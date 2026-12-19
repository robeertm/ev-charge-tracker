# -*- coding: utf-8 -*-
"""GET /api/operator-price: tariff of the day first, else the flat price."""
import json
import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


@pytest.fixture
def app(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-opprice-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'opprice-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


def _get(app, op, day):
    c = app.test_client()
    r = c.get('/api/operator-price', query_string={'operator': op, 'date': day})
    return r, (r.get_json(silent=True) or {})


def test_tariff_beats_flat_price(app):
    from models.database import AppConfig
    from services import operator_tariffs as tar
    AppConfig.set('operator_prices', json.dumps({'Testnetz': 0.39}))
    tar.add('Testnetz', '2026-12-16', '0,37')
    r, j = _get(app, 'testnetz', '2026-12-19')
    assert j['eur_kwh'] == 0.37 and j['source'] == 'tariff' and j['ab'] == '2026-12-16'
    r, j = _get(app, 'Testnetz', '2026-12-10')       # before the period: flat
    assert j['eur_kwh'] == 0.39 and j['source'] == 'flat'


def test_unknown_operator_has_no_price(app):
    r, j = _get(app, 'Niemand', '2026-12-19')
    assert j['eur_kwh'] is None and j['source'] is None
