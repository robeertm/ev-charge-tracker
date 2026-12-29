# -*- coding: utf-8 -*-
"""What the top of the dashboard says about the car: state of charge, range,
odometer, whether it charges, drives or stands, and how old that is.

Read-only and from the stored syncs alone, so the page has its first line
before (and also without) any call to the car.
"""
from datetime import datetime, timedelta

#: two readings this close together with more kilometres on the second one
#: mean the car was moving; the same limit says how long that stays true
MOVING = timedelta(minutes=30)
#: a "charging" older than this describes the past
CHARGING = timedelta(hours=6)


def state_of(rows, now=None):
    """``charging``, ``driving`` or ``parked`` from the newest syncs (newest
    first). ``None`` without any reading."""
    if not rows:
        return None
    now = now or datetime.now()
    last = rows[0]
    if last.is_charging and now - last.timestamp <= CHARGING:
        return 'charging'
    if now - last.timestamp <= MOVING and last.odometer_km is not None:
        before = next((r for r in rows[1:] if r.odometer_km is not None), None)
        if (before is not None and last.odometer_km > before.odometer_km
                and last.timestamp - before.timestamp <= MOVING):
            return 'driving'
    return 'parked'


def head(vehicle_id, now=None):
    """The figures of the dashboard head for one car, each from the newest
    sync that carried it. ``{}`` for a car that never synced."""
    from models.database import VehicleSync
    if not isinstance(vehicle_id, int):
        return {}
    now = now or datetime.now()
    rows = (VehicleSync.query.filter(VehicleSync.vehicle_id == vehicle_id)
            .order_by(VehicleSync.timestamp.desc()).limit(40).all())
    if not rows:
        return {}
    out = {'state': state_of(rows, now), 'at': rows[0].timestamp,
           'age_min': max(0, int((now - rows[0].timestamp).total_seconds() // 60))}
    for key, col in (('soc', 'soc_percent'), ('range_km', 'estimated_range_km'),
                     ('odometer_km', 'odometer_km')):
        out[key] = next((getattr(r, col) for r in rows if getattr(r, col) is not None), None)
    return out
