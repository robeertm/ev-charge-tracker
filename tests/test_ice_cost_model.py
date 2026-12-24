# -*- coding: utf-8 -*-
"""The money comparison uses the comparison car (litres from CO2 + fuel) x price."""
import os
import sys

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import db, AppConfig, Vehicle  # noqa: E402
from services import vehicle_figures as F  # noqa: E402


@pytest.fixture
def app():
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
        yield a
        db.session.remove()


def test_litres_from_co2_and_fuel(app):
    v = Vehicle(name='Macan', fossil_co2_per_km=260, fossil_ref_fuel='petrol')
    d = Vehicle(name='D', fossil_co2_per_km=159, fossil_ref_fuel='diesel')
    h = Vehicle(name='H', fossil_co2_per_km=119, fossil_ref_fuel='hybrid_petrol')
    db.session.add_all([v, d, h]); db.session.commit()
    assert F.fossil_l_per_100km(v)['l'] == pytest.approx(10.9, abs=0.05)
    assert F.fossil_l_per_100km(d)['l'] == pytest.approx(6.0, abs=0.05)
    assert F.fossil_l_per_100km(h)['l'] == pytest.approx(5.0, abs=0.05)


def test_typed_consumption_wins_and_unknown_fuel_is_petrol(app):
    v = Vehicle(name='X', fossil_co2_per_km=200, fossil_l_per_100km=8.2)
    db.session.add(v); db.session.commit()
    r = F.fossil_l_per_100km(v)
    assert r['l'] == 8.2 and r['source'] == 'typed'
    assert F.fossil_fuel(Vehicle(name='Y')) == 'petrol'


def test_price_default_setting_and_legacy(app):
    v = Vehicle(name='Macan', fossil_co2_per_km=260)
    db.session.add(v); db.session.commit()
    m = F.ice_cost_model(v)
    assert m['price'] == 1.65 and m['source'] == 'co2'
    assert m['cost_per_100km'] == pytest.approx(10.924 * 1.65, abs=0.05)
    AppConfig.set('ice_cost_per_100km', '11.55')       # untouched default
    assert F.fuel_price() == (1.65, 'default')
    AppConfig.set('ice_cost_per_100km', '14.0')        # user changed: stays
    assert F.ice_cost_model(v)['cost_per_100km'] == 14.0
    AppConfig.set('fuel_price_fallback', '2.00')       # a price wins
    m = F.ice_cost_model(v)
    assert m['price'] == 2.0 and m['cost_per_100km'] == pytest.approx(10.924 * 2.0, abs=0.05)
