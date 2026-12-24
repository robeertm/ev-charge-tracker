# -*- coding: utf-8 -*-
"""Extra readings of a car beyond the core sync: next service, tyre pressures,
12 V voltage, charge limit, software version (v3.0.270).

The dashboard used to know a handful of things per car (charge, range, odometer,
position). Some data sources deliver much more - the XPENG G6 read through Home
Assistant says when the next service is due, how much air each tyre has, which
software it runs - and none of it reached the tracker.

How it is built, so no brand is hard-wired here:

* A connector fills ``VehicleStatus.extras`` with a flat dict of *normalised*
  readings, keys and units fixed in ``KEYS`` (tyre pressure in kPa, voltage in V,
  distances in km, dates as ``YYYY-MM-DD``). The mapping from the source's own
  entities to these keys lives in that connector (for Home Assistant:
  ``connector_homeassistant.map_extras``), one table per source.
* ``record()`` keeps the latest snapshot per car (``VehicleExtras``) and a
  sparse history (``VehicleExtraPoint``: only when a value moved noticeably and
  a minimum time has passed).
* ``view()`` turns the snapshot into what the page shows. A section whose
  readings the source never delivers is simply ``None`` - the template renders
  nothing, never an empty card.

Nothing here talks to a car; it only stores and describes what a poll brought.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger(__name__)

#: key -> (kind, lowest, highest). A reading outside the range is no reading.
KEYS = {
    'service_days': ('int', -3650, 3650),          # days to the next service (negative = overdue)
    'service_km': ('int', -200000, 500000),        # km to the next service
    'service_date': ('date', None, None),          # YYYY-MM-DD
    'service_warn_km': ('int', 0, 100000),         # the car's own pre-warning thresholds
    'service_warn_days': ('int', 0, 3650),
    'tyre_fl_kpa': ('float', 50, 600),
    'tyre_fr_kpa': ('float', 50, 600),
    'tyre_rl_kpa': ('float', 50, 600),
    'tyre_rr_kpa': ('float', 50, 600),
    'aux_v': ('float', 6, 16),                     # 12 V battery voltage
    'battery_temp_c': ('float', -40, 120),         # traction battery temperature
    'charge_limit_pct': ('int', 1, 100),
    'charge_remaining_min': ('int', 0, 6000),
    'charge_current_limit_a': ('int', 1, 400),
    'ota_version': ('text', None, None),
    'ota_status': ('text', None, None),
    'ota_auto': ('bool', None, None),
    'parked_kwh_today': ('float', 0, 100),
    'data_at': ('text', None, None),               # when the car last reported (ISO, UTC)
    'credentials_valid': ('bool', None, None),     # is the source's own sign-in still good
}

TYRES = ('fl', 'fr', 'rl', 'rr')

# A snapshot key not refreshed for this long is dropped (the entity went away).
KEEP_DAYS = 14

# History: key -> (smallest change that counts, smallest gap in hours).
HISTORY = {
    'tyre_fl_kpa': (3.0, 6), 'tyre_fr_kpa': (3.0, 6),
    'tyre_rl_kpa': (3.0, 6), 'tyre_rr_kpa': (3.0, 6),
    'aux_v': (0.2, 6),
    'service_due_km': (100, 0),        # odometer + km to go: moves only when a service was done
    'service_due_day': (7, 0),         # next service date as an epoch day
}
HISTORY_DAYS = 800

# Service: when the car gives no pre-warning of its own.
SERVICE_WARN_KM = 3000
SERVICE_WARN_DAYS = 60
# First interval of a car we have not seen a service on: counted from 0 km
# and 12 months before the due date - until the car moves its target once.
FIRST_INTERVAL_DAYS = 365

TYRE_LOW_KPA = 200          # below this a tyre is flagged
TYRE_SPREAD_KPA = 35        # more than this between tyres is flagged
AUX_LOW_V = 11.8            # 12 V battery below this is flagged
STALE_AFTER_H = 6           # older than this the data is called old


# ── cleaning ───────────────────────────────────────────────────────────
def clean(raw: dict) -> dict:
    """Only known keys, only plausible values, typed."""
    out = {}
    for key, val in (raw or {}).items():
        spec = KEYS.get(key)
        if spec is None or val is None:
            continue
        kind, lo, hi = spec
        try:
            if kind == 'int':
                v = int(round(float(val)))
            elif kind == 'float':
                v = round(float(val), 2)
            elif kind == 'bool':
                v = bool(val)
            elif kind == 'date':
                v = datetime.strptime(str(val)[:10], '%Y-%m-%d').date().isoformat()
            else:
                v = str(val).strip()[:80]
                if not v:
                    continue
        except (TypeError, ValueError):
            continue
        if lo is not None and not (lo <= v <= hi):
            continue
        out[key] = v
    return out


# ── storing ────────────────────────────────────────────────────────────
def _now() -> datetime:
    return datetime.now()


def _load(row) -> dict:
    try:
        d = json.loads(row.data_json or '{}') if row is not None else {}
    except ValueError:
        d = {}
    d.setdefault('v', {})
    d.setdefault('seen', {})
    return d


def _epoch_day(iso: str) -> int:
    return (datetime.strptime(iso, '%Y-%m-%d').date() - date(1970, 1, 1)).days


def _point(vehicle_id, key, ts, value=None, text=None, odo=None, only_if=None):
    """Write one history point when the rule says so. ``only_if`` is the
    minimum change; text points are written when the text differs."""
    from models.database import db, VehicleExtraPoint as P
    last = (P.query.filter_by(vehicle_id=vehicle_id, key=key)
            .order_by(P.timestamp.desc(), P.id.desc()).first())
    if last is not None:
        if text is not None:
            if last.text == text:
                return False
        else:
            step, hours = HISTORY.get(key, (0, 0))
            if value is None or last.value is None:
                return False
            if abs(value - last.value) < step or abs(value - last.value) == 0:
                return False
            if hours and (ts - last.timestamp) < timedelta(hours=hours):
                return False
    db.session.add(P(vehicle_id=vehicle_id, key=key, timestamp=ts, value=value,
                     text=text, odometer_km=odo))
    return True


def record(vehicle_id, status) -> None:
    """Keep the extras of a successful poll. Never raises: it sits in the sync path."""
    if vehicle_id is None or status is None:
        return
    fresh = clean(getattr(status, 'extras', None) or {})
    if not fresh:
        return
    try:
        from models.database import db, VehicleExtras, VehicleExtraPoint
        now = _now()
        row = VehicleExtras.query.filter_by(vehicle_id=vehicle_id).first()
        snap = _load(row)
        stamp = now.isoformat(timespec='seconds')
        snap['v'].update(fresh)
        for k in fresh:
            snap['seen'][k] = stamp
        for k in list(snap['v']):                       # the entity went away
            try:
                age = now - datetime.fromisoformat(snap['seen'].get(k, stamp))
            except ValueError:
                age = timedelta(0)
            if age > timedelta(days=KEEP_DAYS):
                snap['v'].pop(k, None)
                snap['seen'].pop(k, None)
        odo = getattr(status, 'odometer_km', None)
        if odo is not None:
            snap['odo'] = int(odo)
        snap['at'] = stamp
        if row is None:
            row = VehicleExtras(vehicle_id=vehicle_id)
            db.session.add(row)
        row.data_json = json.dumps(snap, ensure_ascii=False)
        row.updated_at = now

        # sparse history
        for key in ('tyre_fl_kpa', 'tyre_fr_kpa', 'tyre_rl_kpa', 'tyre_rr_kpa', 'aux_v'):
            if key in fresh:
                _point(vehicle_id, key, now, value=fresh[key], odo=odo)
        if 'service_km' in fresh and odo is not None:
            _point(vehicle_id, 'service_due_km', now, value=float(odo + fresh['service_km']), odo=odo)
        if 'service_date' in fresh:
            _point(vehicle_id, 'service_due_day', now, value=float(_epoch_day(fresh['service_date'])), odo=odo)
        if fresh.get('ota_version'):
            _point(vehicle_id, 'ota_version', now, text=fresh['ota_version'], odo=odo)
        # old points
        if now.minute % 10 == 0:
            VehicleExtraPoint.query.filter(
                VehicleExtraPoint.timestamp < now - timedelta(days=HISTORY_DAYS)
            ).delete(synchronize_session=False)
        db.session.commit()
    except Exception as e:                              # pragma: no cover - never break the sync
        logger.warning(f"vehicle extras not stored: {type(e).__name__}: {e}")
        try:
            from models.database import db
            db.session.rollback()
        except Exception:
            pass


# ── describing ─────────────────────────────────────────────────────────
def _fmt_date(d: date) -> str:
    try:
        from services.i18n import get_language
        lang = get_language()
    except Exception:
        lang = 'de'
    return d.strftime('%Y-%m-%d') if lang == 'en' else d.strftime('%d.%m.%Y')


def _points(vehicle_id, key, limit=12):
    from models.database import VehicleExtraPoint as P
    return (P.query.filter_by(vehicle_id=vehicle_id, key=key)
            .order_by(P.timestamp.desc(), P.id.desc()).limit(limit).all())


def _service(vid, v: dict, odo, today: date) -> Optional[dict]:
    """The service picture, or None when the source says nothing about it."""
    if not any(k in v for k in ('service_days', 'service_km', 'service_date')):
        return None
    due_date = None
    if v.get('service_date'):
        due_date = datetime.strptime(v['service_date'], '%Y-%m-%d').date()
    days = (due_date - today).days if due_date else v.get('service_days')
    due_km = None
    km = v.get('service_km')
    if km is not None and odo is not None:
        due_km = odo + km
    warn_km = v.get('service_warn_km') or SERVICE_WARN_KM
    warn_days = v.get('service_warn_days') or SERVICE_WARN_DAYS

    # where this interval began: the moment the car moved its target (a service
    # was done), else the start (0 km, 12 months before the due date)
    km_pts = _points(vid, 'service_due_km')
    day_pts = _points(vid, 'service_due_day')
    base_km, base_date = 0, None
    if len(km_pts) >= 2 and km_pts[0].odometer_km is not None:
        base_km = km_pts[0].odometer_km
    if len(day_pts) >= 2:
        base_date = day_pts[0].timestamp.date()
    elif due_date:
        base_date = due_date - timedelta(days=FIRST_INTERVAL_DAYS)

    fracs = []
    if due_km is not None and odo is not None and due_km > base_km:
        fracs.append((odo - base_km) / float(due_km - base_km))
    if due_date and base_date and due_date > base_date:
        fracs.append((today - base_date).days / float((due_date - base_date).days))
    progress = max(0.0, min(1.0, max(fracs))) if fracs else None

    state = 'ok'
    if (days is not None and days <= 0) or (km is not None and km <= 0):
        state = 'due'
    elif (days is not None and days <= warn_days) or (km is not None and km <= warn_km):
        state = 'soon'

    history = []
    for p in km_pts:
        history.append({'at': _fmt_date(p.timestamp.date()), 'target_km': int(p.value),
                        'at_km': p.odometer_km})
    return {
        'state': state, 'days': days, 'km': km if due_km is None else due_km - odo,
        'due_date': _fmt_date(due_date) if due_date else None,
        'due_km': due_km, 'progress': progress,
        'percent': int(round(progress * 100)) if progress is not None else None,
        'history': history if len(history) >= 2 else [],
    }


def _tyres(v: dict) -> Optional[dict]:
    got = {w: v.get(f'tyre_{w}_kpa') for w in TYRES}
    have = {w: x for w, x in got.items() if x is not None}
    if not have:
        return None
    lo, hi = min(have.values()), max(have.values())
    out = {}
    for w in TYRES:
        x = got[w]
        out[w] = None if x is None else {
            'kpa': x, 'bar': round(x / 100.0, 2),
            'low': x < TYRE_LOW_KPA,
            'off': len(have) > 1 and (hi - lo) > TYRE_SPREAD_KPA and x == lo,
        }
    return {'wheels': out, 'any_low': any(o and o['low'] for o in out.values()),
            'uneven': len(have) > 1 and (hi - lo) > TYRE_SPREAD_KPA}


def _charge(v: dict, at: Optional[datetime], now: datetime) -> Optional[dict]:
    keys = ('charge_limit_pct', 'charge_remaining_min', 'charge_current_limit_a')
    if not any(k in v for k in keys):
        return None
    end = None
    rem = v.get('charge_remaining_min')
    if rem and at is not None:
        eta = at + timedelta(minutes=rem)
        if eta > now:
            end = eta.strftime('%H:%M')
    return {'limit_pct': v.get('charge_limit_pct'), 'end': end,
            'remaining_min': rem if end else None,
            'current_limit_a': v.get('charge_current_limit_a')}


#: the car's own status words -> translation key; an unknown word is not shown
_OTA_STATUS = {'up to date': 'vx.sw_uptodate', 'up-to-date': 'vx.sw_uptodate',
               'update available': 'vx.sw_available', 'available': 'vx.sw_available',
               'downloading': 'vx.sw_downloading', 'installing': 'vx.sw_installing'}


def _software(vid, v: dict) -> Optional[dict]:
    if not v.get('ota_version') and not v.get('ota_status'):
        return None
    pts = _points(vid, 'ota_version', 5)
    return {'version': v.get('ota_version'), 'status': v.get('ota_status'),
            'status_key': _OTA_STATUS.get(str(v.get('ota_status') or '').strip().lower()),
            'auto': v.get('ota_auto'),
            'since': _fmt_date(pts[0].timestamp.date()) if len(pts) >= 2 else None}


def _data(vid, v: dict, odo, now: datetime) -> Optional[dict]:
    age_min = None
    if v.get('data_at'):
        try:
            dt = datetime.fromisoformat(v['data_at'])
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
                age_min = max(0, int((datetime.now(timezone.utc).replace(tzinfo=None) - dt).total_seconds() // 60))
            else:
                age_min = max(0, int((now - dt).total_seconds() // 60))
        except ValueError:
            age_min = None
    creds = v.get('credentials_valid')
    entered = None
    try:
        from models.database import Charge
        c = (Charge.query.filter(Charge.vehicle_id == vid, Charge.odometer.isnot(None))
             .order_by(Charge.date.desc(), Charge.id.desc()).first())
        if c is not None and odo is not None:
            entered = {'km': int(c.odometer), 'date': _fmt_date(c.date),
                       'diff': int(odo) - int(c.odometer)}
    except Exception:
        entered = None
    if age_min is None and creds is None and entered is None and odo is None:
        return None
    return {'age_min': age_min,
            'stale': age_min is not None and age_min > STALE_AFTER_H * 60,
            'creds_ok': creds, 'odometer': odo, 'entered': entered}


def _is_archived(vehicle_id) -> bool:
    try:
        from services import vehicle_archive
        return vehicle_archive.is_archived(vehicle_id)
    except Exception:                                   # pragma: no cover
        return False


def view(vehicle_id, now: Optional[datetime] = None) -> Optional[dict]:
    """What the page shows for one car, or None when the source delivers nothing."""
    if vehicle_id is None:
        return None
    from models.database import VehicleExtras
    row = VehicleExtras.query.filter_by(vehicle_id=vehicle_id).first()
    if row is None:
        return None
    snap = _load(row)
    v = snap['v']
    if not v:
        return None
    now = now or _now()
    odo = snap.get('odo')
    try:
        at = datetime.fromisoformat(snap['at']) if snap.get('at') else None
    except ValueError:
        at = None
    out = {
        # an archived car has no due service (v3.0.300): history only
        'service': (None if _is_archived(vehicle_id)
                    else _service(vehicle_id, v, odo, now.date())),
        'tyres': _tyres(v),
        'aux': {'volts': v['aux_v'], 'low': v['aux_v'] < AUX_LOW_V} if 'aux_v' in v else None,
        'battery_temp': v.get('battery_temp_c'),
        'charge': _charge(v, at, now),
        'software': _software(vehicle_id, v),
        'data': _data(vehicle_id, v, odo, now),
        'parked_kwh': v.get('parked_kwh_today'),
    }
    out['has_any'] = any(out[k] for k in ('service', 'tyres', 'aux', 'charge', 'software', 'data')) \
        or out['battery_temp'] is not None
    return out if out['has_any'] else None


def banners(vehicle_ids) -> list:
    """Service reminders to show in the app: cars whose service is due or close.
    Only in the app - no message goes out."""
    from models.database import Vehicle, db
    out = []
    for vid in vehicle_ids:
        try:
            vw = view(vid)
            sv = (vw or {}).get('service')
            if not sv or sv['state'] == 'ok':
                continue
            car = db.session.get(Vehicle, vid)
            out.append({'vehicle_id': vid, 'name': car.name if car else '', 'state': sv['state'],
                        'days': sv['days'], 'km': sv['km'], 'due_date': sv['due_date']})
        except Exception as e:                          # pragma: no cover
            logger.debug(f"service banner for {vid} failed: {e}")
    return out
