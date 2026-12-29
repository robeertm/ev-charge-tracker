# -*- coding: utf-8 -*-
"""The same question gets the same answer on every page, and a figure that
cannot be right is not shown: cost per 100 km on dashboard and report, trips
from two sources, the average price with unpriced or foreign charges, short
days, recuperation, the calendar week and the range.

Run with:  python3 -m pytest tests/test_one_truth.py
"""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='ev-truth-'))

from flask import Flask                                                       # noqa: E402
from models.database import (db, Charge, Vehicle, VehicleSync, VehicleTrip)   # noqa: E402
from services import drive_cost as D, highlights_service as H, report_range as R  # noqa: E402
from services import stats_service as S, trips_service as T, units            # noqa: E402

TODAY = date.today()
FIRST = date(2015, 1, 1)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI='sqlite://', SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()
    units.set_currency('EUR')


def car(**kw):
    v = Vehicle(name='Car', brand='Any', battery_kwh=kw.pop('battery_kwh', 60.0), **kw)
    db.session.add(v)
    db.session.commit()
    return v.id


def charge(vid, days_ago, kwh, eur, odo=None, **kw):
    db.session.add(Charge(vehicle_id=vid, date=TODAY - timedelta(days=days_ago), kwh_loaded=kwh, total_cost=eur,
                          eur_per_kwh=None if eur is None else eur / kwh, odometer=odo,
                          charge_type=kw.pop('kind', 'AC'), **kw))


def sync(vid, days_ago, hour, soc, odo):
    t = datetime.combine(TODAY - timedelta(days=days_ago), datetime.min.time()) + timedelta(hours=hour)
    db.session.add(VehicleSync(vehicle_id=vid, timestamp=t, soc_percent=soc, odometer_km=odo))


def report(a, vid=None, b=TODAY):
    return R.build_report(a, b, vehicle_id=vid)['summary']


# ── cost per 100 km ─────────────────────────────────────────────────────
def test_report_over_everything_shows_the_dashboards_cost_per_100_km(app):
    vid = car()
    for i in range(10):                     # charged for two years, the odometer known only lately
        charge(vid, 700 - 30 * i, 40.0, 20.0)
    for i in range(5):
        charge(vid, 80 - 20 * i, 40.0, 8.0, odo=20000 + 200 * i)
    db.session.commit()
    s = S.get_summary_stats(vid)
    r = report(FIRST, vid)
    assert s['cost_per_100km'] > 0
    assert r['avg_eur_per_100km'] == s['cost_per_100km'] and r['per_100km_lifetime'] is True


def test_the_car_never_drove_more_than_its_odometer_says(app):
    vid = car()
    # 1 600 kWh over the years at the 15 kWh/100 km of today would be 10 667 km;
    # the odometer says 9 000: 500 EUR / 9 000 km = 5.56, not 4.69
    charge(vid, 900, 1450.0, 450.0)
    charge(vid, 60, 50.0, 16.67, odo=8000)
    charge(vid, 30, 50.0, 16.67, odo=8500)
    charge(vid, 1, 50.0, 16.66, odo=9000)
    db.session.commit()
    s = S.get_summary_stats(vid)
    assert s['consumption_with_recup'] == 15.0
    assert s['cost_per_100km'] == pytest.approx(500 / 90.0, abs=0.01)


# ── trips from two sources ──────────────────────────────────────────────
def test_days_the_feed_does_not_cover_come_from_the_driving_log(app, monkeypatch):
    vid = car()
    charge(vid, 9, 20.0, 5.0)
    feed_day, log_day = TODAY - timedelta(days=8), TODAY - timedelta(days=2)
    for n, km in enumerate((12.0, 8.0)):
        db.session.add(VehicleTrip(vehicle_id=vid, trip_date=feed_day, distance_km=km, drive_minutes=10,
                                   start_time=datetime.combine(feed_day, datetime.min.time()) + timedelta(hours=8 + n)))
    db.session.commit()

    def row(day, km):
        return {'vehicle_id': vid, 'km': km, 'regen_kwh': 0, 'from': {'departed_at': day.isoformat() + 'T08:00:00'}}
    # the log knows both days; the day of the feed must not count twice
    monkeypatch.setattr(T, 'get_trips', lambda **kw: [row(feed_day, 20.0), row(log_day, 30.0), row(log_day, 5.0)])
    data = R.build_report(TODAY - timedelta(days=9), TODAY, vehicle_id=vid)
    s = data['summary']
    assert s['count_trips'] == 4 == sum(data['series']['trips_count'])
    assert s['trip_km'] == 55.0
    assert data['highlights']['longest_trip']['km'] == 30.0


# ── average price ───────────────────────────────────────────────────────
def test_the_average_price_is_formed_over_priced_charges_only(app):
    vid = car()
    charge(vid, 3, 10.0, 4.0)
    charge(vid, 2, 90.0, None)
    db.session.commit()
    assert S.get_summary_stats(vid)['avg_eur_per_kwh'] == 0.4
    assert report(TODAY - timedelta(days=5), vid)['avg_eur_per_kwh'] == 0.4
    assert S.get_ac_dc_stats(vid)['AC']['avg_eur_per_kwh'] == 0.4


def test_no_price_at_all_is_not_a_price_of_zero(app):
    vid = car()
    charge(vid, 2, 30.0, None)
    charge(vid, 1, 12.0, 0.0, kind='PV')
    db.session.commit()
    kinds = S.get_ac_dc_stats(vid)
    assert kinds['AC']['avg_eur_per_kwh'] is None       # unknown
    assert kinds['PV']['avg_eur_per_kwh'] == 0          # known, and free


def test_another_currency_is_in_no_sum(app):
    vid = car()
    charge(vid, 1, 10.0, 3.0)
    charge(vid, 1, 10.0, 70.0, currency='CZK')
    charge(vid, 1, 10.0, 3.0, currency='eur')
    db.session.commit()
    day = TODAY - timedelta(days=1)
    m = [x for x in S.get_monthly_stats(vid) if (x['year'], x['month']) == (day.year, day.month)][0]
    y = [x for x in S.get_yearly_stats(vid) if x['year'] == day.year][0]
    data = R.build_report(day, day, vehicle_id=vid)
    assert m['cost'] == y['cost'] == S.get_ac_dc_stats(vid)['AC']['total_cost'] == 6.0
    assert data['summary']['charges_cost_eur'] == 6.0 and sum(data['charge_type']['cost']) == 6.0
    assert m['cost_per_kwh'] == 0.3 and data['summary']['avg_eur_per_kwh'] == 0.3
    assert m['kwh'] == 30.0                             # the energy counts all the same


# ── a short day ─────────────────────────────────────────────────────────
def test_five_kilometres_do_not_read_sixty_kwh_per_100_km(app):
    vid = car(battery_kwh=77.0)
    odo = 1000
    for d in range(12, 2, -2):                          # 100 km for 26 points of 77 kWh: 20 kWh/100 km
        sync(vid, d, 7, 90, odo)
        sync(vid, d, 19, 64, odo + 100)
        odo += 100
        charge(vid, d - 1, 22.2, 6.0, soc_from=64, soc_to=90, charge_hour=1, charge_end_hour=4)
    sync(vid, 1, 7, 90, odo)
    sync(vid, 1, 19, 86, odo + 5)                       # a cold start: 4 points, 3 kWh for 5 km
    db.session.commit()
    day = TODAY - timedelta(days=1)
    s = report(day, vid, day)
    assert s['drive']['road_only'] is True and s['road_only'] is True
    assert 15 < s['drive']['per100'] < 30 and s['avg_efficiency_kwh_per_100km'] < 30
    assert s['drive']['battery_kwh'] == pytest.approx(3.1, abs=0.1)     # what the day took stays whole
    longer = report(TODAY - timedelta(days=12), vid, TODAY)
    assert longer['drive']['road_only'] is False


# ── recuperation ────────────────────────────────────────────────────────
def test_kilometres_by_recuperation_are_one_figure(app):
    vid = car()
    for i in range(6):
        charge(vid, 100 - 15 * i, 30.0, 9.0, odo=5000 + 150 * i)
        db.session.add(VehicleSync(vehicle_id=vid, timestamp=datetime.combine(TODAY - timedelta(days=100 - 15 * i),
                       datetime.min.time()), regen_cumulative_kwh=10.0 + 20 * i, odometer_km=5000 + 150 * i))
    db.session.commit()
    s = S.get_summary_stats(vid)
    assert s['recup_extra_km'] > 0
    assert s['regen_stats']['lifetime_km_equiv'] == s['recup_extra_km']
    assert abs(S.get_regen_stats(vid)['lifetime_km_equiv'] - s['recup_extra_km']) <= 1


def test_a_period_never_recuperates_more_than_there_was_altogether(app, monkeypatch):
    vid = car()
    charge(vid, 9, 20.0, 5.0)
    db.session.commit()
    day = TODAY - timedelta(days=1)
    rows = [{'vehicle_id': vid, 'km': 10.0, 'regen_kwh': 6.0, 'from': {'departed_at': day.isoformat() + 'T0%d:00:00' % h}}
            for h in (7, 8)]
    monkeypatch.setattr(T, 'get_trips', lambda **kw: rows)
    monkeypatch.setattr(S, 'regen_total', lambda vehicle_id=None: 9.0)
    data = R.build_report(TODAY - timedelta(days=9), TODAY, vehicle_id=vid)
    assert data['summary']['total_regen_kwh'] == 9.0
    assert sum(data['series']['regen_kwh']) == pytest.approx(9.0, abs=0.02)


def test_the_old_fixed_rate_is_a_default_not_the_owners_figure(app):
    from services.vehicle_figures import static_recup_rate
    assert static_recup_rate(car(recuperation_kwh_per_km=0.086))[1] == 'default'
    assert static_recup_rate(car(recuperation_kwh_per_km=0.05)) == (0.05, 'configured')


# ── calendar week ───────────────────────────────────────────────────────
@pytest.mark.parametrize('today, label', [(date(2025, 12, 30), 'KW 1/2026'), (date(2027, 1, 2), 'KW 53/2026'),
                                          (date(2026, 7, 1), 'KW 27/2026')])
def test_the_week_carries_the_year_it_belongs_to(app, monkeypatch, today, label):
    class Day(date):
        @classmethod
        def today(cls):
            return cls(today.year, today.month, today.day)
    monkeypatch.setattr(R, 'date', Day)
    assert R.resolve_range('week', lang='de')[2] == label


# ── range ───────────────────────────────────────────────────────────────
def test_winter_is_not_counted_twice(app):
    # 20 kWh/100 km measured in a cold month, and it is as cold today
    r = H.calculate_range(50, 60, 20.0, temp_c=2.0, base_temp_c=2.0)
    assert r['range_km'] == 150 and r['temp_factor'] == 1.0
    colder = H.calculate_range(50, 60, 20.0, temp_c=-8.0, base_temp_c=12.0)
    assert colder['range_km'] < 150 < H.calculate_range(50, 60, 20.0, temp_c=20.0, base_temp_c=2.0)['range_km']
    assert H.calculate_range(50, 60, 20.0, temp_c=2.0)['range_km'] == 150        # weather then unknown


def test_no_step_in_the_temperature_curve():
    f = [H._temp_factor(t / 2) for t in range(-60, 100)]
    assert max(abs(a - b) for a, b in zip(f, f[1:])) < 0.02 and min(f) == 1.0


def test_the_range_uses_what_left_the_battery(app):
    vid = car(battery_kwh=80.0)
    sync(vid, 5, 7, 90, 1000)
    sync(vid, 5, 19, 40, 1200)                          # 40 kWh over 200 km
    db.session.commit()
    c = H.range_consumption(vid)
    assert c['per100'] == pytest.approx(20.0, abs=0.1) and c['temp_c'] is None
    assert D.window(TODAY - timedelta(days=30), TODAY, vid)['km'] == 200


# ── every kind of source ────────────────────────────────────────────────
@pytest.mark.parametrize('model, feed, counter, currency', [
    ('Niro EV', True, True, 'EUR'),         # trip feed and a recuperation counter
    ('Enyaq', True, False, 'CZK'),          # trip feed, no counter
    ('G6', False, False, 'NOK'),            # state of charge and odometer only
])
def test_dashboard_and_report_agree_whatever_the_car_sends(app, model, feed, counter, currency):
    """Invented figures: eight days of 50 km, 9 kWh each, charged every other
    night. Dashboard, report over all time and report of the year agree."""
    units.set_currency(currency)
    vid = car(battery_kwh=60.0, model=model)
    odo, regen = 5000, 0.0
    for d in range(9, 1, -1):
        odd = d % 2
        top = 80 if odd else 65
        sync(vid, d, 7, top, odo)
        db.session.flush()
        odo, regen = odo + 50, regen + 2.0
        sync(vid, d, 19, top - 15, odo)
        if feed:
            db.session.add(VehicleTrip(vehicle_id=vid, trip_date=TODAY - timedelta(days=d), distance_km=50.0,
                                       drive_minutes=45, start_time=datetime.combine(
                                           TODAY - timedelta(days=d), datetime.min.time()) + timedelta(hours=8)))
        if not odd:
            charge(vid, d - 1, 20.0, 6.0, odo=odo, soc_from=50, soc_to=80, charge_hour=1, charge_end_hour=4)
    if counter:
        for i, row in enumerate(VehicleSync.query.order_by(VehicleSync.timestamp).all()):
            row.regen_cumulative_kwh = 100.0 + i
    db.session.commit()
    s, a = S.get_summary_stats(vid), report(FIRST, vid)
    assert s['km_basis'] == 400 == a['total_km']
    assert 15 <= s['consumption_with_recup'] <= 25
    assert a['avg_efficiency_kwh_per_100km'] == pytest.approx(s['consumption_with_recup'], abs=0.01)
    assert a['avg_eur_per_100km'] == s['cost_per_100km'] > 0
    assert s['avg_eur_per_kwh'] == 0.3 and a['avg_eur_per_kwh'] == 0.3
    if feed:
        assert a['count_trips'] == 8 and a['trip_km'] == 400
    if counter:
        assert s['measured_regen_kwh'] == 15.0
    y = report(date(TODAY.year, 1, 1), vid)
    if TODAY - timedelta(days=9) >= date(TODAY.year, 1, 1):
        assert y['avg_efficiency_kwh_per_100km'] == a['avg_efficiency_kwh_per_100km']
