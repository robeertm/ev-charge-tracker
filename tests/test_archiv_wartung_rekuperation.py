# -*- coding: utf-8 -*-
"""Archived car: no due services; recuperation: one total, a period never
exceeds it (v3.0.300, side findings of the Kia-archive acceptance).

* An archived car keeps its maintenance history but has nothing due: no
  "overdue" / "due in 16 d" list, no service banner from the vendor extras.
* "Recuperation by period" took its buckets from the trip log (km x rate where
  a trip carries no measurement) and its "total" from the vendor counter since
  the first reading: "year 934 kWh" next to "total 722 kWh", and the tile above
  said 810. One rule now (``stats_service.regen_parts``).
"""
import json
import os
import sys
from datetime import date, datetime, timedelta

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import (db, Charge, MaintenanceEntry, Vehicle,  # noqa: E402
                             VehicleExtras, VehicleSync)
from services import maintenance_service as M  # noqa: E402
from services import stats_service as S  # noqa: E402
from services.vehicle import extras as X  # noqa: E402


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


def _cars():
    old = Vehicle(name='Old', api_brand='kia', is_archived=True, retired_at=date(2026, 11, 9))
    new = Vehicle(name='New', api_brand='homeassistant')
    db.session.add_all([old, new]); db.session.commit()
    return old, new


# ── maintenance ──────────────────────────────────────────────────────────

def test_archived_car_has_no_due_services_but_keeps_its_history(app):
    old, new = _cars()
    soon = date.today() + timedelta(days=16)
    for v in (old, new):
        db.session.add(MaintenanceEntry(date=date(2025, 1, 1), item_type='inspection',
                                        vehicle_id=v.id, next_due_date=date(2026, 1, 1)))
        db.session.add(MaintenanceEntry(date=date(2025, 2, 1), item_type='tuv',
                                        vehicle_id=v.id, next_due_date=soon))
    db.session.commit()
    assert M.get_due_items(vehicle_id=old.id) == []
    assert len(M.list_entries(vehicle_id=old.id)) == 2          # history stays
    assert M.get_summary(vehicle_id=old.id)['count'] == 2
    assert len(M.get_due_items(vehicle_id=new.id)) == 2         # the active car still warns
    # fleet view: the archived car's entries do not count either
    assert {i['id'] for i in M.get_due_items()} == {
        e.id for e in MaintenanceEntry.query.filter_by(vehicle_id=new.id)}


def test_archived_car_shows_no_service_from_the_vendor_extras(app):
    old, new = _cars()
    snap = {'v': {'service_days': -3, 'service_km': -100}, 'seen': {}, 'odo': 17000,
            'at': datetime.now().isoformat(timespec='seconds')}
    for v in (old, new):
        db.session.add(VehicleExtras(vehicle_id=v.id, data_json=json.dumps(snap)))
    db.session.commit()
    assert ((X.view(new.id) or {}).get('service') or {}).get('state') == 'due'
    assert ((X.view(old.id) or {}).get('service')) is None
    assert [b['vehicle_id'] for b in X.banners([old.id, new.id])] == [new.id]


# ── recuperation ─────────────────────────────────────────────────────────

def _counter_car(trip_kwh_this_year):
    """A car whose counter started late in the year while its trip log
    (km x rate fallback) reaches back further and sums higher."""
    v = Vehicle(name='Kia', api_brand='kia', battery_kwh=64.0)
    db.session.add(v); db.session.commit()
    y = date.today().year
    db.session.add(Charge(date=date(y - 1, 12, 1), kwh_loaded=20.0, total_cost=5.0,
                          odometer=10000, charge_type='AC', vehicle_id=v.id))
    db.session.add(Charge(date=date(y, 6, 1), kwh_loaded=170.0, total_cost=50.0,
                          odometer=11000, charge_type='AC', vehicle_id=v.id))
    t0 = datetime(y - 1, 12, 15, 8)
    for i, (cum, odo) in enumerate(((0.0, 10500), (100.0, 10800), (250.0, 11000))):
        db.session.add(VehicleSync(vehicle_id=v.id, timestamp=t0 + timedelta(days=60 * i),
                                   odometer_km=odo, regen_cumulative_kwh=cum,
                                   total_regenerated_kwh=cum, soc_percent=50))
    db.session.commit()
    return v


def test_period_never_exceeds_the_total_and_total_equals_the_tile(app, monkeypatch):
    v = _counter_car(0)
    now = datetime.now()
    trips = [{'from': {'departed_at': datetime(now.year, 1, 2, 8).isoformat()}, 'regen_kwh': 600.0},
             {'from': {'departed_at': (now - timedelta(days=1)).isoformat()}, 'regen_kwh': 900.0}]
    import services.trips_service as T
    monkeypatch.setattr(T, 'get_trips', lambda vehicle_id=None, **k: trips)
    rs = S.get_regen_stats(vehicle_id=v.id)
    summary = S.get_summary_stats(vehicle_id=v.id)
    # the trip log says 1 500 kWh this year, the counter only 250 (+ the km before it)
    assert rs['this_year'] <= rs['lifetime']
    assert rs['last_30d'] <= rs['lifetime'] and rs['today'] <= rs['lifetime']
    # one rule: the card's total is the tile's number
    assert rs['lifetime'] == pytest.approx(summary['total_recuperation'], abs=0.06)
    assert summary['total_recuperation'] == pytest.approx(
        summary['historical_regen_kwh'] + summary['measured_regen_kwh'], abs=0.06)
    assert summary['measured_regen_kwh'] == 250.0
    assert summary['historical_regen_kwh'] > 0           # the 500 km before the counter


def test_parts_without_counter_are_tracked_km_times_rate(app):
    v = Vehicle(name='NoCounter', api_brand='homeassistant')
    db.session.add(v); db.session.commit()
    db.session.add(Charge(date=date(2025, 1, 1), kwh_loaded=10.0, total_cost=2.0,
                          odometer=1000, vehicle_id=v.id))
    db.session.add(Charge(date=date(2025, 2, 1), kwh_loaded=170.0, total_cost=9.0,
                          odometer=2000, vehicle_id=v.id))
    db.session.commit()
    b = S.tracked_basis(v.id)['per_vehicle'][v.id]
    p = S.regen_parts(v.id, b)
    assert p['counter'] is False and p['known'] is True
    assert p['estimated'] == pytest.approx(b['km'] * p['rate'])
    assert S.get_summary_stats(vehicle_id=v.id)['total_recuperation'] == round(p['estimated'], 1)
