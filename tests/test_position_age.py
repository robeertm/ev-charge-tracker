# -*- coding: utf-8 -*-
"""'Position vor N min' hint: only for a stale coordinate of a moving car."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

from services.trips_service import position_age_minutes

NOW = datetime(2026, 12, 11, 12, 0, 0)


def _sync(pos_min_ago=None, odo_min_ago=None, speed=None, status=None):
    raw = {}
    if pos_min_ago is not None:
        raw['position_changed_at'] = (NOW - timedelta(minutes=pos_min_ago)).isoformat()
    if odo_min_ago is not None:
        raw['odometer_changed_at'] = (NOW - timedelta(minutes=odo_min_ago)).isoformat()
    if speed is not None:
        raw['speed_kmh'] = speed
    if status:
        raw['polling_status'] = status
    return SimpleNamespace(raw_json=json.dumps(raw))


def test_stale_position_of_moving_car_is_shown():
    assert position_age_minutes(_sync(18, odo_min_ago=3), NOW) == 18


def test_fresh_position_is_quiet():
    assert position_age_minutes(_sync(4, odo_min_ago=1), NOW) is None


def test_parked_quiet_car_is_quiet():
    assert position_age_minutes(_sync(300, odo_min_ago=400), NOW) is None
    assert position_age_minutes(_sync(300, speed=0, status='parked'), NOW) is None


def test_no_source_stamp_or_no_sync_is_quiet():
    assert position_age_minutes(_sync(None), NOW) is None
    assert position_age_minutes(None, NOW) is None
