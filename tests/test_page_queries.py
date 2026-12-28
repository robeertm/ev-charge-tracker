# -*- coding: utf-8 -*-
"""A page must not ask the database once per charge, and the indexed lookups
of the driving log must answer exactly like the plain scans they replace."""
import os
import random
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from flask import Flask  # noqa: E402
from sqlalchemy import event  # noqa: E402

from models.database import (AppConfig, Charge, ParkingEvent, Vehicle,  # noqa: E402
                             VehicleSync, db)
from services import charge_kind, stats_service  # noqa: E402
from services import trips_service as ts  # noqa: E402

BASE = datetime(2025, 1, 6, 8, 0)


@pytest.fixture
def app(tmp_path):
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = f"sqlite:///{tmp_path / 'q.db'}"
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
    return a


def _fill(n):
    db.session.add(Vehicle(id=1, name='Car', battery_kwh=60.0))
    for i in range(n):
        d = BASE + timedelta(days=i)
        db.session.add(Charge(vehicle_id=1, date=d.date(), charge_hour=8, charge_end_hour=11,
                              kwh_loaded=20.0, eur_per_kwh=0.3, total_cost=6.0, loss_kwh=2.0,
                              loss_pct=10.0, co2_kg=6.0, soc_from=40, soc_to=70,
                              charge_type='AC', odometer=1000 + i * 100))
        db.session.add(VehicleSync(vehicle_id=1, timestamp=d, odometer_km=1000 + i * 100,
                                   soc_percent=40))
    db.session.commit()


def _count(app, fn):
    seen = []

    def hook(conn, cur, statement, *rest):
        seen.append(statement)
    with app.test_request_context():
        event.listen(db.engine, 'before_cursor_execute', hook)
        try:
            fn()
        finally:
            event.remove(db.engine, 'before_cursor_execute', hook)
    return len(seen)


def test_queries_do_not_grow_with_the_number_of_charges(app, tmp_path):
    def page():
        stats_service.get_summary_stats(vehicle_id=1)
        stats_service.get_chart_data(vehicle_id=1)
        stats_service.get_ac_dc_stats(vehicle_id=1)
    with app.app_context():
        _fill(20)
    few = _count(app, page)
    with app.app_context():
        for m in (Charge, VehicleSync, Vehicle):
            m.query.delete()
        db.session.commit()
        _fill(200)
    many = _count(app, page)
    assert many <= few + 5, f'{few} queries with 20 charges, {many} with 200'


def test_unset_setting_is_seen_again_once_written(app):
    with app.test_request_context():
        assert AppConfig.get('some_key', 'x') == 'x'
        AppConfig.set('some_key', 'y')
        assert AppConfig.get('some_key', 'x') == 'y'
        assert AppConfig.get('other_key') is None
        db.session.add(AppConfig(key='other_key', value='1'))   # not through set()
        db.session.commit()
        assert AppConfig.get('other_key') == '1'
        db.session.add(AppConfig(key='third', value='3'))       # pending, not flushed
        assert AppConfig.get('third') == '3'
        db.session.delete(db.session.get(AppConfig, 'other_key'))
        db.session.commit()
        assert AppConfig.get('other_key', 'gone') == 'gone'


def test_a_new_request_reads_afresh(app):
    with app.test_request_context():
        assert AppConfig.get('k') is None
    with app.app_context():
        AppConfig.set('k', 'v1')
    with app.test_request_context():
        assert AppConfig.get('k') == 'v1'


def test_outside_a_request_nothing_is_remembered(app):
    """Background threads keep one app context for days."""
    import sqlite3
    path = app.config['SQLALCHEMY_DATABASE_URI'].replace('sqlite:///', '')
    with app.app_context():
        assert AppConfig.get('k') is None
        db.session.rollback()
        c = sqlite3.connect(path)
        c.execute("INSERT INTO app_config(key, value) VALUES('k','other')")
        c.commit()
        c.close()
        assert AppConfig.get('k') == 'other'


# ── same answers as the plain scans ───────────────────────────────────
def test_find_sdk_stats_matches_plain_scan():
    rnd = random.Random(11)
    rows = sorted((NS(id=i, start_time=BASE + timedelta(minutes=rnd.randint(0, 9000)))
                   for i in range(400)), key=lambda r: r.start_time)
    fast = ts._SdkList(rows)
    for _ in range(800):
        t = BASE + timedelta(minutes=rnd.randint(-60, 9100), seconds=rnd.randint(0, 59))
        skip = set(rnd.sample(range(400), 40))
        assert ts._find_sdk_stats(fast, t, skip) is ts._find_sdk_stats(rows, t, skip)


def test_find_pe_containing_matches_plain_scan():
    def plain(events, t):
        for pe in events:
            if pe.arrived_at is None:
                continue
            if pe.arrived_at <= t and (pe.departed_at is None or t <= pe.departed_at):
                return pe
        return None
    rnd = random.Random(5)
    evs = [NS(arrived_at=None, departed_at=BASE)]
    for a in sorted(rnd.randint(0, 9000) for _ in range(300)):
        arr = BASE + timedelta(minutes=a)
        evs.append(NS(arrived_at=arr, departed_at=None if rnd.random() < .02
                      else arr + timedelta(minutes=rnd.randint(0, 200))))
    fast = ts._EvList(evs)
    for _ in range(800):
        t = BASE + timedelta(minutes=rnd.randint(-60, 9300))
        assert ts._find_pe_containing(fast, t) is plain(evs, t)
        assert ts._find_pe_containing(evs, t) is plain(evs, t)


def test_charging_stops_marked_like_a_full_comparison(app):
    rnd = random.Random(3)
    with app.app_context():
        for i in range(60):
            a = BASE + timedelta(hours=i * 9)
            db.session.add(ParkingEvent(id=i + 1, vehicle_id=1 + i % 2, arrived_at=a, label='other',
                                        lat=0.0, lon=0.0, last_seen_at=a,
                                        departed_at=a + timedelta(hours=rnd.randint(1, 8))))
        for i in range(80):
            d = BASE + timedelta(hours=rnd.randint(0, 540))
            long = rnd.random() < .1
            db.session.add(Charge(vehicle_id=1 + i % 2, date=d.date(), charge_hour=d.hour,
                                  charge_start_min=rnd.choice([None, 0, 25]),
                                  charge_end_hour=None if rnd.random() < .1 else (d.hour + (20 if long else 2)) % 24,
                                  charge_end_min=rnd.choice([None, 5, 50]),
                                  charge_type=rnd.choice(['AC', 'DC', 'PV']), kwh_loaded=5.0))
        db.session.commit()
        want = {}
        for pe in ParkingEvent.query.all():
            for c in Charge.query.filter_by(vehicle_id=pe.vehicle_id).all():
                s, e = charge_kind.charge_window(c)
                if e is None or e == s:
                    e = s + timedelta(minutes=1)
                ov = (min(pe.departed_at, e) - max(pe.arrived_at, s)).total_seconds()
                if ov > 0 and ov >= 0.5 * (e - s).total_seconds():
                    if c.charge_type == 'DC' or pe.id not in want:
                        want[pe.id] = 'DC' if c.charge_type == 'DC' else 'AC'
        trips = [{'from': {'id': i + 1}, 'to': {'id': i + 2}} for i in range(59)]
        charge_kind.mark_charging_stops(trips)
        got = {e['id']: e['charge'] for t in trips for e in (t['from'], t['to']) if 'charge' in e}
    assert got == want and 'DC' in got.values() and len(got) > 10
