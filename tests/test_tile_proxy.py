# -*- coding: utf-8 -*-
"""Map tile proxy: cache, backoff, validation, and the maps use it.

The public tile servers block requests without a referer; the app sends
``Referrer-Policy: same-origin``, so the maps load tiles through
``/tiles/{z}/{x}/{y}.png`` instead (services/tile_proxy.py).

No network: the upstream fetch is replaced by a stub. The route and browser
checks run the real app on a throwaway data folder.

Run with:  python3 -m pytest tests/test_tile_proxy.py
"""
import glob
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services import tile_proxy as T                                 # noqa: E402

PNG = T._PNG_MAGIC + b'tile-bytes'


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    T._state.update({'blocked_until': 0.0, 'backoff': 0.0, 'writes': 0})
    yield
    T._state.update({'blocked_until': 0.0, 'backoff': 0.0, 'writes': 0})


def _stub(monkeypatch, result):
    calls = []

    def fake(z, x, y, version, now):
        calls.append((z, x, y, version))
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(T, '_fetch', fake)
    return calls


# ── validation ────────────────────────────────────────────────────────
@pytest.mark.parametrize('z,x,y,ok', [
    (0, 0, 0, True), (19, 524287, 524287, True), (5, 31, 0, True),
    (5, 32, 0, False), (5, 0, 32, False), (20, 0, 0, False),
    (-1, 0, 0, False), (3, -1, 0, False), (3, 0, -1, False),
    (0, 1, 0, False), (True, 0, 0, False), ('3', 0, 0, False),
])
def test_valid_tile(z, x, y, ok):
    assert T.valid_tile(z, x, y) is ok


def test_get_tile_refuses_outside_the_grid(tmp_path, monkeypatch):
    calls = _stub(monkeypatch, (PNG, 3600.0))
    with pytest.raises(ValueError):
        T.get_tile(str(tmp_path), 25, 0, 0, '1')
    assert calls == []


def test_user_agent_identifies_the_app_and_nobody_else():
    ua = T.user_agent('3.0.283')
    assert ua.startswith('EV-Charge-Tracker/3.0.283 ')
    assert 'github.com' in ua
    assert '\n' not in T.user_agent('1.0\r\nX-Evil: 1')
    assert T.user_agent('1.0 X-Evil').split(' ')[0] == 'EV-Charge-Tracker/1.0X-Evil'   # no extra token


def test_upstream_host_is_fixed_and_has_no_subdomain_placeholder():
    assert T.UPSTREAM.startswith('https://tile.openstreetmap.org/')
    assert '{s}' not in T.UPSTREAM


# ── cache ─────────────────────────────────────────────────────────────
def test_second_request_is_a_cache_hit(tmp_path, monkeypatch):
    calls = _stub(monkeypatch, (PNG, 10 * 86400.0))
    assert T.get_tile(str(tmp_path), 3, 4, 5, '1') == (PNG, 'fetched')
    assert T.get_tile(str(tmp_path), 3, 4, 5, '1') == (PNG, 'hit')
    assert len(calls) == 1
    assert calls[0][3] == '1'


def test_expired_tile_is_refetched_and_stale_serves_on_failure(tmp_path, monkeypatch):
    _stub(monkeypatch, (PNG, 7 * 86400.0))
    now = 1_000_000.0
    T.get_tile(str(tmp_path), 3, 4, 5, '1', now=now)
    later = now + 8 * 86400
    calls = _stub(monkeypatch, urllib.error.URLError('down'))
    data, src = T.get_tile(str(tmp_path), 3, 4, 5, '1', now=later)
    assert (data, src) == (PNG, 'stale')
    assert len(calls) == 1


def test_ttl_follows_cache_control_within_bounds():
    assert T._ttl_from_headers('max-age=3600', '', 0) == T.MIN_TTL_S
    assert T._ttl_from_headers('public, max-age=864000', '', 0) == 864000
    assert T._ttl_from_headers('max-age=99999999', '', 0) == T.MAX_TTL_S
    assert T._ttl_from_headers('', '', 0) == T.MAX_TTL_S
    assert T._ttl_from_headers('', 'Thu, 01 Jan 1970 10:00:00 GMT', 0) == T.MIN_TTL_S


def test_garbage_in_cache_is_ignored(tmp_path, monkeypatch):
    p = T.cache_path(str(tmp_path), 1, 0, 0)
    os.makedirs(os.path.dirname(p))
    with open(p, 'wb') as fh:
        fh.write(b'<html>not a tile</html>')
    _stub(monkeypatch, (PNG, 10 * 86400.0))
    assert T.get_tile(str(tmp_path), 1, 0, 0, '1')[1] == 'fetched'


def test_upstream_returning_non_png_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(T.urllib.request, 'urlopen', lambda *a, **k: _Resp(b'<html>blocked</html>'))
    data, src = T.get_tile(str(tmp_path), 2, 1, 1, '1')
    assert src == 'placeholder' and data.startswith(T._PNG_MAGIC)
    assert not os.path.exists(T.cache_path(str(tmp_path), 2, 1, 1))


class _Resp:
    def __init__(self, body):
        self._b = body
        self.headers = {}

    def read(self, n=-1):
        return self._b[:n] if n and n > 0 else self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_request_carries_user_agent_and_no_referer(tmp_path, monkeypatch):
    seen = {}

    def fake_open(req, timeout=None):
        seen['url'] = req.full_url
        seen['headers'] = {k.lower(): v for k, v in req.header_items()}
        return _Resp(PNG)

    monkeypatch.setattr(T.urllib.request, 'urlopen', fake_open)
    T.get_tile(str(tmp_path), 6, 33, 21, '3.0.283')
    assert seen['url'] == 'https://tile.openstreetmap.org/6/33/21.png'
    assert seen['headers']['user-agent'].startswith('EV-Charge-Tracker/3.0.283')
    assert 'referer' not in seen['headers']


# ── backoff ───────────────────────────────────────────────────────────
@pytest.mark.parametrize('err', [
    urllib.error.HTTPError('u', 403, 'Forbidden', {}, None),
    urllib.error.HTTPError('u', 429, 'Too Many', {}, None),
    urllib.error.HTTPError('u', 503, 'Down', {}, None),
    urllib.error.URLError('no route'),
    TimeoutError('slow'),
])
def test_refusal_pauses_upstream_and_serves_placeholder(tmp_path, monkeypatch, err):
    calls = _stub(monkeypatch, err)
    now = 5_000.0
    data, src = T.get_tile(str(tmp_path), 4, 1, 1, '1', now=now)
    assert src == 'placeholder' and data.startswith(T._PNG_MAGIC)
    # second tile while paused: no new upstream request
    data, src = T.get_tile(str(tmp_path), 4, 2, 2, '1', now=now + 5)
    assert src == 'placeholder'
    assert len(calls) == 1
    # after the pause upstream is tried again
    T.get_tile(str(tmp_path), 4, 3, 3, '1', now=now + T.BACKOFF_START_S + 1)
    assert len(calls) == 2


def test_backoff_grows_and_is_capped_and_resets_on_success(tmp_path, monkeypatch):
    _stub(monkeypatch, urllib.error.URLError('x'))
    now = 0.0
    seen = []
    for i in range(8):
        T.get_tile(str(tmp_path), 7, i, 0, '1', now=now)
        seen.append(T._state['backoff'])
        now = T._state['blocked_until'] + 1
    assert seen[0] == T.BACKOFF_START_S and seen[1] == 2 * T.BACKOFF_START_S
    assert max(seen) == T.BACKOFF_MAX_S
    _stub(monkeypatch, (PNG, 10 * 86400.0))
    assert T.get_tile(str(tmp_path), 7, 9, 0, '1', now=now)[1] == 'fetched'
    assert T._state['backoff'] == 0.0


def test_plain_404_does_not_pause_everything(tmp_path, monkeypatch):
    _stub(monkeypatch, urllib.error.HTTPError('u', 404, 'nope', {}, None))
    assert T.get_tile(str(tmp_path), 4, 1, 1, '1')[1] == 'placeholder'
    assert T._state['blocked_until'] == 0.0


# ── size cap ──────────────────────────────────────────────────────────
def test_prune_drops_least_recently_used_first(tmp_path):
    for i in range(10):
        p = T.cache_path(str(tmp_path), 5, i, 0)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'wb') as fh:
            fh.write(PNG + b'0' * 990)
        os.utime(p, (1000 + i, time.time() + 9999))     # atime = LRU clock
    removed = T.prune(str(tmp_path), max_bytes=5 * 1000)
    assert removed >= 5
    left = sorted(os.path.basename(p) for p in glob.glob(str(tmp_path / '5' / '*' / '*.png')))
    assert len(left) <= 5
    newest = T.cache_path(str(tmp_path), 5, 9, 0)
    assert os.path.exists(newest)
    assert not os.path.exists(T.cache_path(str(tmp_path), 5, 0, 0))


def test_placeholder_is_a_png():
    assert T.placeholder().startswith(T._PNG_MAGIC)
    assert T._plain_png(4, 4, (1, 2, 3)).startswith(T._PNG_MAGIC)


# ── nothing talks to the tile servers from the browser any more ───────
def test_no_template_loads_tiles_from_the_tile_servers():
    bad = []
    for path in glob.glob(os.path.join(ROOT, 'templates', '*.html')):
        text = open(path, encoding='utf-8').read()
        if 'tile.openstreetmap.org' in text:
            bad.append(os.path.basename(path))
        assert text.count("L.tileLayer('/tiles/{z}/{x}/{y}.png'") == text.count('L.tileLayer(')
    assert bad == []


# ── the real app: route + browser ─────────────────────────────────────
@pytest.fixture(scope='module')
def live_app():
    data_dir = tempfile.mkdtemp(prefix='evct-tiles-')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = dict(os.environ, EV_DATA_DIR=data_dir, SECRET_KEY='tiles-test-only',
               APP_HOST='127.0.0.1', APP_PORT=str(port))
    seed = subprocess.run([sys.executable, 'tools/seed_demo.py'], cwd=ROOT, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    if seed.returncode != 0:
        pytest.skip('demo data could not be seeded here')
    proc = subprocess.Popen([sys.executable, 'app.py'], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f'http://127.0.0.1:{port}'
    try:
        for _ in range(120):
            if proc.poll() is not None:
                pytest.skip('app did not start in this environment')
            try:
                urllib.request.urlopen(base + '/api/health', timeout=2).read()
                break
            except Exception:
                time.sleep(0.5)
        else:
            pytest.skip('app did not become healthy in time')
        yield base, data_dir
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), b''


def test_route_serves_a_png_and_rejects_bad_paths(live_app):
    base, _ = live_app
    status, headers, body = _get(base + '/tiles/0/0/0.png')   # fetched, or placeholder offline
    assert status == 200
    assert headers['Content-Type'] == 'image/png'
    assert body.startswith(T._PNG_MAGIC)
    assert headers['X-Tile-Source'] in ('fetched', 'hit', 'placeholder', 'stale')
    for bad in ('/tiles/20/0/0.png', '/tiles/3/8/0.png', '/tiles/3/0/8.png',
                '/tiles/3/-1/0.png', '/tiles/a/0/0.png', '/tiles/3/0/0.jpg',
                '/tiles/3/0/0.png/../../x', '/tiles/..%2f..%2fetc/0/0.png'):
        assert _get(base + bad)[0] == 404, bad



def test_maps_load_tiles_from_their_own_host(live_app):
    sync_api = pytest.importorskip('playwright.sync_api')
    base, _ = live_app
    seen = []
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception:
            pytest.skip('no Chromium available')
        ctx = browser.new_context(viewport={'width': 1280, 'height': 900})
        page = ctx.new_page()
        page.on('request', lambda r: seen.append(r.url))
        # Nothing may leave the machine: outside requests are cut.
        ctx.route('**/*', lambda route: route.continue_()
                  if route.request.url.startswith(base) else route.abort())
        try:
            page.goto(base + '/trips', wait_until='load', timeout=60000)
            page.wait_for_timeout(3000)
        finally:
            browser.close()
    tiles = [u for u in seen if '/tiles/' in u or 'openstreetmap' in u]
    if not tiles:
        pytest.skip('the demo trips page showed no map')
    assert all(u.startswith(base + '/tiles/') for u in tiles), tiles
