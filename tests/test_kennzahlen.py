# -*- coding: utf-8 -*-
"""The figures people compare: kWh/100 km, cost per 100 km, charging loss, CO2.

Every expectation below is worked out by hand from a small fixed series and
written next to the series, so a wrong ratio cannot hide behind the code that
produced it. Cases: gapless odometer, gap (charges without a reading), a
reading that runs backwards, a partial charge (battery level differs between
first and last reading), a foreign charge without a price, and a car without
any usable kilometres.
"""
import os
import sys
from datetime import date

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import db, Charge  # noqa: E402
from services import stats_service as S  # noqa: E402
from services.vehicle_figures import FOSSIL_DEFAULT_G_PER_KM  # noqa: E402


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


def _add(d, kwh, cost, odo=None, **kw):
    db.session.add(Charge(date=d, kwh_loaded=kwh, total_cost=cost, odometer=odo,
                          charge_type=kw.pop('typ', 'AC'), **kw))


def _series(odos=(10000, 10300, 10600), kwh=(20.0, 25.0, 20.0),
            cost=(6.0, 7.5, 6.0), **kw):
    days = (date(2025, 1, 1), date(2025, 1, 10), date(2025, 1, 20))
    for d, o, k, c in zip(days, odos, kwh, cost):
        _add(d, k, c, odo=o, **kw)
    db.session.commit()


# ── consumption and cost per 100 km ─────────────────────────────────────

def test_gapless_odometer(app):
    # 10000 -> 10600 = 600 km; 65 kWh; 19.50 EUR
    # 65 / 600 * 100 = 10.833 kWh/100 km ; 19.5 / 600 * 100 = 3.25 EUR/100 km
    _series()
    s = S.get_summary_stats()
    assert s['km_basis'] == 600.0 and s['km_basis_ok'] is True
    assert s['consumption_with_recup'] == 10.833
    assert s['cost_per_100km'] == 3.25
    assert s['avg_eur_per_kwh'] == 0.3          # 19.5 / 65


def test_gap_charge_without_reading_still_counts(app):
    # the middle charge has no odometer: km span unchanged (600), its 25 kWh
    # and 7.50 EUR still count -> identical figures to the gapless case
    _series(odos=(10000, None, 10600))
    s = S.get_summary_stats()
    assert s['km_basis'] == 600.0
    assert s['consumption_with_recup'] == 10.833
    assert s['cost_per_100km'] == 3.25


def test_reading_that_runs_backwards_is_ignored_for_the_span(app):
    # a typo'd, lower reading in the middle never shortens the span:
    # the highest reading (10600) minus the first (10000) is used
    _series(odos=(10000, 9000, 10600))
    s = S.get_summary_stats()
    assert s['km_basis'] == 600.0
    assert s['consumption_with_recup'] == 10.833
    assert s['total_km'] == 10600


def test_first_reading_above_all_later_ones_gives_no_ratio(app):
    # first reading 20000, later ones lower: negative distance -> no figure,
    # never a negative or absurd consumption
    _series(odos=(20000, 10300, 10600))
    s = S.get_summary_stats()
    assert s['km_basis'] == 0 and s['km_basis_ok'] is False
    assert s['consumption_with_recup'] == 0
    assert s['cost_per_100km'] == 0


def test_no_odometer_at_all_gives_zero_not_error(app):
    _series(odos=(None, None, None))
    s = S.get_summary_stats()
    assert s['total_kwh'] == 65.0 and s['total_cost'] == 19.5
    assert s['km_basis'] == 0 and s['km_basis_ok'] is False
    assert s['consumption_with_recup'] == 0
    assert s['consumption_without_recup'] == 0
    assert s['cost_per_100km'] == 0 and s['net_cost_per_100km'] == 0


def test_a_single_reading_is_no_distance(app):
    _series(odos=(10000, None, None))
    s = S.get_summary_stats()
    assert s['km_basis'] == 0 and s['consumption_with_recup'] == 0


def test_under_the_minimum_span_gives_no_ratio(app):
    # 40 km < 50 km minimum: too short to divide by
    _series(odos=(10000, 10020, 10040))
    s = S.get_summary_stats()
    assert s['km_basis_ok'] is False and s['consumption_with_recup'] == 0


def test_implausible_ratio_becomes_an_estimate(app):
    # 65 kWh over 2000 km = 3.25 kWh/100 km (charges missing): below the
    # plausible range and never shown. The kilometres x what such a car
    # typically needs stand there instead, marked as an estimate.
    _series(odos=(10000, 11000, 12000))
    s = S.get_summary_stats()
    assert s['km_basis_ok'] is True and s['km_basis_estimated'] is True
    assert s['km_basis'] == 2000
    assert 15 < s['consumption_with_recup'] < 25
    # at the 0.30 per kWh every charge of this car cost
    assert s['cost_per_100km'] == pytest.approx(s['consumption_with_recup'] * 0.3, rel=0.05)


def test_partial_charge_subtracts_energy_still_in_the_battery(app):
    # 3 charges of 20 kWh, loss 2 each -> efficiency 0.9, 60 kWh from the wall.
    # Level at the first reading 30 %, at the last 40 %: +10 points of a
    # 60 kWh battery = 6 kWh stored = 6 / 0.9 = 6.667 kWh at the plug.
    # Consumed 60 - 6.667 = 53.333 kWh over 500 km = 10.667 kWh/100 km.
    from models.database import Vehicle
    v = Vehicle(name='A', api_brand='kia', battery_kwh=60.0)
    db.session.add(v)
    db.session.commit()
    days = (date(2025, 2, 1), date(2025, 2, 10), date(2025, 2, 20))
    socs = ((30, 50), (45, 65), (60, 40 + 0))
    for d, o, (a, b) in zip(days, (5000, 5250, 5500), socs):
        _add(d, 20.0, 5.0, odo=o, loss_kwh=2.0, soc_from=a, soc_to=b, vehicle_id=v.id)
    db.session.commit()
    s = S.get_summary_stats(vehicle_id=v.id)
    assert s['km_basis'] == 500.0
    assert s['consumption_with_recup'] == 10.667
    # cost follows the same share: 15 EUR * 53.333/60
    basis = S.tracked_basis(v.id)
    assert basis['cost'] == pytest.approx(15.0 * 53.3333333 / 60, rel=1e-6)


def test_partial_charge_correction_never_eats_most_of_the_energy(app):
    # a level jump of +90 points of a 60 kWh battery would "store" more than
    # 70 % of what was charged: the correction is dropped, not applied
    from models.database import Vehicle
    v = Vehicle(name='B', api_brand='kia', battery_kwh=60.0)
    db.session.add(v)
    db.session.commit()
    _add(date(2025, 3, 1), 30.0, 9.0, odo=1000, loss_kwh=3.0, soc_from=5, soc_to=20, vehicle_id=v.id)
    _add(date(2025, 3, 5), 30.0, 9.0, odo=1300, loss_kwh=3.0, soc_from=10, soc_to=95, vehicle_id=v.id)
    db.session.commit()
    s = S.get_summary_stats(vehicle_id=v.id)
    assert S.tracked_basis(v.id)['kwh'] == 60.0    # uncorrected
    assert s['consumption_with_recup'] == 20.0     # 60 / 300 * 100


def test_charge_without_price_is_not_free_per_100_km(app):
    # middle charge has no price: 12 EUR are paid, but its 25 kWh were not
    # free. Per 100 km they count with the 0.30 per kWh the others cost:
    # (12 + 7.50) / 600 km = 3.25 EUR/100 km ; paid on average 12 / 40 priced kWh = 0.30
    _series(cost=(6.0, None, 6.0))
    s = S.get_summary_stats()
    assert s['total_cost'] == 12.0
    assert s['consumption_with_recup'] == 10.833
    assert s['cost_per_100km'] == pytest.approx(3.25, abs=0.02)
    assert s['avg_eur_per_kwh'] == 0.3


def test_charge_in_other_currency_is_kept_apart(app):
    from services import tariff_pricing as P
    home = P._store.default_currency()
    other = 'CHF' if home != 'CHF' else 'EUR'
    _add(date(2025, 1, 1), 20.0, 6.0, odo=10000)
    _add(date(2025, 1, 10), 20.0, 40.0, odo=10300, currency=other)
    _add(date(2025, 1, 20), 20.0, 6.0, odo=10600)
    db.session.commit()
    s = S.get_summary_stats()
    assert s['total_cost'] == 12.0                       # 40 never added
    assert s['cost_other_currencies'] == {other: 40.0}
    assert s['avg_eur_per_kwh'] == 0.3                   # 12 / 40 home kWh (foreign kWh left out)


# ── charging loss ───────────────────────────────────────────────────────

def test_loss_from_battery_energy(app):
    # 60 -> 80 % ... 20 -> 80 % = 60 points of 60 kWh = 36 kWh in the battery;
    # 40 kWh from the wall -> loss 4 kWh = 10 %
    c = Charge(date=date(2025, 1, 1), kwh_loaded=40.0, soc_from=20, soc_to=80, charge_type='AC')
    c.calculate_fields(battery_kwh=60.0)
    assert c.soc_charged == 60
    assert c.loss_kwh == 4.0 and c.loss_pct == 10.0


def test_loss_of_theoretical_kwh_uses_efficiency(app):
    # wall figure equals the battery energy (36 kWh): the loss is rebuilt from
    # efficiency 0.9: 36 * (1/0.9 - 1) = 4.0 ; share of the 36 kWh = 11.11 %
    c = Charge(date=date(2025, 1, 1), kwh_loaded=36.0, soc_from=20, soc_to=80, charge_type='AC')
    c.calculate_fields(battery_kwh=60.0, efficiency=0.9)
    assert c.loss_kwh == pytest.approx(4.0, abs=0.001)
    assert c.loss_pct == pytest.approx(11.11, abs=0.01)


def test_dc_charge_with_theoretical_kwh_has_unknown_loss(app):
    c = Charge(date=date(2025, 1, 1), kwh_loaded=36.0, soc_from=20, soc_to=80, charge_type='DC')
    c.calculate_fields(battery_kwh=60.0, efficiency=0.9)
    assert c.loss_kwh is None and c.loss_pct is None


def test_loss_is_never_negative(app):
    # more energy in the battery than from the wall (rounding, SoC offset)
    c = Charge(date=date(2025, 1, 1), kwh_loaded=30.0, soc_from=20, soc_to=80, charge_type='DC')
    c.calculate_fields(battery_kwh=60.0)       # 36 kWh in battery > 30 from wall
    assert c.loss_kwh in (None, 0.0)
    assert c.loss_pct in (None, 0.0)


def test_no_battery_size_or_level_means_no_loss_figure(app):
    c = Charge(date=date(2025, 1, 1), kwh_loaded=40.0, charge_type='AC')
    c.calculate_fields(battery_kwh=60.0)
    assert c.loss_kwh is None and c.loss_pct is None
    d = Charge(date=date(2025, 1, 1), kwh_loaded=40.0, soc_from=20, soc_to=80, charge_type='AC')
    d.calculate_fields()
    assert d.loss_kwh is None and d.loss_pct is None


def test_stored_loss_is_kept_and_only_the_percentage_follows(app):
    c = Charge(date=date(2025, 1, 1), kwh_loaded=50.0, loss_kwh=5.0, charge_type='AC')
    c.calculate_fields(battery_kwh=60.0)
    assert c.loss_kwh == 5.0 and c.loss_pct == 10.0


def test_stale_loss_is_dropped_when_its_basis_moved(app):
    c = Charge(date=date(2025, 1, 1), kwh_loaded=40.0, soc_from=20, soc_to=80,
               charge_type='AC', loss_kwh=4.0)
    before = c.loss_basis()
    c.kwh_loaded = 45.0                        # metered figure replaced the estimate
    assert c.drop_stale_loss(before) is True
    assert c.loss_kwh is None and c.loss_pct is None
    c.calculate_fields(battery_kwh=60.0)       # 45 - 36 = 9 kWh = 20 %
    assert c.loss_kwh == 9.0 and c.loss_pct == 20.0


def test_hand_typed_loss_beats_the_re_derivation(app):
    c = Charge(date=date(2025, 1, 1), kwh_loaded=40.0, soc_from=20, soc_to=80,
               charge_type='AC', loss_kwh=4.0)
    before = c.loss_basis()
    c.kwh_loaded = 45.0
    c.loss_kwh = 3.0
    assert c.drop_stale_loss(before) is False and c.loss_kwh == 3.0


def test_charge_cycles_count_energy_that_reached_the_battery(app):
    # 4 x 25 kWh from the wall, loss 5 each -> 80 kWh in the battery / 40 kWh
    # battery = 2 cycles (without the loss it would be 2.5 -> 3)
    from models.database import Vehicle
    v = Vehicle(name='C', api_brand='kia', battery_kwh=40.0)
    db.session.add(v)
    db.session.commit()
    for i in range(4):
        _add(date(2025, 1, 1 + i), 25.0, 5.0, odo=1000 + 100 * i, loss_kwh=5.0, vehicle_id=v.id)
    db.session.commit()
    assert S.get_summary_stats(vehicle_id=v.id)['charge_cycles'] == 2


# ── CO2 ─────────────────────────────────────────────────────────────────

def test_co2_from_grid_intensity(app):
    # 40 kWh * 250 g/kWh = 10.0 kg
    c = Charge(date=date(2025, 1, 1), kwh_loaded=40.0, co2_g_per_kwh=250, charge_type='AC')
    c.calculate_fields()
    assert c.co2_kg == 10.0


def test_co2_missing_intensity_stays_empty(app):
    c = Charge(date=date(2025, 1, 1), kwh_loaded=40.0, charge_type='AC')
    c.calculate_fields()
    assert c.co2_kg is None


def test_co2_sum_and_saving_against_a_fuel_car(app):
    # 65 kWh, no vehicle sync: 5 km/kWh default ratio does not apply because
    # the car's own ratio is plausible (600 km / 65 kWh = 9.2308 km/kWh).
    # fuel car: 65 kWh * 9.2308 km/kWh = 600 km * 164 g/km = 98.4 kg
    # EV: 12.0 kg (missing value counts as 0) -> saving (1 - 12/98.4) = 87.8 %
    _series(co2_kg=None)
    for c, v in zip(Charge.query.order_by(Charge.date).all(), (5.0, None, 7.0)):
        c.co2_kg = v
    db.session.commit()
    s = S.get_summary_stats()
    assert s['total_co2_kg'] == 12.0
    assert s['fossil_co2_kg'] == pytest.approx(600 * FOSSIL_DEFAULT_G_PER_KM / 1000, abs=0.01)
    assert s['co2_savings_pct'] == 87.8


def test_co2_saving_is_zero_without_any_co2_data(app):
    _series()
    s = S.get_summary_stats()
    assert s['total_co2_kg'] == 0 and s['co2_savings_pct'] == 0


def test_co2_saving_without_odometer_uses_the_default_ratio(app):
    # no kilometres: 5 km/kWh default -> 65 kWh = 325 km * 164 g = 53.3 kg
    _series(odos=(None, None, None))
    c = Charge.query.first()
    c.co2_kg = 10.66
    db.session.commit()
    s = S.get_summary_stats()
    assert s['fossil_co2_kg'] == pytest.approx(325 * FOSSIL_DEFAULT_G_PER_KM / 1000, abs=0.01)
    assert s['co2_savings_pct'] == 80.0          # 1 - 10.66/53.3
