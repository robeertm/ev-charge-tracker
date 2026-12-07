# -*- coding: utf-8 -*-
"""Statistics: the sums that show money and energy.

``services/stats_service.py`` feeds the dashboard cards, the monthly and
yearly tables and the AC/DC comparison. Half of it ran in no test (52 %),
including the monthly and yearly roll-ups. A wrong sum there is silent: the
page renders, only the numbers are off. These tests compute the expected
figures by hand from a small ledger and pin them.
"""
import os
import sys
from datetime import date

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import db, AppConfig, Charge, ThgQuota, Vehicle, VehicleSync  # noqa: E402
from services import stats_service as S  # noqa: E402


@pytest.fixture
def app():
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
        yield a
        db.session.remove()
        db.drop_all()


def _charge(d, kwh, cost, odo=None, typ='AC', loss=None, co2=None, vid=None):
    db.session.add(Charge(date=d, kwh_loaded=kwh, total_cost=cost, odometer=odo,
                          charge_type=typ, loss_pct=loss, co2_kg=co2,
                          vehicle_id=vid))


def _ledger():
    # 2024-12: 1 charge | 2025-01: 2 charges | 2025-02: 1 DC charge
    _charge(date(2024, 12, 20), 20.0, 5.00, odo=10000, typ='AC', loss=10, co2=4.0)
    _charge(date(2025, 1, 5), 30.0, 9.00, odo=10300, typ='AC', loss=20, co2=6.0)
    _charge(date(2025, 1, 25), 10.0, 6.00, odo=10500, typ='DC', co2=2.0)
    _charge(date(2025, 2, 10), 40.0, 20.0, odo=11000, typ='DC', co2=8.0)
    db.session.commit()


# ── summary ────────────────────────────────────────────────────────────

def test_summary_of_nothing_is_empty(app):
    assert S.get_summary_stats() == {}


def test_summary_totals_and_per_100km(app):
    _ledger()
    s = S.get_summary_stats()
    assert s['total_charges'] == 4
    assert s['total_kwh'] == 100.0
    assert s['total_cost'] == 40.0
    assert s['avg_eur_per_kwh'] == 0.40           # 40 EUR / 100 kWh
    assert s['total_co2_kg'] == 20.0
    assert s['ac_count'] == 2 and s['dc_count'] == 2
    assert s['total_km'] == 11000                  # odometer tile: highest reading
    # v3.0.224: ratios use the km driven WHILE TRACKED (first reading 10 000
    # → 11 000 = 1 000 km), not the absolute odometer: a car whose tracking
    # began at 10 000 km did not cost 0.36 EUR/100 km.
    assert s['km_basis'] == 1000.0
    assert s['cost_per_100km'] == round(40.0 / 1000 * 100, 2)
    assert s['consumption_with_recup'] == round(100.0 / 1000 * 100, 3)
    assert s['first_charge'] == date(2024, 12, 20)
    assert s['last_charge'] == date(2025, 2, 10)
    # Default 64 kWh battery -> 100/64 = 1.5625 -> 2 cycles
    assert s['charge_cycles'] == 2


def test_summary_subtracts_thg_payout_from_net_cost(app):
    _ledger()
    db.session.add(ThgQuota(year_from=2025, year_to=2025, amount_eur=12.5))
    db.session.commit()
    s = S.get_summary_stats()
    assert s['total_thg_eur'] == 12.5
    assert s['net_cost'] == 27.5
    assert s['net_cost_per_100km'] == round((40.0 - 12.5) / 1000 * 100, 2)
    assert s['total_cost'] == 40.0                 # gross stays gross


def test_summary_treats_missing_values_as_zero_not_as_error(app):
    db.session.add(Charge(date=date(2025, 1, 1), kwh_loaded=None, total_cost=None))
    _charge(date(2025, 1, 2), 10.0, 3.0)
    db.session.commit()
    s = S.get_summary_stats()
    assert s['total_kwh'] == 10.0 and s['total_cost'] == 3.0
    assert s['total_charges'] == 2
    assert s['total_km'] == 0 and s['cost_per_100km'] == 0


def test_summary_zero_kwh_does_not_divide_by_zero(app):
    _charge(date(2025, 1, 1), 0.0, 0.0)
    db.session.commit()
    s = S.get_summary_stats()
    assert s['avg_eur_per_kwh'] == 0 and s['co2_savings_pct'] == 0


def test_summary_is_scoped_to_one_vehicle(app):
    a = Vehicle(name='A', api_brand='kia'); b = Vehicle(name='B', api_brand='kia')
    db.session.add_all([a, b]); db.session.commit()
    _charge(date(2025, 1, 1), 10.0, 2.0, odo=1000, vid=a.id)
    _charge(date(2025, 1, 2), 50.0, 25.0, odo=9000, vid=b.id)
    db.session.add(ThgQuota(vehicle_id=a.id, year_from=2025, year_to=2025, amount_eur=5.0))
    db.session.add(ThgQuota(vehicle_id=b.id, year_from=2025, year_to=2025, amount_eur=7.0))
    db.session.commit()
    sa = S.get_summary_stats(vehicle_id=a.id)
    sb = S.get_summary_stats(vehicle_id=b.id)
    fleet = S.get_summary_stats()
    assert (sa['total_kwh'], sa['total_cost'], sa['total_thg_eur']) == (10.0, 2.0, 5.0)
    assert (sb['total_kwh'], sb['total_cost'], sb['total_thg_eur']) == (50.0, 25.0, 7.0)
    assert (fleet['total_kwh'], fleet['total_cost'], fleet['total_thg_eur']) == (60.0, 27.0, 12.0)


def test_summary_battery_size_comes_from_the_vehicle(app):
    v = Vehicle(name='Big', api_brand='kia', battery_kwh=100.0)
    db.session.add(v); db.session.commit()
    _charge(date(2025, 1, 1), 200.0, 50.0, odo=1000, vid=v.id)
    db.session.commit()
    assert S.get_summary_stats(vehicle_id=v.id)['charge_cycles'] == 2   # 200/100


def test_a_second_car_never_borrows_the_legacy_battery_setting(app):
    first = Vehicle(name='First', api_brand='kia')
    second = Vehicle(name='Second', api_brand='kia')       # no capacity set
    db.session.add_all([first, second]); db.session.commit()
    AppConfig.set('battery_kwh', '50')
    assert S._vehicle_field(first.id, 'battery_kwh', 'battery_kwh', 64.0) == 50.0
    assert S._vehicle_field(second.id, 'battery_kwh', 'battery_kwh', 64.0) == 64.0


def test_summary_total_recuperation_uses_static_rate_without_measurements(app):
    _ledger()
    s = S.get_summary_stats()
    # no VehicleSync rows -> tracked km (1 000) x 0.086 kWh/km
    assert s['total_recuperation'] == round(1000 * 0.086, 1)
    assert s['historical_regen_kwh'] == 0


# ── monthly ────────────────────────────────────────────────────────────

def test_monthly_rollup_sums_each_month_separately(app):
    _ledger()
    m = S.get_monthly_stats()
    assert [x['label'] for x in m] == ['12/2024', '01/2025', '02/2025']
    dec, jan, feb = m
    assert (dec['kwh'], dec['cost'], dec['count']) == (20.0, 5.0, 1)
    assert (jan['kwh'], jan['cost'], jan['co2'], jan['count']) == (40.0, 15.0, 8.0, 2)
    assert jan['km'] == 200                          # 10500 - 10300 inside January
    assert jan['cost_per_kwh'] == round(15.0 / 40.0, 2)
    assert jan['avg_loss_pct'] == 20.0               # AVG ignores the NULL row
    assert (feb['kwh'], feb['cost']) == (40.0, 20.0)
    assert sum(x['kwh'] for x in m) == 100.0 and sum(x['cost'] for x in m) == 40.0


def test_monthly_single_charge_has_no_km_and_free_charge_no_price(app):
    _charge(date(2025, 3, 1), 10.0, 0.0, odo=5000)
    db.session.commit()
    m = S.get_monthly_stats()[0]
    assert m['km'] == 0 and m['cost_per_kwh'] == 0


def test_monthly_is_scoped_to_one_vehicle(app):
    a = Vehicle(name='A', api_brand='kia'); b = Vehicle(name='B', api_brand='kia')
    db.session.add_all([a, b]); db.session.commit()
    _charge(date(2025, 1, 1), 10.0, 2.0, vid=a.id)
    _charge(date(2025, 1, 2), 50.0, 25.0, vid=b.id)
    db.session.commit()
    assert S.get_monthly_stats(vehicle_id=a.id)[0]['kwh'] == 10.0
    assert S.get_monthly_stats()[0]['kwh'] == 60.0


# ── yearly + THG ───────────────────────────────────────────────────────

def test_yearly_rollup(app):
    _ledger()
    y = S.get_yearly_stats()
    assert [x['year'] for x in y] == [2024, 2025]
    assert (y[0]['kwh'], y[0]['cost'], y[0]['count']) == (20.0, 5.0, 1)
    assert (y[1]['kwh'], y[1]['cost'], y[1]['co2'], y[1]['count']) == (80.0, 35.0, 16.0, 3)
    assert y[0]['thg'] == 0 and y[1]['net_cost'] == 35.0


def test_thg_payout_is_spread_evenly_over_its_years(app):
    _ledger()
    # 30 EUR for 2024..2025 -> 15 EUR per year
    db.session.add(ThgQuota(year_from=2024, year_to=2025, amount_eur=30.0))
    db.session.commit()
    y = {x['year']: x for x in S.get_yearly_stats()}
    assert y[2024]['thg'] == 15.0 and y[2024]['net_cost'] == -10.0   # 5 - 15
    assert y[2025]['thg'] == 15.0 and y[2025]['net_cost'] == 20.0    # 35 - 15


def test_two_thg_payouts_in_one_year_add_up(app):
    _ledger()
    db.session.add_all([ThgQuota(year_from=2025, year_to=2025, amount_eur=10.0),
                        ThgQuota(year_from=2024, year_to=2025, amount_eur=20.0)])
    db.session.commit()
    y = {x['year']: x for x in S.get_yearly_stats()}
    assert y[2025]['thg'] == 20.0                    # 10 + 20/2
    assert y[2024]['thg'] == 10.0


def test_thg_of_another_vehicle_does_not_leak_into_a_cars_year(app):
    a = Vehicle(name='A', api_brand='kia'); b = Vehicle(name='B', api_brand='kia')
    db.session.add_all([a, b]); db.session.commit()
    _charge(date(2025, 1, 1), 10.0, 4.0, vid=a.id)
    db.session.add(ThgQuota(vehicle_id=b.id, year_from=2025, year_to=2025, amount_eur=99.0))
    db.session.commit()
    assert S.get_yearly_stats(vehicle_id=a.id)[0]['thg'] == 0


# ── AC / DC ────────────────────────────────────────────────────────────

def test_ac_dc_comparison(app):
    _ledger()
    s = S.get_ac_dc_stats()
    assert set(s) == {'AC', 'DC'}                    # PV absent -> no empty entry
    assert (s['AC']['count'], s['AC']['total_kwh'], s['AC']['total_cost']) == (2, 50.0, 14.0)
    assert s['AC']['avg_eur_per_kwh'] == 0.28
    assert s['AC']['avg_kwh_per_charge'] == 25.0
    assert s['AC']['avg_loss_pct'] == 15.0           # (10+20)/2, only rows with a value
    assert (s['DC']['total_kwh'], s['DC']['total_cost']) == (50.0, 26.0)
    assert s['DC']['avg_eur_per_kwh'] == 0.52
    assert s['DC']['avg_loss_pct'] == 0.0            # no row has a loss value


def test_ac_dc_is_scoped_to_one_vehicle(app):
    a = Vehicle(name='A', api_brand='kia'); b = Vehicle(name='B', api_brand='kia')
    db.session.add_all([a, b]); db.session.commit()
    _charge(date(2025, 1, 1), 10.0, 2.0, typ='AC', vid=a.id)
    _charge(date(2025, 1, 2), 10.0, 6.0, typ='DC', vid=b.id)
    db.session.commit()
    assert set(S.get_ac_dc_stats(vehicle_id=a.id)) == {'AC'}
    assert set(S.get_ac_dc_stats()) == {'AC', 'DC'}


# ── state of health scaling ────────────────────────────────────────────

def test_soh_scaling_uses_the_cars_own_baseline(app):
    ev6 = Vehicle(name='EV6', api_brand='kia', battery_soh_baseline=125.0)
    niro = Vehicle(name='Niro', api_brand='kia')               # no baseline set
    db.session.add_all([ev6, niro]); db.session.commit()
    AppConfig.set('battery_soh_baseline', '110')               # belongs to car #1
    assert S.get_soh_baseline(ev6.id) == 125.0
    assert S.scale_soh(125.0, ev6.id) == 100.0                 # new pack reads 100 %
    assert S.scale_soh(118.75, ev6.id) == 95.0
    # the second car never borrows the EV6's baseline: raw value as reported
    assert S.get_soh_baseline(niro.id) == 100.0
    assert S.scale_soh(93.0, niro.id) == 93.0
    assert S.scale_soh(None, ev6.id) is None


def test_soh_baseline_of_the_original_car_falls_back_to_the_legacy_setting(app):
    v = Vehicle(name='Only', api_brand='kia'); db.session.add(v); db.session.commit()
    AppConfig.set('battery_soh_baseline', '110')
    assert S.get_soh_baseline(v.id) == 110.0
    AppConfig.set('battery_soh_baseline', 'nonsense')
    assert S.get_soh_baseline(v.id) == 100.0
    AppConfig.set('battery_soh_baseline', '-5')
    assert S.get_soh_baseline(v.id) == 100.0
