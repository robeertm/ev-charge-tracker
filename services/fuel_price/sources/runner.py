"""The weekly check of the fuel price sources.

Same rhythm as ``services/ice_catalog.py``:

  * Looked at once a week, plus a random offset of up to a day, so a
    thousand installs do not all knock on the same day. A source is also due
    when a country it serves was not part of the last run.
  * Only the countries the user has charged in (from S2) plus the home
    country are asked for. A country served by a national source never goes
    to the World Bank; one served by nobody goes to the World Bank database
    and, after its last month, to the Brent estimate.
  * Checked before the swap (``base.validate``): enough rows, well-formed,
    nearly all prices within 0.3-4 EUR per litre equivalent, not suddenly far
    fewer rows than the last time. A failure keeps the old data; the next
    attempt comes a day later (EIA: three days - its bulk file is fetched
    once a week, never per charge).
  * Switchable in Settings (``fuel_prices_auto``) and per environment
    (``EV_FUEL_PRICES=off``).

The module never writes into ``fuel_prices``: validated rows are handed to
``sink(source, rows, meta, info)`` (wired by the caller). State is kept in
``fuel_prices.state.json`` in the data folder, the Brent series in
``fuel_brent.json``.
"""
from __future__ import annotations

import json
import logging
import os
import random
from datetime import date, datetime, timedelta
from typing import Callable, Iterable, Optional

from . import ADAPTERS, BY_SOURCE, NATIONAL, base, estimate, national_for, worldbank
from . import my_datagov, us_eia

logger = logging.getLogger(__name__)

CHECK_EVERY_DAYS = 7
JITTER_H = 24
RETRY_AFTER_FAIL_H = 24
RETRY_H = {'us_eia': 72}
STATE_NAME = 'fuel_prices.state.json'
BRENT_NAME = 'fuel_brent.json'
BRENT_KEEP_DAYS = 800


# ── switches, paths, state ───────────────────────────────────────────────
def env_disabled() -> bool:
    return (os.environ.get('EV_FUEL_PRICES') or '').strip().lower() in ('off', '0', 'false', 'no')


def _setting(key: str, default: str) -> str:
    try:
        from models.database import AppConfig
        return AppConfig.get(key, default) or default
    except Exception:
        return default


def auto_enabled() -> bool:
    """Weekly check on? Settings switch (default on); the environment wins."""
    if env_disabled():
        return False
    return _setting('fuel_prices_auto', 'true') != 'false'


def off_sources() -> set:
    """Sources switched off in Settings (``services.fuel_price.core``)."""
    from ..core import disabled_sources
    return disabled_sources()


def my_subsidised() -> bool:
    """Malaysia: store the subsidised citizen price instead of the market price."""
    return _setting('fuel_prices_my_subsidised', 'false') == 'true'


def _data_dir() -> str:
    try:
        import config as _config
        return (getattr(_config, 'DATA_DIR', None)
                or getattr(_config.Config, 'DATA_DIR', None)
                or os.path.join(os.path.dirname(os.path.abspath(_config.__file__)), 'data'))
    except Exception:  # pragma: no cover
        return os.path.join(os.getcwd(), 'data')


def _path(name: str, data_dir: Optional[str]) -> str:
    return os.path.join(data_dir or _data_dir(), name)


def _read_json(path: str, default):
    try:
        with open(path, encoding='utf-8') as fh:
            doc = json.load(fh)
        return doc if isinstance(doc, type(default)) else default
    except (OSError, ValueError):
        return default


def _write_json(path: str, doc) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)


def read_state(data_dir: Optional[str] = None) -> dict:
    return _read_json(_path(STATE_NAME, data_dir), {})


def read_brent(data_dir: Optional[str] = None) -> dict:
    return _read_json(_path(BRENT_NAME, data_dir), {})


# ── what to ask whom ────────────────────────────────────────────────────
def normalise(countries: Optional[Iterable[str]], home: Optional[str] = None) -> set:
    out = {str(c).strip().upper() for c in (countries or []) if c and len(str(c).strip()) == 2}
    if home and len(str(home).strip()) == 2:
        out.add(str(home).strip().upper())
    return out


def plan(countries: set) -> dict:
    """``{source: set(countries)}`` for the stage 1 adapters plus
    ``'worldbank'`` for the countries nobody covers. Empty sets are left out."""
    out = {}
    rest = set()
    off = off_sources()
    for c in sorted(countries):
        m = national_for(c)
        if m is None or m.SOURCE in off:
            rest.add(c)
        else:
            out.setdefault(m.SOURCE, set()).add(c)
    if rest and 'worldbank' not in off:
        out['worldbank'] = rest
    return out


def due(source: str, wanted: set, state: dict, now: datetime) -> bool:
    st = state.get(source) or {}
    if not set(st.get('countries') or []) >= wanted:
        return True
    nxt = st.get('next_check')
    if not nxt:
        return True
    try:
        return now >= datetime.fromisoformat(nxt)
    except ValueError:
        return True


def _fetch(mod, countries: set, get: Callable, since: Optional[date]):
    """(rows, brent) from one adapter; ``brent`` only for the EIA."""
    if mod is us_eia:
        return us_eia.fetch_with_brent(countries, get, since)
    if mod is my_datagov:
        return mod.fetch(countries, get, since, subsidised=my_subsidised()), None
    return mod.fetch(countries, get, since), None


# ── the run ─────────────────────────────────────────────────────────────
def run(countries: Optional[Iterable[str]], sink: Callable, get: Optional[Callable] = None,
        home: Optional[str] = None, data_dir: Optional[str] = None,
        now: Optional[datetime] = None, force: bool = False,
        since: Optional[date] = None, rng: Optional[random.Random] = None) -> list:
    """Check every due source for the wanted countries. Returns one result
    dict per source touched: ``{'source', 'result': 'updated'|'failed'|
    'up_to_date'|'skipped', ...}``. Never raises; a failure keeps old data."""
    now = now or datetime.now()
    get = get or base.http_get
    rng = rng or random.Random()
    if env_disabled() and not force:
        return [{'source': None, 'result': 'disabled'}]
    wanted = normalise(countries, home)
    work = plan(wanted)
    state = read_state(data_dir)
    results = []
    ran = False
    brent_known = read_brent(data_dir)
    off = off_sources()
    need_brent = 'worldbank' in work and 'estimate' not in off
    if need_brent and 'us_eia' not in work and 'us_eia' not in off:
        work['us_eia'] = set()               # only for the Brent series
    for source in [m.SOURCE for m in ADAPTERS if m.SOURCE in work]:
        mod = BY_SOURCE[source]
        cs = work[source]
        asked = cs if cs else {'US'}
        if source == 'us_eia' and not cs and brent_known and not _brent_stale(brent_known, now) \
                and not force:
            continue
        if not force and not due(source, asked, state, now):
            results.append({'source': source, 'result': 'up_to_date'})
            continue
        res = _one(mod, cs, get, since, sink, state, now, rng, data_dir, brent_known)
        ran = ran or res['result'] == 'updated'
        results.append(res)
        if res.get('brent'):
            brent_known = res.pop('brent')
    if need_brent:
        results.append(_estimates(work['worldbank'], brent_known, sink, state, now, data_dir))
    try:
        _write_json(_path(STATE_NAME, data_dir), state)
    except OSError as exc:
        logger.warning('fuel price state not saved: %s', exc)
    return results


def _brent_stale(brent: dict, now: datetime) -> bool:
    if not brent:
        return True
    return max(brent) < (now.date() - timedelta(days=CHECK_EVERY_DAYS + 3)).isoformat()


def _one(mod, cs: set, get, since, sink, state: dict, now: datetime, rng, data_dir, brent_known):
    source = mod.SOURCE
    st = state.setdefault(source, {})
    retry = timedelta(hours=RETRY_H.get(source, RETRY_AFTER_FAIL_H))
    try:
        rows, brent = _fetch(mod, cs or {'US'}, get, since)
        if source == 'us_eia' and not cs:
            rows = []                                   # Brent only
        else:
            same = set(st.get('countries') or []) == set(cs)
            reason = base.validate(rows, st.get('rows') if same else None,
                                   min_rows=getattr(mod, 'MIN_ROWS', 20))
            if reason:
                raise base.SourceError('check before swap failed: ' + reason)
        if source == 'worldbank':
            st['last_values'] = _last_values(rows)
        if rows:
            sink(source, rows, mod.META, {'countries': sorted(cs), 'stage': mod.STAGE})
        if brent:
            brent_known = _save_brent(brent, brent_known, data_dir, now)
        wait = timedelta(days=CHECK_EVERY_DAYS, minutes=rng.randint(0, JITTER_H * 60))
        st.update({'checked_at': now.isoformat(timespec='seconds'), 'last_error': None,
                   'last_result': 'updated', 'rows': len(rows), 'countries': sorted(cs or {'US'}),
                   'next_check': (now + wait).isoformat(timespec='seconds'),
                   'newest': max((r['period_start'] for r in rows), default=None)})
        logger.info('fuel prices %s: %d rows', source, len(rows))
        res = {'source': source, 'result': 'updated', 'rows': len(rows)}
        if brent:
            res['brent'] = brent_known
        return res
    except Exception as exc:  # noqa: BLE001 - offline, blocked, bad data: keep what we have
        msg = (str(exc)[:300] or exc.__class__.__name__)
        st.update({'checked_at': now.isoformat(timespec='seconds'), 'last_error': msg,
                   'last_result': 'failed',
                   'next_check': (now + retry).isoformat(timespec='seconds')})
        logger.warning('fuel prices %s failed, keeping the old data: %s', source, msg)
        return {'source': source, 'result': 'failed', 'error': msg}


def _last_values(rows: list) -> list:
    """The newest row per country, fuel and grade: all an estimate needs."""
    best = {}
    for r in rows:
        k = (r['country'], r['fuel'], r['grade'])
        if k not in best or r['period_start'] > best[k]['period_start']:
            best[k] = r
    return sorted(best.values(), key=lambda r: (r['country'], r['fuel'], r['grade']))


def _save_brent(new: dict, old: dict, data_dir, now: datetime) -> dict:
    merged = dict(old)
    merged.update(new)
    keep_from = (now.date() - timedelta(days=BRENT_KEEP_DAYS)).isoformat()
    merged = {k: v for k, v in merged.items() if k >= keep_from}
    _write_json(_path(BRENT_NAME, data_dir), merged)
    return merged


def _estimates(countries: set, brent: dict, sink, state: dict, now: datetime, data_dir,
               fx: Optional[Callable] = None) -> dict:
    """Estimate rows for the countries only the World Bank database knows."""
    last = [r for r in (state.get('worldbank') or {}).get('last_values') or []
            if r['country'] in countries]
    if not last or not brent:
        return {'source': estimate.SOURCE, 'result': 'skipped',
                'reason': 'no World Bank price' if not last else 'no Brent series'}
    rows = []
    for r in last:
        rows.extend(estimate.estimate_rows(r, brent, now.date(), fx))
    if rows:
        sink(estimate.SOURCE, rows, estimate.META, {'countries': sorted(countries), 'stage': 5})
    return {'source': estimate.SOURCE, 'result': 'updated' if rows else 'up_to_date', 'rows': len(rows)}


def tick(countries_provider: Callable, sink: Callable, home: Optional[str] = None,
         get: Optional[Callable] = None, data_dir: Optional[str] = None) -> Optional[list]:
    """One look at the clock for the background loop (wired by the caller):
    nothing when switched off, else ``run`` for the countries the provider
    names right now."""
    if not auto_enabled():
        return None
    return run(countries_provider(), sink, get=get, home=home, data_dir=data_dir)


def status(data_dir: Optional[str] = None) -> dict:
    st = read_state(data_dir)
    return {'auto': auto_enabled(), 'env_disabled': env_disabled(),
            'sources': {s: {k: v for k, v in (st.get(s) or {}).items() if k != 'last_values'}
                        for s in BY_SOURCE},
            'attribution': {m.SOURCE: m.META for m in ADAPTERS}}
