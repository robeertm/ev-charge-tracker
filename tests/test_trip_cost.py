# -*- coding: utf-8 -*-
"""What a single trip used and cost (services/trip_cost.py): the trips of a
day, the drives outside the log, the standing and the base fee are the day of
the report, to the cent.

Run with:  python3 -m pytest tests/test_trip_cost.py -n 2
"""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'tests', 'fixtures')]
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='ev-tripcost-'))

from flask import Flask                                                                # noqa: E402
from models.database import db, Vehicle                                                # noqa: E402
from services import drive_cost as D, trip_cost as T, units                            # noqa: E402
from services.report_range import build_report                                         # noqa: E402
from services.trips_service import get_trips                                           # noqa: E402
from trip_cost_seed import seed                                                       # noqa: E402

TODAY = date.today()
CAP = 80.0


def trip(day, hour, km, soc=None, guessed=False, end=None, **kw):
    a = datetime.combine(day, datetime.min.time()) + timedelta(hours=hour)
    b = end or a + timedelta(minutes=30)
    return {'from': {'id': None, 'departed_at': a.isoformat()}, 'to': {'id': None, 'arrived_at': b.isoformat()},
            'km': km, 'soc_used': soc, 'soc_estimated': guessed, 'vehicle_id': 1, **kw}


def ledger(*days):
    led = D.Ledger()
    for x in days:
        led.days[x.day] = x
    return led


def day(d, km, kwh, park=0.0, source='soc', price=0.4):
    return D.Day(d, kwh=kwh, park=park, drive=kwh - park, source=source, km=km, cost=kwh * price,
                 cost_park=park * price, plug=kwh / 0.9)


D1, D2, D3 = date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 4)


def test_printed_parts_add_up_to_the_printed_total():
    for total, parts, nd in ((10.0, [1, 1, 1], 2), (8.32, [27, 60, 0.4], 2), (0.1, [1, 1, 1], 1), (0, [1, 2], 2)):
        got = T.split_round(total, parts, nd)
        assert round(sum(got), nd) == total and len(got) == len(parts)
        assert all(abs(g - p / sum(parts) * total) <= 10 ** -nd for g, p in zip(got, parts))
    assert T.split_round(5.0, [0, 0], 2) == [0.0, 0.0]


def test_the_state_of_charge_says_which_trip_took_more():
    led = ledger(day(D1, 87, 19.2))
    a, b = T.share([trip(D1, 8, 27, 9), trip(D1, 17, 60, 15)], led, CAP)
    assert a['kwh'] == pytest.approx(7.2) and b['kwh'] == pytest.approx(12.0)
    assert a['cost'] + b['cost'] == pytest.approx(19.2 * 0.4)
    assert not a['sure'] and not b['sure']


def test_on_a_measured_day_it_only_compares_the_trips():
    # the maker says 24.7 kWh, the display fell by 16 points (12.8 kWh): the trip
    # without a reading of its own must not get what the display did not show
    led = ledger(day(D1, 87, 24.7, source='report'))
    got = T.share([trip(D1, 7, 21, 6), trip(D1, 9, 26, 5.8, True), trip(D1, 12, 23, 6), trip(D1, 17, 17, 4)], led, CAP)
    assert sum(p['kwh'] for p in got) == pytest.approx(24.7)
    assert got[1]['kwh'] / 26 == pytest.approx(24.7 / 87)


def test_a_drop_of_the_display_that_cannot_be_the_trip_is_ignored():
    led = ledger(day(D1, 112, 22.4))
    a, b = T.share([trip(D1, 8, 100, 0), trip(D1, 17, 12, 36)], led, CAP)
    assert a['kwh'] == pytest.approx(20.0) and b['kwh'] == pytest.approx(2.4)


def test_the_only_trip_of_a_measured_day_is_no_estimate():
    led = ledger(day(D1, 40, 8.0, source='report'), day(D2, 40, 8.0))
    a, b = T.share([trip(D1, 8, 40), trip(D2, 8, 40)], led, CAP)
    assert a['sure'] and not b['sure']


def test_drives_the_log_does_not_know_stay_visible_and_standing_stays_out():
    led = ledger(day(D1, 60, 13.0, park=1.0))
    a, rest = T.share([trip(D1, 8, 40)], led, CAP)
    assert rest['trip'] is None and rest['km'] == 20
    assert a['kwh'] == pytest.approx(8.0) and rest['kwh'] == pytest.approx(4.0)


def test_a_trip_over_midnight_goes_where_the_books_have_its_kilometres():
    late = trip(D1, 23, 80, end=datetime(2026, 3, 3, 1))
    led = ledger(day(D1, 30, 6.0), day(D2, 80, 16.0), day(D3, 10, 2.0))
    got = T.share([trip(D1, 9, 30), late], led, CAP)
    assert sum(p['kwh'] for p in got if p['trip'] == 0) == pytest.approx(6.0)
    assert sum(p['kwh'] for p in got if p['trip'] == 1) == pytest.approx(16.0)


def test_several_days_without_a_word_from_the_car():
    long = trip(D1, 9, 300, end=datetime(2026, 3, 4, 20))
    led = ledger(day(D2, 150, 30.0), day(D3, 150, 30.0))
    got = T.share([long], led, CAP)
    assert {p['trip'] for p in got} == {0} and sum(p['kwh'] for p in got) == pytest.approx(60.0)


# ── with a database ───────────────────────────────────────────────────
@pytest.fixture
def ctx():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI='sqlite://', SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()
    units.set_currency('EUR')


@pytest.mark.parametrize('cars,vid', [(1, 1), (2, 2), (2, None)])
def test_a_day_is_the_day_of_the_report_to_the_cent(ctx, cars, vid):
    seed(cars=cars)
    trips = get_trips(vehicle_id=vid)
    days = T.for_trips(trips, vid)
    assert len(days) == 5 and all(t['use'] for t in trips)
    assert len(trips) == 10 * (cars if vid is None else 1)      # two cars never share a trip
    for iso, x in days.items():
        d = date.fromisoformat(iso)
        drive = build_report(d, d, vehicle_id=vid)['summary']['drive']
        assert x['eur'] == drive['total_eur'] > 0 and x['kwh'] == drive['kwh']
        assert round(sum(p['eur'] for p in x['parts']), 2) == x['eur']
        assert round(sum(p['kwh'] for p in x['parts']), 1) == x['kwh']
        mine = [t['use'] for t in trips if t['from']['departed_at'][:10] == iso]
        assert round(sum(u['eur'] for u in mine), 2) == x['parts'][0]['eur']
        assert round(sum(u['kwh'] for u in mine), 1) == x['parts'][0]['kwh']
        for t in trips:
            u = t['use']
            assert u['est'] and u['eur100'] == pytest.approx(u['eur'] / t['km'] * 100, abs=0.06)


def test_a_page_of_the_log_shows_the_same_figures_as_the_whole(ctx):
    seed()
    whole = get_trips(vehicle_id=1)
    T.for_trips(whole, 1)
    part = get_trips(limit=3, vehicle_id=1)
    days = T.for_trips(part, 1)
    assert [t['use'] for t in part] == [t['use'] for t in whole[:3]]
    assert len(days) == 2


def test_nothing_known_is_empty_not_an_error(ctx):
    assert T.for_trips([], None) == {}
    db.session.add(Vehicle(name='New'))
    db.session.commit()
    t = trip(TODAY, 1, 12)
    assert T.for_trips([t], 1) == {} and t['use'] is None
    assert T.rows_by_day([{'gap': None, 'trip': t}], {})[0]['day']['sums'] is None
