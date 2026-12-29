# -*- coding: utf-8 -*-
"""Maintenance due: newest entry per kind, usual interval as fallback, km
projected from the last 90 days, each car with its own odometer."""
import os
import sys
from datetime import date, datetime, timedelta

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import db, MaintenanceEntry, Vehicle, VehicleSync  # noqa: E402
from services import maintenance_service as M  # noqa: E402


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


def _car(name='Car', odo=20000, per_day=30):
    v = Vehicle(name=name, api_brand='kia')
    db.session.add(v); db.session.commit()
    for days in (60, 0):
        db.session.add(VehicleSync(vehicle_id=v.id, odometer_km=odo - per_day * days,
                                   timestamp=datetime.now() - timedelta(days=days)))
    db.session.commit()
    return v


def _entry(v, item_type, ago=100, **kw):
    e = MaintenanceEntry(vehicle_id=v.id, item_type=item_type,
                         date=date.today() - timedelta(days=ago), **kw)
    db.session.add(e); db.session.commit()
    return e


def _in(days):
    return date.today() + timedelta(days=days)


def test_inspection_date_and_tyre_km(app):
    v = _car()
    _entry(v, 'tuv', next_due_date=_in(20))
    _entry(v, 'tires_summer', next_due_km=20600)
    items = M.get_due_items(vehicle_id=v.id)
    # 600 km at 30 km a day are 20 days
    assert [i['item_type'] for i in items] == ['tuv', 'tires_summer']
    assert [i['severity'] for i in items] == ['due_soon', 'due_soon']
    assert '3' in items[0]['reasons'][0]
    assert '600' in items[1]['reasons'][0] and '3' in items[1]['reasons'][0]


def test_nothing_due_gives_nothing(app):
    v = _car()
    _entry(v, 'tuv', next_due_date=_in(31))
    _entry(v, 'brakes', next_due_km=22000)
    assert M.get_due_items(vehicle_id=v.id) == []


def test_projection_reaches_a_limit_beyond_1000_km(app):
    v = _car(per_day=100)
    _entry(v, 'brakes', next_due_km=22000)
    assert len(M.get_due_items(vehicle_id=v.id)) == 1


def test_newer_entry_replaces_and_interval_is_the_fallback(app):
    v = _car()
    _entry(v, 'tires_winter', ago=300, next_due_date=_in(-100))
    _entry(v, 'tires_summer', ago=10)                      # due in about 6 months
    _entry(v, 'wiper', ago=360)                            # 12 months
    _entry(v, 'inspection', ago=10, odometer_km=19500)     # 30 000 km
    items = M.get_due_items(vehicle_id=v.id)
    assert [i['item_type'] for i in items] == ['wiper']


def test_each_car_has_its_own_odometer(app):
    a, b = _car('A', odo=20000), _car('B', odo=90000)
    _entry(a, 'brakes', next_due_km=20500)
    _entry(b, 'brakes', next_due_km=95000)
    items = M.dashboard_line(None)
    assert [(i['car'], i['severity']) for i in items] == [('A', 'due_soon')]
