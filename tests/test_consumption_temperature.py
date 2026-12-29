# -*- coding: utf-8 -*-
"""Consumption against temperature: per 100 km and month, never kWh charged.

Run with:  python3 -m pytest tests/test_consumption_temperature.py
"""
import os
import sys
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from flask import Flask                                                       # noqa: E402
from models.database import db, Charge, Vehicle, VehicleSync                  # noqa: E402
from services import report_range as R, weather_service as W                  # noqa: E402

THIS = date.today().replace(day=1)
WARM = (THIS - timedelta(days=1)).replace(day=1)          # last month
COLD = (WARM - timedelta(days=1)).replace(day=1)          # the one before


@pytest.fixture
def app(monkeypatch):
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI='sqlite://', SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    monkeypatch.setattr(W, '_get_home_coords', lambda: (50.0, 10.0))
    monkeypatch.setattr(W, 'fetch_range', lambda a, b, lat, lon: {
        (a + timedelta(days=i)).isoformat(): (0.0 if a + timedelta(days=i) < WARM else 20.0)
        for i in range((b - a).days + 1)})
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def month(vid, first, days, km, points, odo):
    """``days`` drives of ``km`` for ``points`` of the battery, each charged up again."""
    for n in range(days):
        d = datetime.combine(first + timedelta(days=2 * n + 1), datetime.min.time())
        for hour, soc, o in ((7, 90, odo), (19, 90 - points, odo + km)):
            db.session.add(VehicleSync(vehicle_id=vid, timestamp=d + timedelta(hours=hour), soc_percent=soc,
                                       odometer_km=o))
        db.session.add(Charge(vehicle_id=vid, date=d.date(), kwh_loaded=points * 0.6 / 0.9, charge_type='AC',
                              soc_from=90 - points, soc_to=90, charge_hour=21, charge_end_hour=23,
                              eur_per_kwh=0.3, total_cost=points * 0.2))
        odo += km
    return odo


def seed(cold_days=4, warm_days=8):
    v = Vehicle(name='Car', brand='Any', battery_kwh=60.0)
    db.session.add(v)
    db.session.commit()
    odo = month(v.id, COLD, cold_days, 100, 40, 1000)     # 24 kWh/100 km out of the battery
    month(v.id, WARM, warm_days, 100, 25, odo)            # 15
    db.session.commit()
    return v.id


def test_the_cold_month_uses_more_although_less_was_charged(app):
    vid = seed()
    cold, warm = W.get_consumption_temperature_correlation(vehicle_id=vid)
    assert (cold['temp_avg_c'], warm['temp_avg_c']) == (0.0, 20.0)
    charged = [sum(c.kwh_loaded for c in Charge.query.all() if a <= c.date < b)
               for a, b in ((COLD, WARM), (WARM, THIS))]
    assert charged[0] < charged[1]                        # what the chart used to show
    assert cold['per100'] > 1.4 * warm['per100']
    assert 24 <= cold['per100'] <= 28 and 15 <= warm['per100'] <= 18


def test_every_month_is_the_reports_figure(app):
    vid = seed()
    rows = W.get_consumption_temperature_correlation(vehicle_id=vid)
    for row, (a, b) in zip(rows, ((COLD, WARM), (WARM, THIS))):
        drive = R.build_report(a, b - timedelta(days=1), vehicle_id=vid)['summary']['drive']
        assert row['per100'] == drive['per100']


def test_no_home_no_drives_no_temperature_no_figure(app, monkeypatch):
    assert W.get_consumption_temperature_correlation() is None        # nothing there at all
    vid = seed()
    monkeypatch.setattr(W, 'fetch_range', lambda a, b, lat, lon: {})
    assert W.get_consumption_temperature_correlation(vehicle_id=vid) is None
    monkeypatch.setattr(W, '_get_home_coords', lambda: None)
    assert W.get_consumption_temperature_correlation(vehicle_id=vid) is None
