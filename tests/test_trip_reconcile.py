# -*- coding: utf-8 -*-
"""Trip reconcile: the nightly pass that REWRITES stored timestamps.

``services/trip_reconcile.py`` aligns the polled parking events with the
minute-exact trips the Kia/Hyundai cloud reports, and it fills gaps with
synthetic stops. It changes data the user reads in the Fahrtenbuch, and
until now no test ran it (coverage 6 %). These tests pin the rules that
protect the data:

* a departure is moved to the cloud trip's start, an arrival only EARLIER;
* a match that would put the departure outside the stop pair is refused
  and burns neither the trip nor the pair;
* trips of another distance (beyond the tolerance) never pair;
* one cloud trip binds to one pair only;
* other vehicles' events are never touched;
* brands without a trip endpoint are left alone;
* synthetic stops skip phantoms, never duplicate a trip that already has a
  pair, close the open stop and chain the odometer;
* the once-a-day gate and the gap walk.
"""
import os
import sys
from datetime import date, datetime, timedelta

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import db, AppConfig, ParkingEvent, Vehicle, VehicleTrip  # noqa: E402
from services import trip_reconcile as TR  # noqa: E402

DAY = date(2026, 3, 10)


@pytest.fixture
def app():
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
        AppConfig.set('vehicle_api_brand', 'kia')
        yield a
        db.session.remove()
        db.drop_all()


def _pe(arrived, departed=None, odo_arr=None, odo_dep=None, vid=None):
    pe = ParkingEvent(arrived_at=arrived, departed_at=departed, lat=51.0,
                      lon=14.0, label='home', odometer_arrived=odo_arr,
                      odometer_departed=odo_dep, vehicle_id=vid)
    db.session.add(pe)
    return pe


def _trip(start, drive, km, idle=0, vid=None):
    t = VehicleTrip(trip_date=start.date(), start_time=start,
                    drive_minutes=drive, idle_minutes=idle, distance_km=km,
                    vehicle_id=vid)
    db.session.add(t)
    return t


def _at(h, m=0, day=DAY):
    return datetime(day.year, day.month, day.day, h, m)


# ── reconcile_day: what is rewritten ───────────────────────────────────

def test_departure_moves_to_cloud_start_and_stale_arrival_moves_earlier(app):
    # Polling only noticed the car at 09:40 (stale), departure 'confirmed'
    # at 06:00. The cloud says: left 08:00, drove 30 min, parked at once.
    a = _pe(_at(5), departed=_at(6), odo_arr=1000, odo_dep=1000)
    b = _pe(_at(9, 40), odo_arr=1020)
    _trip(_at(8), 30, 20.0)
    db.session.commit()

    r = TR.reconcile_day(DAY)

    assert r['applied'] == 1 and r['arr_applied'] == 1
    assert r['skipped_conflict'] == 0 and r['unmatched_sdk'] == 0
    assert db.session.get(ParkingEvent, a.id).departed_at == _at(8)
    assert db.session.get(ParkingEvent, b.id).arrived_at == _at(8, 30)
    ch = r['changes'][0]
    assert ch['old_dep'].endswith('06:00:00') and ch['new_dep'].endswith('08:00:00')
    assert ch['arr_delta_min'] == 70.0


def test_arrival_is_never_pushed_later(app):
    # The cloud arrival (08:30 + 120 min idle = 10:30) lies AFTER the polled
    # arrival 09:40: the first parked sync cannot precede the real arrival,
    # so only the departure may change.
    a = _pe(_at(5), departed=_at(6), odo_arr=1000, odo_dep=1000)
    b = _pe(_at(9, 40), odo_arr=1020)
    _trip(_at(8), 30, 20.0, idle=120)
    db.session.commit()

    r = TR.reconcile_day(DAY)

    assert r['applied'] == 1 and r['arr_applied'] == 0
    assert db.session.get(ParkingEvent, a.id).departed_at == _at(8)
    assert db.session.get(ParkingEvent, b.id).arrived_at == _at(9, 40)


def test_already_exact_pair_is_a_no_op(app):
    _pe(_at(5), departed=_at(8), odo_arr=1000, odo_dep=1000)
    _pe(_at(8, 30), odo_arr=1020)
    _trip(_at(8), 30, 20.0)
    db.session.commit()

    r = TR.reconcile_day(DAY)

    assert r['applied'] == 0 and r['arr_applied'] == 0 and r['changes'] == []
    assert r['unmatched_pe'] == 0 and r['unmatched_sdk'] == 0


# ── reconcile_day: what is refused ─────────────────────────────────────

def test_distance_mismatch_blocks_the_match(app):
    # Odometer says 5 km, the cloud trip says 40 km: different drive.
    a = _pe(_at(5), departed=_at(6), odo_arr=1000, odo_dep=1000)
    _pe(_at(8, 40), odo_arr=1005)
    _trip(_at(8), 30, 40.0)
    db.session.commit()

    r = TR.reconcile_day(DAY)

    assert r['applied'] == 0
    assert r['unmatched_pe'] == 1 and r['unmatched_sdk'] == 1
    assert db.session.get(ParkingEvent, a.id).departed_at == _at(6)


def test_short_trip_within_absolute_km_tolerance_pairs(app):
    # 1.0 km vs 3.5 km: relative gap is big, absolute gap 2.5 km <= 3 km.
    _pe(_at(5), departed=_at(6), odo_arr=1000, odo_dep=1000)
    _pe(_at(8, 30), odo_arr=1001)
    _trip(_at(8), 30, 3.5)
    db.session.commit()
    assert TR.reconcile_day(DAY)['applied'] == 1


def test_arrival_outside_four_hour_window_blocks_the_match(app):
    _pe(_at(1), departed=_at(2), odo_arr=1000, odo_dep=1000)
    _pe(_at(14), odo_arr=1020)             # cloud arrival 08:30, 5.5 h away
    _trip(_at(8), 30, 20.0)
    db.session.commit()
    r = TR.reconcile_day(DAY)
    assert r['applied'] == 0 and r['unmatched_sdk'] == 1


def test_conflicting_departure_is_refused_and_does_not_burn_the_trip(app):
    # Pairs: P(07:00..07:30) -> A(08:20..08:25) -> B(08:35).
    # The cloud trip starts 08:10, drives 30 min (arrives 08:40).
    #   A->B scores best (arrival 5 min off) but would move A's departure
    #   to 08:10 -- before A even arrived (08:20): physically impossible.
    #   P->A is the real pair (arrival 20 min off).
    # The refused A->B match must not use up the trip.
    p = _pe(_at(7), departed=_at(7, 30))
    a = _pe(_at(8, 20), departed=_at(8, 25))
    b = _pe(_at(8, 35))
    _trip(_at(8, 10), 30, 10.0)
    db.session.commit()

    r = TR.reconcile_day(DAY)

    assert r['skipped_conflict'] >= 1
    assert db.session.get(ParkingEvent, p.id).departed_at == _at(8, 10)   # got the trip
    assert db.session.get(ParkingEvent, a.id).departed_at == _at(8, 25)   # untouched
    assert db.session.get(ParkingEvent, b.id).arrived_at == _at(8, 35)


def test_trip_that_starts_after_the_pair_has_arrived_is_a_conflict(app):
    # The car 'arrived' at 08:00 according to polling; a cloud trip that only
    # starts at 08:30 (arrives 09:00, an hour off, inside the window) cannot be
    # the drive that ended at 08:00. The departure must not move after the
    # arrival.
    a = _pe(_at(5), departed=_at(6))
    _pe(_at(8))
    _trip(_at(8, 30), 30, 10.0)
    db.session.commit()

    r = TR.reconcile_day(DAY)

    assert r['skipped_conflict'] == 1 and r['applied'] == 0
    assert db.session.get(ParkingEvent, a.id).departed_at == _at(6)


def test_one_cloud_trip_binds_to_one_pair_only(app):
    a = _pe(_at(5), departed=_at(7), odo_arr=1000, odo_dep=1000)
    b = _pe(_at(8, 30), departed=_at(9), odo_arr=1020, odo_dep=1020)
    c = _pe(_at(9, 35), odo_arr=1040)
    _trip(_at(8), 30, 20.0)                 # only ONE trip, two pairs
    db.session.commit()

    r = TR.reconcile_day(DAY)

    assert r['unmatched_pe'] == 1 and r['unmatched_sdk'] == 0
    assert db.session.get(ParkingEvent, a.id).departed_at == _at(8)
    assert db.session.get(ParkingEvent, b.id).departed_at == _at(9)   # not touched


def test_closest_arrival_wins_when_two_trips_compete(app):
    a = _pe(_at(5), departed=_at(7), odo_arr=1000, odo_dep=1000)
    b = _pe(_at(8, 32), odo_arr=1020)
    near = _trip(_at(8), 30, 20.0)          # arrives 08:30 (2 min off)
    _trip(_at(7, 30), 30, 20.0)             # arrives 08:00 (32 min off)
    db.session.commit()

    r = TR.reconcile_day(DAY)

    assert db.session.get(ParkingEvent, a.id).departed_at == near.start_time
    assert r['unmatched_sdk'] == 1


def test_other_vehicle_is_never_touched(app):
    v1 = Vehicle(name='A', api_brand='kia'); v2 = Vehicle(name='B', api_brand='kia')
    db.session.add_all([v1, v2]); db.session.commit()
    a1 = _pe(_at(5), departed=_at(6), odo_arr=1000, odo_dep=1000, vid=v1.id)
    _pe(_at(9, 40), odo_arr=1020, vid=v1.id)
    a2 = _pe(_at(5), departed=_at(6), odo_arr=1000, odo_dep=1000, vid=v2.id)
    _pe(_at(9, 40), odo_arr=1020, vid=v2.id)
    _trip(_at(8), 30, 20.0, vid=v1.id)
    db.session.commit()

    TR.reconcile_day(DAY, vehicle_id=v1.id)

    assert db.session.get(ParkingEvent, a1.id).departed_at == _at(8)
    assert db.session.get(ParkingEvent, a2.id).departed_at == _at(6)


def test_open_stop_and_other_days_are_skipped(app):
    # departed_at None (car still parked) can never be a pair start.
    _pe(_at(5), odo_arr=1000)
    _pe(_at(9), odo_arr=1020)
    _trip(_at(8), 30, 20.0)
    db.session.commit()
    r = TR.reconcile_day(DAY)
    assert r['applied'] == 0 and r['unmatched_pe'] == 0 and r['unmatched_sdk'] == 1
    # a day without anything is shape-stable
    other = TR.reconcile_day(date(2026, 1, 1))
    assert other['unmatched_pe'] == 0 and other['unmatched_sdk'] == 0


def test_unsupported_brand_is_left_alone(app):
    AppConfig.set('vehicle_api_brand', 'skoda_api')
    a = _pe(_at(5), departed=_at(6), odo_arr=1000, odo_dep=1000)
    _pe(_at(9, 40), odo_arr=1020)
    _trip(_at(8), 30, 20.0)
    db.session.commit()
    r = TR.reconcile_day(DAY)
    assert r['skipped_reason'] == 'brand_unsupported' and r['applied'] == 0
    assert db.session.get(ParkingEvent, a.id).departed_at == _at(6)
    assert TR.synthesize_day(DAY)['skipped_reason'] == 'brand_unsupported'
    assert TR.reconcile_range(2)['skipped_reason'] == 'brand_unsupported'
    assert TR.should_run_daily() is False


def test_vehicle_brand_decides_over_appconfig(app):
    AppConfig.set('vehicle_api_brand', 'skoda_api')
    v = Vehicle(name='K', api_brand='Hyundai'); db.session.add(v); db.session.commit()
    assert TR._brand_supports_trip_info(v.id) is True
    assert TR._brand_supports_trip_info(None) is False


# ── synthesize_day ─────────────────────────────────────────────────────

def test_synthesize_skips_phantoms_and_closes_open_stop(app):
    open_pe = _pe(_at(6), odo_arr=1000)                  # still 'parked'
    _trip(_at(7), 1, 0.2)                                 # phantom
    _trip(_at(8), 20, 15.0)
    _trip(_at(10), 30, 25.0)
    db.session.commit()

    r = TR.synthesize_day(DAY)

    assert r['skipped_phantoms'] == 1
    assert r['created_pes'] == 2 and r['closed_open_pe'] == 1
    assert db.session.get(ParkingEvent, open_pe.id).departed_at == _at(8)
    synth = (ParkingEvent.query.filter_by(favorite_name='_synth')
             .order_by(ParkingEvent.arrived_at).all())
    assert [s.arrived_at for s in synth] == [_at(8, 20), _at(10, 30)]
    assert [s.odometer_arrived for s in synth] == [1015, 1040]   # chained
    assert synth[0].departed_at == _at(10)               # first closed by 2nd
    assert synth[1].departed_at is None
    assert all(s.label == 'unknown' and s.lat == 0.0 for s in synth)


def test_synthesize_does_not_duplicate_a_trip_that_has_a_pair(app):
    _pe(_at(5), departed=_at(8), odo_arr=1000, odo_dep=1000)
    _pe(_at(8, 30), odo_arr=1020)
    _trip(_at(8), 30, 20.0)
    db.session.commit()
    before = ParkingEvent.query.count()
    r = TR.synthesize_day(DAY)
    assert r['created_pes'] == 0 and ParkingEvent.query.count() == before


def test_synthesize_is_idempotent(app):
    _pe(_at(6), odo_arr=1000)
    _trip(_at(8), 20, 15.0)
    db.session.commit()
    TR.synthesize_day(DAY)
    n = ParkingEvent.query.count()
    again = TR.synthesize_day(DAY)
    assert again['created_pes'] == 0 and ParkingEvent.query.count() == n


def test_synthesize_never_inserts_before_the_latest_known_stop(app):
    _pe(_at(9), odo_arr=1000)
    _trip(_at(8), 20, 15.0)                  # starts before the anchor
    db.session.commit()
    n = ParkingEvent.query.count()
    r = TR.synthesize_day(DAY)
    assert r['created_pes'] == 0 and ParkingEvent.query.count() == n


def test_synthesize_without_any_event_creates_nothing(app):
    _trip(_at(8), 20, 15.0)
    db.session.commit()
    assert TR.synthesize_day(DAY)['created_pes'] == 0
    assert ParkingEvent.query.count() == 0


# ── range walk + gates ─────────────────────────────────────────────────

def test_reconcile_range_remembers_the_run_per_vehicle(app):
    r = TR.reconcile_range(2)
    assert r['days_attempted'] == 2 and len(r['per_day']) == 2
    assert AppConfig.get('last_reconcile_at')
    v = Vehicle(name='V', api_brand='kia'); db.session.add(v); db.session.commit()
    vid = v.id if v.id != 1 else None
    if vid is None:       # make a second car so the keyed path is used
        v2 = Vehicle(name='V2', api_brand='kia'); db.session.add(v2); db.session.commit()
        vid = v2.id
    TR.reconcile_range(1, vehicle_id=vid)
    assert AppConfig.get(f'last_reconcile_at_{vid}')


def test_should_run_daily_once_per_calendar_day(app):
    assert TR.should_run_daily() is True                   # never ran
    AppConfig.set('last_reconcile_at', datetime.now().isoformat())
    assert TR.should_run_daily() is False                  # ran today
    AppConfig.set('last_reconcile_at',
                  (datetime.now() - timedelta(days=1)).isoformat())
    assert TR.should_run_daily() is True                   # yesterday
    AppConfig.set('last_reconcile_at', 'garbage')
    assert TR.should_run_daily() is True                   # unreadable -> run


def test_gap_walk_is_bounded(app):
    assert TR.gap_days_since_last_reconcile() == 3                 # fresh
    AppConfig.set('last_reconcile_at',
                  (datetime.now() - timedelta(days=10)).isoformat())
    assert TR.gap_days_since_last_reconcile() == 10
    AppConfig.set('last_reconcile_at',
                  (datetime.now() - timedelta(days=400)).isoformat())
    assert TR.gap_days_since_last_reconcile() == 30                # capped
    AppConfig.set('last_reconcile_at',
                  (datetime.now() - timedelta(days=1)).isoformat())
    assert TR.gap_days_since_last_reconcile() == 3                 # floor
    AppConfig.set('last_reconcile_at', 'garbage')
    assert TR.gap_days_since_last_reconcile() == 3
