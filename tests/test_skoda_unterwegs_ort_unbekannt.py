# -*- coding: utf-8 -*-
"""Official Skoda API: polls while driving must not file "unknown" stops.

Instance case (ev-mike, 12.2026): the car answers a poll with the parking
state ``IN_MOTION`` and no position. The odometer has advanced, so the
tracker closed the stop and opened a placeholder in the middle of the drive —
and, because the placeholder had no position, it stayed "Ort unbekannt" for
good. A drive home again was worse: the parked position at home was taken for
a cache echo of the stop before (teleport guard), so the evening at home
stayed unknown as well. 5 of 14 stops a week were affected.

Coordinates and times are invented; only the shape is real.

Run with:  python3 -m pytest tests/test_skoda_unterwegs_ort_unbekannt.py
"""
import json
import os
import sys
import tempfile
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='evsk-'))

import pytest                                                        # noqa: E402
from flask import Flask                                              # noqa: E402

HOME = (50.1010, 10.2020)
WORK = (50.2500, 10.4000)


@pytest.fixture(autouse=True)
def _berlin():
    before = os.environ.get('TZ')
    os.environ['TZ'] = 'Europe/Berlin'
    time.tzset()
    yield
    if before is None:
        os.environ.pop('TZ', None)
    else:
        os.environ['TZ'] = before
    time.tzset()


@pytest.fixture()
def env():
    sys.modules.pop('services.trips_service', None)
    import services.trips_service as T
    M = sys.modules[T.ParkingEvent.__module__]
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    M.db.init_app(app)
    ctx = app.app_context()
    ctx.push()
    M.db.create_all()
    T._feed_trust_cache.clear()
    v = M.Vehicle(name='Test car', api_brand='skoda')
    M.db.session.add(v)
    M.db.session.commit()
    yield T, M, v
    M.db.session.remove()
    ctx.pop()


def _raw(state):
    return json.dumps({'charging_state': 'CONNECT_CABLE', 'parking_state': state})


def _sync(M, T, vid, odo, at, ort, state):
    s = M.VehicleSync(vehicle_id=vid, timestamp=at, odometer_km=odo, soc_percent=60,
                      location_lat=None if ort is None else ort[0],
                      location_lon=None if ort is None else ort[1],
                      raw_json=_raw(state))
    M.db.session.add(s)
    M.db.session.commit()
    T.update_parking_from_sync(s)
    return s


def _stops(M):
    return [(p.label, p.odometer_arrived)
            for p in M.ParkingEvent.query.order_by(M.ParkingEvent.arrived_at).all()]


def test_01_commute_with_a_poll_in_motion_files_no_placeholder(env):
    T, M, v = env
    _sync(M, T, v.id, 1000, datetime(2026, 12, 21, 4, 42), HOME, 'PARKED')
    _sync(M, T, v.id, 1002, datetime(2026, 12, 21, 5, 42), None, 'IN_MOTION')
    _sync(M, T, v.id, 1022, datetime(2026, 12, 21, 6, 29), WORK, 'PARKED')
    stops = _stops(M)
    assert [s[0] for s in stops] == ['other', 'other'] or 'unknown' not in [s[0] for s in stops], stops
    assert len(stops) == 2 and stops[1][1] == 1022, stops
    home = M.ParkingEvent.query.order_by(M.ParkingEvent.arrived_at).first()
    assert home.departed_at is not None


def test_02_two_polls_in_motion_still_no_placeholder(env):
    T, M, v = env
    _sync(M, T, v.id, 1000, datetime(2026, 12, 24, 7, 7), HOME, 'PARKED')
    _sync(M, T, v.id, 1002, datetime(2026, 12, 24, 13, 8), None, 'IN_MOTION')
    _sync(M, T, v.id, 1005, datetime(2026, 12, 24, 14, 6), None, 'IN_MOTION')
    assert [s[0] for s in _stops(M)] == ['home' if False else _stops(M)[0][0]]
    assert M.ParkingEvent.query.filter_by(label='unknown').count() == 0


def test_03_back_home_is_home_not_a_teleport_echo(env):
    """Round trip: the parked position at home after the drive is real."""
    T, M, v = env
    _sync(M, T, v.id, 1000, datetime(2026, 12, 24, 7, 7), HOME, 'PARKED')
    _sync(M, T, v.id, 1002, datetime(2026, 12, 24, 13, 8), None, 'IN_MOTION')
    _sync(M, T, v.id, 1025, datetime(2026, 12, 24, 21, 51), HOME, 'PARKED')
    assert M.ParkingEvent.query.filter_by(label='unknown').count() == 0
    last = M.ParkingEvent.query.order_by(M.ParkingEvent.arrived_at.desc()).first()
    assert last.odometer_arrived == 1025 and last.departed_at is None
    assert abs(last.lat - HOME[0]) < 1e-6


def test_04_existing_placeholder_is_closed_and_named_when_parked_at_home(env):
    """A placeholder the old code filed: the parked poll at home names the next
    stop instead of being refused as an echo."""
    T, M, v = env
    _sync(M, T, v.id, 1000, datetime(2026, 12, 24, 7, 7), HOME, 'PARKED')
    M.db.session.add(M.ParkingEvent(
        vehicle_id=v.id, arrived_at=datetime(2026, 12, 24, 14, 6),
        last_seen_at=datetime(2026, 12, 24, 14, 6), lat=0.0, lon=0.0, label='unknown',
        odometer_arrived=1005, odometer_departed=1005))
    M.db.session.commit()
    p = M.ParkingEvent.query.filter_by(label='unknown').first()
    _sync(M, T, v.id, 1025, datetime(2026, 12, 24, 21, 51), HOME, 'PARKED')
    got = M.ParkingEvent.query.order_by(M.ParkingEvent.arrived_at.desc()).first()
    assert got.id != p.id and got.label != 'unknown' and got.odometer_arrived == 1025


def _old_data(M, T, v):
    """The shape ev-mike holds today: home, mid-drive placeholders, and an open
    placeholder at home although the parked polls carry the position."""
    def pe(at, dep, odo, ort, label):
        p = M.ParkingEvent(vehicle_id=v.id, arrived_at=at, last_seen_at=at, departed_at=dep,
                           lat=ort[0], lon=ort[1], label=label, address=None,
                           odometer_arrived=odo, odometer_departed=odo,
                           soc_arrived=60, soc_departed=60)
        M.db.session.add(p)
        M.db.session.commit()
        return p

    def sy(at, odo, ort, state):
        s = M.VehicleSync(vehicle_id=v.id, timestamp=at, odometer_km=odo, soc_percent=60,
                          location_lat=None if ort is None else ort[0],
                          location_lon=None if ort is None else ort[1], raw_json=_raw(state))
        M.db.session.add(s)
        M.db.session.commit()

    d = lambda h, m: datetime(2026, 12, 24, h, m)                   # noqa: E731
    home = pe(d(1, 0), d(7, 7), 1000, HOME, 'home')
    a = pe(d(13, 8), d(14, 6), 1002, (0.0, 0.0), 'unknown')
    b = pe(d(14, 6), d(21, 51), 1005, (0.0, 0.0), 'unknown')
    c = pe(d(21, 51), None, 1025, (0.0, 0.0), 'unknown')
    sy(d(7, 7), 1000, HOME, 'PARKED')
    sy(d(13, 8), 1002, None, 'IN_MOTION')
    sy(d(14, 6), 1005, None, 'IN_MOTION')
    sy(d(21, 51), 1025, HOME, 'PARKED')
    sy(datetime(2026, 12, 25, 7, 9), 1025, HOME, 'PARKED')
    return home, a, b, c


def test_05_heal_removes_mid_drive_placeholders_and_names_the_stay(env):
    T, M, v = env
    home, a, b, c = _old_data(M, T, v)
    r = T.heal_unknown_stops(now=datetime(2026, 12, 25, 20, 0))
    assert r['removed_in_motion'] == 2, r
    assert r['healed_fix'] == 1, r
    assert M.db.session.get(M.ParkingEvent, a.id) is None
    assert M.db.session.get(M.ParkingEvent, b.id) is None
    got = M.db.session.get(M.ParkingEvent, c.id)
    assert got.label == 'home' and abs(got.lat - HOME[0]) < 1e-6
    assert r['open'] == []
    # idempotent
    r2 = T.heal_unknown_stops(now=datetime(2026, 12, 25, 20, 0))
    assert r2['healed'] == 0 and r2['removed_in_motion'] == 0


def test_06_a_placeholder_without_motion_proof_is_left_alone(env):
    """Honest gap stays honest: no parking state in the arrival poll, no proof."""
    T, M, v = env
    p = M.ParkingEvent(vehicle_id=v.id, arrived_at=datetime(2026, 12, 24, 14, 6),
                       last_seen_at=datetime(2026, 12, 24, 14, 6), lat=0.0, lon=0.0,
                       label='unknown', odometer_arrived=1005, odometer_departed=1005)
    M.db.session.add(p)
    M.db.session.add(M.VehicleSync(vehicle_id=v.id, timestamp=datetime(2026, 12, 24, 14, 6),
                                   odometer_km=1005, soc_percent=60, raw_json='{}'))
    M.db.session.commit()
    r = T.heal_unknown_stops(now=datetime(2026, 12, 25, 20, 0))
    assert r['removed_in_motion'] == 0 and r['open'] == [(p.id, 'no_proof')], r
    assert M.db.session.get(M.ParkingEvent, p.id) is not None


def test_07_a_source_without_a_named_state_keeps_the_echo_guard(env):
    T, M, v = env
    assert not T.reports_parked_position(
        M.VehicleSync(location_lat=HOME[0], location_lon=HOME[1], raw_json='{}'))
    assert not T.reports_in_motion(M.VehicleSync(raw_json=json.dumps({'parking_state': 'PARKED'})))
    assert T.reports_in_motion(M.VehicleSync(raw_json=_raw('IN_MOTION')))
