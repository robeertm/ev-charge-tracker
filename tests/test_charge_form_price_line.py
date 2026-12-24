# -*- coding: utf-8 -*-
"""Charge forms: tariff choice, "only this charge differs", operator list."""
import os
import sys
import tempfile
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


@pytest.fixture
def app(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-formline-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'formline-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


def _tariff():
    from models.database import db, Tariff, TariffPrice
    t = Tariff(name='Testkarte', issuer='Testnetz', currency='EUR', archived=False)
    db.session.add(t)
    db.session.flush()
    db.session.add(TariffPrice(tariff_id=t.id, scope='own', kind='any',
                               valid_from=date(2026, 1, 1), per_kwh=0.37))
    db.session.commit()
    return t


def test_form_operators_fallback_without_tariff(app):
    import app as appmod
    assert appmod._tariff_choices() == []
    assert appmod._form_operators() == appmod._get_operator_list()


def test_form_operators_from_tariff_network(app):
    import app as appmod
    t = _tariff()
    t.network = 'Zweitnetz'
    from models.database import db
    db.session.commit()
    ops = appmod._form_operators()
    assert 'Testnetz' in ops and 'Zweitnetz' in ops
    assert [c['name'] for c in appmod._tariff_choices()] == ['Testkarte']


def test_api_operator_price_returns_tariff(app):
    t = _tariff()
    r = app.test_client().get('/api/operator-price?operator=Testnetz&date=2026-06-01')
    j = r.get_json()
    assert j['source'] == 'tariff' and j['tariff'] == 'Testkarte'
    assert j['tariff_id'] == t.id


def test_apply_price_choice_manual_and_tariff(app):
    import app as appmod
    from models.database import Charge
    t = _tariff()
    c = Charge(date=date(2026, 6, 1), kwh_loaded=10, eur_per_kwh=0.5,
               price_source='tariff')
    appmod._apply_price_choice(c, {'tariff_id': str(t.id), 'price_manual': '1'})
    assert c.tariff_id == t.id and c.price_source == 'manual'
    c2 = Charge(date=date(2026, 6, 1), kwh_loaded=10, eur_per_kwh=0.37,
                price_source='tariff')
    appmod._apply_price_choice(c2, {'tariff_id': '99999'})
    assert c2.tariff_id is None and c2.price_source == 'tariff'
