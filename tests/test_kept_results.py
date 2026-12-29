# -*- coding: utf-8 -*-
"""Results kept across requests (services/kept.py): the second page does not
work them out again, and no page ever shows yesterday's answer.

Run with:  python3 -m pytest tests/test_kept_results.py
"""
import os
import sys
import tempfile
import threading
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='ev-kept-'))

from flask import Flask                                                       # noqa: E402
from sqlalchemy import text                                                   # noqa: E402
from models.database import (db, AppConfig, Charge, ParkingEvent, Vehicle, VehicleSync)  # noqa: E402
from services import drive_cost as D, kept, stats_service as S, trips_service as T  # noqa: E402

NOW = datetime.combine(date.today(), datetime.min.time())


@pytest.fixture
def app(tmp_path):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI='sqlite:///%s' % (tmp_path / 'k.db'),
                      SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    app.before_request(kept.begin)
    with app.app_context():
        db.create_all()
        db.session.add(Vehicle(name='Car', brand='Any', battery_kwh=60.0))
        for n in range(4):
            a = NOW - timedelta(days=3) + timedelta(hours=8 + 3 * n)
            db.session.add(ParkingEvent(vehicle_id=1, arrived_at=a, last_seen_at=a, label='other',
                                        departed_at=a + timedelta(hours=2) if n < 3 else None,
                                        lat=50.0 + n / 10.0, lon=10.0, odometer_arrived=1000 + 20 * n,
                                        odometer_departed=1000 + 20 * n))
            db.session.add(VehicleSync(vehicle_id=1, timestamp=a, soc_percent=80 - 5 * n, odometer_km=1000 + 20 * n))
        db.session.commit()
        db.session.remove()
    return app


@pytest.fixture
def work(monkeypatch):
    """How often the two were really worked out."""
    n = {'trips': 0, 'ledger': 0}
    a, b = T._get_trips_uncached, D._build

    def trips(*x, **k):
        n['trips'] += 1
        return a(*x, **k)

    def build(*x, **k):
        n['ledger'] += 1
        return b(*x, **k)
    monkeypatch.setattr(T, '_get_trips_uncached', trips)
    monkeypatch.setattr(D, '_build', build)
    return n


def page(app, then=None):
    with app.test_request_context('/'):
        app.preprocess_request()
        trips, led = T.get_trips(vehicle_id=1), D.ledger(1)
        if then:
            then(trips, led)
        return trips, sum(x.km for x in led.days.values())


def test_the_second_page_works_nothing_out(app, work):
    one, two = page(app), page(app)
    assert work == {'trips': 1, 'ledger': 1}
    assert one == two and len(one[0]) == 3 and one[1] == 60


def test_a_page_may_change_its_copy(app, work):
    def spoil(trips, led):
        trips[0]['km'] = 999
        led.days.clear()
    page(app, spoil)
    trips, km = page(app)
    assert trips[0]['km'] == 20 and km == 60 and work['trips'] == 1


@pytest.mark.parametrize('change', ['orm', 'sql', 'delete', 'setting', 'charge', 'engine'])
def test_every_kind_of_write_is_seen_on_the_next_page(app, work, change):
    page(app)
    with app.app_context():
        if change == 'orm':
            db.session.get(ParkingEvent, 2).odometer_departed = 1025
        elif change == 'sql':
            db.session.execute(text('UPDATE parking_events SET odometer_departed = 1025 WHERE id = 2'))
        elif change == 'delete':
            ParkingEvent.query.filter_by(id=4).delete()
        elif change == 'charge':
            db.session.add(Charge(vehicle_id=1, date=date.today(), kwh_loaded=10.0, charge_type='AC'))
        elif change == 'setting':
            AppConfig.set('home_lat', '50.0')
        if change == 'engine':
            with db.engine.begin() as c:
                c.execute(text('UPDATE parking_events SET odometer_departed = 1025 WHERE id = 2'))
        db.session.commit()
    with app.app_context():
        fresh = T._get_trips_uncached(vehicle_id=1)
    n = work['trips']
    assert page(app)[0] == fresh and work['trips'] == n + 1


def test_a_write_taken_back_and_a_note_change_nothing(app, work):
    page(app)
    with app.app_context():
        db.session.execute(text('UPDATE parking_events SET odometer_departed = 5 WHERE id = 2'))
        db.session.rollback()
        AppConfig.set('last_force_refresh_at', 'x')
        AppConfig.set('vehicle_1_last_poll', 'y')
        db.session.commit()
    page(app)
    assert work == {'trips': 1, 'ledger': 1}


def test_a_page_sees_its_own_uncommitted_change_and_keeps_nothing(app, work):
    page(app)
    with app.test_request_context('/'):
        app.preprocess_request()
        db.session.get(ParkingEvent, 2).odometer_departed = 1025
        db.session.flush()
        inside = T.get_trips(vehicle_id=1)
        db.session.rollback()
    assert work['trips'] == 2
    assert page(app)[0] != inside and work['trips'] == 2


def test_a_write_during_a_page_does_not_leave_its_old_rows_behind(app, work):
    def write():
        with app.app_context():
            db.session.get(ParkingEvent, 2).odometer_departed = 1025
            db.session.commit()
    with app.test_request_context('/'):
        app.preprocess_request()
        held = ParkingEvent.query.all()             # rows of before, still in the session
        t = threading.Thread(target=write)
        t.start()
        t.join()
        T.get_trips(vehicle_id=1)
        assert held
    with app.app_context():
        fresh = T._get_trips_uncached(vehicle_id=1)
    assert page(app)[0] == fresh


def test_the_next_day_is_another_result(app, work, monkeypatch):
    page(app)
    monkeypatch.setattr(D, '_this_hour', lambda: (date.today() + timedelta(days=1), 0))
    page(app)
    assert work == {'trips': 1, 'ledger': 2}


def test_after_a_sync_the_answer_is_ready_before_the_page_asks(app, work):
    page(app)
    with app.app_context():
        db.session.add(VehicleSync(vehicle_id=1, timestamp=NOW, soc_percent=40, odometer_km=1100))
        db.session.commit()
    with app.app_context():
        assert kept.refresh() == 2 and kept.refresh() == 0
    n = dict(work)
    assert page(app)[1] == 100 and work == n


def test_another_language_is_another_answer(app, work):
    # a charging stop nobody named is called in words, in the language of the page
    from services import i18n
    before = i18n.get_language()
    try:
        i18n.set_language('de')
        page(app)
        i18n.set_language('en')
        page(app)
        assert work == {'trips': 2, 'ledger': 2}
    finally:
        i18n.set_language(before)


def test_background_code_never_gets_a_kept_list(app, work):
    with app.app_context():
        T.get_trips(vehicle_id=1)
        T.get_trips(vehicle_id=1)
    assert work['trips'] == 2


def test_the_dashboard_figures_are_the_same_with_and_without(app):
    def figures():
        with app.test_request_context('/'):
            app.preprocess_request()
            return S.get_summary_stats(1), S.get_overview_tiles(1)
    first, again = figures(), figures()
    with app.app_context():
        kept._state().entries.clear()
    assert first == again == figures()
