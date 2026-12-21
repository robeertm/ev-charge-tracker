# -*- coding: utf-8 -*-
"""Map tile proxy: the browser asks this app, the app asks OpenStreetMap.

Why: the public OpenStreetMap tile servers refuse requests that carry
neither a valid ``Referer`` nor an identifying ``User-Agent`` (they answer
with a tile reading "Access blocked"). This app sends
``Referrer-Policy: same-origin`` (forms are checked against their origin),
so a browser loading tiles straight from the tile server never sends a
referer and every map turned grey. Fetching the tiles on the server fixes
that for good, and it follows the tile usage policy properly:

* one identifying ``User-Agent`` (app name, version, project page),
* a disk cache that honours ``Cache-Control`` (at least a week, at most 30
  days) so a tile is fetched once, not on every page view,
* no hammering: after a refusal (403/429/5xx/network error) the proxy stops
  asking upstream for a growing pause and serves a placeholder tile instead,
  and a failed refresh serves the stale copy if there is one,
* a small number of parallel upstream requests,
* a hard size cap on the cache folder (least recently used goes first).

Only integer ``z/x/y`` inside the tile grid are accepted and the upstream
host is fixed, so this is not an open proxy. The route sits behind the web
login like every other page.

The cache entry's modification time is its *expiry time*; the access time
is the LRU clock.
"""
from __future__ import annotations

import io
import logging
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.request
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

UPSTREAM = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
APP_URL = 'https://github.com/robeertm/ev-charge-tracker'
MAX_ZOOM = 19
MIN_TTL_S = 7 * 86400          # tile policy: honour headers, but at least a week
MAX_TTL_S = 30 * 86400
CACHE_MAX_BYTES = 200 * 1024 * 1024
MAX_TILE_BYTES = 512 * 1024    # real tiles are a few KB; refuse anything odd
UPSTREAM_TIMEOUT_S = 8
BACKOFF_START_S = 60
BACKOFF_MAX_S = 900
PRUNE_EVERY = 200              # writes between cache size checks

_PNG_MAGIC = b'\x89PNG\r\n\x1a\n'
_lock = threading.Lock()
_upstream_slots = threading.BoundedSemaphore(2)
_state = {'blocked_until': 0.0, 'backoff': 0.0, 'writes': 0}
_placeholder_png: Optional[bytes] = None


def valid_tile(z: int, x: int, y: int) -> bool:
    """True only for a tile that exists in the Web-Mercator grid."""
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in (z, x, y)):
        return False
    if z < 0 or z > MAX_ZOOM:
        return False
    n = 1 << z
    return 0 <= x < n and 0 <= y < n


def user_agent(version: str) -> str:
    v = re.sub(r'[^0-9A-Za-z.\-+]', '', str(version or '')) or 'dev'
    return f'EV-Charge-Tracker/{v} (self-hosted app; +{APP_URL})'


def cache_path(cache_dir: str, z: int, x: int, y: int) -> str:
    return os.path.join(cache_dir, str(z), str(x), f'{y}.png')


def _ttl_from_headers(cache_control: str, expires: str, now: float) -> float:
    """Seconds a fresh tile may be reused, clamped to the allowed range."""
    ttl = None
    m = re.search(r'max-age\s*=\s*(\d+)', cache_control or '', re.I)
    if m:
        ttl = float(m.group(1))
    elif expires:
        try:
            from email.utils import parsedate_to_datetime
            ttl = parsedate_to_datetime(expires).timestamp() - now
        except Exception:
            ttl = None
    if ttl is None:
        ttl = MAX_TTL_S
    return float(min(MAX_TTL_S, max(MIN_TTL_S, ttl)))


def placeholder() -> bytes:
    """A 256 px tile saying the map picture is temporarily unavailable."""
    global _placeholder_png
    if _placeholder_png is not None:
        return _placeholder_png
    png = None
    try:
        from PIL import Image, ImageDraw
        im = Image.new('RGB', (256, 256), (233, 236, 240))
        d = ImageDraw.Draw(im)
        for off in range(0, 256, 32):
            d.line([(off, 0), (off, 255)], fill=(220, 224, 230))
            d.line([(0, off), (255, off)], fill=(220, 224, 230))
        d.text((128, 124), 'Map tile unavailable', fill=(90, 98, 110), anchor='mm')
        d.text((128, 142), 'Retrying shortly', fill=(120, 128, 140), anchor='mm')
        buf = io.BytesIO()
        im.save(buf, 'PNG', optimize=True)
        png = buf.getvalue()
    except Exception:
        png = None
    if png is None:
        png = _plain_png(256, 256, (233, 236, 240))
    _placeholder_png = png
    return png


def _plain_png(w: int, h: int, rgb: Tuple[int, int, int]) -> bytes:
    """Single-colour PNG without any imaging library."""
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        c = struct.pack('>I', len(data)) + tag + data
        return c + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)

    row = b'\x00' + bytes(rgb) * w
    raw = row * h
    return (_PNG_MAGIC
            + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 9))
            + chunk(b'IEND', b''))


def _read_cached(path: str, now: float) -> Tuple[Optional[bytes], bool]:
    """(bytes, fresh) for a cached tile, (None, False) when absent."""
    try:
        st = os.stat(path)
        with open(path, 'rb') as fh:
            data = fh.read(MAX_TILE_BYTES + 1)
    except OSError:
        return None, False
    if not data.startswith(_PNG_MAGIC) or len(data) > MAX_TILE_BYTES:
        return None, False
    try:   # LRU clock; keep the modification time (= expiry)
        os.utime(path, (now, st.st_mtime))
    except OSError:
        pass
    return data, st.st_mtime > now


def _store(path: str, data: bytes, expires_at: float) -> None:
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix='.part')
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
        os.utime(tmp, (time.time(), expires_at))
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def prune(cache_dir: str, max_bytes: int = CACHE_MAX_BYTES) -> int:
    """Delete least recently used tiles until the folder fits. Returns count."""
    files = []
    total = 0
    for root, _dirs, names in os.walk(cache_dir):
        for n in names:
            p = os.path.join(root, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if n.endswith('.part') and time.time() - st.st_mtime > 3600:
                try:
                    os.unlink(p)
                except OSError:
                    pass
                continue
            total += st.st_size
            files.append((st.st_atime, st.st_size, p))
    removed = 0
    if total <= max_bytes:
        return 0
    files.sort()
    target = int(max_bytes * 0.9)
    for _at, size, p in files:
        if total <= target:
            break
        try:
            os.unlink(p)
            total -= size
            removed += 1
        except OSError:
            pass
    return removed


def _fetch(z: int, x: int, y: int, version: str, now: float):
    """(data, ttl) from upstream; raises on refusal or network failure."""
    req = urllib.request.Request(
        UPSTREAM.format(z=z, x=x, y=y),
        headers={'User-Agent': user_agent(version),
                 'Accept': 'image/png,image/*;q=0.8'})
    with urllib.request.urlopen(req, timeout=UPSTREAM_TIMEOUT_S) as resp:
        data = resp.read(MAX_TILE_BYTES + 1)
        cc = resp.headers.get('Cache-Control', '')
        ex = resp.headers.get('Expires', '')
    if len(data) > MAX_TILE_BYTES or not data.startswith(_PNG_MAGIC):
        raise ValueError('upstream did not return a tile image')
    return data, _ttl_from_headers(cc, ex, now)


def _block(now: float) -> None:
    with _lock:
        b = _state['backoff'] or 0.0
        b = BACKOFF_START_S if b <= 0 else min(BACKOFF_MAX_S, b * 2)
        _state['backoff'] = b
        _state['blocked_until'] = now + b


def _unblock() -> None:
    with _lock:
        _state['backoff'] = 0.0
        _state['blocked_until'] = 0.0


def get_tile(cache_dir: str, z: int, x: int, y: int, version: str,
             now: Optional[float] = None) -> Tuple[bytes, str]:
    """Return ``(png, source)``; source is hit | fetched | stale | placeholder.

    Never raises for upstream trouble: the worst case is the placeholder.
    """
    now = time.time() if now is None else now
    if not valid_tile(z, x, y):
        raise ValueError('tile outside the grid')
    path = cache_path(cache_dir, z, x, y)
    data, fresh = _read_cached(path, now)
    if data is not None and fresh:
        return data, 'hit'
    if now < _state['blocked_until']:
        return (data, 'stale') if data is not None else (placeholder(), 'placeholder')
    if not _upstream_slots.acquire(timeout=UPSTREAM_TIMEOUT_S):
        return (data, 'stale') if data is not None else (placeholder(), 'placeholder')
    try:
        try:
            new, ttl = _fetch(z, x, y, version, now)
        except urllib.error.HTTPError as e:
            if e.code in (403, 429) or e.code >= 500:
                logger.warning('tile upstream answered %s, pausing', e.code)
                _block(now)
            # 404 and friends: just this tile, no pause
            return (data, 'stale') if data is not None else (placeholder(), 'placeholder')
        except Exception as e:   # network, timeout, bad body
            logger.warning('tile upstream failed: %s', e)
            _block(now)
            return (data, 'stale') if data is not None else (placeholder(), 'placeholder')
    finally:
        _upstream_slots.release()
    _unblock()
    try:
        _store(path, new, now + ttl)
        with _lock:
            _state['writes'] += 1
            due = _state['writes'] % PRUNE_EVERY == 0
        if due:
            prune(cache_dir)
    except OSError as e:
        logger.warning('tile cache write failed: %s', e)
    return new, 'fetched'
