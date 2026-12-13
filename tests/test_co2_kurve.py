# -*- coding: utf-8 -*-
"""CO2 saving curve (v3.0.244): reference named, weekly points, target
line only when within reach, new vehicle field in the settings form.

Found on a real installation: a three-week-old car showed a flat green
line at 0 next to a 6 000 kg battery line, with only two month points and
a footer that did not say which fuel car it was measured against.
"""
import os
import sys
from datetime import date, timedelta

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import db, Charge, Vehicle  # noqa: E402
from services import stats_service as S  # noqa: E402
from services import vehicle_figures as F  # noqa: E402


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


def _charge(vid, d, kwh, odo, soc, co2):
    db.session.add(Charge(vehicle_id=vid, date=d, kwh_loaded=kwh, odometer=odo,
                          total_cost=round(kwh * 0.3, 2), eur_per_kwh=0.3, co2_kg=co2,
                          soc_from=soc[0], soc_to=soc[1], charge_type='AC'))


def _young_car(**kw):
    """A car three weeks into tracking, seven charges, ~3 km/kWh."""
    v = Vehicle(name='G6', api_brand='homeassistant', battery_kwh=80.0,
                battery_kwh_gross=80.8, battery_chemistry='lfp', **kw)
    db.session.add(v); db.session.commit()
    for d, odo, kwh, soc, co2 in ((date(2026, 11, 10), 92, 45.4, (44, 91), 13.8),
                                  (date(2026, 12, 1), 230, 44.3, (37, 85), 18.0),
                                  (date(2026, 12, 2), 286, 41.2, (63, 100), 16.2),
                                  (date(2026, 12, 6), 485, 15.0, (33, 49), 8.7),
                                  (date(2026, 12, 7), 506, 44.8, (41, 87), 27.1),
                                  (date(2026, 12, 9), 671, 43.0, (36, 81), 14.1),
                                  (date(2026, 12, 12), 824, 43.0, (35, 81), 15.7)):
        _charge(v.id, d, kwh, odo, soc, co2)
    db.session.commit()
    return v


def test_default_reference_is_named_as_default(app):
    v = _young_car()
    ref = S.get_chart_data(vehicle_id=v.id)['co2_reference']
    assert ref['source'] == 'default' and ref['g'] == F.FOSSIL_DEFAULT_G_PER_KM
    assert ref['name'] is None and ref['km_per_kwh_own']


def test_own_reference_with_name_changes_the_saving(app):
    v = _young_car()
    base = S.get_chart_data(vehicle_id=v.id)
    v.fossil_co2_per_km, v.fossil_ref_source, v.fossil_ref_label = 260.0, 'catalog', 'Comparison car'
    db.session.commit()
    c = S.get_chart_data(vehicle_id=v.id)
    assert c['co2_reference'] == {**c['co2_reference'], 'g': 260.0, 'name': 'Comparison car',
                                  'source': 'vehicle'}
    # km paid for by the charges x 260 g, minus the electricity CO2 (113.5 kg)
    km = sum([45.4, 44.3, 41.2, 15.0, 44.8, 43.0, 43.0]) * c['co2_reference']['km_per_kwh']
    assert abs(c['cumulative_co2_savings'][-1] - (km * 0.26 - 113.6)) < 3
    assert c['cumulative_co2_savings'][-1] > 3 * base['cumulative_co2_savings'][-1]


def test_weekly_points_cover_every_week_up_to_today_and_end_at_the_total(app):
    v = _young_car()
    c = S.get_chart_data(vehicle_id=v.id)
    p = c['co2_progress']
    assert p['step'] == 'week'
    # Monday of the first charge week to the Monday of the latest charge
    assert p['starts'][0] == '2026-11-09'
    mondays = [date.fromisoformat(x) for x in p['starts']]
    assert all((b - a).days == 7 for a, b in zip(mondays, mondays[1:]))
    assert mondays[-1] >= date(2026, 12, 7)
    # a point stands for the END of its week (the last one for today), so the
    # line reaches the latest charge instead of stopping at the opening Monday
    assert p['labels'] == p['ends']
    assert all(date.fromisoformat(e) >= date.fromisoformat(b) for b, e in zip(p['starts'], p['ends']))
    assert date.fromisoformat(p['labels'][-1]) >= date(2026, 12, 12)
    # the line grows, never falls, and ends where the monthly figure ends
    assert p['values'] == sorted(p['values'])
    assert abs(p['values'][-1] - c['cumulative_co2_savings'][-1]) < 0.05


def test_today_extends_the_series_with_flat_weeks(app):
    v = _young_car()
    p = S._co2_progress(v.id, S.tracked_basis(v.id), today=date(2026, 12, 28))
    assert p['labels'][-1] == '2026-12-28' and p['ends'][-1] == '2026-12-28'
    assert p['starts'][-1] == '2026-12-28'
    assert p['values'][-1] == p['values'][-2]


def test_long_history_falls_back_to_months(app):
    v = Vehicle(name='Old', api_brand='kia', battery_kwh=64.0)
    db.session.add(v); db.session.commit()
    d0 = date(2024, 1, 3)
    for i in range(30):
        _charge(v.id, d0 + timedelta(days=30 * i), 40.0, 1000 + 250 * i, (30, 80), 10.0)
    db.session.commit()
    p = S._co2_progress(v.id, S.tracked_basis(v.id), today=date(2026, 6, 1))
    assert p['step'] == 'month' and p['labels'][0] == '2024-01-01'
    assert all(x.endswith('-01') for x in p['labels'])
    assert p['ends'][-1] == '2026-06-01' and p['starts'][-1] == '2026-06-01'


def test_target_line_only_within_reach_and_percent(app):
    v = _young_car()
    be = S.get_chart_data(vehicle_id=v.id)['co2_breakeven']
    assert be['progress_pct'] is not None and be['progress_pct'] < 2     # ~25 kg of 6 060
    assert not be['target_in_range']                                    # would flatten the curve
    v.fossil_co2_per_km = 2000.0                                        # absurd, but in reach
    db.session.commit()
    be2 = S.get_chart_data(vehicle_id=v.id)['co2_breakeven']
    assert be2['target_in_range']


def test_fleet_reference_is_each_cars_own(app):
    _young_car()
    other = Vehicle(name='B', api_brand='kia', battery_kwh=60.0)
    db.session.add(other); db.session.commit()
    _charge(other.id, date(2026, 12, 3), 30.0, 100, (20, 70), 9.0)
    db.session.commit()
    assert S.get_chart_data()['co2_reference']['source'] == 'fleet'


def test_catalog_name_of_the_comparison_car_is_the_reference_name(app):
    v = _young_car()
    assert F.fossil_reference(v)['name'] is None
    v.fossil_co2_per_km, v.fossil_ref_source, v.fossil_ref_label = 260.0, 'catalog', 'Comparison SUV'
    db.session.commit()
    ref = F.fossil_reference(db.session.get(Vehicle, v.id))
    assert ref == {'g': 260.0, 'name': 'Comparison SUV', 'source': 'vehicle'}
    # a typed value carries no name
    v.fossil_ref_source = 'manual'
    db.session.commit()
    assert F.fossil_reference(db.session.get(Vehicle, v.id))['name'] is None


def test_charts_format_numbers_in_the_page_language():
    """Axis ticks and tooltips follow the app language (1.234 / 1,234), not
    the browser default — one source: U.lang -> Chart.defaults.locale."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert 'lang: L,' in (root / 'templates/base.html').read_text()
    assert 'Chart.defaults.locale = U.lang' in (root / 'static/js/chart-setup.js').read_text()
    dash = (root / 'templates/dashboard.html').read_text()
    assert "toLocaleString('de-DE'" not in dash and "v.toLocaleString() + ' kg'" not in dash


def test_text_sum_is_the_last_point_of_the_curve(app):
    """The sentence under the chart ("x of y kg") and the end of the line are
    one number, not two sums that agree only by luck."""
    v = _young_car()
    c = S.get_chart_data(vehicle_id=v.id)
    assert c['co2_breakeven']['saved_kg'] == round(c['co2_progress']['values'][-1], 0)


def test_stray_early_charge_does_not_stretch_the_axis(app):
    """One charge three years before the real use left 40 empty monthly
    points; the axis starts after the gap, the early charge still counts."""
    v = Vehicle(name='Late', api_brand='kia', battery_kwh=72.6)
    db.session.add(v); db.session.commit()
    _charge(v.id, date(2023, 1, 20), 28.9, 533, (20, 80), 18.0)
    for i, d in enumerate((date(2026, 4, 17), date(2026, 4, 20), date(2026, 5, 3),
                           date(2026, 6, 1), date(2026, 10, 12), date(2026, 11, 5))):
        _charge(v.id, d, 40.0, 50527 + 250 * i, (30, 80), 9.0)
    db.session.commit()
    p = S._co2_progress(v.id, S.tracked_basis(v.id), today=date(2026, 12, 7))
    assert p['starts'][0] >= '2026-04-13'
    assert len(p['values']) < 60
    full = S.get_chart_data(vehicle_id=v.id)
    assert full['co2_breakeven']['saved_kg'] == round(p['values'][-1], 0)
    # the early charge is in the sum: without it the total would be larger
    assert p['values'][0] != 0


def test_island_cut_needs_a_real_gap_and_few_days():
    from datetime import date as D
    assert S._leading_island_end([D(2023, 1, 20), D(2026, 4, 17), D(2026, 4, 20)]) == D(2026, 4, 17)
    assert S._leading_island_end([D(2026, 1, 1), D(2026, 2, 1), D(2026, 3, 1)]) is None
    assert S._leading_island_end([D(2023, 1, 1), D(2023, 1, 5)]) is None      # too little to judge
    assert S._leading_island_end([D(2023, 1, 1), D(2023, 2, 1), D(2023, 3, 1), D(2026, 4, 1)]) is None


def test_catalog_names_show_in_title_case():
    from services.car_names import pretty
    assert pretty('KIA PICANTO') == 'Kia Picanto'
    assert pretty('ALFA ROMEO GIULIA') == 'Alfa Romeo Giulia'
    assert pretty('BMW X3') == 'BMW X3'
    assert pretty('VW GOLF GTI') == 'VW Golf GTI'
    assert pretty('MG MG4') == 'MG MG4' and pretty('DS DS 3') == 'DS DS 3'
    assert pretty('MERCEDES-BENZ GLC 300 AMG') == 'Mercedes-Benz GLC 300 AMG'
    assert pretty('Opel Corsa-e') == 'Opel Corsa-e'          # typed: untouched
    assert pretty(None) is None and pretty('') == ''


def test_reference_name_is_shown_in_title_case_data_stays(app):
    v = _young_car()
    v.fossil_co2_per_km, v.fossil_ref_source, v.fossil_ref_label = 144.0, 'catalog', 'ALFA ROMEO GIULIA'
    db.session.commit()
    row = db.session.get(Vehicle, v.id)
    assert F.fossil_reference(row)['name'] == 'Alfa Romeo Giulia'
    assert row.fossil_ref_label == 'ALFA ROMEO GIULIA'           # stored data unchanged
    from services import ice_web
    assert ice_web.ref_lines([row])[0]['label'] == 'Alfa Romeo Giulia'
