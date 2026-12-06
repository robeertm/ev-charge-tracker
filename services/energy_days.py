# -*- coding: utf-8 -*-
"""Daily energy report of a car, as the vendor computes it (v3.0.218).

The import side (``POST /api/energy-days/import``) is used by a helper that
runs outside the container and reads the vendor's report with the owner's
web session (``tools/xpeng_energy_fetch.py``). The session never comes here:
the helper sends only the per-day figures and whether the session still
works.

Protection is a token of its own (``python3 -m services.energy_import_token
new``), stored as a SHA-256 hash like the read-only token. It can only add or
update rows in ``energy_days`` and the per-vehicle report state — nothing
else.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta

#: AppConfig key holding the SHA-256 (hex) of the import token.
TOKEN_HASH_KEY = 'energy_import_token_sha256'
TOKEN_CREATED_KEY = 'energy_import_token_created_at'
#: Per vehicle and source: {"session", "checked_at", "last_ok_at", "since"}.
STATE_KEY = 'vehicle_{vid}_energy_report_{source}'

SOURCES = ('xpeng_web',)
SESSIONS = ('ok', 'expired', 'error')
MAX_DAYS = 400
#: A report that has not been checked for this long counts as "resting".
STALE_AFTER = timedelta(hours=36)

_DAY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_CAT_RE = re.compile(r'^[A-Za-z_]{1,32}$')
#: field -> (lowest, highest) accepted value
LIMITS = {
    'km': (0, 3000),
    'kwh_per_100km': (0, 150),
    'kwh_total': (0, 600),
    'kwh_drive': (0, 600),
    'kwh_park': (0, 200),
    'kwh_recovered': (0, 300),
    'avg_speed_kmh': (0, 300),
    'avg_temp_c': (-60, 60),
}
CATEGORY_KEYS = ('__evSys', '__hvac', '__seatHeat', '__seatVentilator',
                 '__wirelessCharging', '__winWiper', '__sentryMode',
                 '__battRecharging', '__discharging', '__others')


class ImportError_(ValueError):
    """A request the import refuses; ``code`` is a short machine word."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _num(v, field):
    if v is None or v == '':
        return None
    if isinstance(v, bool):
        raise ImportError_(f'bad_{field}')
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ImportError_(f'bad_{field}') from None
    lo, hi = LIMITS[field]
    if f != f or f < lo or f > hi:
        raise ImportError_(f'bad_{field}')
    return round(f, 3)


def _cats(items):
    out = []
    if items is None:
        return out
    if not isinstance(items, list) or len(items) > 20:
        raise ImportError_('bad_categories')
    for it in items:
        if not isinstance(it, dict):
            raise ImportError_('bad_categories')
        t = str(it.get('type') or '')
        if not _CAT_RE.match(t):
            raise ImportError_('bad_categories')
        try:
            k = float(it.get('kwh'))
        except (TypeError, ValueError):
            raise ImportError_('bad_categories') from None
        if k != k or k < 0 or k > 600:
            raise ImportError_('bad_categories')
        out.append({'type': t, 'kwh': round(k, 3)})
    return out


def _ts(v):
    if not v:
        return None
    s = str(v).strip()
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is not None:
        d = d.astimezone().replace(tzinfo=None)
    return d


def clean_day(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ImportError_('bad_day')
    d = str(raw.get('day') or '')
    if not _DAY_RE.match(d):
        raise ImportError_('bad_day')
    try:
        day = date.fromisoformat(d)
    except ValueError:
        raise ImportError_('bad_day') from None
    row = {'day': day}
    for f in LIMITS:
        row[f] = _num(raw.get(f), f)
    cats = {'drive': _cats(raw.get('drive_categories')),
            'park': _cats(raw.get('park_categories'))}
    row['categories_json'] = (json.dumps(cats, sort_keys=True)
                              if cats['drive'] or cats['park'] else None)
    row['source_updated_at'] = _ts(raw.get('source_updated_at'))
    return row


def apply_import(payload: dict) -> dict:
    """Validate and store one import. Raises ``ImportError_`` on bad input."""
    from models.database import AppConfig, EnergyDay, Vehicle, db
    if not isinstance(payload, dict):
        raise ImportError_('bad_payload')
    source = payload.get('source') or 'xpeng_web'
    if source not in SOURCES:
        raise ImportError_('bad_source')
    try:
        vid = int(payload.get('vehicle_id'))
    except (TypeError, ValueError):
        raise ImportError_('bad_vehicle') from None
    if db.session.get(Vehicle, vid) is None:
        raise ImportError_('unknown_vehicle')
    session = payload.get('session') or 'ok'
    if session not in SESSIONS:
        raise ImportError_('bad_session')
    days = payload.get('days') or []
    if not isinstance(days, list) or len(days) > MAX_DAYS:
        raise ImportError_('bad_days')
    rows = [clean_day(d) for d in days]

    counts = {'inserted': 0, 'updated': 0, 'unchanged': 0}
    fields = list(LIMITS) + ['categories_json', 'source_updated_at']
    for r in rows:
        ex = EnergyDay.query.filter_by(vehicle_id=vid, day=r['day'],
                                       source=source).first()
        if ex is None:
            db.session.add(EnergyDay(vehicle_id=vid, source=source,
                                     imported_at=datetime.now(), **r))
            counts['inserted'] += 1
            continue
        changed = False
        for f in fields:
            if getattr(ex, f) != r[f]:
                setattr(ex, f, r[f])
                changed = True
        if changed:
            ex.imported_at = datetime.now()
            counts['updated'] += 1
        else:
            counts['unchanged'] += 1

    now = datetime.now().isoformat(timespec='seconds')
    key = STATE_KEY.format(vid=vid, source=source)
    try:
        state = json.loads(AppConfig.get(key, '') or '{}')
    except ValueError:
        state = {}
    if session == 'ok':
        state.update(session='ok', checked_at=now, last_ok_at=now, since=None)
    else:
        if state.get('session') == 'ok' or not state.get('since'):
            state['since'] = now
        state.update(session=session, checked_at=now)
    entry = db.session.get(AppConfig, key)
    if entry:
        entry.value = json.dumps(state, sort_keys=True)
    else:
        db.session.add(AppConfig(key=key, value=json.dumps(state, sort_keys=True)))
    db.session.commit()
    return counts


# ── read side ─────────────────────────────────────────────────────────
def report_state(vid: int, source: str = 'xpeng_web', now: datetime | None = None):
    """{"session", "checked_at", "last_ok_at", "since", "stale"} or None."""
    from models.database import AppConfig
    try:
        state = json.loads(AppConfig.get(STATE_KEY.format(vid=vid, source=source), '') or '{}')
    except ValueError:
        return None
    if not state:
        return None
    now = now or datetime.now()
    checked = _ts(state.get('checked_at'))
    state['stale'] = bool(checked is None or now - checked > STALE_AFTER)
    return state


def vehicles_with_days():
    from models.database import EnergyDay, db
    return [v for (v,) in db.session.query(EnergyDay.vehicle_id).distinct().all()]


def _wavg(pairs):
    num = sum(v * w for v, w in pairs if v is not None and w)
    den = sum(w for v, w in pairs if v is not None and w)
    return (num / den) if den else None


def summarize(rows) -> dict:
    """Totals for a list of EnergyDay rows (any order)."""
    def s(f):
        vals = [getattr(r, f) for r in rows if getattr(r, f) is not None]
        return round(sum(vals), 1) if vals else None
    km = s('km')
    driving = [r for r in rows if (r.km or 0) > 0]
    per100 = _wavg([(r.kwh_per_100km, r.km) for r in driving])
    hours = sum((r.km / r.avg_speed_kmh) for r in driving if r.avg_speed_kmh)
    km_timed = sum(r.km for r in driving if r.avg_speed_kmh)
    temps = [r.avg_temp_c for r in driving if r.avg_temp_c is not None]
    cats = {'drive': {}, 'park': {}}
    for r in rows:
        if not r.categories_json:
            continue
        try:
            c = json.loads(r.categories_json)
        except ValueError:
            continue
        for side in ('drive', 'park'):
            for it in c.get(side) or []:
                cats[side][it['type']] = cats[side].get(it['type'], 0) + it['kwh']
    return {
        'days': len(rows),
        'driving_days': len(driving),
        'km': km,
        'kwh_total': s('kwh_total'),
        'kwh_drive': s('kwh_drive'),
        'kwh_park': s('kwh_park'),
        'kwh_recovered': s('kwh_recovered'),
        'kwh_per_100km': round(per100, 1) if per100 is not None else None,
        'avg_speed_kmh': round(km_timed / hours, 1) if hours else None,
        'avg_temp_c': round(sum(temps) / len(temps), 1) if temps else None,
        'categories': {side: sorted(((k, round(v, 1)) for k, v in d.items()),
                                    key=lambda kv: -kv[1])
                       for side, d in cats.items()},
    }


def temperature_trend(rows, min_points: int = 5):
    """Least-squares slope of kWh/100 km over outside temperature.

    Only driving days with at least 5 km count — a 2 km hop to the bakery
    says more about the heater warming up than about the weather. Returns
    {"slope", "intercept", "points"} or None with too few points or no
    spread in temperature."""
    pts = [(r.avg_temp_c, r.kwh_per_100km) for r in rows
           if r.avg_temp_c is not None and r.kwh_per_100km and (r.km or 0) >= 5]
    if len(pts) < min_points:
        return None
    n = len(pts)
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    if sxx < 1e-6:
        return None
    slope = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx
    return {'slope': round(slope, 3), 'intercept': round(my - slope * mx, 3),
            'points': n}
