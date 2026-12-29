# -*- coding: utf-8 -*-
"""What a parked car uses per night and place (services/standing.py), the range
of a full battery by week (services/full_range.py), and the odometer that
comes later than the state of charge (services/drive_cost.py).

Run with:  python3 -m pytest tests/test_battery_over_time.py
"""
import os
import sys
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'tests', 'fixtures')]

from services import drive_cost as D                                  # noqa: E402
from services import full_range as R                                  # noqa: E402
from services import standing as S                                    # noqa: E402
from services.drive_cost import Day, Ledger, Reading                  # noqa: E402

D0 = date(2026, 11, 2)


def day(n):
    return D0 + timedelta(days=n)


def at(n, hour, minute=0):
    return datetime.combine(day(n), datetime.min.time()) + timedelta(hours=hour, minutes=minute)


def ledger(parks, source='report', price=0.5, idle=()):
    led = Ledger(first=D0, price=price, reported=source == 'report', idle=list(idle))
    for n, park in parks.items():
        led.days[day(n)] = Day(day=day(n), kwh=park + 5, park=park, cost=(park + 5) * price,
                               cost_park=park * price, source=source)
    return led


def test_the_makers_figure_of_a_day_goes_to_the_places_by_hours():
    stops = [(at(0, 0), at(1, 8), 'home'), (at(1, 8), at(1, 14), 'work'), (at(1, 14), at(3, 0), 'home')]
    got = S.lay_out(stops, ledger({0: 1.2, 1: 2.4, 2: 0.6}), day(0), day(2))
    by = {}
    for r in got['stops']:
        by[r['place']] = by.get(r['place'], 0) + r['kwh']
    assert by['work'] == pytest.approx(0.6) and by['home'] == pytest.approx(3.6)
    assert sum(r['cost'] for r in got['stops']) == pytest.approx(4.2 * 0.5)
    assert got['open'] == {'kwh': 0.0, 'cost': 0.0}


def test_what_the_display_showed_goes_to_the_stop_it_fell_at():
    stops = [(at(0, 0), at(1, 8), 'home'), (at(1, 8), at(2, 0), 'work')]
    led = ledger({0: 0.0, 1: 2.0}, idle=[(at(1, 9), at(1, 15), 1.6)])
    home, work = S.lay_out(stops, led, day(0), day(1))['stops']
    assert work['kwh'] == pytest.approx(1.6 + 0.4 * 16 / 24) and home['kwh'] == pytest.approx(0.4 * 8 / 24)


def test_the_night_belongs_to_the_day_it_ends_on():
    led = ledger({0: 2.4, 1: 2.4, 2: 2.4})
    got = S.lay_out([(at(0, 18), at(1, 7), 'home'), (at(1, 8), at(1, 9), 'shop'), (at(1, 20), at(2, 7), 'hotel')],
                    led, day(0), day(2))
    assert [(d, n['place'], n['hours']) for d, n in sorted(got['nights'].items())] == \
        [(day(1), 'home', 13.0), (day(2), 'hotel', 11.0)]


def test_standing_without_a_known_stop_is_not_lost():
    got = S.lay_out([(at(0, 0), at(1, 0), 'home')], ledger({0: 1.0, 1: 3.0}), day(0), day(1))
    assert got['open']['kwh'] == pytest.approx(3.0) and got['open']['cost'] == pytest.approx(1.5)


@pytest.mark.parametrize('kwh,hit', [(6.0, True), (3.0, False)])     # 80 kWh: four points are 3.2
def test_only_a_night_far_out_is_an_outlier(kwh, hit):
    nights = {day(n): {'kwh': 0.8 if n % 3 == 0 else 0.0, 'hours': 10.0} for n in range(20)}
    nights[day(20)] = {'kwh': kwh, 'hours': 10.0}
    assert (list(S.outliers(nights, 80.0)) == [day(20)]) is hit
    if not hit:
        assert S.outliers(nights, 80.0) == {}


def test_a_few_nights_are_no_habit():
    nights = {day(n): {'kwh': 0.0 if n else 9.0, 'hours': 10.0} for n in range(5)}
    assert S.outliers(nights, 80.0) == {}


def test_the_range_of_a_week_is_the_median_and_a_low_battery_does_not_count():
    rows = [(at(0, 8), 50, 200), (at(1, 8), 80, 328), (at(2, 8), 60, 240), (at(3, 8), 90, 90 * 9),
            (at(4, 8), 10, 90), (at(7, 8), 50, 210)]
    assert R.from_readings(rows) == {day(0): pytest.approx(405.0)}


def test_without_a_stated_range_the_consumption_gives_it():
    led = Ledger(first=D0, km_from=D0)
    for n in range(7):
        led.days[day(n)] = Day(day=day(n), kwh=8.0, km=40.0)
    led.days[day(8)] = Day(day=day(8), kwh=2.0, km=10.0)
    assert R.from_books(led, 60.0) == {day(0): pytest.approx(300.0)}


@pytest.mark.parametrize('later,gap,moved', [(101, 10, True), (101, 200, False), (20, 10, False)])
def test_an_odometer_that_comes_later_still_belongs_to_the_drive(later, gap, moved):
    t = at(0, 8)
    reads = [Reading(t, 82, 1000), Reading(t + timedelta(minutes=90), 57, 1000),
             Reading(t + timedelta(minutes=90 + gap), 57, 1000 + later), Reading(t + timedelta(hours=9), 57, 1000 + later)]
    led = D.compute([], reads, 80.0, today=day(1))
    parked, driven = led.days[day(0)].park, led.days[day(0)].kwh - led.days[day(0)].park
    assert led.days[day(0)].kwh >= 20.0 - 0.01
    if moved:
        assert parked == pytest.approx(0) and driven == pytest.approx(20.0) and not led.idle
    else:
        assert parked == pytest.approx(20.0) and sum(x[2] for x in led.idle) == pytest.approx(20.0)


@pytest.fixture
def web(fresh_app_modules, tmp_path):
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=str(tmp_path), SECRET_KEY='battery-test')
    from app import create_app
    app = create_app()
    app.config['TESTING'] = True
    from trip_cost_seed import seed
    with app.app_context():
        vid = seed()[0]
    return app, vid


def _ask(app, vid):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess['vehicle_filter'], sess['cw_shown'] = vid, True
    return c, c.get('/api/battery-over-time').get_json()


def test_the_dashboard_gets_both_and_the_total_is_the_books(web):
    from models.database import db, VehicleSync
    app, vid = web
    noon = datetime.combine(date.today(), datetime.min.time()) + timedelta(hours=12)
    with app.app_context():
        for week in range(60):
            for n in range(3):
                db.session.add(VehicleSync(vehicle_id=vid, timestamp=noon - timedelta(weeks=week + 2, hours=n),
                                           soc_percent=50, estimated_range_km=200 if week < 10 else 210))
        db.session.commit()
    c, got = _ask(app, vid)
    r, s = got['range'], got['standing']
    assert r['source'] == 'car' and r['km'] == 400 and r['best']['km'] == 420 and r['year_ago'] == 420
    assert r['change_pct'] == pytest.approx(-4.8)
    assert s['measured'] is False and s['at'] == 'plug' and s['note'] is None 
    # tonight counts from three o'clock on
    assert s['days'] - 2 <= len(s['nights']) <= s['days'] - 1
    assert sum(p['kwh'] for p in s['places']) == pytest.approx(s['all']['kwh'], abs=.2)
    with app.app_context():
        from services import drive_cost
        led = drive_cost.ledger(vid)
        assert s['all']['eur'] + s['open_eur'] == pytest.approx(sum(x.cost_park for x in led.days.values()), abs=.03)
    page = c.get('/').get_data(as_text=True)
    assert 'id="fullRangeChart"' in page and 'id="standChart"' in page and 'dash.full_range' not in page


def test_a_car_that_went_silent_shows_no_nights(web):
    app, vid = web
    with app.app_context():
        assert S.card(vid, date.today() - timedelta(days=60)) is None
        from models.database import db, ParkingEvent, VehicleSync
        for m, cols in ((VehicleSync, ('timestamp', 'confirmed_at')), (ParkingEvent, ('arrived_at', 'departed_at'))):
            for x in m.query.all():
                for f in cols:
                    if getattr(x, f):
                        setattr(x, f, getattr(x, f) - timedelta(days=90))
        db.session.commit()
        from services import standing
        assert standing.card(vid) is None


def test_an_empty_installation_answers_with_nothing(fresh_app_modules, tmp_path):
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=str(tmp_path), SECRET_KEY='battery-test')
    from app import create_app
    got = create_app().test_client().get('/api/battery-over-time').get_json()
    assert got['range'] is None and got['standing'] is None
