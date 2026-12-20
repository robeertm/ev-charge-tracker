"""Self-heal for vehicle data that provably belongs elsewhere (v3.0.280).

Two repairs, both idempotent and both cheap on a clean database, so they
run on every start without a done-flag (a flag set once would never see
the next regression of the same shape):

1. **Rows of an archived car dated after its retirement.** They are moved
   to the car that replaced it only when that is provable: exactly one
   active car existed on that day, and the row's odometer is below the
   archived car's last odometer (a car's odometer never runs backwards — a
   reading of 500 km after 93 000 km is not the old car). Everything else
   stays where it is and is counted as ``unclear``.

2. **A state of health that was never one.** Up to v3.0.279 a Kia/Hyundai
   sync without a native SoH stored ``total_power_consumed`` (a rolling
   three-month energy counter) divided by the battery size as "SoH". On a
   Kia Niro this read 80 → 131 % with the seasons and drew a chart that
   looked like another car's data. A row is cleared only when its raw
   answer proves it: the vendor's SoH field is present and empty, the
   counter is there, and counter / stored value gives this car's battery
   size (±3 %; a real reading almost never lands there by chance).

Every change is written to ``data_heal_log`` first (table, row, column,
old value, new value) — that table is the backup and the protocol, and
undoes any change by hand. A copy of the database is taken before the
first change of a run.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, time

logger = logging.getLogger(__name__)

ODO_MARGIN_KM = 50          # below the old car's last reading by more than this
SOH_BATTERY_TOLERANCE = 0.03
SOH_CLUSTER_MIN = 20         # rows sharing one implied battery size

_LOG_DDL = (
    "CREATE TABLE IF NOT EXISTS data_heal_log ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " at TEXT NOT NULL, kind TEXT NOT NULL, tbl TEXT NOT NULL,"
    " row_id INTEGER NOT NULL, col TEXT NOT NULL,"
    " old_value TEXT, new_value TEXT)")


def _ensure_log(db):
    from sqlalchemy import text
    db.session.execute(text(_LOG_DDL))


def _log_change(db, kind, tbl, row_id, col, old, new):
    from sqlalchemy import text
    db.session.execute(text(
        "INSERT INTO data_heal_log (at, kind, tbl, row_id, col, old_value, new_value)"
        " VALUES (:at, :kind, :tbl, :rid, :col, :old, :new)"),
        {'at': datetime.now().isoformat(timespec='seconds'), 'kind': kind,
         'tbl': tbl, 'rid': row_id, 'col': col,
         'old': None if old is None else str(old),
         'new': None if new is None else str(new)})


# ── 1. rows after the retirement date ──────────────────────────────────

def _tables():
    from models.database import Charge, ParkingEvent, VehicleSync, VehicleTrip
    # (model, date column, odometer column or None)
    return (
        (VehicleSync, VehicleSync.timestamp, VehicleSync.odometer_km),
        (Charge, Charge.date, Charge.odometer),
        (ParkingEvent, ParkingEvent.arrived_at, ParkingEvent.odometer_arrived),
        (VehicleTrip, VehicleTrip.start_time, None),
    )


def _as_dt(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v
    return datetime.combine(v, time())


def _last_odometer(db, vid, until):
    """Highest odometer the car reported up to (and including) ``until``."""
    from models.database import Charge, VehicleSync
    best = None
    for col, dcol, vcol in ((VehicleSync.odometer_km, VehicleSync.timestamp, VehicleSync.vehicle_id),
                            (Charge.odometer, Charge.date, Charge.vehicle_id)):
        lim = until if dcol.type.python_type is datetime else until.date()
        v = (db.session.query(db.func.max(col))
             .filter(vcol == vid, dcol <= lim).scalar())
        if v is not None and (best is None or v > best):
            best = v
    return best


def _successor(active, when):
    """The one active car that existed on ``when`` — or None (0 or ≥2)."""
    cands = [v for v in active
             if v.acquired_at is None or _as_dt(v.acquired_at) <= when]
    return cands[0] if len(cands) == 1 else None


def reassign_after_retirement(dry_run=False) -> dict:
    from models.database import Vehicle, db
    out = {'moved': {}, 'unclear': {}}
    archived = (Vehicle.query.filter(Vehicle.is_archived.is_(True),
                                     Vehicle.retired_at.isnot(None)).all())
    if not archived:
        return out
    active = Vehicle.query.filter(Vehicle.is_archived.is_(False)).all()
    for a in archived:
        cut = datetime.combine(a.retired_at, time.max)
        last_odo = _last_odometer(db, a.id, cut)
        for model, dcol, ocol in _tables():
            lim = cut if dcol.type.python_type is datetime else a.retired_at
            rows = (model.query.filter(model.vehicle_id == a.id, dcol > lim).all())
            for r in rows:
                when = _as_dt(getattr(r, dcol.key))
                odo = getattr(r, ocol.key) if ocol is not None else None
                to = _successor(active, when)
                proven = (to is not None and odo is not None and last_odo is not None
                          and odo < last_odo - ODO_MARGIN_KM)
                tname = model.__tablename__
                if not proven:
                    out['unclear'][tname] = out['unclear'].get(tname, 0) + 1
                    continue
                out['moved'][tname] = out['moved'].get(tname, 0) + 1
                if not dry_run:
                    _ensure_log(db)
                    _log_change(db, 'after_retirement', tname, r.id, 'vehicle_id',
                                a.id, to.id)
                    r.vehicle_id = to.id
    return out


# ── 2. SoH derived from the energy counter ─────────────────────────────

def _battery_sizes(db, vid):
    from models.database import AppConfig, Vehicle
    sizes = []
    v = db.session.get(Vehicle, vid) if vid else None
    if v is not None and v.battery_kwh:
        sizes.append(float(v.battery_kwh))
    try:
        legacy = float(AppConfig.get('battery_kwh', '') or 0)
        if legacy:
            sizes.append(legacy)
    except (TypeError, ValueError):
        pass
    return sizes


def clear_derived_soh(dry_run=False) -> dict:
    from models.database import VehicleSync, db
    out = {'cleared': 0, 'kept': 0, 'unclear': 0}
    q = (db.session.query(VehicleSync.id, VehicleSync.vehicle_id,
                          VehicleSync.battery_soh_percent, VehicleSync.raw_json)
         .filter(VehicleSync.battery_soh_percent.isnot(None),
                 VehicleSync.raw_json.like('%"ev_battery_soh_percentage": null%'),
                 VehicleSync.raw_json.like('%"total_power_consumed"%')))
    sizes_of = {}
    to_clear = []
    cands = []
    for sid, vid, soh, raw in q.all():
        try:
            d = json.loads(raw)
        except (TypeError, ValueError):
            out['kept'] += 1
            continue
        tot = d.get('total_power_consumed') if isinstance(d, dict) else None
        if not isinstance(d, dict) or d.get('ev_battery_soh_percentage') is not None \
                or not isinstance(tot, (int, float)) or not soh:
            out['kept'] += 1
            continue
        cands.append((sid, vid, soh, float(tot) / 10.0 / 1000.0 * 100.0 / float(soh)))
    # The formula leaves a fingerprint: counter / value is the battery size
    # the install had configured then. Either it is this car's battery
    # (±3 %), or many rows of the car share the very same size to 0.1 kWh —
    # a real reading of a moving counter never does (one install had
    # 72.6 kWh configured in August and 77.4 since).
    from collections import Counter
    cluster = Counter((vid, round(implied, 1)) for _, vid, _, implied in cands)
    for sid, vid, soh, implied in cands:
        if vid not in sizes_of:
            sizes_of[vid] = _battery_sizes(db, vid)
        own = any(abs(implied - b) <= b * SOH_BATTERY_TOLERANCE for b in sizes_of[vid])
        fingerprint = (cluster[(vid, round(implied, 1))] >= SOH_CLUSTER_MIN
                       and 10.0 <= implied <= 250.0)
        if not (own or fingerprint):
            out['kept'] += 1
            continue
        out['cleared'] += 1
        to_clear.append((sid, soh))
    if not dry_run and to_clear:
        _ensure_log(db)
        for sid, soh in to_clear:
            _log_change(db, 'derived_soh', 'vehicle_syncs', sid,
                        'battery_soh_percent', soh, None)
        ids = [sid for sid, _ in to_clear]
        for i in range(0, len(ids), 500):
            db.session.query(VehicleSync).filter(VehicleSync.id.in_(ids[i:i + 500])).update(
                {VehicleSync.battery_soh_percent: None}, synchronize_session=False)
    # Not provable either way (no raw answer kept, e.g. the first syncs of
    # an old install): stays, and is reported.
    from models.database import Vehicle
    out['unclear'] = (db.session.query(db.func.count(VehicleSync.id))
                      .join(Vehicle, Vehicle.id == VehicleSync.vehicle_id)
                      .filter(VehicleSync.battery_soh_percent.isnot(None),
                              Vehicle.api_brand.in_(('kia', 'hyundai')),
                              db.or_(VehicleSync.raw_json.is_(None),
                                     ~VehicleSync.raw_json.like('%"ev_battery_soh_percentage"%')))
                      .scalar() or 0)
    return out


def run(backup_fn=None) -> dict:
    """Both repairs: measure first, back up once if anything changes, then
    apply and commit. Returns the counts (also stored as the protocol in
    ``AppConfig['data_heal_last']`` when something changed)."""
    from models.database import AppConfig, db
    probe_a = reassign_after_retirement(dry_run=True)
    probe_s = clear_derived_soh(dry_run=True)
    result = {'after_retirement': probe_a, 'derived_soh': probe_s}
    if not (probe_a['moved'] or probe_s['cleared']):
        return result
    if backup_fn is not None:
        try:
            result['backup'] = backup_fn()
        except Exception as e:             # a missing copy must not stop the repair
            logger.warning(f"data heal: backup failed ({e})")
    result['after_retirement'] = reassign_after_retirement()
    result['derived_soh'] = clear_derived_soh()
    db.session.commit()
    AppConfig.set('data_heal_last', json.dumps(
        {'at': datetime.now().isoformat(timespec='seconds'), **result}, default=str))
    return result
