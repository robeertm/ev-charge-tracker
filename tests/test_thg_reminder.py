# -*- coding: utf-8 -*-
"""The yearly GHG quota reminder: it stays away once answered, per vehicle and year, and never counts as money.

Real app, temporary database, invented data.
"""
import os
import sys
import tempfile
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
Y = date.today().year - 1


@pytest.fixture
def app(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-thg-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d, SECRET_KEY=os.environ.get('SECRET_KEY') or 'thg-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


@pytest.fixture
def R(app, monkeypatch):
    from services import thg_reminder
    monkeypatch.setattr(thg_reminder, 'LAST_MONTH', 12)        # the page tests hold in every month
    return thg_reminder


@pytest.fixture
def client(app):
    return app.test_client()


def _cars():
    from models.database import Vehicle, db
    first = Vehicle.query.order_by(Vehicle.id.asc()).first()
    second = Vehicle(name='Second car')
    db.session.add(second)
    db.session.commit()
    return first, second


def _quota(vid, a, b, eur=90.0):
    from models.database import ThgQuota, db
    db.session.add(ThgQuota(vehicle_id=vid, year_from=a, year_to=b, amount_eur=eur))
    db.session.commit()


def _shown(client, url='/'):
    return 'action="/thg/reminder"' in client.get(url).get_data(as_text=True).split('id="sec-thg"')[0]


def test_it_asks_from_january_to_march_for_the_year_before(app):
    from services import thg_reminder as R
    vid = _cars()[0].id
    assert [R.year_to_ask([vid], date(2027, m, 1)) for m in (1, 3, 4, 12)] == [2026, 2026, None, None]
    _quota(vid, 2026, 2026)
    assert R.year_to_ask([vid], date(2027, 1, 1)) is None


@pytest.mark.parametrize('what', ['applied', 'hidden'])
def test_an_answer_holds_for_its_year_and_the_next_year_asks_again(app, what):
    from services import thg_reminder as R
    vid = _cars()[0].id
    R.answer([vid], 2026, what)
    assert R.year_to_ask([vid], date(2027, 2, 1)) is None and R.year_to_ask([vid], date(2028, 2, 1)) == 2027
    R.answer([vid], 2026, 'open')
    assert R.year_to_ask([vid], date(2027, 2, 1)) == 2026


def test_every_car_has_its_own_answer(app):
    from services import thg_reminder as R
    a, b = _cars()
    R.answer([a.id], 2026, 'applied')
    assert R.missing([a.id, b.id], 2026) == [b.id]


def test_the_amount_closes_the_open_entry(app):
    from services import thg_reminder as R
    a, b = _cars()
    R.answer([a.id, b.id], 2026, 'applied')
    R.answer([a.id], 2025, 'hidden')
    assert R.open_amounts([a.id, b.id]) == [(a.id, 2026), (b.id, 2026)]
    _quota(a.id, 2026, 2026)
    assert R.open_amounts([a.id, b.id]) == [(b.id, 2026)]


@pytest.mark.parametrize('broken', ['', 'x', '[]', '{"1": 5}', 'null'])
def test_a_broken_note_only_means_it_asks(app, broken):
    from models.database import AppConfig
    from services import thg_reminder as R
    AppConfig.set(R.KEY, broken)
    assert R.missing([1], 2026) == [1] and R.open_amounts([1]) == []


def test_applied_for_on_the_page_stays_away_and_waits_in_the_settings(client, R):
    from models.database import ThgQuota
    assert _shown(client) and _shown(client, '/history')
    r = client.post('/thg/reminder', data={'year': Y, 'answer': 'applied'}, headers={'Referer': 'http://localhost/history?page=2'})
    assert r.status_code == 302 and r.headers['Location'].endswith('/history?page=2')
    for url in ('/', '/history', '/'):
        assert not _shown(client, url), url
    html = client.get('/settings').get_data(as_text=True)
    assert 'ev-thg-open' in html and str(Y) in html.split('ev-thg-open')[1][:900]
    assert ThgQuota.query.count() == 0                                           # no amount, no money
    client.post('/thg/reminder', data={'year': Y, 'answer': 'open', 'vehicle_id': 1}, headers={'Referer': 'http://localhost/settings'})
    assert _shown(client)


def test_the_close_button_is_kept_without_an_open_entry(client, R):
    client.post('/thg/reminder', data={'year': Y, 'answer': 'hidden'})
    assert not _shown(client) and 'ev-thg-open' not in client.get('/settings').get_data(as_text=True)


def test_the_fleet_view_answers_for_every_car_in_use_and_an_archived_car_is_left_alone(client, R):
    from models.database import db
    a, b = _cars()
    with client.session_transaction() as s:
        s['vehicle_filter'] = 'all'
    client.post('/thg/reminder', data={'year': Y, 'answer': 'applied'})
    assert R.missing([a.id, b.id], Y) == []
    R.answer([a.id, b.id], Y, 'open')
    b.is_archived = True
    db.session.commit()
    with client.session_transaction() as s:
        s['vehicle_filter'] = b.id
    assert not _shown(client)


@pytest.mark.parametrize('ref', ['https://evil.example/x', 'http://localhost//evil.example', '', 'javascript:1'])
def test_it_only_ever_leads_back_into_the_app(client, R, ref):
    r = client.post('/thg/reminder', data={'year': Y, 'answer': 'hidden'}, headers={'Referer': ref} if ref else {})
    # a foreign page is turned away by the same-origin guard, everything else lands on the start page
    assert r.status_code == 403 or (r.status_code == 302 and r.headers['Location'].endswith('/') and 'evil' not in r.headers['Location'])


@pytest.mark.parametrize('data', [{}, {'year': 'x'}, {'year': 1999, 'answer': 'applied'}, {'year': Y + 9, 'answer': 'applied'},
                                  {'year': Y, 'answer': 'applied', 'vehicle_id': 999}])
def test_nonsense_changes_nothing(client, R, data):
    assert client.post('/thg/reminder', data=data).status_code == 302
    assert _shown(client) and R._answers() == {}
