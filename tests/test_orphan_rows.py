# -*- coding: utf-8 -*-
"""Rows without a car find their car, even when one of them is a duplicate.

One trip fetched twice, once without and once with a car, used to make the
assignment of ALL trips fail on every start (unique car + start time)."""
import json
import os
import sys
from datetime import datetime, timedelta

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from models.database import ParkingEvent, Vehicle, VehicleTrip, db  # noqa: E402
from services.orphan_rows import adopt                              # noqa: E402

T0 = datetime(2026, 3, 1, 8, 0)


@pytest.fixture
def app():
    a = Flask(__name__)
    a.config.update(SQLALCHEMY_DATABASE_URI='sqlite:///:memory:',
                    SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(a)
    with a.app_context():
        db.create_all()
        db.session.add_all([Vehicle(id=1, name='A'), Vehicle(id=2, name='B')])
        db.session.commit()
        yield a
        db.session.remove()


def _trip(vid, day, km, minutes=None):
    start = T0 + timedelta(days=day)
    db.session.add(VehicleTrip(vehicle_id=vid, trip_date=start.date(), start_time=start,
                               distance_km=km, drive_minutes=minutes, source='test'))


def test_a_duplicate_no_longer_blocks_all_other_trips(app):
    for day in range(5):
        _trip(None, day, 10 + day, 20)
    _trip(1, 4, 14, None)      # the same trip, already with its car, no minutes
    _trip(2, 4, 99, 1)         # another car starting at the same second stays
    db.session.commit()

    assert adopt(db, 1, ['vehicle_trips']) == {'vehicle_trips': {'assigned': 4, 'merged': 1}}

    db.session.expire_all()
    mine = VehicleTrip.query.filter_by(vehicle_id=1).order_by(VehicleTrip.start_time).all()
    assert [t.distance_km for t in mine] == [10, 11, 12, 13, 14]
    assert mine[-1].drive_minutes == 20, 'the kept row takes over what it lacked'
    assert VehicleTrip.query.filter_by(vehicle_id=None).count() == 0
    assert VehicleTrip.query.filter_by(vehicle_id=2).one().distance_km == 99


def test_the_removed_copy_is_kept_in_the_heal_log(app):
    _trip(None, 0, 10, 20)
    _trip(1, 0, 10, 20)
    db.session.commit()
    adopt(db, 1, ['vehicle_trips'])
    rows = db.session.execute(db.text(
        "SELECT old_value FROM data_heal_log WHERE kind='orphan_duplicate'")).all()
    assert len(rows) == 1 and json.loads(rows[0][0])['distance_km'] == 10


def test_two_copies_without_a_car_become_one(app):
    _trip(None, 0, 10)
    _trip(None, 0, 10, 20)
    db.session.commit()
    adopt(db, 1, ['vehicle_trips'])
    t = VehicleTrip.query.one()
    assert (t.vehicle_id, t.distance_km, t.drive_minutes) == (1, 10, 20)


def test_second_run_and_a_missing_table_change_nothing(app):
    _trip(None, 0, 10)
    db.session.add(ParkingEvent(arrived_at=T0, lat=1.0, lon=2.0))
    db.session.commit()
    first = adopt(db, 1, ['no_such_table', 'parking_events', 'vehicle_trips'])
    assert set(first) == {'parking_events', 'vehicle_trips'}
    assert adopt(db, 1, ['parking_events', 'vehicle_trips']) == {}
