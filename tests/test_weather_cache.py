# -*- coding: utf-8 -*-
"""The temperature cache: a request that failed is no weather, and a gap closes by itself.

Up to 3.3.0 a failed request was stored as "no temperature" for good: the day was
missing in the comparison with the temperature, and the range estimate of that day
did not know how cold it was. In the first hour after midnight every request
failed, because the service counts its days in UTC.
"""
import json
import os
import sys
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from flask import Flask                                                       # noqa: E402
from models.database import WeatherCache, db                                  # noqa: E402
from services import weather_service as W                                     # noqa: E402

TODAY = date.today()
AT = (50.0, 10.0)


class Service:
    """Open-Meteo as a stub: ``temps`` by day, ``down`` = it does not answer."""

    def __init__(self):
        self.temps, self.down, self.asked = {}, False, []

    def __call__(self, req, timeout=None):
        q = dict(x.split('=') for x in req.full_url.split('?')[1].split('&'))
        a, b = date.fromisoformat(q['start_date']), date.fromisoformat(q['end_date'])
        self.asked.append((a, b))
        if self.down:
            raise OSError('HTTP Error 400: Bad Request')
        days = [a + timedelta(days=i) for i in range((b - a).days + 1)]
        body = json.dumps({'daily': {'time': [d.isoformat() for d in days],
                                     'temperature_2m_mean': [self.temps.get(d) for d in days]}}).encode()

        class R:
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def read(s): return body
        return R()


@pytest.fixture
def web(monkeypatch):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI='sqlite://', SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    s = Service()
    monkeypatch.setattr(W.urllib.request, 'urlopen', s)
    monkeypatch.setattr(W, '_pause_until', 0.0)
    monkeypatch.setattr(W, '_newest_day', lambda: TODAY)
    with app.app_context():
        db.create_all()
        yield s
        db.session.remove()
        db.drop_all()


def row(d, temp, at):
    db.session.add(WeatherCache(date=d, lat_key='50.00', lon_key='10.00', temp_mean_c=temp, fetched_at=at))
    db.session.commit()


def test_a_failure_is_not_stored_and_pauses(web, monkeypatch):
    web.down = True
    assert W.fetch_temp_for_date(TODAY, *AT) is None
    assert WeatherCache.query.count() == 0
    assert W.fetch_temp_for_date(TODAY, *AT) is None and len(web.asked) == 1      # no second wait on the next page view
    web.down, web.temps[TODAY] = False, 3.5
    monkeypatch.setattr(W, '_pause_until', 0.0)
    assert W.fetch_temp_for_date(TODAY, *AT) == 3.5


def test_a_day_the_service_does_not_know_yet_is_not_asked(web, monkeypatch):
    monkeypatch.setattr(W, '_newest_day', lambda: TODAY - timedelta(days=1))       # 00:30 in Europe
    web.temps = {TODAY - timedelta(days=1): 6.7}
    assert W.fetch_temp_for_date(TODAY, *AT) is None and web.asked == []
    assert W.fetch_range(TODAY - timedelta(days=1), TODAY, *AT) == {(TODAY - timedelta(days=1)).isoformat(): 6.7}


def test_gaps_left_behind_close_in_one_request(web):
    old = [TODAY - timedelta(days=n) for n in (200, 90, 2)]
    for d in old:
        row(d, None, datetime.now() - timedelta(days=2))
        web.temps[d] = 11.0
    row(TODAY - timedelta(days=100), 9.0, datetime.now() - timedelta(days=50))
    got = W.fetch_range(old[0], old[-1], *AT)
    assert [got[d.isoformat()] for d in old] == [11.0] * 3 and len(web.asked) == 1
    assert got[(TODAY - timedelta(days=100)).isoformat()] == 9.0
    assert WeatherCache.query.filter_by(date=old[0]).count() == 1                  # healed in place, no second row


def test_an_empty_answer_waits_before_the_next_question(web):
    d = TODAY - timedelta(days=1)
    assert W.fetch_temp_for_date(d, *AT) is None and len(web.asked) == 1
    assert W.fetch_temp_for_date(d, *AT) is None and len(web.asked) == 1
    WeatherCache.query.filter_by(date=d).one().fetched_at = datetime.now() - timedelta(hours=2)
    web.temps[d] = 4.0
    assert W.fetch_temp_for_date(d, *AT) == 4.0


def test_the_mean_of_a_running_day_is_taken_again_when_it_is_over(web):
    d = TODAY - timedelta(days=1)
    row(d, 1.0, datetime.combine(d, datetime.min.time()) + timedelta(hours=8))
    web.temps[d] = 5.0
    assert W.fetch_temp_for_date(d, *AT) == 5.0
    assert W.fetch_temp_for_date(d, *AT) == 5.0 and len(web.asked) == 1


def test_a_known_value_survives_failures_and_empty_answers(web, monkeypatch):
    d = TODAY - timedelta(days=1)
    row(d, 1.0, datetime.combine(d, datetime.min.time()) + timedelta(hours=8))
    assert W.fetch_temp_for_date(d, *AT) == 1.0                                    # answered without a value
    WeatherCache.query.one().fetched_at = datetime.combine(d, datetime.min.time())
    web.down = True
    assert W.fetch_temp_for_date(d, *AT) == 1.0
