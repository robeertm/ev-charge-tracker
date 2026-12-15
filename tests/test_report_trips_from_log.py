# -*- coding: utf-8 -*-
"""A car without VehicleTrip rows (trips exist only in the driving log) must
not show "0 trips" and no longest trip in the report.

Run with:  python3 tests/test_report_trips_from_log.py
"""
import os
import sys
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from flask import Flask  # noqa: E402
from models.database import db, Charge  # noqa: E402
import services.trips_service as ts  # noqa: E402
from services.report_range import build_report  # noqa: E402

_failures = []


def check(cond, msg):
    print(("  ok: " if cond else "  FAIL: ") + msg)
    if not cond:
        _failures.append(msg)


def _row(day, km):
    return {'km': km, 'from': {'departed_at': f'2025-12-{day:02d}T08:00:00'}, 'regen_kwh': 0.5}


def test_log_trips_are_counted():
    print("driving-log trips fill the report count and longest trip")
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(app)
    with app.app_context():
        db.create_all()
        db.session.add(Charge(date=date(2025, 12, 15), kwh_loaded=30.0, total_cost=9.0, charge_type='AC'))
        db.session.commit()
        old = ts.get_trips
        ts.get_trips = lambda **kw: [_row(3, 12.0), _row(9, 34.0), _row(20, 5.0), {'km': 99, 'from': {'departed_at': '2025-11-30T08:00:00'}}]
        try:
            r = build_report(date(2025, 12, 1), date(2025, 12, 31))
        finally:
            ts.get_trips = old
    check(r['summary']['count_trips'] == 3, f"3 trips in the window (got {r['summary']['count_trips']})")
    lt = (r.get('highlights') or {}).get('longest_trip')
    check(lt is not None and lt['km'] == 34.0 and lt['date'] == '2025-12-09', f"longest = 34 km on 9 Dec (got {lt})")


if __name__ == '__main__':
    test_log_trips_are_counted()
    print("FAILED" if _failures else "ALL OK")
    sys.exit(1 if _failures else 0)
