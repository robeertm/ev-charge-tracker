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
    # v3.0.224: the car's recuperation rate follows its own report
    # (rolling 30 days) unless the owner typed a value in.
    if rows:
        try:
            from services.vehicle_figures import refresh_auto_recup_rate
            db.session.flush()
            refresh_auto_recup_rate(vid)
        except Exception:
            pass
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


def per100(kwh, km):
    """kWh per 100 km as everybody computes it: energy divided by distance.
    None below 1 km — a 100 m shunt would print as several hundred."""
    if kwh is None or km is None or km < 1:
        return None
    return round(kwh / km * 100, 1)


def _categories_of(r):
    c = getattr(r, 'categories', None)
    if c is not None:
        return c
    if not getattr(r, 'categories_json', None):
        return None
    try:
        return json.loads(r.categories_json)
    except ValueError:
        return None


def summarize(rows) -> dict:
    """Totals for a list of days (any order).

    v3.0.225: the average is **sum kWh / sum km** of the same days — the
    figure a reader gets with a calculator from the totals next to it.
    Before it was the km-weighted mean of the vendor's daily figure, which
    counts only the energy while the wheels turn and so never matched the
    kWh shown beside it (Ø 21.2 next to 148.6 kWh / 540 km = 27.5)."""
    def s(f):
        vals = [getattr(r, f) for r in rows if getattr(r, f) is not None]
        return round(sum(vals), 1) if vals else None
    km = s('km')
    driving = [r for r in rows if (r.km or 0) > 0]
    hours = sum((r.km / r.avg_speed_kmh) for r in driving if r.avg_speed_kmh)
    km_timed = sum(r.km for r in driving if r.avg_speed_kmh)
    temps = [r.avg_temp_c for r in driving if r.avg_temp_c is not None]
    cats = {'drive': {}, 'park': {}}
    for r in rows:
        c = _categories_of(r)
        if not c:
            continue
        for side in ('drive', 'park'):
            for it in c.get(side) or []:
                cats[side][it['type']] = cats[side].get(it['type'], 0) + it['kwh']
    total, drive = s('kwh_total'), s('kwh_drive')
    return {
        'days': len(rows),
        'driving_days': len(driving),
        'km': km,
        'kwh_total': total,
        'kwh_drive': drive,
        'kwh_park': s('kwh_park'),
        'kwh_recovered': s('kwh_recovered'),
        # computed from the rounded totals above, so the printed figures
        # divide to exactly the printed average
        'kwh_per_100km': per100(total, km),
        'kwh_per_100km_drive': per100(drive, km),
        'avg_speed_kmh': round(km_timed / hours, 1) if hours else None,
        'avg_temp_c': round(sum(temps) / len(temps), 1) if temps else None,
        'categories': {side: sorted(((k, round(v, 1)) for k, v in d.items()),
                                    key=lambda kv: -kv[1])
                       for side, d in cats.items()},
    }


def temperature_trend(rows, min_points: int = 5):
    """Least-squares slope of the driving consumption (drive kWh / km) over
    outside temperature.

    Drive energy only: what the weather changes is heating and the battery
    on the road; parked energy depends on how long the car stood. Only
    driving days with at least 5 km count — a 2 km hop to the bakery says
    more about the heater warming up than about the weather. Returns
    {"slope", "intercept", "points"} or None with too few points or no
    spread in temperature."""
    pts = [(r.avg_temp_c, per100(r.kwh_drive, r.km)) for r in rows
           if r.avg_temp_c is not None and (r.km or 0) >= 5 and r.kwh_drive]
    pts = [p for p in pts if p[1]]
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


# ── calendar days (v3.0.225) ──────────────────────────────────────────
# The vendor cuts its report at midnight of ITS time zone: an XPENG day is
# a calendar day in China (UTC+8), i.e. 17:00 to 17:00 in Central Europe
# in winter and 18:00 to 18:00 in summer. Measured on the 07.12.2026
# report of a real car: 57.1 km in the report, 489 → ≈ 546 km on the
# odometer between 17:00 and 17:00, but 95 km over the local day; and the
# report of day D is written in the early morning of D+1 China time
# (20:40–22:20 here), hours before a local day D would even be over.
#
# A local day is therefore made of two vendor days: the part of vendor day
# D after local midnight (00:00–17:00) and the part of vendor day D+1
# before it (17:00–24:00). The report has no finer figures (no hours, no
# trips with energy), so each vendor day is split at local midnight by the
# odometer: drive energy, recovered energy and the categories of the drive
# by the kilometres driven on each side, parked energy by the hours. With
# no odometer readings around a boundary the vendor day is kept whole and
# the day says which hours it covers — nothing is dropped, nothing counted
# twice: the parts of one vendor day always add up to that vendor day.
#
# A local day is complete once both vendor days are final (written after
# their end). Until then it is provisional: odometer kilometres of the
# whole day (live), energy of the parts that are there, no average.

#: Hours ahead of UTC of the vendor's report day, per source. China has no
#: daylight saving time; a fixed offset needs no time zone database.
VENDOR_UTC_OFFSET = {'xpeng_web': 8}
#: Two odometer readings further apart than this, with distance between
#: them, say nothing about where in between the car crossed a boundary.
ODO_MAX_GAP = timedelta(hours=3)


def _naive_local(aware, tz=None):
    return (aware.astimezone(tz) if tz else aware.astimezone()).replace(tzinfo=None)


def vendor_window(day, source='xpeng_web', tz=None):
    """Start and end of a vendor report day in local time (naive)."""
    from datetime import time as _time, timezone as _tz
    hours = VENDOR_UTC_OFFSET.get(source)
    if hours is None:
        start = datetime.combine(day, _time())
        return start, start + timedelta(days=1)
    zone = _tz(timedelta(hours=hours))
    start = datetime(day.year, day.month, day.day, tzinfo=zone)
    return _naive_local(start, tz), _naive_local(start + timedelta(days=1), tz)


class Odometer:
    """Odometer readings of one car with a lookup at any moment."""

    def __init__(self, samples):
        clean = sorted((t, float(k)) for t, k in samples if t is not None and k is not None)
        self.t = [t for t, _ in clean]
        self.k = [k for _, k in clean]

    def at(self, when):
        """Reading at ``when``: exact on a sample, linear between two
        samples, the same value across any gap the car stood still. None
        outside the samples or across a long gap with distance in it."""
        from bisect import bisect_left
        if not self.t:
            return None
        i = bisect_left(self.t, when)
        if i < len(self.t) and self.t[i] == when:
            return self.k[i]
        if i == 0 or i == len(self.t):
            return None
        t0, k0, t1, k1 = self.t[i - 1], self.k[i - 1], self.t[i], self.k[i]
        if k1 < k0:
            return None
        if k1 == k0:
            return k0
        if t1 - t0 > ODO_MAX_GAP:
            return None
        return k0 + (k1 - k0) * ((when - t0).total_seconds() / (t1 - t0).total_seconds())

    def last_before(self, when):
        """Newest reading at or before ``when`` as ``(time, km)`` or None."""
        from bisect import bisect_right
        i = bisect_right(self.t, when)
        return (self.t[i - 1], self.k[i - 1]) if i else None


class CalDay:
    """One local calendar day built from parts of vendor days. Carries the
    same attributes as an ``EnergyDay`` row, so the summaries, charts and
    templates take either."""

    def __init__(self, day):
        self.day = day
        self.parts = []          # (row, drive share, time share, km, start, end, cut)
        self.provisional = False
        self.tacho_km = None     # odometer km of the whole local day (live)

    def finish(self):
        def tot(attr, idx):
            vals = [getattr(p[0], attr) * p[idx] for p in self.parts
                    if getattr(p[0], attr) is not None]
            return round(sum(vals), 2) if vals else None
        self.kwh_drive = tot('kwh_drive', 1)
        self.kwh_park = tot('kwh_park', 2)
        self.kwh_recovered = tot('kwh_recovered', 1)
        if self.kwh_drive is None and self.kwh_park is None:
            self.kwh_total = tot('kwh_total', 2)
        else:
            self.kwh_total = round((self.kwh_drive or 0) + (self.kwh_park or 0), 2)
        kms = [p[3] for p in self.parts if p[3] is not None]
        self.km = round(sum(kms), 1) if kms else None
        self.km_source = 'vendor'
        # v3.0.226: a day's km come from ONE source — the odometer when it
        # covers the whole local day and every part is cut at midnight, the
        # vendor's km of the parts otherwise; never a mix of both
        if (not self.provisional and self.tacho_km is not None
                and self.parts and all(p[6] == 'cut' for p in self.parts)
                and min(p[4] for p in self.parts) == datetime.combine(self.day, datetime.min.time())
                and max(p[5] for p in self.parts) == datetime.combine(self.day, datetime.min.time()) + timedelta(days=1)):
            self.km = self.tacho_km
            self.km_source = 'odometer'
        # speed: distance over driving time, each part's time scaled by its share
        hours = sum(p[0].km * p[1] / p[0].avg_speed_kmh for p in self.parts
                    if p[0].km and p[0].avg_speed_kmh and p[1])
        dist = sum(p[0].km * p[1] for p in self.parts if p[0].km and p[0].avg_speed_kmh and p[1])
        self.avg_speed_kmh = round(dist / hours, 1) if hours else None
        # temperature: the vendor's is a driving average → weighted by distance,
        # by time on a day without driving
        tw = [(p[0].avg_temp_c, (p[0].km or 0) * p[1]) for p in self.parts
              if p[0].avg_temp_c is not None]
        if tw and sum(w for _, w in tw) <= 0:
            tw = [(p[0].avg_temp_c, p[2]) for p in self.parts if p[0].avg_temp_c is not None]
        den = sum(w for _, w in tw)
        self.avg_temp_c = round(sum(v * w for v, w in tw) / den, 1) if den else None
        cats = {'drive': {}, 'park': {}}
        for p in self.parts:
            c = _categories_of(p[0]) or {}
            for side, share in (('drive', p[1]), ('park', p[2])):
                for it in c.get(side) or []:
                    cats[side][it['type']] = cats[side].get(it['type'], 0) + it['kwh'] * share
        self.categories = {side: [{'type': k, 'kwh': round(v, 2)} for k, v in d.items()]
                           for side, d in cats.items()}
        self.categories_json = None
        self.start = min(p[4] for p in self.parts)
        self.end = max(p[5] for p in self.parts)
        midnight = datetime.combine(self.day, datetime.min.time())
        self.whole_day = (self.start == midnight and self.end == midnight + timedelta(days=1))
        self.cut = 'local' if all(p[6] == 'cut' for p in self.parts) else 'vendor'
        stamps = [p[0].imported_at for p in self.parts if getattr(p[0], 'imported_at', None)]
        self.imported_at = max(stamps) if stamps else None
        # the vendor's own figure only where the day IS one vendor day
        whole = [p for p in self.parts if p[6] == 'vendor']
        self.vendor_per100 = (whole[0][0].kwh_per_100km
                              if len(self.parts) == 1 and len(whole) == 1 else None)
        if self.provisional:
            self.kwh_per_100km = self.kwh_per_100km_drive = None
        else:
            self.kwh_per_100km = per100(self.kwh_total, self.km)
            self.kwh_per_100km_drive = per100(self.kwh_drive, self.km)
        return self

    @property
    def window_label(self):
        """"06.12. 17:00 – 07.12. 17:00" when the day is not 00:00–24:00."""
        if self.whole_day and not self.provisional:
            return None
        end = self.end
        if self.provisional and self.energy_until:
            end = self.energy_until
        return '%s – %s' % (self.start.strftime('%d.%m. %H:%M'),
                            end.strftime('%d.%m. %H:%M'))

    energy_until = None


def _row_end(r, start, end):
    """End of what a vendor row covers: its day end once the vendor wrote
    it after that, else the moment it was written (a day in progress)."""
    upd = getattr(r, 'source_updated_at', None) or getattr(r, 'imported_at', None)
    if upd is None or upd >= end:
        return end, True
    return max(start, upd), False


def _drive_share_before_midnight(vendor_km, oa, om, oe):
    """Share of a vendor day's driving that falls before local midnight.

    * readings at start, midnight and end → odometer km before / all km;
    * one end unknown → the odometer km on the known side, the rest of the
      vendor's distance on the other ("overhang"): 57.1 km in the vendor
      day, 489 → 545.7 after midnight = 56.7 → 0.4 km before;
    * nothing driven → ``'time'`` (split by hours);
    * midnight unknown → None (the vendor day stays whole)."""
    if om is None:
        return None
    if oa is not None and oe is not None:
        if not (oa <= om <= oe):
            return None
        dist = oe - oa
        return (om - oa) / dist if dist > 0 else 'time'
    if not vendor_km:
        if oe is not None and oe == om or oa is not None and oa == om:
            return 'time'
        return None
    if oe is not None and oe >= om:
        return max(0.0, vendor_km - (oe - om)) / vendor_km
    if oa is not None and om >= oa:
        return min(1.0, (om - oa) / vendor_km)
    return None


def calendar_days(rows, odometer, now=None, tz=None):
    """Local calendar days from vendor report rows (oldest first).

    ``odometer`` is an :class:`Odometer` of the same car. Returns
    :class:`CalDay` objects, oldest first; ``provisional`` marks the days
    that still wait for a vendor day."""
    now = now or datetime.now()
    rows = sorted(rows, key=lambda r: r.day)
    if not rows:
        return []
    by_day = {r.day: r for r in rows}
    final_days = set()
    days = {}

    def day_obj(d):
        if d not in days:
            days[d] = CalDay(d)
        return days[d]

    for r in rows:
        source = getattr(r, 'source', None) or 'xpeng_web'
        a, b = vendor_window(r.day, source, tz)
        end, final = _row_end(r, a, b)
        if final:
            final_days.add(r.day)
        midnight = datetime.combine(r.day, datetime.min.time())
        if not (a < midnight < b):
            # report day equals the local day (no offset known)
            day_obj(r.day).parts.append((r, 1.0, 1.0, r.km, a, end, 'vendor'))
            continue
        oa, om, oe = odometer.at(a), odometer.at(min(midnight, end)), odometer.at(end)
        if end <= midnight:
            if oa is not None and oe is not None and oe >= oa:
                day_obj(r.day - timedelta(days=1)).parts.append(
                    (r, 1.0, 1.0, r.km, a, end, 'cut'))
            else:
                day_obj(r.day).parts.append((r, 1.0, 1.0, r.km, a, end, 'vendor'))
            continue
        d_early = _drive_share_before_midnight(r.km, oa, om, oe)
        if d_early is None:
            day_obj(r.day).parts.append((r, 1.0, 1.0, r.km, a, end, 'vendor'))
            continue
        span = (end - a).total_seconds()
        t_early = (midnight - a).total_seconds() / span
        if d_early == 'time':
            d_early = t_early
        # v3.0.226: the parts carry the VENDOR's kilometres split by the
        # share — their sum is the vendor day, never more. Odometer km only
        # stand for a whole local day the odometer covers (see finish()).
        km_early = round(r.km * d_early, 1) if r.km is not None else None
        km_late = round(r.km - km_early, 1) if r.km is not None else None
        day_obj(r.day - timedelta(days=1)).parts.append(
            (r, d_early, t_early, km_early, a, midnight, 'cut'))
        day_obj(r.day).parts.append(
            (r, 1 - d_early, 1 - t_early, km_late, midnight, end, 'cut'))

    newest_final = max(final_days) if final_days else None
    out = []
    for d in sorted(days):
        cd = days[d]
        if not cd.parts:
            continue
        # every vendor day this local day takes a part of must be final;
        # a vendor day that never came counts as known once a later one is
        needed = {p[0].day for p in cd.parts}
        cut_late = any(p[6] == 'cut' and p[0].day == d for p in cd.parts)
        if cut_late:
            needed.add(d + timedelta(days=1))
        provisional = False
        for nd in needed:
            if nd in by_day:
                if nd not in final_days:
                    provisional = True
            elif newest_final is None or newest_final <= nd:
                provisional = True
        cd.provisional = provisional
        if provisional:
            cd.energy_until = max(p[5] for p in cd.parts)
            midnight = datetime.combine(d, datetime.min.time())
            start_km = odometer.at(midnight)
            last = odometer.last_before(min(now, midnight + timedelta(days=1)))
            if start_km is not None and last:
                cd.tacho_km = round(max(0.0, last[1] - start_km), 1) \
                    if last[0] >= midnight else 0.0
        else:
            midnight = datetime.combine(d, datetime.min.time())
            a_km, b_km = odometer.at(midnight), odometer.at(midnight + timedelta(days=1))
            if a_km is not None and b_km is not None and b_km >= a_km:
                cd.tacho_km = round(b_km - a_km, 1)
        out.append(cd.finish())
    return out


def charge_samples(c):
    """Odometer readings a charge vouches for: the car stood at its start
    and end. v3.0.226: only times with a known minute — older charges keep
    the hour only (minute 0 or empty), and "17:00" for a charge that ended
    at 16:20 put the boundary of a vendor day on the wrong side of a drive
    home."""
    if c.odometer is None or getattr(c, 'needs_review', False):
        return []
    base = datetime.combine(c.date, datetime.min.time())
    out = []
    for h, m in ((c.charge_hour, c.charge_start_min), (getattr(c, 'charge_end_hour', None),
                                                     getattr(c, 'charge_end_min', None))):
        if h is not None and m:
            out.append((base + timedelta(hours=h, minutes=m), c.odometer))
    if len(out) == 2 and not (timedelta(0) < out[1][0] - out[0][0] < timedelta(hours=24)):
        out = out[:1]
    return out


def odometer_for(vid, rows):
    """Odometer readings of one car around the report days: synced
    readings, parking spells (the car stood between arrival and the last
    sighting) and charges (it stood while charging)."""
    from models.database import Charge, ParkingEvent, VehicleSync
    if not rows:
        return Odometer([])
    lo = vendor_window(rows[0].day)[0] - timedelta(days=1)
    hi = vendor_window(rows[-1].day)[1] + timedelta(days=2)
    samples = [(t, k) for t, k in VehicleSync.query
               .with_entities(VehicleSync.timestamp, VehicleSync.odometer_km)
               .filter(VehicleSync.vehicle_id == vid, VehicleSync.odometer_km.isnot(None),
                       VehicleSync.timestamp >= lo, VehicleSync.timestamp <= hi).all()]
    for pe in ParkingEvent.query.filter(ParkingEvent.vehicle_id == vid,
                                        ParkingEvent.arrived_at >= lo,
                                        ParkingEvent.arrived_at <= hi).all():
        if pe.odometer_arrived is None:
            continue
        samples.append((pe.arrived_at, pe.odometer_arrived))
        # the last sighting, not the departure: older spells stamped the
        # departure with the arrival at the next place
        seen = pe.last_seen_at or pe.departed_at
        if seen and seen >= pe.arrived_at and (pe.odometer_departed in (None, pe.odometer_arrived)):
            samples.append((seen, pe.odometer_arrived))
    for c in Charge.query.filter(Charge.vehicle_id == vid, Charge.odometer.isnot(None),
                                 Charge.date >= lo.date(), Charge.date <= hi.date()).all():
        samples += charge_samples(c)
    # a reading that disagrees with its neighbours in time order is a typo
    # or a stale echo; the lookup refuses to interpolate across a drop
    return Odometer(samples)


def days_for(vid, now=None):
    """The local calendar days of one car (complete and provisional)."""
    rows = all_rows(vid)
    if not rows:
        return []
    try:
        odo = odometer_for(vid, rows)
    except Exception:
        odo = Odometer([])
    return calendar_days(rows, odo, now=now)


def complete(days):
    """The finished days — the only ones a summary may add up."""
    return [d for d in days if not getattr(d, 'provisional', False)]


# ── shared windows (v3.0.220) ─────────────────────────────────────────
# Dashboard card, report page and export cut their window with the SAME
# function, so "30 days" on the dashboard and "30 days" in the report can
# never disagree. The window ends at the newest reported day, not today:
# the vendor reports yesterday at the earliest.
RANGES = {'7': 7, '30': 30, '90': 90, 'all': None}


def all_rows(vid):
    from models.database import EnergyDay
    if not vid:
        return []
    return EnergyDay.query.filter_by(vehicle_id=vid).order_by(EnergyDay.day.asc()).all()


def window(rows, days):
    """The rows of the last ``days`` days up to the newest reported day."""
    if not rows or not days:
        return list(rows)
    cutoff = rows[-1].day - timedelta(days=days - 1)
    return [r for r in rows if r.day >= cutoff]


def previous_window(rows, days):
    """The ``days`` days right before ``window(rows, days)`` — for the
    period comparison. Empty when the history does not reach back."""
    if not rows or not days:
        return []
    end = rows[-1].day - timedelta(days=days)
    start = end - timedelta(days=days - 1)
    return [r for r in rows if start <= r.day <= end]


def compare(cur: dict, prev: dict, days: int) -> dict | None:
    """Change of the main figures against the previous period, or None
    when there is nothing fair to compare with: no driving day before, or
    a previous period that the history covers less than 80 % of (30 days
    of kilometres against 10 would read as a drop that never happened)."""
    if not prev or not prev.get('driving_days') or prev.get('days', 0) < 0.8 * days:
        return None

    def d(f):
        a, b = cur.get(f), prev.get(f)
        return None if a is None or b is None else round(a - b, 1)
    return {'kwh_per_100km': d('kwh_per_100km'), 'km': d('km'),
            'kwh_total': d('kwh_total'), 'avg_temp_c': d('avg_temp_c'),
            'prev_days': days}


def months(rows) -> list:
    """One summary per calendar month, newest first."""
    by = {}
    for r in rows:
        by.setdefault((r.day.year, r.day.month), []).append(r)
    out = []
    for (y, m) in sorted(by, reverse=True):
        s = summarize(by[(y, m)])
        s['year'], s['month'] = y, m
        out.append(s)
    return out


def latest_day(rows):
    """The newest reported day (the "today" of a report that lags a day)."""
    return rows[-1] if rows else None


CSV_FIELDS = ('day', 'provisional', 'from', 'to', 'km', 'odometer_km',
              'kwh_total', 'kwh_drive', 'kwh_park', 'kwh_recovered',
              'kwh_per_100km', 'kwh_per_100km_drive', 'avg_speed_kmh', 'avg_temp_c',
              'vendor_kwh_per_100km')


def to_csv(rows) -> str:
    """Plain CSV of the days (dot decimals, ISO dates) — for spreadsheets
    and anybody who wants the raw figures, in any language.

    v3.0.225: ``kwh_per_100km`` = kwh_total / km × 100 and
    ``kwh_per_100km_drive`` = kwh_drive / km × 100 of the same row;
    ``from``/``to`` are the hours the energy covers (local time);
    ``vendor_kwh_per_100km`` is the vendor's own figure, only on rows that
    are exactly one vendor day."""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\n')
    w.writerow(CSV_FIELDS)

    def v(x):
        return '' if x is None else x
    for r in rows:
        start = getattr(r, 'start', None)
        end = getattr(r, 'energy_until', None) or getattr(r, 'end', None)
        w.writerow([
            r.day.isoformat(), 1 if getattr(r, 'provisional', False) else 0,
            start.isoformat(timespec='minutes') if start else '',
            end.isoformat(timespec='minutes') if end else '',
            v(r.km), v(getattr(r, 'tacho_km', None)),
            v(r.kwh_total), v(r.kwh_drive), v(r.kwh_park), v(r.kwh_recovered),
            v(per100(r.kwh_total, r.km) if not getattr(r, 'provisional', False) else None),
            v(per100(r.kwh_drive, r.km) if not getattr(r, 'provisional', False) else None),
            v(r.avg_speed_kmh), v(r.avg_temp_c),
            v(getattr(r, 'vendor_per100', None)),
        ])
    return buf.getvalue()


def headline(summary: dict | None, since=None) -> dict | None:
    """The three headline figures of a car that has a vendor energy report —
    consumption, recuperation and the kilometres it brought — from ONE
    summary (sum kWh / sum km of finished days). Dashboard tiles, the PDF
    report and the API all print THESE values, so the same name never shows
    two numbers (v3.0.229).

    ``recup_km`` is the recovered energy at the gross rate: used + recovered
    per distance (``gross_per100``), i.e. what the car would have needed
    without regeneration. None when the summary cannot form a consumption.
    """
    if not summary:
        return None
    km, total, rec = summary.get('km'), summary.get('kwh_total'), summary.get('kwh_recovered')
    per = summary.get('kwh_per_100km')
    if not (per and km and total):
        return None
    out = {'per100': per, 'km': km, 'kwh_total': total, 'recovered': rec,
           'since': since, 'recup_km': None, 'gross_per100': None, 'recup_share_pct': None}
    if rec is not None and (total or 0) + rec > 0:
        out['recup_km'] = km * rec / (total + rec)
        out['gross_per100'] = (total + rec) / km * 100
        out['recup_share_pct'] = out['recup_km'] / km * 100
    return out


def headline_for(vid, now=None) -> dict | None:
    """``headline`` of one car over every finished day, or None without a
    vendor report (or without a usable consumption)."""
    if not isinstance(vid, int):
        return None
    days = days_for(vid, now=now)
    done = complete(days)
    if not done:
        return None
    return headline(summarize(done), since=done[0].day)


def dashboard_card(vid, now=None) -> dict | None:
    """What the dashboard's energy card shows for one car, or None.

    v3.0.225: local calendar days; the newest one may be provisional (shown
    as such), the 30-day block adds up finished days only — sum kWh / sum
    km of exactly the days it names."""
    days = days_for(vid, now=now)
    if not days:
        return None
    done = complete(days)
    last = days[-1]
    w30 = window(done, 30)
    summary_all = summarize(done)
    return {
        'vehicle_id': vid,
        'last': last,
        'last_driven': (last.km or 0) > 0 or (last.tacho_km or 0) > 0,
        'summary30': summarize(w30),
        'summary_all': summary_all,
        'headline': headline(summary_all, since=(done or days)[0].day),
        'since': (done or days)[0].day,
        'w30_from': w30[0].day if w30 else None,
        'w30_to': w30[-1].day if w30 else None,
        'chart': mini_chart(w30),
        'trend': temperature_trend(w30),
        'state': report_state(vid),
    }


def _nice_top(v):
    """Round an axis maximum up to 1, 2, 2.5 or 5 × 10^k."""
    import math
    if not v or v <= 0:
        return 1
    k = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * k + 1e-9:
            return m * k
    return 10 * k


def per100_of(r):
    """A day's consumption worth plotting: total kWh / km (the bars of the
    chart are drive + park, so the line divides exactly them). None below
    1 km."""
    return per100(r.kwh_total, r.km)


def mini_chart(rows) -> dict | None:
    """Geometry of the dashboard's 30-day chart, drawn as inline SVG.

    SVG instead of a canvas: crisp at any pixel density, nothing to
    initialise, and WebKit showed the dashboard canvas at 3× zoom on a
    phone. Units are percent of the plot box (viewBox 0 0 100 100,
    stretched); text stays in HTML so it never stretches with it."""
    if not rows:
        return None
    n = len(rows)
    top_kwh = _nice_top(max(((r.kwh_drive or 0) + (r.kwh_park or 0)) for r in rows))
    per = [per100_of(r) for r in rows]
    top_per = _nice_top(max([p for p in per if p] or [1]))
    slot = 100.0 / n
    w = slot * 0.68
    bars, line, seg = [], [], []
    for i, r in enumerate(rows):
        x = i * slot + (slot - w) / 2
        hd = 100.0 * (r.kwh_drive or 0) / top_kwh
        hp = 100.0 * (r.kwh_park or 0) / top_kwh
        bars.append({'x': round(x, 3), 'w': round(w, 3),
                     'yd': round(100 - hd, 3), 'hd': round(hd, 3),
                     'yp': round(100 - hd - hp, 3), 'hp': round(hp, 3),
                     'row': r, 'per100': per[i]})
        if per[i] is None:
            if seg:
                line.append(seg)
            seg = []
        else:
            seg.append((round(i * slot + slot / 2, 3), round(100 - 100.0 * per[i] / top_per, 3)))
    if seg:
        line.append(seg)
    return {
        'bars': bars,
        'lines': [' '.join('%s,%s' % p for p in s) for s in line if len(s) > 1],
        'dots': [(round(max(0, s[0][0] - w / 2), 3), round(min(100, s[0][0] + w / 2), 3), s[0][1])
                 for s in line if len(s) == 1],
        'top_kwh': top_kwh, 'top_per': top_per,
        'first': rows[0].day, 'mid': rows[n // 2].day, 'last': rows[-1].day,
    }


# ── daily log: parked days as one block (v3.0.222) ─────────────────────
def _idle(r):
    return ((r.km or 0) < 1 and (getattr(r, 'tacho_km', None) or 0) < 1
            and not getattr(r, 'provisional', False))


def span_label(first, last):
    """"15.–29.11.2026", "28.10.–03.11.2026", "30.12.2025–02.01.2026"."""
    if first.year != last.year:
        return '%s–%s' % (first.strftime('%d.%m.%Y'), last.strftime('%d.%m.%Y'))
    if first.month != last.month:
        return '%s–%s' % (first.strftime('%d.%m.'), last.strftime('%d.%m.%Y'))
    return '%s–%s' % (first.strftime('%d.'), last.strftime('%d.%m.%Y'))


def log_entries(rows):
    """The daily log, newest first: driving days one by one, two or more
    reported days in a row without driving (< 1 km) as one block — a car
    that stood for two weeks should not push the driving days off screen.
    Each entry is ``{'day': row}`` or ``{'idle': {...}}``."""
    out, run = [], []

    def flush():
        if len(run) >= 2:
            temps = [r.avg_temp_c for r in run if r.avg_temp_c is not None]
            out.append({'idle': {
                'first': run[-1].day, 'last': run[0].day, 'n': len(run),
                'label': span_label(run[-1].day, run[0].day),
                'kwh_park': round(sum(r.kwh_park or 0 for r in run), 2),
                'kwh_total': round(sum(r.kwh_total or 0 for r in run), 2),
                'avg_temp_c': round(sum(temps) / len(temps), 1) if temps else None,
            }})
        else:
            out.extend({'day': r} for r in run)
        run.clear()

    for r in rows:
        if _idle(r):
            run.append(r)
            continue
        flush()
        out.append({'day': r})
    flush()
    return out


# ── consumption vs. outside temperature as server SVG (v3.0.222) ────────
def _nice_ticks(lo, hi, want=4):
    """Round tick values covering lo..hi (step 1, 2, 2.5 or 5 × 10^k)."""
    import math
    if hi - lo < 1e-9:
        lo, hi = lo - 1, hi + 1
    raw = (hi - lo) / max(1, want - 1)
    k = 10 ** math.floor(math.log10(raw))
    step = next((m * k for m in (1, 2, 2.5, 5, 10) if raw <= m * k + 1e-9), 10 * k)
    first = math.floor(lo / step) * step
    last = math.ceil(hi / step) * step
    ticks, v = [], first
    while v <= last + step / 1000:
        ticks.append(round(v, 6))
        v += step
    # As many decimals as the step needs: 2.5 → 1, 0.25 → 2 (17.5 must not
    # print as 18 next to 20).
    nd = next((d for d in range(4) if abs(round(step, d) - step) < 1e-9), 3)
    return ticks, nd


def scatter_plot(points, trend):
    """Points ``{'x': °C, 'y': per 100, 'd': day, 'km': distance}`` (already
    in the owner's unit) and the trend ``{'slope', 'intercept'}`` → positions
    in a 0..100 box plus round axis ticks. WebKit on phones painted the
    canvas version 3× zoomed; an SVG has no backing store to get wrong."""
    if not points:
        return None
    xs = [p['x'] for p in points]
    ys = [p['y'] for p in points]
    tl = None
    if trend:
        lo_x, hi_x = min(xs), max(xs)
        tl = (lo_x, trend['intercept'] + trend['slope'] * lo_x, hi_x, trend['intercept'] + trend['slope'] * hi_x)
        ys = ys + [tl[1], tl[3]]
    xt, xd = _nice_ticks(min(xs), max(xs))
    yt, yd = _nice_ticks(min(ys), max(ys))
    x0, x1, y0, y1 = xt[0], xt[-1], yt[0], yt[-1]

    def X(v):
        return round((v - x0) / (x1 - x0) * 100, 2)

    def Y(v):
        return round((y1 - v) / (y1 - y0) * 100, 2)

    return {
        'points': [dict(p, cx=X(p['x']), cy=Y(p['y'])) for p in points],
        'trend': tl and {'x1': X(tl[0]), 'y1': Y(tl[1]), 'x2': X(tl[2]), 'y2': Y(tl[3])},
        'xticks': [(v, X(v)) for v in xt], 'yticks': [(v, Y(v)) for v in reversed(yt)],
        'xd': xd, 'yd': yd,
    }
