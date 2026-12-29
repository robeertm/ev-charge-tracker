"""Country and region of a charge, worked out on this machine.

``region_of(charge)`` answers ``(country, region, how)``: ``country`` is an
ISO 3166-1 alpha-2 code ("DE"), ``region`` the first-level subdivision as an
ISO 3166-2 code ("DE-SN") or None, ``how`` says where the answer came from.
No coordinate ever leaves the machine: the only network traffic of this module
is the download of one public border file, the same request for every install.

Order of the sources (first answer wins):

  a. ``geocode``   - a Nominatim answer that is already in ``geocode_cache``
                     (``address.country_code``, ``ISO3166-2-lvl4``/``lvl6``).
                     Costs no new request: the cache is only read here.
  b. ``borders``   - point in polygon against a local border file: Natural
                     Earth Admin-1 (public domain), simplified to about 1 km
                     and kept in the data folder like the fuel-car table in
                     ``ice_catalog`` - fetched at runtime, checked before the
                     swap, never part of the image. Fallback: Natural Earth
                     Admin-0 110m, countries only (``borders_country``).
                     ``borders_near`` = the point lies just off a polygon
                     (a quay, a coast, a simplified border).
  c. ``home``      - the charge is marked as private/work charging (wallbox
                     measurement, "home"/"work" place, the translated names)
                     and there is no coordinate: the home region.
  d. ``default``   - no coordinate, no label: the home country/region from
                     Settings (suggested from the browser language and the
                     currency, never stored without the user saving it).

The result for a coordinate is cached per rounded coordinate (4 decimals, the
key of ``GeocodeCache``). ``country_of_point`` / ``region_of_point`` are the
same lookup without a charge - for everything that only needs "country from
coordinate" (charging-station files per country), so it exists once.

Border file: ``geo_borders.json.gz`` in the data folder, state in
``geo_borders.state.json``. Switch ``geo_borders_auto`` in Settings and
``EV_GEO_BORDERS=off`` in the environment; ``EV_GEO_BORDERS_URL`` /
``EV_GEO_BORDERS_COUNTRIES_URL`` point the download at a mirror.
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
import urllib.request
from datetime import datetime, timedelta
from typing import Callable, Optional

logger = logging.getLogger(__name__)

SOURCE_NAME = 'Natural Earth - Admin-1 states and provinces, Admin-0 countries'
SOURCE_LINK = 'https://www.naturalearthdata.com/'
LICENSE = 'Public domain'
_NE = 'https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/'
ADM1_URL = _NE + 'ne_10m_admin_1_states_provinces.geojson'
ADM0_URL = _NE + 'ne_110m_admin_0_countries.geojson'

FILE_NAME = 'geo_borders.json.gz'
PREV_NAME = 'geo_borders.prev.json.gz'
STATE_NAME = 'geo_borders.state.json'

TOLERANCE_DEG = 0.01         # Douglas-Peucker, about 1 km
NEAR_DEG = 0.08              # "just off a polygon": about 9 km
MAX_DOWNLOAD = 96 * 1024 * 1024
CHECK_EVERY_DAYS = 90
FALLBACK_RECHECK_DAYS = 7
RETRY_AFTER_FAIL_H = 24
LOOP_TICK_S = 6 * 3600
FIRST_DELAY_S = 120
CACHE_MAX = 20000

# Validation before the swap (module constants so tests can size them).
MIN_FEATURES = {'adm1': 2000, 'adm0': 150}
MIN_COUNTRIES = {'adm1': 150, 'adm0': 150}
MIN_SHARE_OF_PREVIOUS = 0.6
# well-known spots a usable file must place (lat, lon, country)
CHECK_POINTS = ((52.52, 13.405, 'DE'), (48.857, 2.352, 'FR'),
                (40.713, -74.006, 'US'), (-33.87, 151.21, 'AU'))

_REGION_RE = re.compile(r'^[A-Z]{2}-[A-Z0-9]{1,3}$')
_CC_RE = re.compile(r'^[A-Z]{2}$')

_lock = threading.Lock()
_doc_cache: dict = {'key': None, 'doc': None}
_point_cache: dict = {}
_loop_started = False
_fetching = False


class SourceError(Exception):
    """The source answered something unusable."""


# ── paths and state ─────────────────────────────────────────────────────
def _data_dir() -> str:
    try:
        import config as _config
        return (getattr(_config, 'DATA_DIR', None)
                or getattr(_config.Config, 'DATA_DIR', None)
                or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data'))
    except Exception:  # pragma: no cover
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
    return (os.environ.get('EV_GEO_BORDERS') or '').strip().lower() in ('off', '0', 'false', 'no')


def auto_enabled() -> bool:
    if env_disabled():
        return False
    try:
        from models.database import AppConfig
        return (AppConfig.get('geo_borders_auto', 'true') or 'true') != 'false'
    except Exception:
        return True


def _adm1_url() -> str:
    return (os.environ.get('EV_GEO_BORDERS_URL') or ADM1_URL).strip()


def _adm0_url() -> str:
    return (os.environ.get('EV_GEO_BORDERS_COUNTRIES_URL') or ADM0_URL).strip()


# ── geometry ────────────────────────────────────────────────────────────
def _simplify(pts: list, tol: float) -> list:
    """Douglas-Peucker on a list of (x, y); iterative, ends are kept."""
    n = len(pts)
    if n < 3:
        return list(pts)
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    tol2 = tol * tol
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        len2 = dx * dx + dy * dy
        best, idx = -1.0, -1
        for i in range(a + 1, b):
            px, py = pts[i]
            if len2 == 0:
                d2 = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / len2
                t = 0.0 if t < 0 else (1.0 if t > 1 else t)
                d2 = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2
            if d2 > best:
                best, idx = d2, i
        if best > tol2:
            keep[idx] = True
            stack.append((a, idx))
            stack.append((idx, b))
    return [p for p, k in zip(pts, keep) if k]


def _ring_area(pts) -> float:
    s = 0.0
    for i in range(len(pts) - 1):
        s += pts[i][0] * pts[i + 1][1] - pts[i + 1][0] * pts[i][1]
    return abs(s) / 2.0


def _flat(pts) -> list:
    out = []
    for x, y in pts:
        out.append(round(x, 3))
        out.append(round(y, 3))
    return out


def _polys_of(geometry: dict) -> list:
    if not isinstance(geometry, dict):
        return []
    t = geometry.get('type')
    c = geometry.get('coordinates') or []
    if t == 'Polygon':
        return [c]
    if t == 'MultiPolygon':
        return list(c)
    return []


def simplify_geometry(geometry: dict, tol: float = TOLERANCE_DEG):
    """-> (polys, bbox). polys = [[ring, hole, ...], ...], a ring a flat list
    [x0, y0, x1, y1, ...] (closed). Tiny parts that collapse are dropped; a
    feature that would vanish completely keeps its bounding box."""
    out = []
    w = s = 1e9
    e = n = -1e9
    for poly in _polys_of(geometry):
        rings = []
        for k, ring in enumerate(poly):
            pts = [(float(p[0]), float(p[1])) for p in ring if len(p) >= 2]
            if len(pts) < 4:
                if k == 0:
                    break
                continue
            if k == 0:
                for x, y in pts:
                    w, e = min(w, x), max(e, x)
                    s, n = min(s, y), max(n, y)
            sp = _simplify(pts, tol)
            if len(sp) >= 4 and _ring_area(sp) > 0:
                rings.append(_flat(sp))
            elif k == 0:
                break          # the outer ring collapsed: no part, no holes
        if rings:
            out.append(rings)
    if w > e:
        return [], None
    if not out:
        out = [[_flat([(w, s), (e, s), (e, n), (w, n), (w, s)])]]
    return out, [round(w, 3), round(s, 3), round(e, 3), round(n, 3)]


def _in_ring(x: float, y: float, flat: list) -> bool:
    inside = False
    n = len(flat) // 2
    j = n - 1
    for i in range(n):
        xi, yi = flat[2 * i], flat[2 * i + 1]
        xj, yj = flat[2 * j], flat[2 * j + 1]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _in_poly(x: float, y: float, poly: list) -> bool:
    if not poly or not _in_ring(x, y, poly[0]):
        return False
    return not any(_in_ring(x, y, h) for h in poly[1:])


def _dist_ring(x: float, y: float, flat: list) -> float:
    """Smallest distance (degrees, longitude scaled by cos(lat)) to the ring."""
    k = math.cos(math.radians(y))
    best = 1e9
    n = len(flat) // 2
    for i in range(n - 1):
        ax, ay = flat[2 * i] * k, flat[2 * i + 1]
        bx, by = flat[2 * i + 2] * k, flat[2 * i + 3]
        px, py = x * k, y
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
        d = math.hypot(px - ax - t * dx, py - ay - t * dy)
        if d < best:
            best = d
    return best


# ── reading the source ──────────────────────────────────────────────────
def _iter_features(text: str):
    """Features of a GeoJSON text one by one - the 40 MB Admin-1 file is not
    turned into Python objects all at once."""
    i = text.find('"features"')
    if i < 0:
        raise SourceError('no feature list')
    i = text.find('[', i)
    if i < 0:
        raise SourceError('no feature list')
    dec = json.JSONDecoder()
    i += 1
    ln = len(text)
    while i < ln:
        while i < ln and text[i] in ' \r\n\t,':
            i += 1
        if i >= ln or text[i] == ']':
            return
        obj, i = dec.raw_decode(text, i)
        if isinstance(obj, dict):
            yield obj


def _cc(value) -> Optional[str]:
    v = str(value or '').strip().upper()
    return v if _CC_RE.match(v) else None


def _adm1_row(props: dict) -> Optional[tuple]:
    cc = _cc(props.get('iso_a2'))
    if not cc:
        a3 = str(props.get('adm0_a3') or '')
        cc = _A3_FIX.get(a3)
    if not cc:
        return None
    code = str(props.get('iso_3166_2') or '').strip().upper()
    if not _REGION_RE.match(code) or not code.startswith(cc + '-'):
        postal = re.sub(r'[^A-Z0-9]', '', str(props.get('postal') or '').upper())
        code = '%s-%s' % (cc, postal) if 1 <= len(postal) <= 3 else ''
    name = str(props.get('name') or props.get('name_en') or '').strip()
    return cc, code, name


# a few countries Natural Earth marks "-99" in the plain ISO field
_A3_FIX = {'FRA': 'FR', 'NOR': 'NO', 'XKX': 'XK', 'KOS': 'XK'}


def _adm0_row(props: dict) -> Optional[tuple]:
    cc = _cc(props.get('ISO_A2_EH')) or _cc(props.get('ISO_A2'))
    if not cc:
        cc = _A3_FIX.get(str(props.get('ADM0_A3') or ''))
    if not cc:
        return None
    return cc, '', str(props.get('NAME_EN') or props.get('NAME') or '').strip()


def build(text: str, layer: str, tol: float = TOLERANCE_DEG) -> dict:
    """The compact border document from a GeoJSON text."""
    row_of = _adm1_row if layer == 'adm1' else _adm0_row
    feats = []
    for f in _iter_features(text):
        row = row_of(f.get('properties') or {})
        if not row:
            continue
        polys, bbox = simplify_geometry(f.get('geometry'), tol)
        if polys and bbox:
            feats.append([row[0], row[1], row[2], bbox, polys])
    return {'meta': {'layer': layer, 'tolerance': tol, 'features': len(feats),
                     'countries': len({f[0] for f in feats}),
                     'source': SOURCE_NAME, 'license': LICENSE,
                     'built': datetime.now().isoformat(timespec='seconds')},
            'features': feats}


def validate(doc: dict, previous: Optional[dict] = None) -> None:
    """Raise SourceError unless the document may replace what is there."""
    meta = (doc or {}).get('meta') or {}
    layer = meta.get('layer')
    feats = (doc or {}).get('features') or []
    if layer not in MIN_FEATURES:
        raise SourceError('unknown layer')
    if len(feats) < MIN_FEATURES[layer]:
        raise SourceError('only %d features' % len(feats))
    if len({f[0] for f in feats}) < MIN_COUNTRIES[layer]:
        raise SourceError('too few countries')
    ok = 0
    for lat, lon, cc in CHECK_POINTS:
        hit = _lookup_in(doc, lat, lon)
        if hit and hit[0] == cc:
            ok += 1
    if ok < len(CHECK_POINTS) - 1:
        raise SourceError('well-known places not found (%d of %d)' % (ok, len(CHECK_POINTS)))
    if previous and (previous.get('meta') or {}).get('layer') == layer:
        old = len(previous.get('features') or [])
        if old and len(feats) < old * MIN_SHARE_OF_PREVIOUS:
            raise SourceError('far smaller than the table it replaces')


# ── file and lookup ─────────────────────────────────────────────────────
def _read_file(path: str) -> Optional[dict]:
    try:
        with gzip.open(path, 'rt', encoding='utf-8') as fh:
            doc = json.load(fh)
        if isinstance(doc, dict) and isinstance(doc.get('features'), list):
            return doc
    except (OSError, ValueError, EOFError):
        pass
    return None


def load(data_dir: Optional[str] = None) -> Optional[dict]:
    """The local border document (cached until the file changes)."""
    p = paths(data_dir)['file']
    try:
        st = os.stat(p)
    except OSError:
        return None
    key = (p, st.st_mtime_ns, st.st_size)
    with _lock:
        if _doc_cache['key'] == key:
            return _doc_cache['doc']
    doc = _read_file(p)
    with _lock:
        _doc_cache['key'] = key
        _doc_cache['doc'] = doc
        _point_cache.clear()
    return doc


def write_table(doc: dict, data_dir: Optional[str] = None) -> None:
    p = paths(data_dir)
    os.makedirs(p['dir'], exist_ok=True)
    tmp = p['file'] + '.tmp'
    with gzip.open(tmp, 'wt', encoding='utf-8', compresslevel=6) as fh:
        json.dump(doc, fh, separators=(',', ':'), ensure_ascii=False)
    if os.path.exists(p['file']):
        try:
            os.replace(p['file'], p['prev'])
        except OSError:
            pass
    os.replace(tmp, p['file'])


def _lookup_in(doc: dict, lat: float, lon: float) -> Optional[tuple]:
    """(country, region code, name, how) or None. how: 'borders',
    'borders_country' (country-only file) or 'borders_near'."""
    feats = doc.get('features') or []
    layer = (doc.get('meta') or {}).get('layer')
    x, y = float(lon), float(lat)
    for cc, code, name, bb, polys in feats:
        if bb[0] <= x <= bb[2] and bb[1] <= y <= bb[3]:
            for poly in polys:
                if _in_poly(x, y, poly):
                    return (cc, code or None, name or None,
                            'borders' if layer == 'adm1' else 'borders_country')
    best = None
    for cc, code, name, bb, polys in feats:
        if (bb[0] - NEAR_DEG <= x <= bb[2] + NEAR_DEG
                and bb[1] - NEAR_DEG <= y <= bb[3] + NEAR_DEG):
            for poly in polys:
                d = _dist_ring(x, y, poly[0])
                if d <= NEAR_DEG and (best is None or d < best[0]):
                    best = (d, cc, code, name)
    if best:
        return (best[1], best[2] or None, best[3] or None, 'borders_near')
    return None


def _key(value: float) -> str:
    return f'{value:.4f}'


def _valid(lat, lon) -> bool:
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(la) and math.isfinite(lo)):
        return False
    if abs(la) > 90 or abs(lo) > 180:
        return False
    return not (la == 0 and lo == 0)


# ── stage a: the geocode cache (read only) ─────────────────────────────
def from_geocode_cache(lat: float, lon: float) -> Optional[tuple]:
    """(country, region) from a Nominatim answer already stored; None when
    there is none or it names no country. Never asks Nominatim."""
    try:
        from models.database import GeocodeCache
        row = GeocodeCache.query.filter_by(lat_key=_key(lat), lon_key=_key(lon)).first()
    except Exception:
        logger.debug('geocode cache read failed', exc_info=True)
        return None
    if not row or not row.raw_json:
        return None
    try:
        addr = (json.loads(row.raw_json) or {}).get('address') or {}
    except ValueError:
        return None
    if not isinstance(addr, dict):
        return None
    cc = _cc(addr.get('country_code'))
    if not cc:
        return None
    region = None
    for k in ('ISO3166-2-lvl4', 'ISO3166-2-lvl6', 'ISO3166-2-lvl3', 'ISO3166-2-lvl5'):
        v = str(addr.get(k) or '').strip().upper()
        if _REGION_RE.match(v) and v.startswith(cc + '-'):
            region = v
            break
    return cc, region


# ── the lookup by coordinate ───────────────────────────────────────────
def locate(lat, lon, *, data_dir: Optional[str] = None, use_geocode: bool = True) -> Optional[tuple]:
    """(country, region, how) for a coordinate, or None. a, then b."""
    if not _valid(lat, lon):
        return None
    k = (_key(float(lat)), _key(float(lon)), use_geocode, data_dir)
    with _lock:
        hit = _point_cache.get(k)
    if hit is not None:
        return hit or None
    res = None
    if use_geocode:
        g = from_geocode_cache(float(lat), float(lon))
        if g:
            res = (g[0], g[1], 'geocode')
    doc = load(data_dir)
    b = _lookup_in(doc, float(lat), float(lon)) if doc else None
    if b and res is None:
        res = (b[0], b[1], b[3])
    elif b and b[0] == res[0] and b[1] and b[1] != res[1]:
        # Nominatim and Natural Earth cut regions differently (a French
        # "region" against a department); one coordinate must always give
        # the same code, so the local file's code wins when it is there.
        res = (res[0], b[1], 'geocode+borders')
    if res is None and doc is None:
        _ensure_async()
        return None
    if res is None:
        with _lock:
            if len(_point_cache) >= CACHE_MAX:
                _point_cache.clear()
            _point_cache[k] = False
        return None
    with _lock:
        if len(_point_cache) >= CACHE_MAX:
            _point_cache.clear()
        _point_cache[k] = res
    return res


def country_of_point(lat, lon, **kw) -> Optional[str]:
    """ISO country code of a coordinate - the one place that answers this."""
    r = locate(lat, lon, **kw)
    return r[0] if r else None


def region_of_point(lat, lon, **kw) -> Optional[tuple]:
    r = locate(lat, lon, **kw)
    return (r[0], r[1]) if r else None


# ── the home region (stages c and d) ───────────────────────────────────
def get_home() -> tuple:
    """(country, region) saved in Settings; (None, None) when not set."""
    try:
        from models.database import AppConfig
        cc = _cc(AppConfig.get('home_country'))
        reg = str(AppConfig.get('home_region') or '').strip().upper()
    except Exception:
        return None, None
    if not cc:
        return None, None
    return cc, (reg if _REGION_RE.match(reg) and reg.startswith(cc + '-') else None)


def set_home(country: str, region: str = '') -> tuple:
    """Save the home country/region. An empty country clears both. Returns
    what was stored; raises ValueError on a malformed code."""
    from models.database import AppConfig
    cc = str(country or '').strip().upper()
    reg = str(region or '').strip().upper()
    if not cc:
        AppConfig.set('home_country', '')
        AppConfig.set('home_region', '')
        return None, None
    if not _CC_RE.match(cc):
        raise ValueError('country')
    if reg and not (_REGION_RE.match(reg) and reg.startswith(cc + '-')):
        raise ValueError('region')
    AppConfig.set('home_country', cc)
    AppConfig.set('home_region', reg)
    return cc, (reg or None)


def suggest_home(accept_languages=None, currency: Optional[str] = None) -> Optional[str]:
    """A country to suggest as home: the browser language's country, else
    the one country that uses the currency. Never saved by itself."""
    from services import units
    cc = units.country_of(accept_languages)
    if cc:
        return cc
    cur = (currency or '').upper()
    if cur and cur != 'EUR':
        matches = [c for c, v in units.COUNTRY_CURRENCY.items() if v == cur]
        if len(matches) == 1:
            return matches[0]
    return None


_HOME_SOURCES = ('home', 'work', 'wallbox')


def place_words(kind=None) -> set:
    """The names of the "home" / "work" place (``kind`` None: of both) in
    every app language."""
    if kind in _words_cache:
        return _words_cache[kind]
    keys = {'home': ('set.op_home_private',), 'work': ('set.op_work',)}.get(
        kind, ('set.op_home_private', 'set.op_work'))
    words = set()
    try:
        tr_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              'translations')
        for fn in os.listdir(tr_dir):
            if not fn.endswith('.json'):
                continue
            with open(os.path.join(tr_dir, fn), encoding='utf-8') as fh:
                d = json.load(fh)
            for k in keys:
                if d.get(k):
                    words.add(str(d[k]).strip().lower())
    except Exception:
        logger.debug('label words unavailable', exc_info=True)
    _words_cache[kind] = words
    return words


_words_cache: dict = {}


def is_private_place(charge) -> bool:
    """A charge at home or at work: a wallbox measurement, a "home"/"work"
    source of the provider, or the translated name of those places."""
    if getattr(charge, 'wallbox_charge_id', None):
        return True
    if (getattr(charge, 'operator_source', None) or '') in _HOME_SOURCES:
        return True
    words = place_words()
    for field in ('operator', 'location_name'):
        v = (getattr(charge, field, None) or '').strip().lower()
        if v and v in words:
            return True
    return False


# ── the answer for a charge ─────────────────────────────────────────────
def region_of(charge, *, data_dir: Optional[str] = None) -> tuple:
    """(country, region, how) for a charge; (None, None, 'unknown') when
    nothing says where it was."""
    lat = getattr(charge, 'location_lat', None)
    lon = getattr(charge, 'location_lon', None)
    if _valid(lat, lon):
        hit = locate(lat, lon, data_dir=data_dir)
        if hit:
            return hit
    cc, reg = get_home()
    if cc and is_private_place(charge):
        return cc, reg, 'home'
    if cc:
        return cc, reg, 'default'
    return None, None, 'unknown'


# ── fetching the border file ───────────────────────────────────────────
def _http_get_text(url: str, timeout: float = 120.0) -> str:
    if not url.lower().startswith('https://'):
        raise SourceError('only https sources')
    req = urllib.request.Request(url, headers={'User-Agent': 'EV-Charge-Tracker (self-hosted)'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(MAX_DOWNLOAD + 1)
    if len(body) > MAX_DOWNLOAD:
        raise SourceError('answer larger than %d MB' % (MAX_DOWNLOAD // 1048576))
    return body.decode('utf-8')


def status(data_dir: Optional[str] = None) -> dict:
    doc = load(data_dir)
    meta = (doc or {}).get('meta') or {}
    st = _read_state(data_dir)
    return {'ready': bool(doc), 'layer': meta.get('layer'), 'features': meta.get('features'),
            'countries': meta.get('countries'), 'built': meta.get('built'),
            'source': SOURCE_NAME, 'link': SOURCE_LINK, 'license': LICENSE,
            'auto': auto_enabled(), 'last_error': st.get('last_error'),
            'next_check': st.get('next_check')}


def update(force: bool = False, fetch: Optional[Callable] = None,
           data_dir: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """Fetch and swap in the border file. Admin-1 first; only when that fails
    and there is no Admin-1 table yet, the countries-only file. Never raises;
    a failure keeps what is there."""
    now = now or datetime.now()
    fetch = fetch or _http_get_text
    st = _read_state(data_dir)
    if env_disabled() and not force:
        return {'result': 'disabled'}
    current = load(data_dir)
    cur_layer = ((current or {}).get('meta') or {}).get('layer')
    err1 = None
    try:
        try:
            doc = build(fetch(_adm1_url()), 'adm1')
            validate(doc, current)
        except Exception as exc:  # noqa: BLE001
            err1 = str(exc)[:300] or exc.__class__.__name__
            if cur_layer == 'adm1':
                raise
            doc = build(fetch(_adm0_url()), 'adm0')
            validate(doc, current)
        write_table(doc, data_dir)
        wait = timedelta(days=FALLBACK_RECHECK_DAYS if doc['meta']['layer'] == 'adm0'
                         else CHECK_EVERY_DAYS)
        st.update({'checked_at': now.isoformat(timespec='seconds'), 'last_error': None,
                   'primary_error': err1, 'last_result': 'updated',
                   'next_check': (now + wait).isoformat(timespec='seconds')})
        _write_state(st, data_dir)
        logger.info('border file: %s, %d features', doc['meta']['layer'], doc['meta']['features'])
        return {'result': 'updated', 'layer': doc['meta']['layer'],
                'features': doc['meta']['features']}
    except Exception as exc:  # noqa: BLE001 - offline, bad data
        msg = str(exc)[:300] or exc.__class__.__name__
        st.update({'checked_at': now.isoformat(timespec='seconds'), 'last_error': msg,
                   'primary_error': err1, 'last_result': 'failed',
                   'next_check': (now + timedelta(hours=RETRY_AFTER_FAIL_H)).isoformat(timespec='seconds')})
        try:
            _write_state(st, data_dir)
        except OSError:
            pass
        logger.warning('border file update failed, keeping the current one: %s', msg)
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


def tick(data_dir: Optional[str] = None) -> Optional[dict]:
    if not auto_enabled() or not due(data_dir):
        return None
    return update(data_dir=data_dir)


def _ensure_async() -> None:
    """A lookup found no border file: fetch it in the background, once."""
    global _fetching
    import sys
    if _fetching or 'pytest' in sys.modules or not auto_enabled():
        return
    if load() is not None or not due():
        return
    _fetching = True

    def _run():
        global _fetching
        try:
            update()
        finally:
            _fetching = False

    threading.Thread(target=_run, daemon=True, name='geo-borders-fetch').start()


def start_loop(app) -> bool:
    """Background check, once per process; not under the test runner."""
    global _loop_started
    import sys
    if _loop_started or 'pytest' in sys.modules or env_disabled():
        return False
    _loop_started = True

    def _loop():
        time.sleep(FIRST_DELAY_S if load() else 30)
        while True:
            try:
                with app.app_context():
                    tick()
            except Exception:  # noqa: BLE001
                logger.debug('border file loop', exc_info=True)
            time.sleep(LOOP_TICK_S)

    threading.Thread(target=_loop, daemon=True, name='geo-borders-loop').start()
    return True


def regions_of(country: str, data_dir: Optional[str] = None) -> list:
    """[(code, name)] of the first-level regions of a country in the local file."""
    doc = load(data_dir)
    if not doc or (doc.get('meta') or {}).get('layer') != 'adm1':
        return []
    cc = str(country or '').upper()
    return sorted({(f[1], f[2] or f[1]) for f in doc['features'] if f[0] == cc and f[1]})


def countries(data_dir: Optional[str] = None) -> list:
    """Country codes known to the local file."""
    doc = load(data_dir)
    return sorted({f[0] for f in doc['features']}) if doc else []
