# -*- coding: utf-8 -*-
"""The report, the dashboard figures and the API on top of the books of the
battery (services/drive_cost.py) — with a database, for a car that nobody
entered anything for, and in a country without the euro.

Run with:  python3 -m pytest tests/test_drive_cost_report.py -n 2
"""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='ev-drive-'))

from flask import Flask                                                       # noqa: E402
from models.database import (db, AppConfig, Charge, Vehicle, VehicleSync)     # noqa: E402
from services import drive_cost as D, units                                   # noqa: E402
from services.report_range import build_report, resolve_range                 # noqa: E402

TODAY = date.today()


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


def car(brand='', model='', **kw):
    v = Vehicle(name='Car', brand=brand, model=model, **kw)
    db.session.add(v)
    db.session.commit()
    return v.id


def sync(vid, days_ago, hour, soc, odo):
    t = datetime.combine(TODAY - timedelta(days=days_ago), datetime.min.time()) + timedelta(hours=hour)
    db.session.add(VehicleSync(vehicle_id=vid, timestamp=t, soc_percent=soc, odometer_km=odo))


def logged(vid, days_ago, hour, frm, to, eur, kwh, **kw):
    db.session.add(Charge(vehicle_id=vid, date=TODAY - timedelta(days=days_ago), charge_hour=hour,
                          charge_end_hour=hour + 1, soc_from=frm, soc_to=to, total_cost=eur,
                          eur_per_kwh=(eur / kwh if eur is not None else None), kwh_loaded=kwh,
                          charge_type=kw.pop('kind', 'AC'), **kw))


def a_week(vid, with_charge=True):
    sync(vid, 5, 7, 30, 1000)
    if with_charge:
        logged(vid, 5, 20, 30, 90, 20.0, 50.0)
    sync(vid, 4, 7, 90, 1000)
    sync(vid, 4, 19, 60, 1100)
    sync(vid, 0, 0, 60, 1100)
    sync(vid, 0, 1, 40, 1180)
    db.session.commit()


def test_today_without_a_charge_costs_what_was_driven(app):
    vid = car('Any', 'Car', battery_kwh=75.0)
    a_week(vid)
    r = build_report(TODAY, TODAY, vehicle_id=vid)
    s, d = r['summary'], r['summary']['drive']
    assert s['count_charges'] == 0 and s['total_cost'] == 0
    assert s['total_km'] == 80
    assert d['battery_kwh'] == 15.0 and d['known'] and d['estimated']
    assert d['total_eur'] == d['power_eur'] == pytest.approx(15.0 * 20.0 / 45.0, abs=0.01)
    assert s['avg_eur_per_100km'] == pytest.approx(d['power_eur'] / 80 * 100, abs=0.02)
    assert d['per100'] == pytest.approx(s['avg_efficiency_kwh_per_100km'], abs=0.06) and d['per100'] > 15
    # compared with fuel: minus what the electricity cost, not minus nothing
    assert s['cost_saved_eur'] == pytest.approx(s['ice_cost_eur'] - d['power_eur'], abs=0.02)
    assert s['co2_saved_kg'] <= s['ice_co2_kg']
    assert r['series']['drive_eur'] == [d['power_eur']]


def test_the_columns_of_the_report_meet(app):
    vid = car('Any', 'Car', battery_kwh=75.0)
    a_week(vid)
    r = build_report(TODAY - timedelta(days=6), TODAY, vehicle_id=vid)
    s, d, se = r['summary'], r['summary']['drive'], r['series']
    assert s['total_cost'] == 20.0 and d['charged_eur'] == 20.0
    assert round(d['charged_eur'] + d['stock_start_eur'] - d['stock_end_eur'], 2) == d['power_eur']
    assert sum(se['drive_eur']) + sum(se['park_eur']) == pytest.approx(d['power_eur'], abs=0.05)
    assert sum(se['km']) == s['total_km'] == 180
    assert len(se['bucket_starts']) == len(se['bucket_labels']) == 7


@pytest.mark.parametrize('country,currency', [('DE', 'EUR'), ('SE', 'SEK'), ('US', 'USD'), ('', 'JPY'), ('', 'EUR')])
def test_kilometres_and_a_state_of_charge_are_enough(app, country, currency):
    """No tariff, no battery size, no place, no charge."""
    from services.stats_service import get_monthly_stats, get_overview_tiles, get_summary_stats, get_yearly_stats
    AppConfig.set('currency', currency)
    AppConfig.set('home_country', country)
    units.set_currency(currency)
    vid = car('Skoda', 'Enyaq')
    a_week(vid, with_charge=False)
    s = build_report(TODAY, TODAY, vehicle_id=vid)['summary']
    d = s['drive']
    assert d['known'] and d['estimated'] and d['total_eur'] > 0 and d['co2_kg'] > 0
    assert {'soc', 'battery', 'price', 'country'} <= set(d['basis'])
    from services.typical_values import electricity
    assert d['price'] == pytest.approx(electricity('AC')[0], rel=0.01)
    stats = get_summary_stats(vid)
    assert stats['drive']['total_eur'] > 0 and stats['cost_per_100km'] > 0
    assert sum(m['drive']['total_eur'] for m in get_monthly_stats(vid)) == pytest.approx(
        stats['drive']['total_eur'], abs=0.03)
    assert get_yearly_stats(vid)[-1]['drive_km'] > 0
    assert get_overview_tiles(vid)['month']['drive']['known']
    # the dashboard of a car without a charge shows what it used, not a row of zeros
    from services.stats_service import get_chart_data
    chart = get_chart_data(vid)
    assert chart['only_driven'] and sum(chart['monthly_kwh']) > 0 and sum(chart['monthly_co2']) > 0
    assert chart['cumulative_cost'][-1] == pytest.approx(stats['drive']['total_eur'], abs=0.03)
    assert chart['co2_progress']['values'][-1] > 0 and 0 < stats['co2_savings_pct'] < 100


def test_fuel_costs_what_it_costs_in_the_currency(app):
    """1.65 is a price in euro; in kronor it made every saving disappear."""
    AppConfig.set('currency', 'SEK')
    units.set_currency('SEK')
    vid = car('Skoda', 'Enyaq')
    a_week(vid, with_charge=False)
    s = build_report(TODAY, TODAY, vehicle_id=vid)['summary']
    assert s['ice_fuel_price'] > 10 and s['cost_saved_eur'] > 0


def test_the_build_default_is_not_a_battery_somebody_entered(app):
    from services.vehicle_figures import battery_basis
    row = lambda **kw: db.session.get(Vehicle, car(**kw))                   # noqa: E731
    assert battery_basis(row(brand='Hyundai', model='Ioniq 5 LR 72,6 kWh', battery_kwh=64.0)) == (72.6, 'name')
    assert battery_basis(row(brand='Hyundai', model='Ioniq 5 LR 72,6 kWh', battery_kwh=70.0)) == (70.0, 'own')
    assert battery_basis(row(brand='Kia', model='Niro EV 64 kWh', battery_kwh=64.0)) == (64.0, 'own')
    assert battery_basis(row(brand='Nobody', model='Knows', battery_kwh=64.0)) == (64.0, 'own')


def test_an_empty_installation_answers_without_figures(app):
    from services.stats_service import get_summary_stats
    assert get_summary_stats(None) == {}
    for preset in ('day', 'week', 'month', 'quarter', 'half', 'year', 'all'):
        a, b, label = resolve_range(preset)
        s = build_report(a, b)['summary']
        assert label and s['drive']['known'] is False and s['cost_saved_eur'] == 0


def test_the_fleet_is_the_sum_of_its_cars(app):
    one, two = car('Any', 'One', battery_kwh=75.0), car('Any', 'Two', battery_kwh=50.0)
    a_week(one)
    a_week(two)
    span = (TODAY - timedelta(days=6), TODAY)
    a, b, both = (D.window(*span, vehicle_id=v) for v in (one, two, None))
    for k in ('kwh', 'cost', 'km', 'paid', 'value_end', 'co2'):
        assert both[k] == pytest.approx(a[k] + b[k]), k


def test_an_unconfirmed_price_is_told_apart(app):
    """``cost_estimated`` on a charge: the money counts, but not as paid."""
    class Row:
        currency = tariff_id = None
        total_cost, cost_estimated = 12.5, True
    assert D.charge_price(Row()) == (12.5, True)
    Row.cost_estimated = False
    assert D.charge_price(Row()) == (12.5, False)


def test_labels_and_weekdays_follow_the_language(app):
    vid = car('Any', 'Car', battery_kwh=75.0)
    a_week(vid)
    seen = set()
    for lang in ('de', 'en', 'fr', 'es', 'it', 'nl'):
        a, b, label = resolve_range('month', lang=lang)
        r = build_report(a, b, lang=lang, vehicle_id=vid)
        assert len(r['day_of_week']['labels']) == 7
        seen.add((label, r['day_of_week']['labels'][1]))
        assert not any(x.startswith(str(a.year) + '-') for x in r['series']['bucket_labels'])
        assert '-%02d-' % TODAY.month not in resolve_range('day', lang=lang)[2] or lang == 'nl'
    assert len(seen) == 6


def test_weekdays_count_the_trips_of_the_driving_log(app, monkeypatch):
    from services import trips_service
    when = datetime.combine(TODAY, datetime.min.time()) + timedelta(minutes=5)
    monkeypatch.setattr(trips_service, 'get_trips', lambda **kw: [
        {'from': {'departed_at': when.isoformat()}, 'km': 30.0},
        {'from': {'departed_at': when.isoformat()}, 'km': 57.0}])
    vid = car('Any', 'Car', battery_kwh=75.0)
    a_week(vid)
    r = build_report(TODAY, TODAY, vehicle_id=vid)
    assert r['summary']['count_trips'] == 2
    assert r['day_of_week']['trips'][TODAY.weekday()] == 2
    assert r['day_of_week']['km'][TODAY.weekday()] == 80
    assert sum(r['trip_length_dist']['counts']) == 2
