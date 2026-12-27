# -*- coding: utf-8 -*-
"""Year in review: sums equal the statistics page, empty state, comparison only with data."""
import json
import os
import sys
from datetime import date
from pathlib import Path

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import db, Charge  # noqa: E402
from services import stats_service as S  # noqa: E402
from services import year_review as Y  # noqa: E402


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


def _c(d, kwh, cost, odo, place=None, price=None):
    db.session.add(Charge(date=d, kwh_loaded=kwh, total_cost=cost, odometer=odo, charge_type='AC',
                          eur_per_kwh=price if price is not None else (cost / kwh),
                          location_name=place, co2_kg=kwh * 0.1))


def test_default_year_rule():
    assert Y.default_year([2025, 2026], date(2027, 1, 1)) == 2026
    assert Y.default_year([2025, 2026], date(2026, 12, 1)) == 2026
    assert Y.default_year([2025, 2026], date(2026, 6, 1)) == 2025
    assert Y.default_year([2024], date(2027, 3, 1)) == 2024     # newest with data
    assert Y.default_year([], date(2027, 3, 1)) is None


def test_empty_instance(app):
    r = Y.build(None, today=date(2027, 1, 2))
    assert r['empty'] is True and r['years'] == []


def test_sums_match_statistics_and_comparison(app):
    _c(date(2025, 3, 1), 20, 8.0, 1000, 'Home')
    _c(date(2025, 9, 1), 30, 12.0, 2000, 'Home')
    _c(date(2026, 2, 1), 10, 5.0, 5000, 'Home', price=0.5)
    _c(date(2026, 5, 1), 40, 30.0, 5600, 'Fast', price=0.75)
    _c(date(2026, 8, 1), 25, 10.0, 6200, 'Home', price=0.4)
    db.session.commit()
    r = Y.build(2026)
    stat = {x['year']: x for x in S.get_yearly_stats()}[2026]
    assert r['totals']['kwh'] == stat['kwh'] == 75.0
    assert r['totals']['cost'] == stat['cost'] == 45.0
    assert r['totals']['count'] == 3
    assert r['totals']['km'] == 4200      # last odometer of 2026 (6200) minus last of 2025 (2000)
    assert r['cheapest']['eur_per_kwh'] == 0.4 and r['dearest']['eur_per_kwh'] == 0.75
    assert r['places'][0] == {'place': 'Home', 'count': 2, 'kwh': 35.0}
    assert r['previous']['year'] == 2025 and r['delta']['kwh'] == 50.0
    assert r['delta']['cost'] == 125.0
    first = Y.build(2025)
    assert 'previous' not in first and 'delta' not in first


def test_unknown_year_is_empty(app):
    _c(date(2026, 2, 1), 10, 5.0, 5000)
    db.session.commit()
    assert Y.build(2019)['empty'] is True


def test_translations_in_all_languages():
    keys = ['report.tab_year'] + [k for k in json.loads(Path('translations/en.json').read_text())
                                  if k.startswith('yr.')]
    assert len(keys) > 15
    for f in Path('translations').glob('*.json'):
        d = json.loads(f.read_text())
        for k in keys:
            assert d.get(k), (f.name, k)


@pytest.fixture
def web(fresh_app_modules):
    import tempfile
    d = tempfile.mkdtemp(prefix='evct-yr-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'yr-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


def test_page_and_api_on_empty_instance(web):
    c = web.test_client()
    r = c.get('/report/year')
    assert r.status_code == 200
    assert b'yrEmpty' in r.data
    j = c.get('/api/report/year').get_json()
    assert j['empty'] is True and j['years'] == []
