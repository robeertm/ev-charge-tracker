# -*- coding: utf-8 -*-
"""Year in review: the same sums as the report and the dashboard, estimated
prices named apart, unknown kilometres are no zero, the change against the
year before over the same days, and what the turn of the year does.

Invented figures; the clock is set by the tests themselves.
"""
import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='ev-year-'))

from models.database import db, Charge, Vehicle, VehicleSync  # noqa: E402
from services import drive_cost as D, operator_fees as F, report_range as R  # noqa: E402
from services import stats_service as S, units, year_review as Y  # noqa: E402


@pytest.fixture
def app():
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
        db.session.add(Vehicle(id=1, name='Car', brand='Any', battery_kwh=60.0))
        db.session.commit()
        yield a
        db.session.remove()
        db.drop_all()
    units.set_currency('EUR')


@pytest.fixture
def clock(monkeypatch):
    """Set the day for every module that has a part in the figures."""
    def put(day):
        class _Meta(type):
            def __instancecheck__(cls, x):
                return isinstance(x, date)

        class Day(date, metaclass=_Meta):
            @classmethod
            def today(cls):
                return day
        for m in (D, F, R, S, Y):
            monkeypatch.setattr(m, 'date', Day)
    return put


def _c(d, kwh, eur, odo=None, place='Home', **kw):
    db.session.add(Charge(vehicle_id=1, date=d, kwh_loaded=kwh, total_cost=eur, odometer=odo,
                          eur_per_kwh=None if eur is None else eur / kwh, location_name=place,
                          charge_type=kw.pop('kind', 'AC'), co2_kg=kwh * 0.1, **kw))


def _two_years(estimated=True, odometer_2026=True):
    """2025: 100 kWh, 30.00, 400 km; up to 29 December 70 kWh and 21.00.
    2026: 140 kWh, 58.00 for the charges, 16.00 of it estimated, 800 km.
    A base fee of 5.00 a month from 1 November 2026 on."""
    odo = (lambda n: n) if odometer_2026 else (lambda n: None)
    _c(date(2025, 1, 1), 20, 6.0, 10000)
    _c(date(2025, 6, 10), 40, 12.0, 10200)
    _c(date(2025, 12, 29), 10, 3.0, 10400)
    _c(date(2025, 12, 31), 30, 9.0, 10400)
    _c(date(2026, 1, 1), 20, 8.0, odo(10400))
    _c(date(2026, 7, 1), 50, 25.0, odo(10800), place='Fast', kind='DC')
    guess = dict(cost_estimated=True, price_source='estimate', price_quality='likely') if estimated else {}
    _c(date(2026, 10, 5), 40, 16.0, odo(11000), place='Fast', **guess)
    _c(date(2026, 12, 20), 30, 9.0, odo(11200))
    # the car's own readings in between (a longer silence counts as not watched)
    for day, km in ((date(2025, 4, 1), 10100), (date(2025, 9, 20), 10300), (date(2026, 4, 1), odo(10600))):
        if km:
            db.session.add(VehicleSync(vehicle_id=1, odometer_km=km,
                                       timestamp=datetime.combine(day, datetime.min.time())))
    db.session.commit()
    F.add('Net', '2026-11-01', 5.0)


# ── the sums ──────────────────────────────────────────────────────────
@pytest.mark.parametrize('estimated', [True, False])
def test_review_report_and_dashboard_show_the_same_sums(app, clock, estimated):
    clock(date(2026, 12, 29))
    _two_years(estimated)
    y = Y.build(2026, 1)['totals']
    # 8 + 25 + 16 + 9 = 58.00, base fee 5.00 (November) + 5.00 x 29/31 = 4.68
    assert (y['kwh'], y['cost'], y['fees'], y['count']) == (140.0, 67.68, 9.68, 4)
    assert y['estimated_cost'] == (16.0 if estimated else 0)
    assert y['km'] == 800 and y['co2'] == 14.0
    assert y['cost_per_kwh'] == round(67.68 / 140, 4)

    r = R.build_report(*R.resolve_range('year')[:2], vehicle_id=1)['summary']
    assert (r['total_kwh'], r['total_cost'], r['estimated_cost_eur'], r['total_km'], r['total_co2_kg'],
            r['count_charges']) == (y['kwh'], y['cost'], y['estimated_cost'], y['km'], y['co2'], y['count'])

    d = {x['year']: x for x in S.get_yearly_stats(1)}       # the dashboard's list of years
    assert (d[2026]['kwh'], d[2026]['cost'], d[2026]['fees'], d[2026]['count'], d[2026]['co2']) == \
        (y['kwh'], y['cost'], y['fees'], y['count'], y['co2'])
    assert d[2026]['estimated'] is estimated
    assert sum(Y.build(2026, 1)['months']) == 140.0


@pytest.mark.parametrize('estimated', [True, False])
def test_the_dashboards_totals_when_2026_is_all_there_is(app, clock, estimated):
    clock(date(2026, 12, 29))
    _two_years(estimated)
    Charge.query.filter(Charge.date < date(2026, 1, 1)).delete()
    db.session.commit()
    s, r = S.get_summary_stats(1), Y.build(None, 1)
    y = r['totals']
    assert r['year'] == 2026 and r['previous'] is None and r['previous_from'] is None
    assert (s['total_kwh'], s['total_cost'], s['estimated_cost'], s['total_charges'], s['total_co2_kg']) == \
        (y['kwh'], y['cost'], y['estimated_cost'], y['count'], y['co2']) == \
        (140.0, 67.68, 16.0 if estimated else 0, 4, 14.0)


def test_an_estimate_is_never_the_cheapest_or_dearest(app, clock):
    clock(date(2026, 12, 29))
    _two_years()
    _c(date(2026, 3, 1), 10, 9.9, cost_estimated=True, price_source='estimate')     # 0.99
    _c(date(2026, 3, 2), 10, 0.0)                                                   # free
    db.session.commit()
    r = Y.build(2026, 1)
    assert (r['cheapest']['eur_per_kwh'], r['cheapest']['date']) == (0.3, '2026-12-20')
    assert (r['dearest']['eur_per_kwh'], r['dearest']['place']) == (0.5, 'Fast')
    assert r['places'][0] == {'place': 'Home', 'count': 4, 'kwh': 70.0}


def test_another_currency_is_named_and_not_added(app, clock):
    clock(date(2026, 12, 29))
    _two_years()
    _c(date(2026, 8, 1), 20, 12.5, currency='CHF')
    db.session.commit()
    r = Y.build(2026, 1)
    assert r['totals']['cost'] == 67.68 and r['cost_other_currencies'] == {'CHF': 12.5}


# ── the year before ───────────────────────────────────────────────────
def test_the_change_is_formed_over_the_same_days(app, clock):
    clock(date(2026, 12, 29))
    _two_years()
    r = Y.build(2026, 1)
    p = r['previous']
    assert (p['start'], p['end']) == ('2025-01-01', '2025-12-29')
    assert (p['kwh'], p['cost'], p['count'], p['km']) == (70.0, 21.0, 3, 400)   # without 31 December
    assert r['delta'] == {'km': 100.0, 'kwh': 100.0, 'cost': 222.3, 'co2': 100.0, 'count': 33.3}


def test_no_change_against_a_year_recorded_only_in_part(app, clock):
    clock(date(2026, 12, 29))
    _two_years()
    Charge.query.filter(Charge.date < date(2025, 6, 1)).delete()
    db.session.commit()
    r = Y.build(2026, 1)
    assert r['previous'] is None and r['delta'] is None and r['previous_from'] == '2025-06-10'
    assert r['totals']['cost'] == 67.68


def test_a_year_without_odometer_has_no_kilometres_and_no_change(app, clock):
    clock(date(2026, 12, 29))
    _two_years(odometer_2026=False)
    r = Y.build(2026, 1)
    assert r['totals']['km'] is None and r['delta']['km'] is None
    assert r['delta']['kwh'] == 100.0 and r['previous']['km'] == 400
    # and the other way round: nothing known about the year before
    Charge.query.update({Charge.odometer: None})
    VehicleSync.query.delete()
    _c(date(2026, 1, 2), 1, 0.3, 20000)
    _c(date(2026, 12, 21), 1, 0.3, 20600)
    db.session.commit()
    r = Y.build(2026, 1)
    assert r['totals']['km'] == 600 and r['previous']['km'] is None and r['delta']['km'] is None


# ── the turn of the year ──────────────────────────────────────────────
def test_turn_of_the_year(app, clock):
    clock(date(2026, 12, 31))
    _two_years()
    r = Y.build(None, 1)
    assert (r['year'], r['as_of'], r['previous']['end']) == (2026, '2026-12-31', '2025-12-31')
    assert r['previous']['kwh'] == 100.0 and r['totals']['cost'] == 68.0

    clock(date(2027, 1, 1))
    _c(date(2027, 1, 1), 10, 3.0, 11200)
    db.session.commit()
    r = Y.build(None, 1)
    assert (r['year'], r['as_of']) == (2026, None) and r['years'] == [2025, 2026, 2027]
    assert (r['totals']['kwh'], r['totals']['cost']) == (140.0, 68.0)           # the whole year, both fees
    assert (r['previous']['end'], r['delta']['kwh']) == ('2025-12-31', 40.0)
    new = Y.build(2027, 1)
    assert (new['as_of'], new['previous']['start'], new['previous']['end']) == \
        ('2027-01-01', '2026-01-01', '2026-01-01')
    assert new['totals']['kwh'] == 10.0 and new['previous']['kwh'] == 20.0


def test_default_year_rule():
    assert Y.default_year([2025, 2026, 2027], date(2027, 1, 1)) == 2026
    assert Y.default_year([2025, 2026], date(2026, 12, 1)) == 2026
    assert Y.default_year([2025, 2026], date(2026, 6, 1)) == 2025
    assert Y.default_year([2024], date(2027, 3, 1)) == 2024     # newest with charges
    assert Y.default_year([2027], date(2027, 3, 1)) == 2027
    assert Y.default_year([], date(2027, 3, 1)) is None
    assert Y._same_day(date(2028, 2, 29), 2027) == date(2027, 2, 28)


def test_unknown_year_and_empty_instance(app, clock):
    clock(date(2026, 12, 29))
    r = Y.build(None, 1)
    assert r['empty'] is True and r['years'] == [] and r['year'] is None
    _two_years()
    assert Y.build(2019, 1)['empty'] is True and Y.build(99999, 1)['empty'] is True


# ── the page ──────────────────────────────────────────────────────────
def test_translations_in_all_languages():
    tr = {f.stem: json.loads(f.read_text(encoding='utf-8')) for f in Path(ROOT, 'translations').glob('*.json')}
    keys = ['report.tab_year'] + [k for k in tr['en'] if k.startswith('yr.')]
    assert len(tr) == 6 and len(keys) > 20
    for lang, d in tr.items():
        for k in keys:
            assert d.get(k), (lang, k)
            for hole in ('{year}', '{date}', '{start}', '{end}', '{n}'):
                assert (hole in d[k]) == (hole in tr['en'][k]), (lang, k, hole)


@pytest.fixture
def web(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-yr-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'yr-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


def test_page_and_api(web):
    c = web.test_client()
    r = c.get('/report/year')
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert 'id="yrActions" hidden' in html          # image and PDF only with figures
    assert html.count('href="/report/year"') == 1 and '/report/energy' not in html
    j = c.get('/api/report/year').get_json()
    assert j['empty'] is True and j['years'] == []

    from models.database import Charge as C, Vehicle as V, db as base
    vid, today = V.query.order_by(V.id).first().id, date.today()
    for i, guess in ((0, False), (1, True)):
        base.session.add(C(vehicle_id=vid, date=max(today - timedelta(days=i), date(today.year, 1, 1)),
                           kwh_loaded=20, eur_per_kwh=0.4, total_cost=8.0, charge_type='AC', co2_kg=2.0,
                           cost_estimated=guess, price_source='estimate' if guess else 'manual'))
    base.session.commit()
    y = c.get(f'/api/report/year?year={today.year}').get_json()
    s = c.get('/api/report?preset=year').get_json()['summary']
    assert (y['totals']['cost'], y['totals']['estimated_cost'], y['totals']['kwh'], y['totals']['km']) == \
        (s['total_cost'], s['estimated_cost_eur'], s['total_kwh'], None) == (16.0, 8.0, 40.0, None)
    assert y['as_of'] == today.isoformat()
