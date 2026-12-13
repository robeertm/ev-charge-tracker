"""Fuel-car catalogue for the comparison car (CO2 savings).

The CO2 saving of an electric car is only as honest as the fuel car it is
compared with. A flat EU mean (164 g/km) flatters a small car and sells a
large, powerful one short. This module keeps a small local table of fuel cars
that were really sold, with their power, mass, wheelbase and WLTP CO2, so the
app can suggest a comparable one (``services/ice_suggest.py``).

Source: European Environment Agency, "Monitoring of CO2 emissions from
passenger cars - Regulation (EU) 2019/631". Every new car registered in the
EU is one row there, with make, commercial name, fuel, engine power (kW),
mass in running order (kg), wheelbase (mm) and WLTP CO2 (g/km). The data is
published under CC BY 4.0 and queried through the EEA's public SQL endpoint
("Discodata"); the grouping happens on the server, so only one small row per
make, name, fuel and power travels.

Fallback source: when the EEA services are down (they were for days in
December 2026, every host answering 503) and there is no table yet - or only
a fallback table - the updater takes ADEME "Car Labelling" instead: the
French environment agency's open table of new cars on offer in France, with
make, model, fuel, body, maximum power (kW), mass in running order and WLTP
CO2 per version (Licence Ouverte / Open Licence, read through its open data
API). Same type-approval figures, no registration counts and no wheelbase,
but a body style. A fallback table never replaces an EEA table; as soon as
the EEA answers again, the next check (weekly while on the fallback) brings
the EEA table back.

Design:
  * Not part of the image. The table is fetched by the app itself and kept in
    the data folder (``ice_catalog.json.gz``); nothing about it is committed.
  * Checked monthly, and only downloaded when the source lists a dataset the
    local table was not built from (one new year, provisional, then final).
  * Checked before the swap: enough rows, enough makes, plausible numbers and
    not suddenly far smaller than the table it replaces. A failed check keeps
    the old table.
  * The previous table is kept as ``ice_catalog.prev.json.gz``.
  * Switchable in Settings (``ice_catalog_auto``) and per environment
    (``EV_ICE_CATALOG=off``). Offline-proof: without network the last table
    stays, the next attempt comes a day later.
  * ``EV_ICE_CATALOG_FALLBACK=off`` switches the fallback off,
    ``EV_ICE_CATALOG_FALLBACK_URL`` points it at a mirror.
  * Make and model names only ever exist in the downloaded table and on the
    screen - never in this repository.
"""
from __future__ import annotations

import gzip
import json
import logging
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Callable, Optional

logger = logging.getLogger(__name__)

SOURCE_URL = 'https://discodata.eea.europa.eu/sql'
SOURCE_NAME = ('European Environment Agency (EEA) - Monitoring of CO2 emissions '
               'from passenger cars, Regulation (EU) 2019/631')
SOURCE_LINK = 'https://www.eea.europa.eu/en/datahub'
LICENSE = 'CC BY 4.0'
DATABASE = 'CO2Emission'
SCHEMA = 'latest'
TABLE_RE = re.compile(r'^co2cars_(\d{4})([FP])v(\d+)$', re.I)
# Tables known to exist when this was written. Only a starting point for the
# probe when the source does not list its tables; newer ones are found by
# counting the version and the year upwards.
KNOWN_TABLES = ('co2cars_2023Fv28', 'co2cars_2024Fv30', 'co2cars_2025Pv31')
YEARS_KEPT = 3            # newest registration years merged into the table
PAGE_SIZE = 10000
MAX_PAGES = 25
MIN_REGISTRATIONS = 5     # a type with fewer new cars is noise, not an offer
PROBE_BUDGET = 40

CHECK_EVERY_DAYS = 30
RETRY_AFTER_FAIL_H = 24
LOOP_TICK_S = 6 * 3600
FIRST_DELAY_S = 600
FIRST_DELAY_EMPTY_S = 20

# Validation before the swap (module constants so tests can size them).
MIN_ROWS = 300
MIN_MAKES = 15
MIN_PLAUSIBLE_SHARE = 0.95
MIN_SHARE_OF_PREVIOUS = 0.4

FILE_NAME = 'ice_catalog.json.gz'
PREV_NAME = 'ice_catalog.prev.json.gz'
STATE_NAME = 'ice_catalog.state.json'
COLS = ('make', 'model', 'fuel', 'kw', 'kg', 'wb', 'co2', 'n', 'year', 'body')

# Fallback source (see the module text).
FALLBACK_URL = 'https://data.ademe.fr/data-fair/api/v1/datasets/ademe-car-labelling'
FALLBACK_NAME = 'ADEME (French environment agency) - Car Labelling, new cars on offer with WLTP CO2'
FALLBACK_LINK = 'https://data.ademe.fr/datasets/ademe-car-labelling'
FALLBACK_LICENSE = 'Licence Ouverte / Open Licence (Etalab)'
FALLBACK_TAG = 'ademe-car-labelling'
FALLBACK_RECHECK_DAYS = 7     # while on the fallback, look for the EEA weekly
FALLBACK_PAGE = 10000
FALLBACK_MIN_ROWS = 150      # the offer list is smaller than the registrations (~300 types)
_FB_FIELDS = ('Marque', 'Libellé_modèle', 'Modèle', 'Description_Commerciale', 'Energie',
              'Carrosserie', 'Puissance_maximale', 'Masse_OM_Min', 'Masse_OM_Max',
              'CO2_vitesse_mixte_Min', 'CO2_vitesse_mixte_Max')
# fuel words of the fallback → our code; plug-in ("HR", rechargeable) and
# electric rows are left out like in the EEA table
_FB_FUELS = {
    'essence': 'petrol', 'gazole': 'diesel', 'superethanol': 'petrol',
    'ess+g.p.l.': 'lpg', 'ess+gnv': 'cng', 'gnv': 'cng',
    'ess+elec hnr': 'hybrid_petrol', 'gaz+elec hnr': 'hybrid_diesel',
}
# body words of the fallback → a coarse body class
_FB_BODIES = {
    'ts terrains/chemins': 'suv', 'berline': 'car', 'break': 'car', 'coupe': 'car',
    'cabriolet': 'car', 'combispace': 'van', 'minibus': 'van', 'monospace': 'van',
    'monospace compact': 'van', 'minispace': 'van',
}

# Fuel words in the source → our short code. Plug-in hybrids (Fm 'P') and
# electric cars are left out: a plug-in's WLTP figure assumes a charged
# battery and says nothing about the fuel car it stands in for.
_FUELS = {
    'petrol': 'petrol', 'diesel': 'diesel',
    'petrol/electric': 'hybrid_petrol', 'diesel/electric': 'hybrid_diesel',
    'lpg': 'lpg', 'ng': 'cng', 'ng-biomethane': 'cng', 'e85': 'petrol',
}
_MODES = ('M', 'H', 'B', 'F')

_lock = threading.Lock()
_cache: dict = {'key': None, 'doc': None}
_loop_started = False


# ── paths and state ─────────────────────────────────────────────────────
def _data_dir() -> str:
    try:
        import config as _config
        return (getattr(_config, 'DATA_DIR', None)
                or getattr(_config.Config, 'DATA_DIR', None)
                or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data'))
    except Exception:  # pragma: no cover - config import trouble shows elsewhere
        return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data')


def paths(data_dir: Optional[str] = None) -> dict:
    d = data_dir or _data_dir()
    return {'file': os.path.join(d, FILE_NAME), 'prev': os.path.join(d, PREV_NAME),
            'state': os.path.join(d, STATE_NAME), 'dir': d}


def _read_state(data_dir=None) -> dict:
    try:
        with open(paths(data_dir)['state'], encoding='utf-8') as fh:
            st = json.load(fh)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(st: dict, data_dir=None) -> None:
    p = paths(data_dir)
    os.makedirs(p['dir'], exist_ok=True)
    tmp = p['state'] + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(st, fh, ensure_ascii=False)
    os.replace(tmp, p['state'])


def env_disabled() -> bool:
    return (os.environ.get('EV_ICE_CATALOG') or '').strip().lower() in (
        'off', '0', 'false', 'no')


def auto_enabled() -> bool:
    """Monthly check switched on? Settings switch, default on; the
    environment variable wins (offline installs)."""
    if env_disabled():
        return False
    try:
        from models.database import AppConfig
        return (AppConfig.get('ice_catalog_auto', 'true') or 'true') != 'false'
    except Exception:
        return True


def source_url() -> str:
    return (os.environ.get('EV_ICE_CATALOG_URL') or SOURCE_URL).strip()


def fallback_enabled() -> bool:
    return (os.environ.get('EV_ICE_CATALOG_FALLBACK') or '').strip().lower() not in (
        'off', '0', 'false', 'no')


def fallback_url() -> str:
    return (os.environ.get('EV_ICE_CATALOG_FALLBACK_URL') or FALLBACK_URL).strip().rstrip('/')


def _meta_source(meta: dict) -> str:
    return 'fallback' if (meta or {}).get('source_id') == 'fallback' else 'eea'


# ── reading the local table ────────────────────────────────────────────
BASE_NAME = 'ice_catalog_base.json.gz'
_base_cache: dict = {'doc': None, 'done': False}


def base_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bundled', BASE_NAME)


def load_base() -> Optional[dict]:
    """The small table that ships with the app (a snapshot of the fallback
    source), so the comparison car can be chosen without any network.
    Never raises."""
    with _lock:
        if _base_cache['done']:
            return _base_cache['doc']
    doc = _read_file(base_path())
    with _lock:
        _base_cache.update(doc=doc, done=True)
    return doc


def load(data_dir: Optional[str] = None) -> Optional[dict]:
    """The table in use: the downloaded one, else the one shipped with the
    app (offline fallback). Never raises."""
    doc = load_local(data_dir)
    if doc and doc['rows']:
        return doc
    return load_base() or doc


def load_local(data_dir: Optional[str] = None) -> Optional[dict]:
    """The downloaded table as ``{'meta': {...}, 'rows': [dict, ...]}`` or
    None. Cached until the file changes. Never raises."""
    p = paths(data_dir)['file']
    try:
        st = os.stat(p)
    except OSError:
        return None
    key = (p, st.st_mtime_ns, st.st_size)
    with _lock:
        if _cache['key'] == key:
            return _cache['doc']
    doc = _read_file(p)
    with _lock:
        _cache['key'] = key
        _cache['doc'] = doc
    return doc


def _read_file(path: str) -> Optional[dict]:
    try:
        with gzip.open(path, 'rt', encoding='utf-8') as fh:
            raw = json.load(fh)
        cols = raw.get('cols') or []
        rows = [dict(zip(cols, r)) for r in raw.get('rows') or []]
        return {'meta': raw.get('meta') or {}, 'rows': rows}
    except Exception as exc:  # noqa: BLE001 - a broken file means "no table"
        logger.warning('fuel-car catalogue unreadable (%s)', exc)
        return None


def rows(data_dir: Optional[str] = None) -> list:
    doc = load(data_dir)
    return doc['rows'] if doc else []


def search(query: str, limit: int = 30, data_dir: Optional[str] = None) -> list:
    """Rows whose make + model contain every word of ``query``, most
    registrations first. Empty query → []."""
    words = _fold(query or '').split()
    if not words:
        return []
    hits = []
    for r in rows(data_dir):
        hay = _fold('%s %s %s' % (r.get('make', ''), r.get('model', ''), r.get('kw') or ''))
        if all(w in hay for w in words):
            hits.append(r)
    hits.sort(key=lambda r: (-(r.get('n') or 0)))
    return [public_row(r) for r in hits[:max(1, limit)]]


def public_row(r: dict) -> dict:
    kw = r.get('kw')
    return {
        'make': r.get('make'), 'model': r.get('model'), 'fuel': r.get('fuel'),
        'kw': kw, 'ps': int(round(kw * 1.35962)) if kw else None,
        'kg': r.get('kg'), 'wb': r.get('wb'), 'co2_g_km': r.get('co2'),
        'year': r.get('year'), 'n': r.get('n'), 'body': r.get('body'),
        'label': label_of(r),
    }


def label_of(r: dict) -> str:
    from services.car_names import pretty
    make = pretty((r.get('make') or '').strip())
    model = pretty((r.get('model') or '').strip())
    return ('%s %s' % (make, model)).strip()


def status(data_dir: Optional[str] = None) -> dict:
    doc = load(data_dir)
    st = _read_state(data_dir)
    meta = (doc or {}).get('meta') or {}
    return {
        'available': bool(doc and doc['rows']),
        'rows': len(doc['rows']) if doc else 0,
        'makes': meta.get('makes'),
        'tables': meta.get('tables') or [],
        'years': meta.get('years') or [],
        'built_at': meta.get('built_at'),
        'bundled': bool(doc) and not (load_local(data_dir) or {}).get('rows'),
        'checked_at': st.get('checked_at'),
        'last_error': st.get('last_error'),
        'last_result': st.get('last_result'),
        'next_check': st.get('next_check'),
        'auto': auto_enabled(),
        'env_disabled': env_disabled(),
        'has_backup': os.path.exists(paths(data_dir)['prev']),
        'source_id': _meta_source(meta) if doc else None,
        'source_date': meta.get('source_date'),
        'primary_error': st.get('primary_error'),
        'source': meta.get('source') or SOURCE_NAME,
        'source_link': meta.get('source_link') or SOURCE_LINK,
        'license': meta.get('license') or LICENSE,
    }


# ── talking to the source ──────────────────────────────────────────────
def _http_get_json(url: str, params: dict, timeout: int = 120) -> dict:
    full = url + ('&' if '?' in url else '?') + urllib.parse.urlencode(params)
    req = urllib.request.Request(full, headers={
        'User-Agent': 'ev-charge-tracker catalogue updater',
        'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(64 * 1024 * 1024 + 1)
    if len(body) > 64 * 1024 * 1024:
        raise ValueError('answer larger than 64 MB')
    try:
        return json.loads(body)
    except ValueError:
        # The source answers maintenance with an HTML page and status 200
        # behind some proxies; that is "not available", not a parser bug.
        raise ValueError('source answered without JSON (maintenance?)')


class SourceError(RuntimeError):
    pass


def _sql(get_json: Callable, sql: str, page: int = 1, hits: int = PAGE_SIZE) -> list:
    body = get_json(source_url(), {'query': sql, 'p': page, 'nrOfHits': hits})
    if not isinstance(body, dict):
        raise SourceError('unexpected answer')
    if body.get('errors'):
        raise SourceError(str(body.get('errors'))[:300])
    res = body.get('results')
    if not isinstance(res, list):
        raise SourceError('answer without results')
    return res


def _tbl(name: str) -> str:
    return '[%s].[%s].[%s]' % (DATABASE, SCHEMA, name)


def _parse_table(name: str):
    m = TABLE_RE.match(name or '')
    if not m:
        return None
    return int(m.group(1)), m.group(2).upper(), int(m.group(3))


def discover_tables(get_json: Callable, hint: tuple = ()) -> list:
    """Names of the per-year tables the source offers. First ask the
    source for its table list; when that is refused, probe names from the
    known ones upwards (version and year). A source that does not answer
    at all (network, HTTP error, maintenance page) is not probed: that
    would only wait for the same error a few dozen times."""
    names = []
    try:
        res = _sql(get_json, "SELECT TABLE_NAME AS t FROM [%s].INFORMATION_SCHEMA.TABLES "
                             "WHERE TABLE_NAME LIKE 'co2cars[_]%%'" % DATABASE, hits=500)
        names = [str(r.get('t') or r.get('TABLE_NAME') or '') for r in res]
        names = [n for n in names if _parse_table(n)]
    except SourceError as exc:
        logger.info('fuel-car catalogue: table list refused (%s), probing', exc)
    if names:
        return sorted(set(names))
    return _probe_tables(get_json, tuple(hint) + KNOWN_TABLES)


def _exists(get_json, name) -> bool:
    try:
        _sql(get_json, 'SELECT TOP 1 1 AS x FROM %s' % _tbl(name), hits=1)
        return True
    except SourceError:
        return False


def _probe_tables(get_json, seeds) -> list:
    budget = [PROBE_BUDGET]

    def probe(name):
        if budget[0] <= 0:
            return False
        budget[0] -= 1
        return _exists(get_json, name)

    parsed = sorted({p for p in (_parse_table(s) for s in seeds) if p})
    if not parsed:
        return []
    found = []
    for y, s, v in parsed:
        name = 'co2cars_%d%sv%d' % (y, s, v)
        if probe(name):
            found.append(name)
    top_v = max(v for _, _, v in parsed)
    top_y = max(y for y, _, _ in parsed)
    this_year = datetime.now().year
    # newer versions: a new year (provisional) and finals of earlier years
    # each raise the version counter by one
    for v in range(top_v + 1, top_v + 6):
        hit = False
        for y in range(top_y - 1, min(this_year, top_y + 2) + 1):
            for s in ('F', 'P'):
                name = 'co2cars_%d%sv%d' % (y, s, v)
                if name not in found and probe(name):
                    found.append(name)
                    hit = True
        if not hit and v > top_v + 2:
            break
    return sorted(set(found))


def choose_tables(names, keep: int = YEARS_KEPT) -> list:
    """Newest ``keep`` registration years; per year the final table beats the
    provisional one, a higher version beats a lower one."""
    best = {}
    for n in names:
        p = _parse_table(n)
        if not p:
            continue
        y, s, v = p
        rank = (1 if s == 'F' else 0, v)
        if y not in best or rank > best[y][0]:
            best[y] = (rank, n)
    years = sorted(best, reverse=True)[:keep]
    return [best[y][1] for y in sorted(years)]


_COLUMN_PATTERNS = {
    'mk': r'^mk$', 'cn': r'^cn$', 'ft': r'^ft$', 'fm': r'^fm$',
    'kw': r'^ep\b', 'kg': r'^m \(kg\)$', 'co2': r'^ewltp\b',
    'wb': r'^w \(mm\)$', 'r': r'^r$',
}
_REQUIRED = ('mk', 'cn', 'ft', 'kw', 'kg', 'co2')


def map_columns(sample: dict) -> dict:
    """Source column names by role, matched case-insensitively so a renamed
    capital letter does not break the update."""
    out = {}
    for key in sample or {}:
        k = re.sub(r'\s+', ' ', str(key).strip().lower())
        for role, pat in _COLUMN_PATTERNS.items():
            if role not in out and re.match(pat, k):
                out[role] = key
    missing = [r for r in _REQUIRED if r not in out]
    if missing:
        raise SourceError('columns missing: %s' % ', '.join(missing))
    return out


def _q(col: str) -> str:
    return '[%s]' % col.replace(']', ']]')


def build_query(table: str, cols: dict) -> str:
    w = 'CAST(%s AS float)' % _q(cols['r']) if 'r' in cols else '1.0'

    def wavg(role):
        c = _q(cols[role])
        return ('SUM(%s * %s) / NULLIF(SUM(CASE WHEN %s IS NULL THEN 0 ELSE %s END), 0)'
                % (w, c, c, w))

    sel = ['%s AS mk' % _q(cols['mk']), '%s AS cn' % _q(cols['cn']),
           '%s AS ft' % _q(cols['ft']),
           ('%s AS fm' % _q(cols['fm'])) if 'fm' in cols else "'' AS fm",
           '%s AS kw' % _q(cols['kw']), 'SUM(%s) AS n' % w,
           '%s AS co2' % wavg('co2'), '%s AS kg' % wavg('kg'),
           ('%s AS wb' % wavg('wb')) if 'wb' in cols else 'NULL AS wb']
    where = ['%s > 0' % _q(cols['co2']), '%s > 0' % _q(cols['kw'])]
    if 'fm' in cols:
        where.append('%s IN (%s)' % (_q(cols['fm']), ','.join("'%s'" % m for m in _MODES)))
    where.append('LOWER(%s) IN (%s)' % (_q(cols['ft']), ','.join("'%s'" % f for f in _FUELS)))
    group = [_q(cols['mk']), _q(cols['cn']), _q(cols['ft'])]
    if 'fm' in cols:
        group.append(_q(cols['fm']))
    group.append(_q(cols['kw']))
    return ('SELECT %s FROM %s WHERE %s GROUP BY %s HAVING SUM(%s) >= %d'
            % (', '.join(sel), _tbl(table), ' AND '.join(where), ', '.join(group),
               w, MIN_REGISTRATIONS))


def fetch_table(get_json: Callable, table: str) -> list:
    sample = _sql(get_json, 'SELECT TOP 1 * FROM %s' % _tbl(table), hits=1)
    if not sample:
        raise SourceError('%s is empty' % table)
    sql = build_query(table, map_columns(sample[0]))
    out = []
    for page in range(1, MAX_PAGES + 1):
        batch = _sql(get_json, sql, page=page)
        out.extend(batch)
        if len(batch) < PAGE_SIZE:
            return out
    raise SourceError('%s: more than %d pages' % (table, MAX_PAGES))


# ── turning source rows into the local table ───────────────────────────
def _fold(text: str) -> str:
    import unicodedata
    d = unicodedata.normalize('NFKD', str(text or ''))
    return ''.join(c for c in d if not unicodedata.combining(c)).lower()


def _key(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', ' ', _fold(text)).strip()


def _clean(text) -> str:
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def _num(value, lo, hi):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v) or v < lo or v > hi:
        return None
    return v


def _fuel(ft, fm) -> Optional[str]:
    if (fm or '').upper() not in ('',) + _MODES:
        return None                     # plug-in hybrid / electric
    f = _FUELS.get(_clean(ft).lower())
    if f is None:
        return None
    if (fm or '').upper() == 'H' and not f.startswith('hybrid'):
        f = 'hybrid_' + ('diesel' if f == 'diesel' else 'petrol')
    return f


def aggregate(raw_by_year: dict) -> list:
    """Source rows (per year) → one row per make, model, fuel and power.
    Same make/model written differently collapses onto the spelling with
    the most registrations; a type seen in several years keeps its newest
    year's figures."""
    groups = {}
    for year in sorted(raw_by_year):
        for r in raw_by_year[year]:
            make, model = _clean(r.get('mk')), _clean(r.get('cn'))
            if not make or not model:
                continue
            if _key(model).startswith(_key(make) + ' '):
                model = _clean(model[len(make):]) or model
            fuel = _fuel(r.get('ft'), r.get('fm'))
            kw = _num(r.get('kw'), 20, 1200)
            co2 = _num(r.get('co2'), 20, 700)
            n = _num(r.get('n'), 0, 1e8) or 0
            if fuel is None or kw is None or co2 is None or n <= 0:
                continue
            key = (_key(make), _key(model), fuel, int(round(kw)))
            g = groups.get(key)
            if g is None or year > g['year']:
                g = groups[key] = {'year': year, 'n': 0.0, 'co2': 0.0, 'kg': 0.0, 'kgw': 0.0,
                                   'wb': 0.0, 'wbw': 0.0, 'names': {}, 'kw': kw}
            elif year < g['year']:
                continue
            g['n'] += n
            g['co2'] += co2 * n
            kg = _num(r.get('kg'), 500, 4500)
            if kg:
                g['kg'] += kg * n
                g['kgw'] += n
            wb = _num(r.get('wb'), 1500, 4500)
            if wb:
                g['wb'] += wb * n
                g['wbw'] += n
            nm = (make, model)
            g['names'][nm] = g['names'].get(nm, 0) + n
    out = []
    for (mk, md, fuel, kw), g in groups.items():
        make, model = max(g['names'].items(), key=lambda kv: kv[1])[0]
        out.append({
            'make': make, 'model': model, 'fuel': fuel, 'kw': int(round(g['kw'])),
            'kg': int(round(g['kg'] / g['kgw'])) if g['kgw'] else None,
            'wb': int(round(g['wb'] / g['wbw'])) if g['wbw'] else None,
            'co2': int(round(g['co2'] / g['n'])), 'n': int(round(g['n'])),
            'year': g['year'],
        })
    out.sort(key=lambda r: (_key(r['make']), _key(r['model']), r['fuel'], r['kw']))
    return out


# ── fallback source ────────────────────────────────────────────────────
def _unmangle(text) -> str:
    """Undo UTF-8 read as Latin-1 ("Ã©" → "é"), seen in the fallback."""
    t = _clean(text)
    if '\u00c3' in t or '\u00c2' in t:
        try:
            return t.encode('latin-1').decode('utf-8')
        except (UnicodeEncodeError, UnicodeDecodeError):
            return t
    return t


def _make_name(text) -> str:
    t = _unmangle(text)
    if re.fullmatch(r'(?:[A-Z]\.){2,}[A-Z]?\.?', t):      # dotted initials → plain
        t = t.replace('.', '')
    return t


def _fallback_model(make: str, label, model) -> str:
    """The fallback has a model label ("range 5", sometimes the make
    again) and a model code ("540"); take the label when it already holds
    the code, else the code."""
    label, model = _unmangle(label), _unmangle(model)
    if not label:
        return model
    if not model or _key(model) in _key(label) and _key(label) != _key(make):
        return label
    return model


def fallback_info(get_json: Callable) -> dict:
    """Metadata of the fallback dataset: rows and the date of its data."""
    body = get_json(fallback_url(), {})
    if not isinstance(body, dict) or not body.get('id'):
        raise SourceError('fallback: unexpected answer')
    return {'date': str(body.get('dataUpdatedAt') or body.get('updatedAt') or '')[:10],
            'count': body.get('count')}


def fetch_fallback(get_json: Callable) -> list:
    """All rows of the fallback dataset (a few thousand), only the fields
    needed, page by page."""
    out = []
    url = fallback_url() + '/lines'
    params = {'size': FALLBACK_PAGE, 'select': ','.join(_FB_FIELDS)}
    for _ in range(MAX_PAGES):
        body = get_json(url, params)
        if not isinstance(body, dict) or not isinstance(body.get('results'), list):
            raise SourceError('fallback: answer without results')
        out.extend(body['results'])
        nxt = body.get('next')
        if not nxt or not body['results']:
            return out
        url, params = nxt, {}
    raise SourceError('fallback: more than %d pages' % MAX_PAGES)


def aggregate_fallback(raw: list, year: Optional[int] = None) -> list:
    """Fallback versions → one row per make, model, fuel and power. The
    figures are the mean over the distinct versions; ``n`` counts versions
    (the fallback has no registration numbers)."""
    groups = {}
    seen = set()
    for r in raw:
        make = _make_name(r.get('Marque'))
        model = _fallback_model(make, r.get('Libellé_modèle'), r.get('Modèle'))
        if not make or not model:
            continue
        if _key(model).startswith(_key(make) + ' '):
            model = _clean(model[len(make):]) or model
        fuel = _FB_FUELS.get(_clean(r.get('Energie')).lower())
        kw = _num(r.get('Puissance_maximale'), 20, 1200)
        co2s = [v for v in (_num(r.get('CO2_vitesse_mixte_Min'), 20, 700),
                            _num(r.get('CO2_vitesse_mixte_Max'), 20, 700)) if v]
        if fuel is None or kw is None or not co2s:
            continue
        co2 = sum(co2s) / len(co2s)
        kgs = [v for v in (_num(r.get('Masse_OM_Min'), 500, 4500),
                           _num(r.get('Masse_OM_Max'), 500, 4500)) if v]
        kg = sum(kgs) / len(kgs) if kgs else None
        body = _FB_BODIES.get(_clean(r.get('Carrosserie')).lower())
        version = (_key(make), _key(model), fuel, round(kw), _key(r.get('Description_Commerciale')),
                   round(co2, 1), round(kg or 0))
        if version in seen:                    # the same version listed per option
            continue
        seen.add(version)
        key = (_key(make), _key(model), fuel, int(round(kw)))
        g = groups.setdefault(key, {'fuel': fuel, 'n': 0, 'co2': 0.0, 'kg': 0.0, 'kgn': 0, 'kw': kw,
                                    'names': {}, 'bodies': {}})
        g['n'] += 1
        g['co2'] += co2
        if kg:
            g['kg'] += kg
            g['kgn'] += 1
        g['names'][(make, model)] = g['names'].get((make, model), 0) + 1
        if body:
            g['bodies'][body] = g['bodies'].get(body, 0) + 1
    out = []
    for g in groups.values():
        make, model = max(g['names'].items(), key=lambda kv: kv[1])[0]
        out.append({
            'make': make, 'model': model, 'fuel': g['fuel'], 'kw': int(round(g['kw'])),
            'kg': int(round(g['kg'] / g['kgn'])) if g['kgn'] else None, 'wb': None,
            'co2': int(round(g['co2'] / g['n'])), 'n': g['n'], 'year': year,
            'body': max(g['bodies'].items(), key=lambda kv: kv[1])[0] if g['bodies'] else None,
        })
    out.sort(key=lambda r: (_key(r['make']), _key(r['model']), r['fuel'], r['kw']))
    return out


def validate(new_rows: list, previous: Optional[list] = None,
             min_rows: int = MIN_ROWS) -> Optional[str]:
    """None when the table may replace the old one, else the reason."""
    if len(new_rows) < min_rows:
        return 'only %d rows (need %d)' % (len(new_rows), min_rows)
    makes = {_key(r['make']) for r in new_rows}
    if len(makes) < MIN_MAKES:
        return 'only %d makes (need %d)' % (len(makes), MIN_MAKES)
    ok = sum(1 for r in new_rows
             if 50 <= (r.get('co2') or 0) <= 450 and 30 <= (r.get('kw') or 0) <= 900
             and (r.get('kg') is None or 700 <= r['kg'] <= 3800))
    if ok < MIN_PLAUSIBLE_SHARE * len(new_rows):
        return 'only %d of %d rows plausible' % (ok, len(new_rows))
    if previous and len(new_rows) < MIN_SHARE_OF_PREVIOUS * len(previous):
        return '%d rows, the current table has %d' % (len(new_rows), len(previous))
    return None


def write_table(new_rows: list, meta: dict, data_dir: Optional[str] = None) -> None:
    """Write next to the old table, read it back, keep the old one as
    backup, then swap in one step."""
    p = paths(data_dir)
    os.makedirs(p['dir'], exist_ok=True)
    tmp = p['file'] + '.tmp'
    doc = {'meta': meta, 'cols': list(COLS),
           'rows': [[r.get(c) for c in COLS] for r in new_rows]}
    with gzip.open(tmp, 'wt', encoding='utf-8') as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(',', ':'))
    back = _read_file(tmp)
    if not back or len(back['rows']) != len(new_rows):
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise SourceError('written table does not read back')
    if os.path.exists(p['file']):
        os.replace(p['file'], p['prev'])
    os.replace(tmp, p['file'])


def restore_backup(data_dir: Optional[str] = None) -> bool:
    """Swap the previous table back in (Settings button)."""
    p = paths(data_dir)
    if not os.path.exists(p['prev']) or not _read_file(p['prev']):
        return False
    if os.path.exists(p['file']):
        os.replace(p['file'], p['file'] + '.undo')
    os.replace(p['prev'], p['file'])
    if os.path.exists(p['file'] + '.undo'):
        os.replace(p['file'] + '.undo', p['prev'])
    return True


# ── the update itself ──────────────────────────────────────────────────
def _from_primary(get_json: Callable, current: Optional[dict], now: datetime) -> tuple:
    """(result, rows, meta) from the EEA; rows is None when up to date."""
    cur_meta = (current or {}).get('meta') or {}
    cur_tables = list(cur_meta.get('tables') or []) if _meta_source(cur_meta) == 'eea' else []
    names = discover_tables(get_json, hint=tuple(cur_tables))
    chosen = choose_tables(names)
    if not chosen:
        raise SourceError('no dataset found at the source')
    if current and current['rows'] and chosen == cur_tables:
        return {'result': 'up_to_date', 'tables': chosen}, None, None
    raw = {}
    for name in chosen:
        raw[_parse_table(name)[0]] = fetch_table(get_json, name)
    new_rows = aggregate(raw)
    prev = (current or {}).get('rows') if _meta_source(cur_meta) == 'eea' else None
    reason = validate(new_rows, prev)
    if reason:
        raise SourceError('check before swap failed: ' + reason)
    meta = {'tables': chosen, 'years': sorted(raw), 'source_id': 'eea',
            'built_at': now.isoformat(timespec='seconds'),
            'makes': len({_key(r['make']) for r in new_rows}),
            'source': SOURCE_NAME, 'source_link': SOURCE_LINK, 'license': LICENSE}
    return {'result': 'updated', 'tables': chosen, 'rows': len(new_rows)}, new_rows, meta


def _from_fallback(get_json: Callable, current: Optional[dict], now: datetime) -> tuple:
    """(result, rows, meta) from the fallback; rows is None when up to date."""
    info = fallback_info(get_json)
    tag = '%s@%s' % (FALLBACK_TAG, info['date'] or '?')
    cur_meta = (current or {}).get('meta') or {}
    if current and current['rows'] and cur_meta.get('tables') == [tag]:
        return {'result': 'up_to_date', 'tables': [tag], 'via': 'fallback'}, None, None
    raw = fetch_fallback(get_json)
    year = int(info['date'][:4]) if info['date'][:4].isdigit() else None
    new_rows = aggregate_fallback(raw, year)
    prev = (current or {}).get('rows') if _meta_source(cur_meta) == 'fallback' else None
    reason = validate(new_rows, prev, min_rows=FALLBACK_MIN_ROWS)
    if reason:
        raise SourceError('fallback check before swap failed: ' + reason)
    meta = {'tables': [tag], 'years': [], 'source_id': 'fallback',
            'source_date': info['date'] or None,
            'built_at': now.isoformat(timespec='seconds'),
            'makes': len({_key(r['make']) for r in new_rows}),
            'source': FALLBACK_NAME, 'source_link': FALLBACK_LINK, 'license': FALLBACK_LICENSE}
    return ({'result': 'updated', 'tables': [tag], 'rows': len(new_rows), 'via': 'fallback'},
            new_rows, meta)


def update(force: bool = False, get_json: Optional[Callable] = None,
           data_dir: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """Check the source and rebuild the table when it offers newer data.

    The EEA first. Only when it fails and there is no table yet (or only a
    fallback table) the fallback source is asked. Returns ``{'result':
    'updated'|'up_to_date'|'failed'|'disabled', ...}`` (``'via':
    'fallback'`` when the fallback answered). Never raises; a failure keeps
    the existing table.
    """
    now = now or datetime.now()
    get_json = get_json or _http_get_json
    st = _read_state(data_dir)
    if env_disabled() and not force:
        return {'result': 'disabled'}
    current = load_local(data_dir)
    on_fallback = bool(current and current['rows']
                       and _meta_source(current.get('meta')) == 'fallback')
    primary_error = None
    try:
        try:
            result, new_rows, meta = _from_primary(get_json, current, now)
        except Exception as exc:  # noqa: BLE001 - EEA down, maintenance, bad data
            primary_error = str(exc)[:300] or exc.__class__.__name__
            if not fallback_enabled() or (current and current['rows'] and not on_fallback):
                raise
            try:
                result, new_rows, meta = _from_fallback(get_json, current, now)
            except Exception as fexc:  # noqa: BLE001
                raise SourceError('%s; fallback: %s' % (
                    primary_error, str(fexc)[:200] or fexc.__class__.__name__))
        if new_rows is not None:
            write_table(new_rows, meta, data_dir)
        wait = timedelta(days=FALLBACK_RECHECK_DAYS if result.get('via') else CHECK_EVERY_DAYS)
        st.update({'checked_at': now.isoformat(timespec='seconds'), 'last_error': None,
                   'last_result': result['result'], 'primary_error': primary_error,
                   'next_check': (now + wait).isoformat(timespec='seconds')})
        _write_state(st, data_dir)
        logger.info('fuel-car catalogue: %s %s%s', result['result'], result.get('tables'),
                    ' (EEA unavailable: %s)' % primary_error if primary_error else '')
        return result
    except Exception as exc:  # noqa: BLE001 - offline, maintenance, bad data
        msg = str(exc)[:300] or exc.__class__.__name__
        st.update({'checked_at': now.isoformat(timespec='seconds'), 'last_error': msg,
                   'last_result': 'failed', 'primary_error': primary_error,
                   'next_check': (now + timedelta(hours=RETRY_AFTER_FAIL_H)).isoformat(timespec='seconds')})
        try:
            _write_state(st, data_dir)
        except OSError:
            pass
        logger.warning('fuel-car catalogue update failed, keeping the current table: %s', msg)
        return {'result': 'failed', 'error': msg}


def due(data_dir: Optional[str] = None, now: Optional[datetime] = None) -> bool:
    now = now or datetime.now()
    nxt = _read_state(data_dir).get('next_check')
    if not nxt:
        return True
    try:
        return now >= datetime.fromisoformat(nxt)
    except ValueError:
        return True


def tick(data_dir: Optional[str] = None, first: bool = False) -> Optional[dict]:
    """One look at the clock. ``first`` (the first round after the app
    started): with no table at all the date of the next check is ignored -
    a failure recorded by an older version, or before the fallback existed,
    must not leave a fresh install without suggestions for a day."""
    if not auto_enabled():
        return None
    if not due(data_dir) and not (first and not load_local(data_dir)):
        return None
    return update(data_dir=data_dir)


def start_loop(app) -> bool:
    """Background check, once per process; not under the test runner."""
    global _loop_started
    import sys
    if _loop_started or 'pytest' in sys.modules or env_disabled():
        return False
    _loop_started = True

    def _loop():
        # no table yet: fetch soon, the first-run dialog is waiting for it
        time.sleep(FIRST_DELAY_S if load_local() else FIRST_DELAY_EMPTY_S)
        first = True
        while True:
            try:
                with app.app_context():
                    tick(first=first)
                    # also a car connected later, or a table that just arrived
                    from services import ice_web
                    ice_web.auto_pick_all()
            except Exception:  # noqa: BLE001
                logger.debug('fuel-car catalogue loop', exc_info=True)
            first = False
            time.sleep(LOOP_TICK_S)

    threading.Thread(target=_loop, daemon=True, name='ice-catalog-loop').start()
    return True
