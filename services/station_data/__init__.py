# -*- coding: utf-8 -*-
"""Open charging-station data, kept locally — stage 2 of operator detection.

Sources (each an :class:`~services.station_data.base.Adapter` with name,
licence, attribution, url and ``needs_key``):

* **national registers** (``registers``): Germany (Bundesnetzagentur,
  CC BY 4.0) and France (IRVE, Licence Ouverte 2.0) — one file per country,
  fetched at most once a month and only after a charge lies in that country,
  then searched locally;
* **OpenStreetMap** (``osm``, ODbL) — worldwide, asked through Overpass for a
  whole 0.25° tile (≈ 25 km), never for the charge's position; the tile is
  kept for 90 days in ``station_cache``;
* **Open Charge Map** (``ocm``, CC BY-SA 4.0) — optional, only with an API
  key, also per tile.

:func:`lookup` answers from local data only, unless asked to fetch
synchronously (a person pressed a button). Missing tiles and register files
are fetched in the background; until then the answer is ``None`` and the
operator chain falls back to stage 1 (own charges, home, work). The switch
``station_data_enabled`` (Settings, default on) turns all of this off.
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import threading
from collections import deque
from datetime import datetime, timedelta

from . import net, ocm, osm, registers
from .base import FAR_DC_M, MATCH_M, best_match
from .tiles import in_tile, tile_key, tiles_around

logger = logging.getLogger(__name__)

TILE_MAX_AGE = timedelta(days=90)
REGISTER_MAX_AGE = timedelta(days=30)
RETRY_AFTER = timedelta(days=1)
CONFIG_KEY = 'station_data_enabled'

# Order of the search: official registers first, then OpenStreetMap, then OCM.
ADAPTERS = registers.ALL + (osm.ADAPTER, ocm.ADAPTER)
# Run background jobs inline (tests).
RUN_INLINE = False

_JOBS: set[str] = set()
_JOBS_LOCK = threading.Lock()
_QUEUE: deque = deque()
_WORKER: threading.Thread | None = None
# Tiles cut from a register file, kept in memory: (source, tile, file date).
_REG_TILES: dict = {}
_REG_TILES_MAX = 64


# ── settings ────────────────────────────────────────────────────────────
def enabled() -> bool:
    from models.database import AppConfig
    try:
        return (AppConfig.get(CONFIG_KEY, 'true') or 'true') != 'false'
    except Exception:
        return False


def _ocm_key() -> str:
    from models.database import AppConfig
    try:
        return (AppConfig.get('ocm_api_key', '') or '').strip()
    except Exception:
        return ''


def active(adapter) -> bool:
    if not adapter.ready:
        return False
    if adapter.key == 'ocm':
        return bool(_ocm_key())
    return not adapter.needs_key


def attribution() -> list[dict]:
    """Sources in use, for the notice on the page (name, licence, links)."""
    out = []
    for a in ADAPTERS:
        if a.ready and (a.key != 'ocm' or _ocm_key()):
            out.append({'key': a.key, 'name': a.name, 'licence': a.licence,
                        'licence_url': a.licence_url, 'attribution': a.attribution,
                        'url': a.url})
    return out


# ── local store ─────────────────────────────────────────────────────────
def _row(source: str, key: str):
    from models.database import StationCache
    return StationCache.query.filter_by(source=source, tile_key=key).first()


def _put(source: str, key: str, points, status: str = 'ok', when: datetime | None = None):
    from models.database import StationCache, db
    row = _row(source, key)
    if row is None:
        row = StationCache(source=source, tile_key=key)
        db.session.add(row)
    row.fetched_at = when or datetime.now()
    row.status = status if points or status != 'ok' else 'empty'
    row.count = len(points or ())
    row.stations_json = json.dumps(points or [], separators=(',', ':'), ensure_ascii=False)
    db.session.commit()
    return row


def _points(row) -> list:
    if row is None or row.status not in ('ok', 'empty') or not row.stations_json:
        return []
    try:
        return json.loads(row.stations_json)
    except ValueError:
        return []


def _data_dir() -> str:
    from config import DATA_DIR
    path = os.path.join(DATA_DIR, 'station_data')
    os.makedirs(path, exist_ok=True)
    return path


def _slug(adapter) -> str:
    return adapter.key.replace(':', '-')


def _meta_path(adapter) -> str:
    return os.path.join(_data_dir(), _slug(adapter) + '.json')


def _file_path(adapter) -> str:
    return os.path.join(_data_dir(), _slug(adapter) + '.jsonl.gz')


def _meta(adapter) -> dict:
    try:
        with open(_meta_path(adapter), encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _write_meta(adapter, **values) -> None:
    meta = _meta(adapter)
    meta.update(values)
    tmp = _meta_path(adapter) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, _meta_path(adapter))


def _ts(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


# ── background jobs ─────────────────────────────────────────────────────
def _spawn(job: str, fn, *args) -> None:
    """Queue ``fn`` for the one background worker (own app context, one job
    after the other — a heal over many old charges must not open a request
    burst). A job already queued or running is not added twice."""
    if not net.available():
        return
    try:
        from flask import current_app
        app = current_app._get_current_object()
    except RuntimeError:
        return
    with _JOBS_LOCK:
        if job in _JOBS:
            return
        _JOBS.add(job)
        _QUEUE.append((job, app, fn, args))
        if RUN_INLINE:
            start = False
        else:
            global _WORKER
            start = _WORKER is None or not _WORKER.is_alive()
            if start:
                _WORKER = _new_worker()
    if RUN_INLINE:
        _work()
    elif start:
        _WORKER.start()


def _new_worker() -> threading.Thread:
    return threading.Thread(target=_work, daemon=True, name='station-data')


def _work() -> None:
    while True:
        with _JOBS_LOCK:
            if not _QUEUE:
                return
            job, app, fn, args = _QUEUE.popleft()
        try:
            with app.app_context():
                fn(*args)
        except Exception:
            logger.warning('station data job %s failed', job, exc_info=True)
        finally:
            with _JOBS_LOCK:
                _JOBS.discard(job)


# ── tiles (OpenStreetMap, Open Charge Map) ──────────────────────────────
def fetch_tile(adapter, key: str) -> list:
    """Ask the source for one whole tile and keep it. On failure an error row
    throttles the next attempt to once a day."""
    try:
        if adapter.key == 'osm':
            pts = osm.fetch_tile(key)
        elif adapter.key == 'ocm':
            pts = ocm.fetch_tile(key, _ocm_key())
        else:
            raise ValueError(adapter.key)
    except Exception as e:
        logger.info('station tile %s from %s not fetched: %s', key, adapter.key,
                    type(e).__name__)
        _put(adapter.key, key, [], status='error')
        return []
    _put(adapter.key, key, pts)
    logger.info('station tile %s from %s: %d stations', key, adapter.key, len(pts))
    return pts


def _tile_points(adapter, keys, fetch: str) -> list:
    now = datetime.now()
    pts = []
    for key in keys:
        row = _row(adapter.key, key)
        stale = (row is None
                 or (row.status == 'error' and now - row.fetched_at > RETRY_AFTER)
                 or (row.status != 'error' and now - row.fetched_at > TILE_MAX_AGE))
        if stale and fetch == 'sync' and net.available():
            _release_read()
            pts.extend(fetch_tile(adapter, key))
            continue
        if stale and fetch == 'async':
            _spawn(f'{adapter.key}:{key}', fetch_tile, adapter, key)
        pts.extend(_points(row))
    return pts


def _release_read() -> None:
    """Before a network call: end a clean read transaction so no session waits
    on the network (the "session clean before network" rule)."""
    try:
        from models.database import db
        s = db.session
        if not (s.new or s.dirty or s.deleted):
            s.rollback()
    except Exception:
        pass


# ── national registers ──────────────────────────────────────────────────
def refresh_register(adapter) -> int:
    """Download the national file and fold it into one compact local file
    (one station per line, sorted by latitude). Tiles cut from the previous
    file are keyed by its date and no longer used. Returns station count."""
    _write_meta(adapter, last_attempt=datetime.now().isoformat(timespec='seconds'))
    raw = os.path.join(_data_dir(), _slug(adapter) + '.download')
    try:
        url = registers.file_url(adapter)
        net.fetch(url, dest=raw, timeout=600)
        pts = registers.parse(adapter, raw)
        if not pts:
            raise ValueError('file holds no stations')
        tmp = _file_path(adapter) + '.tmp'
        with gzip.open(tmp, 'wt', encoding='utf-8') as fh:
            for p in sorted(pts, key=lambda p: (p['lat'], p['lon'])):
                fh.write(json.dumps(p, separators=(',', ':'), ensure_ascii=False) + '\n')
        os.replace(tmp, _file_path(adapter))
    except Exception as e:
        logger.info('register %s not refreshed: %s', adapter.key, type(e).__name__)
        _write_meta(adapter, last_error=type(e).__name__)
        return 0
    finally:
        try:
            os.remove(raw)
        except OSError:
            pass
    _write_meta(adapter, fetched_at=datetime.now().isoformat(timespec='seconds'),
                source_url=url, stations=len(pts), last_error=None)
    logger.info('register %s refreshed: %d stations', adapter.key, len(pts))
    return len(pts)


def _extract(adapter, key: str, when: datetime) -> list:
    """Stations of one tile from the local register file. Kept in memory
    only: a lookup never writes to the database (it runs inside other
    work's open session, e.g. a heal over old charges)."""
    ck = (adapter.key, key, when)
    if ck in _REG_TILES:
        return _REG_TILES[ck]
    pts = []
    try:
        with gzip.open(_file_path(adapter), 'rt', encoding='utf-8') as fh:
            for line in fh:
                p = json.loads(line)
                if in_tile(key, p['lat'], p['lon']):
                    pts.append(p)
    except (OSError, ValueError):
        return []
    if len(_REG_TILES) >= _REG_TILES_MAX:
        _REG_TILES.pop(next(iter(_REG_TILES)))
    _REG_TILES[ck] = pts
    return pts


def _country_points(adapter, lat, lon, keys, fetch: str) -> list:
    meta = _meta(adapter)
    got = _ts(meta.get('fetched_at'))
    tried = _ts(meta.get('last_attempt'))
    now = datetime.now()
    if fetch != 'never' and (got is None or now - got > REGISTER_MAX_AGE) \
            and (tried is None or now - tried > RETRY_AFTER):
        _spawn(adapter.key, refresh_register, adapter)
        got = _ts(_meta(adapter).get('fetched_at'))     # done already when run inline
    if got is None or not os.path.exists(_file_path(adapter)):
        return []
    pts = []
    for key in keys:
        pts.extend(_extract(adapter, key, got))
    return pts


# ── the lookup ──────────────────────────────────────────────────────────
def lookup(lat, lon, kind=None, *, fetch: str = 'async', power_kw=None, used=None):
    """The charging station the car stood at, from open data.

    ``fetch``: ``async`` (default) answers from local data and fetches what
    is missing in the background; ``sync`` fetches missing tiles right away
    (a person is waiting for the answer); ``never`` stays local.

    Returns ``{'operator', 'name', 'distance_m', 'power_kw', 'station_kind',
    'confidence', 'source', 'price', 'candidates'}`` for the nearest station
    with an operator within 50 m (:func:`~.base.best_match`; ``power_kw`` and
    ``used`` go there), or ``None``."""
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    if not enabled():
        return None
    keys = tiles_around(lat, lon, (FAR_DC_M if kind == 'DC' else MATCH_M) + 20)
    for adapter in ADAPTERS:
        if not active(adapter) or not adapter.covers(lat, lon):
            continue
        try:
            if adapter.mode == 'country':
                pts = _country_points(adapter, lat, lon, keys, fetch)
            else:
                pts = _tile_points(adapter, keys, fetch)
        except Exception:
            logger.warning('station source %s failed', adapter.key, exc_info=True)
            continue
        hit = best_match(pts, lat, lon, kind, power_kw=power_kw, used=used)
        if hit:
            hit['source'] = adapter.key
            return hit
    return None


def none_nearby(lat, lon, metres: float = 120.0):
    """True: the data of this area is here and names no station within
    ``metres``; False: there is one; None: nobody knows (switched off, not
    fetched yet). Local data only."""
    from .base import haversine_m
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not enabled():
        return None
    known = False
    keys = tiles_around(lat, lon, metres + 20)
    for adapter in ADAPTERS:
        if not active(adapter) or not adapter.covers(lat, lon):
            continue
        if adapter.mode == 'country':
            pts = _country_points(adapter, lat, lon, keys, 'never')
            here = bool(pts)
        else:
            rows = [_row(adapter.key, k) for k in keys]
            here = all(r is not None and r.status in ('ok', 'empty') for r in rows)
            pts = [p for r in rows for p in _points(r)]
        known = known or here
        if any(haversine_m(lat, lon, p['lat'], p['lon']) <= metres for p in pts):
            return False
    return True if known else None


def status() -> dict:
    """Counts for the settings page: tiles kept per source, register files."""
    from models.database import StationCache, db
    out = {'tiles': {}, 'registers': {}}
    try:
        for source, n in (db.session.query(StationCache.source, db.func.count(StationCache.id))
                          .group_by(StationCache.source).all()):
            out['tiles'][source] = n
    except Exception:
        pass
    for a in registers.ALL:
        if a.ready:
            m = _meta(a)
            if m.get('fetched_at'):
                out['registers'][a.key] = {'fetched_at': m['fetched_at'],
                                           'stations': m.get('stations')}
    return out


__all__ = ['ADAPTERS', 'attribution', 'enabled', 'lookup', 'none_nearby', 'refresh_register',
           'fetch_tile', 'status', 'tile_key']
