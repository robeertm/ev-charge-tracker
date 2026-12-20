"""One answer to "is this car archived, and since when are its data old?".

An archived car (sold, replaced) keeps its whole history, but nothing about
it is live any more: no vendor account is asked, no sync runs, no warning
about its 12 V battery or a stale GPS fix makes sense, and no page may
fill its gaps with the data of the car that replaced it.

Before v3.0.280 each page decided this on its own, and most did not decide
it at all: picking the archived car on a two-car install asked the vendor
for it on every dashboard load ("no vehicle in the account"), lit the
"position and trip log stalled for 40 days" banner, and the log page showed
the active car's live lines. Every place that needs the answer now asks
here.
"""
from __future__ import annotations

from datetime import date, datetime


def vehicle_of(vehicle_id):
    from models.database import Vehicle, db
    if not isinstance(vehicle_id, int):
        return None
    return db.session.get(Vehicle, vehicle_id)


def is_archived(vehicle_id) -> bool:
    v = vehicle_of(vehicle_id)
    return bool(v is not None and v.is_archived)


def last_data_at(vehicle_id):
    """Newest moment anything was recorded for this car (sync, charge,
    trip, parking, vendor report day) — ``datetime`` or ``None``."""
    from models.database import (Charge, EnergyDay, ParkingEvent,
                                 VehicleSync, VehicleTrip, db)
    if not isinstance(vehicle_id, int):
        return None
    cands = []
    for col, flt in ((VehicleSync.timestamp, VehicleSync.vehicle_id),
                     (Charge.date, Charge.vehicle_id),
                     (VehicleTrip.start_time, VehicleTrip.vehicle_id),
                     (ParkingEvent.arrived_at, ParkingEvent.vehicle_id),
                     (EnergyDay.day, EnergyDay.vehicle_id)):
        try:
            v = (db.session.query(db.func.max(col))
                 .filter(flt == vehicle_id).scalar())
        except Exception:
            v = None
        if v is None:
            continue
        if isinstance(v, str):
            try:
                v = datetime.fromisoformat(v)
            except ValueError:
                continue
        if isinstance(v, date) and not isinstance(v, datetime):
            v = datetime(v.year, v.month, v.day)
        cands.append(v)
    return max(cands) if cands else None


def info(vehicle_id) -> dict | None:
    """``None`` for an active (or unknown) car; for an archived one:
    ``{'vehicle_id', 'name', 'since', 'last_data_at'}`` with ISO strings
    (``since`` may be ``None`` when no retirement date was entered)."""
    v = vehicle_of(vehicle_id)
    if v is None or not v.is_archived:
        return None
    last = last_data_at(v.id)
    return {
        'vehicle_id': v.id,
        'name': v.name,
        'since': v.retired_at.isoformat() if v.retired_at else None,
        'last_data_at': last.isoformat() if last else None,
        # display forms (day.month.year, as every date on the pages)
        'since_text': v.retired_at.strftime('%d.%m.%Y') if v.retired_at else None,
        'last_text': (last.strftime('%d.%m.%Y %H:%M') if last and (last.hour or last.minute)
                      else (last.strftime('%d.%m.%Y') if last else None)),
    }


def last_sync(vehicle_id):
    """The newest stored sync row of this car (no vendor call)."""
    from models.database import VehicleSync
    if not isinstance(vehicle_id, int):
        return None
    return (VehicleSync.query.filter(VehicleSync.vehicle_id == vehicle_id)
            .order_by(VehicleSync.timestamp.desc()).first())


def last_values(vehicle_id) -> dict:
    """The car's last known readings, each from the newest sync that
    carried it — what the dashboard shows in place of a live card."""
    from models.database import VehicleSync
    from services.stats_service import scale_soh
    from services.vehicle.base import plausible_percent
    out = {}
    if not isinstance(vehicle_id, int):
        return out
    base = VehicleSync.query.filter(VehicleSync.vehicle_id == vehicle_id)

    def newest(col):
        row = (base.filter(col.isnot(None))
               .order_by(VehicleSync.timestamp.desc()).first())
        return row

    for key, col in (('soc', VehicleSync.soc_percent),
                     ('range_km', VehicleSync.estimated_range_km),
                     ('odometer_km', VehicleSync.odometer_km),
                     ('battery_12v', VehicleSync.battery_12v_percent),
                     ('soh', VehicleSync.battery_soh_percent)):
        row = newest(col)
        if row is None:
            continue
        val = getattr(row, col.key)
        if key == 'battery_12v':
            val = plausible_percent(val)
        elif key == 'soh':
            val = scale_soh(val, vehicle_id)
        if val is not None:
            out[key] = val
    gps = newest(VehicleSync.location_lat)
    if gps is not None and gps.location_lon is not None:
        out['lat'], out['lon'] = gps.location_lat, gps.location_lon
        out['gps_at'] = gps.timestamp.isoformat()
    last = last_sync(vehicle_id)
    if last is not None:
        out['synced_at'] = last.timestamp.isoformat()
    return out
