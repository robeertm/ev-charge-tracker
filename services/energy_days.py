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


CSV_FIELDS = ('day', 'km', 'kwh_per_100km', 'kwh_total', 'kwh_drive',
              'kwh_park', 'kwh_recovered', 'avg_speed_kmh', 'avg_temp_c')


def to_csv(rows) -> str:
    """Plain CSV of the days (dot decimals, ISO dates) — for spreadsheets
    and anybody who wants the raw figures, in any language."""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\n')
    w.writerow(CSV_FIELDS)
    for r in rows:
        w.writerow([r.day.isoformat()] + [
            '' if getattr(r, f) is None else getattr(r, f) for f in CSV_FIELDS[1:]])
    return buf.getvalue()


def dashboard_card(vid) -> dict | None:
    """What the dashboard's energy card shows for one car, or None."""
    rows = all_rows(vid)
    if not rows:
        return None
    last = latest_day(rows)
    w30 = window(rows, 30)
    return {
        'vehicle_id': vid,
        'last': last,
        'last_driven': (last.km or 0) > 0,
        'summary30': summarize(w30),
        'summary_all': summarize(rows),
        'since': rows[0].day,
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
    """Consumption of a day worth plotting: the vendor reports 0.0 kWh/100 km
    for a 100 m shunt, which would draw a dive to zero."""
    return r.kwh_per_100km if (r.km or 0) >= 1 and r.kwh_per_100km else None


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
    return (r.km or 0) < 1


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
