"""Germany - Tankerkönig live prices (only with the user's own key, off).

Tankerkönig (tankerkoenig.de) publishes the prices of the Markttransparenzstelle
für Kraftstoffe, CC BY 4.0. Each user gets an API key of their own; the
terms allow one request per minute and no regular mass requests that the
user did not trigger. So this module does exactly one thing:

  * switched on only when the user entered a key AND turned the switch on
    (Settings ``tankerkoenig_enabled`` = true; ``EV_TANKERKOENIG=off``
    overrides);
  * for each NEW charge ONE ``list.php`` request, at a random 1-10 minutes
    after the charge was saved, never faster than one per minute;
  * the position is rounded to 0.05 degree (about 5 km), radius 10 km, only
    the fuel of the comparison car (``e5`` / ``e10`` / ``diesel``);
  * the median of the open stations becomes ONE row of level ``area`` for the
    charge day, marked ``live`` ("live from the charge day": there is no
    history; a charge older than yesterday is skipped);
  * no retry of a failed request, no request without a charge.

The Tankerkönig archive is CC BY-NC-SA and only for checked accounts, so it
is not used (option O2). The key is never logged, never returned by
``status`` and never part of an error text.
"""
from __future__ import annotations

import json
import logging
import os
import random
import urllib.parse
from datetime import date, datetime, timedelta
from statistics import median
from typing import Callable, Optional

from . import base, stations as st

logger = logging.getLogger(__name__)

SOURCE = 'tankerkoenig'
STAGE = 1
COUNTRIES = frozenset({'DE'})
API_URL = 'https://creativecommons.tankerkoenig.de/json/list.php'
PAGE_URL = 'https://creativecommons.tankerkoenig.de/'
RADIUS_KM = 10
ROUND_DEG = 0.05
DELAY_MIN_S, DELAY_MAX_S = 60, 600
MIN_GAP_S = 65                      # one request per minute at most
MAX_PER_DAY = 30
LIVE_MAX_AGE_DAYS = 1
STATE_NAME = 'tankerkoenig.state.json'
KEEP_JOBS = 200
META = base.meta(
    'Tankerkönig - Markttransparenzstelle für Kraftstoffe (live)',
    PAGE_URL, 'CC BY 4.0',
    'Source: Tankerkönig (tankerkoenig.de), data of the Markttransparenzstelle für Kraftstoffe, '
    'CC BY 4.0 - live price from the day of the charge',
    levels=['area'], needs_key=True, live=True)
TYPE_OF = {('petrol', 'ron95'): 'e5', ('petrol', 'e10'): 'e10', ('diesel', 'standard'): 'diesel'}
GRADE_OF = {'e5': ('petrol', 'ron95'), 'e10': ('petrol', 'e10'), 'diesel': ('diesel', 'standard')}


# ── switches ────────────────────────────────────────────────────────────
def env_disabled() -> bool:
    return (os.environ.get('EV_TANKERKOENIG') or '').strip().lower() in ('off', '0', 'false', 'no')


def _setting(key: str, default: str = '') -> str:
    try:
        from models.database import AppConfig
        return (AppConfig.get(key, default) or default).strip()
    except Exception:  # noqa: BLE001
        return default


def api_key() -> str:
    return _setting('tankerkoenig_key')


def enabled() -> bool:
    """Key entered AND switch on (default off); the environment wins."""
    if env_disabled():
        return False
    return _setting('tankerkoenig_enabled', 'false') == 'true' and bool(api_key())


def status(data_dir: Optional[str] = None) -> dict:
    """What Settings may show: never the key itself."""
    state = _load(data_dir)
    jobs = state.get('jobs') or {}
    return {'enabled': enabled(), 'switch': _setting('tankerkoenig_enabled', 'false') == 'true',
            'key_set': bool(api_key()), 'env_disabled': env_disabled(),
            'pending': sum(1 for j in jobs.values() if j.get('status') == 'pending'),
            'attribution': META}


# ── the request ─────────────────────────────────────────────────────────
def round_position(lat: float, lon: float) -> tuple:
    return (round(round(lat / ROUND_DEG) * ROUND_DEG, 2), round(round(lon / ROUND_DEG) * ROUND_DEG, 2))


def build_url(lat: float, lon: float, typ: str, key: str) -> str:
    rl, ro = round_position(lat, lon)
    return API_URL + '?' + urllib.parse.urlencode({
        'lat': '%.2f' % rl, 'lng': '%.2f' % ro, 'rad': RADIUS_KM, 'sort': 'dist',
        'type': typ, 'apikey': key})


def scrub(text: str, key: str) -> str:
    text = str(text)
    return text.replace(key, '***') if key else text


def parse(data, typ: str) -> list:
    """Prices (EUR/L) of the open stations in an answer."""
    try:
        doc = json.loads(data if isinstance(data, str) else bytes(data).decode('utf-8', 'replace'))
    except ValueError as exc:
        raise base.SourceError('answer is no JSON: %s' % exc)
    if not isinstance(doc, dict) or not doc.get('ok'):
        msg = str(doc.get('message') if isinstance(doc, dict) else '')[:120]
        raise base.SourceError('service refused the request: %s' % msg)
    out = []
    for s in doc.get('stations') or []:
        if not isinstance(s, dict) or s.get('isOpen') is False:
            continue
        v = base.num(s.get('price'), 0.3, 4.0)
        if v is not None:
            out.append(v)
    return out


def live_row(day: date, lat: float, lon: float, typ: str, prices: list) -> Optional[dict]:
    """One ``area`` row: median of ``prices`` for the day, centre = the
    rounded position."""
    if not prices or typ not in GRADE_OF:
        return None
    fuel, grade = GRADE_OF[typ]
    rl, ro = round_position(lat, lon)
    return base.make_row(SOURCE, 'DE', fuel, grade, (base.iso(day), base.iso(day)),
                         median(prices), 'EUR', 'L', 'area', station_key='tk%.2f,%.2f' % (rl, ro),
                         lat=rl, lon=ro, stations=len(prices), live=True)


def query(day: date, lat: float, lon: float, fuel: str, grade: str, get: Callable,
          key: Optional[str] = None) -> Optional[dict]:
    """ONE request for one charge. None when the fuel is not published
    (LPG, CNG) or no open station answered."""
    typ = TYPE_OF.get((fuel, grade))
    key = key or api_key()
    if typ is None or not key:
        return None
    try:
        data = get(build_url(lat, lon, typ, key), timeout=30, max_bytes=2 * 1024 * 1024,
                   accept='application/json')
        return live_row(day, lat, lon, typ, parse(data, typ))
    except Exception as exc:  # noqa: BLE001 - the key must never reach a log or an error text
        raise base.SourceError(scrub(str(exc)[:200] or exc.__class__.__name__, key)) from None


# ── the queue: one job per new charge ───────────────────────────────────
def _path(data_dir: Optional[str]) -> str:
    from .runner import _path as p
    return p(STATE_NAME, data_dir)


def _load(data_dir: Optional[str]) -> dict:
    from .runner import _read_json
    return _read_json(_path(data_dir), {})


def _save(state: dict, data_dir: Optional[str]) -> None:
    from .runner import _write_json
    jobs = state.get('jobs') or {}
    if len(jobs) > KEEP_JOBS:
        for k in sorted(jobs, key=lambda k: jobs[k].get('due', ''))[:len(jobs) - KEEP_JOBS]:
            jobs.pop(k, None)
    _write_json(_path(data_dir), state)


def schedule(charge_id, day: date, now: Optional[datetime] = None, data_dir: Optional[str] = None,
             rng: Optional[random.Random] = None, force: bool = False) -> Optional[str]:
    """Called when a NEW charge is saved: books its single request for a
    random 1-10 minutes later. Returns the due time, or None (off, the
    charge is older than yesterday, or it is booked already)."""
    now = now or datetime.now()
    if not force and not enabled():
        return None
    if day is None or (now.date() - day).days > LIVE_MAX_AGE_DAYS or day > now.date():
        return None
    state = _load(data_dir)
    jobs = state.setdefault('jobs', {})
    k = str(charge_id)
    if k in jobs:
        return None
    due = now + timedelta(seconds=(rng or random).randint(DELAY_MIN_S, DELAY_MAX_S))
    jobs[k] = {'due': due.isoformat(timespec='seconds'), 'status': 'pending'}
    _save(state, data_dir)
    return jobs[k]['due']


def tick(describe: Callable, sink: Callable, get: Optional[Callable] = None,
         now: Optional[datetime] = None, data_dir: Optional[str] = None) -> Optional[dict]:
    """One look at the clock for the background loop: runs AT MOST ONE due
    job (and only a minute after the last request). ``describe(charge_id)``
    returns ``{'day', 'lat', 'lon', 'fuel', 'grade'}`` or None; ``sink`` is
    ``sink(source, rows, meta, info)``. Returns what was done, or None."""
    now = now or datetime.now()
    if not enabled():
        return None
    get = get or base.http_get
    state = _load(data_dir)
    jobs = state.get('jobs') or {}
    due = sorted((j['due'], k) for k, j in jobs.items()
                 if j.get('status') == 'pending' and j.get('due', '') <= now.isoformat(timespec='seconds'))
    if not due:
        return None
    last = state.get('last_request')
    if last:
        try:
            if (now - datetime.fromisoformat(last)).total_seconds() < MIN_GAP_S:
                return None
        except ValueError:
            pass
    day_key = now.date().isoformat()
    today_n = state.get('count') if state.get('count_day') == day_key else 0
    if today_n >= MAX_PER_DAY:
        return None
    key = due[0][1]
    job = jobs[key]
    info = describe(key)
    done = {'charge': key}
    try:
        if not info or info.get('day') is None or (now.date() - info['day']).days > LIVE_MAX_AGE_DAYS:
            job['status'] = 'skipped'
            job['reason'] = 'no live price for this charge'
        else:
            state['last_request'] = now.isoformat(timespec='seconds')
            state['count_day'], state['count'] = day_key, today_n + 1
            row = query(info['day'], info['lat'], info['lon'], info['fuel'], info['grade'], get)
            if row is None:
                job['status'] = 'skipped'
                job['reason'] = 'no price'
            else:
                sink(SOURCE, [row], META, {'countries': ['DE'], 'stage': 1, 'live': True})
                job['status'] = 'done'
    except Exception as exc:  # noqa: BLE001 - no retry: one request per charge
        job['status'] = 'failed'
        job['reason'] = scrub(str(exc)[:200], api_key())
        logger.warning('tankerkoenig: request failed (%s)', job['reason'])
    job['finished'] = now.isoformat(timespec='seconds')
    state['jobs'] = jobs
    _save(state, data_dir)
    done['status'] = job['status']
    return done
