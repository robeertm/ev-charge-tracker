# -*- coding: utf-8 -*-
"""Chart axes never repeat a label, charts follow the window (v3.0.269).

1. A small axis (-3 … 2 kg) printed "2 kg, 2 kg, 1 kg, 1 kg …" because the tick
   callback rounded to whole numbers. evAxisTick() takes the decimals from the
   tick step instead.
2. A chart created on a wide window and then shown narrow (phone turned, window
   resized) kept its wide canvas and desktop-sized labels: Chart.js resizes on
   requestAnimationFrame, which a busy WebKit may not deliver for seconds.
"""
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETUP = os.path.join(ROOT, 'static', 'js', 'chart-setup.js')
TEMPLATES = os.path.join(ROOT, 'templates')

NODE_PROBE = r"""
global.window = {matchMedia: () => ({matches: false, addEventListener() {}}), addEventListener() {}};
global.Chart = {defaults: {font: {}}, register() {}, instances: {}};
window.Chart = global.Chart;
require(process.argv[1]);
const ticks = vs => vs.map(value => ({value}));
const run = (vs, floor) => { const t = ticks(vs), f = window.evAxisTick((v, d) => v.toFixed(d), floor);
                             return t.map((x, i) => f(x.value, i, t)); };
console.log(JSON.stringify({
  small: run([-3, -2.5, -2, -1.5, -1, -0.5, 0, 0.5, 1, 1.5, 2]),
  whole: run([0, 20, 40, 60, 80, 100, 120]),
  quarter: run([0, 0.25, 0.5, 0.75, 1]),
  noise: run([0, 0.1, 0.2, 0.30000000000000004]),
  money: run([0, 5, 10], 0),
  one: run([5]),
}));
"""


@pytest.mark.skipif(not shutil.which('node'), reason='node not installed')
def test_axis_labels_take_their_decimals_from_the_tick_step():
    import json
    out = subprocess.run(['node', '-e', NODE_PROBE, SETUP], check=True, capture_output=True, text=True).stdout
    r = json.loads(out)
    assert r['small'] == ['-3.0', '-2.5', '-2.0', '-1.5', '-1.0', '-0.5', '0.0', '0.5', '1.0', '1.5', '2.0']
    assert r['whole'] == ['0', '20', '40', '60', '80', '100', '120']      # big axes stay whole
    assert r['quarter'] == ['0.00', '0.25', '0.50', '0.75', '1.00']
    assert r['noise'] == ['0.0', '0.1', '0.2', '0.3']                      # float noise is no step
    assert r['money'] == ['0', '5', '10']
    for k, labels in r.items():
        assert len(set(labels)) == len(labels), k                          # never a repeated label


def test_no_axis_rounds_to_whole_numbers_on_its_own():
    # A tick callback that formats with a fixed 0 decimals repeats labels on a small axis.
    bad = re.compile(r"callback:\s*v\s*=>\s*(U\.fmt\(v,\s*0\)|U\.money\(v,\s*0\)|nl\(v\))")
    for name in sorted(os.listdir(TEMPLATES)):
        if not name.endswith('.html'):
            continue
        with open(os.path.join(TEMPLATES, name), encoding='utf-8') as fh:
            assert not bad.search(fh.read()), name


def test_charts_follow_the_window_without_waiting_for_frames():
    with open(SETUP, encoding='utf-8') as fh:
        js = fh.read()
    assert "addEventListener('resize'" in js and "addEventListener('orientationchange'" in js
    assert 'c.stop()' in js and 'c.resize()' in js     # an unfinished animation would hold the resize back


def test_dashboard_sizes_follow_the_current_width():
    with open(os.path.join(TEMPLATES, 'dashboard.html'), encoding='utf-8') as fh:
        html = fh.read()
    # decided when the chart is drawn, not once when the page loads
    assert 'const narrowNow = () => window.innerWidth < 768;' in html
    assert re.search(r"const mobileYTicks = \{ font: \{ size: \(\) => narrowNow\(\)", html)


sync_api = pytest.importorskip('playwright.sync_api', reason='Playwright not installed')

SIZES_JS = """() => { const out = {};
  document.querySelectorAll('canvas[id^=chart]').forEach(c => { const ch = Chart.getChart(c); if (!ch) return;
    const r = c.getBoundingClientRect(), box = c.parentElement.getBoundingClientRect();
    out[c.id] = {css: Math.round(r.width), box: Math.round(box.width), bitmap: c.width,
                 dpr: window.devicePixelRatio, font: ch.scales.y ? ch.scales.y.options.ticks.font.size : null}; });
  return {charts: out, overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth}; }"""


@pytest.fixture(scope='module')
def demo_app():
    data_dir = tempfile.mkdtemp(prefix='evct-axis-')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = dict(os.environ, EV_DATA_DIR=data_dir, SECRET_KEY='axis-test-only', EV_SEED_DAYS='60',
               APP_HOST='127.0.0.1', APP_PORT=str(port))
    seed = subprocess.run([sys.executable, 'tools/seed_demo.py'], cwd=ROOT, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    if seed.returncode != 0:
        pytest.skip('demo data could not be seeded here')
    proc = subprocess.Popen([sys.executable, 'app.py'], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f'http://127.0.0.1:{port}'
    try:
        import urllib.request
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
        con = sqlite3.connect(os.path.join(data_dir, 'ev_tracker.db'))
        con.execute("DELETE FROM app_config WHERE key='app_language'")
        con.execute("INSERT INTO app_config (key, value) VALUES ('app_language', 'de')")
        con.commit()
        con.close()
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


def _draw_last_chart(page):
    """Charts are drawn when their card is near the screen (evLazyChart): bring the
    last one into view so every chart on the page exists."""
    page.wait_for_function("() => document.getElementById('chartCumulativeCo2')")
    page.evaluate("() => document.getElementById('chartCumulativeCo2').scrollIntoView({block: 'center'})")
    page.wait_for_function("() => window.Chart && Chart.getChart(document.getElementById('chartCumulativeCo2'))")


def _open(browser, base, **ctx):
    c = browser.new_context(locale='de-DE', **ctx)
    c.route('**/tiles/**', lambda route: route.abort())
    page = c.new_page()
    page.set_default_timeout(90000)
    page.goto(base + '/', wait_until='domcontentloaded')        # first visit goes to the wizard once
    page.goto(base + '/?open=all', wait_until='domcontentloaded')     # charts in closed sections are drawn on opening
    _draw_last_chart(page)
    return page


def _launch(p):
    try:
        return p.webkit.launch()
    except Exception:
        try:
            return p.chromium.launch()
        except Exception:
            pytest.skip('no browser available')


def test_fresh_phone_load_draws_every_chart_at_phone_size(demo_app):
    with sync_api.sync_playwright() as p:
        b = _launch(p)
        page = _open(b, demo_app, viewport={'width': 390, 'height': 844}, device_scale_factor=3, has_touch=True)
        page.wait_for_timeout(1500)
        r = page.evaluate(SIZES_JS)
        b.close()
    assert r['charts'], 'no charts on the dashboard'
    assert r['overflow'] <= 1, r
    for cid, c in r['charts'].items():
        assert c['css'] <= c['box'] + 1, (cid, c)
        assert abs(c['bitmap'] - c['css'] * c['dpr']) <= 3, (cid, c)
        assert c['font'] is None or c['font'] <= 10, (cid, c)


def test_chart_shrinks_with_the_window_and_gets_phone_labels(demo_app):
    with sync_api.sync_playwright() as p:
        b = _launch(p)
        page = _open(b, demo_app, viewport={'width': 1440, 'height': 900}, device_scale_factor=3, has_touch=True)
        page.wait_for_timeout(1500)
        wide = page.evaluate(SIZES_JS)['charts']['chartCumulativeCo2']
        page.set_viewport_size({'width': 390, 'height': 844})
        r = None
        for _ in range(40):                                     # up to ~10 s
            page.wait_for_timeout(250)
            r = page.evaluate(SIZES_JS)
            c = r['charts']['chartCumulativeCo2']
            if c['css'] <= c['box'] + 1 and r['overflow'] <= 1 and c['font'] <= 10:
                break
        b.close()
    assert wide['font'] >= 12, wide
    c = r['charts']['chartCumulativeCo2']
    assert c['css'] <= c['box'] + 1 and c['css'] < wide['css'], (wide, c)
    assert r['overflow'] <= 1, r
    assert c['font'] <= 10, c


def test_cluster_bubble_count_has_its_own_dark_text_colour():
    # the bubble is pale in both themes; the count must not inherit the (light) dark-mode text colour
    with open(os.path.join(TEMPLATES, 'trips.html'), encoding='utf-8') as fh:
        html = fh.read()
    assert re.search(r"\.marker-cluster > div > span \{[^}]*color:\s*#111827", html)


# ── Charts are drawn without animation (#3267) ──────────────────────────
# Chart.js draws an animated chart only inside requestAnimationFrame callbacks.
# A loading or busy WebKit at a phone's pixel density either never delivered
# those frames (empty card, seen on a full-page photo at 1440) or drew them at
# the wrong scale (axis labels three times too big, no line): 6 of 6 cold loads
# broken with the animation, 0 of 6 without. These tests look at the PICTURE,
# not at the chart's internal state, because the internal state was healthy
# (bitmap = CSS x DPR, font 9) while the screen was wrong.

def test_charts_never_animate():
    with open(SETUP, encoding='utf-8') as fh:
        js = fh.read()
    assert 'Chart.defaults.animation = false;' in js
    assert "if (mq('(prefers-reduced-motion: reduce)')) Chart.defaults.animation = false;" not in js
    assert 'chart.config.options.animation = false' in js          # a page config cannot switch it back on
    assert "addEventListener('pageshow'" in js                       # back/forward cache: draw once, now
    # plain (CPU) canvas for every chart: the GPU canvas drew timer/frame redraws at DPR x DPR
    assert "canvas.getContext('2d', {willReadFrequently: true})" in js
    assert 'Chart.DomPlatform.prototype.acquireContext = function' in js
    for name in sorted(os.listdir(TEMPLATES)):
        if name.endswith('.html'):
            with open(os.path.join(TEMPLATES, name), encoding='utf-8') as fh:
                assert not re.search(r"animation\s*:\s*(true|\{)", fh.read()), name


NICE_PROBE = r"""
global.window = {matchMedia: () => ({matches: false, addEventListener() {}}), addEventListener() {}};
require(process.argv[1]);
const cases = [[32, 90, 100], [61, 103, 100], [95, 100, 100], [122, 376, null], [465, 909, null],
               [0.1, 0.4, null], [-3, 2, null], [5, 5, null], [18000, 18950, null]];
console.log(JSON.stringify(cases.map(([a, b, c]) => ({a, b, c, ...window.evNiceAxis(a, b, c)}))));
"""


@pytest.mark.skipif(not shutil.which('node'), reason='node not installed')
def test_small_tile_axes_are_round_and_percent_stops_at_100():
    import json
    out = subprocess.run(['node', '-e', NICE_PROBE, SETUP], check=True, capture_output=True, text=True).stdout
    for r in json.loads(out):
        lo, hi, mid = r['lo'], r['hi'], (r['lo'] + r['hi']) / 2
        assert lo <= min(r['a'], r['c'] or r['a']) + 1e-9 and hi >= min(r['b'], r['c'] or r['b']) - 1e-9, r
        if r['c'] is not None:
            assert hi <= 100 and lo >= 0, r                          # SoC never reads 103 %
        if r['a'] >= 0:
            assert lo >= 0, r
        for v in (lo, mid, hi):                                      # every label a round number
            assert abs(v * 10 ** r['dec'] - round(v * 10 ** r['dec'])) < 1e-6, r
    by = {(r['a'], r['b']): (r['lo'], r['hi']) for r in json.loads(out)}
    assert by[(32, 90)] == (30, 90)
    assert by[(61, 103)][1] == 100
    assert by[(122, 376)] == (120, 420)
    assert by[(465, 909)] == (450, 950)


def test_small_tiles_use_the_round_axis():
    with open(os.path.join(TEMPLATES, 'dashboard.html'), encoding='utf-8') as fh:
        html = fh.read()
    # percent tiles stop at 100 %, except a series that opts out (SoH can read above 100 %)
    assert 'evNiceAxis(' in html and "(def.suf === ' %' && !def.noCap) ? 100 : null" in html
    soh_def = next(l for l in html.splitlines() if "id: 'vhSoh'" in l)
    assert 'noCap: true' in soh_def
    soc_def = next(l for l in html.splitlines() if "field: 'soc'" in l and 'suf' in l)
    assert 'noCap' not in soc_def                                       # SoC keeps the 100 % cap
    assert 'const pad = (hi - lo) * 0.06' not in html                  # the padding that produced 103 %
    assert 'if (sc.max > 100) sc.max = 100' in html                     # fullscreen chart of a percent series


CHART_IDS = ['chartMonthlyCost', 'chartCumulative', 'chartMonthlyKwh', 'chartMonthlyCo2', 'chartCumulativeCo2']

PTS_JS = r"""(id) => { const c = document.getElementById(id); const ch = c && Chart.getChart(c); if (!ch) return null;
  const r = c.getBoundingClientRect(), pts = [];
  ch.data.datasets.forEach((d, i) => { const m = ch.getDatasetMeta(i); if (m.hidden) return;
    (m.data || []).forEach(p => { if (!isFinite(p.x) || !isFinite(p.y)) return;
      const bar = typeof p.base === 'number' && Math.abs(p.base - p.y) > 6;
      if (typeof p.base === 'number' && !bar) return;
      pts.push([p.x, bar ? (p.y + p.base) / 2 : p.y]); }); });
  const y = ch.scales.y;
  return {css: [r.width, r.height], pts: pts, left: ch.chartArea.left, top: ch.chartArea.top,
          bottom: ch.chartArea.bottom, font: y.options.ticks.font.size}; }"""


STABLE_JS = """() => Object.values(Chart.instances).every(ch => { const c = ch.canvas, r = c.getBoundingClientRect(),
   box = c.parentElement.getBoundingClientRect();
   return r.width === 0 || (Math.abs(ch.width - box.width) <= 1 && Math.abs(c.width - Math.floor(ch.width * devicePixelRatio)) <= 1); })"""


def picture_check(page, cid):
    """Screenshot of the canvas: (share of data points with ink, tallest y-label glyph run / expected)."""
    import io
    from collections import Counter
    from PIL import Image
    loc = page.locator('#' + cid)
    # to the middle of the screen: at the top edge the fixed navigation bar covers the chart
    page.evaluate('(id) => document.getElementById(id).scrollIntoView({block: "center"})', cid)
    try:                                                               # the window settled: chart = box, bitmap = CSS x DPR
        page.wait_for_function(STABLE_JS, timeout=60000, polling=250)
    except Exception:
        pass
    page.wait_for_timeout(2000)                                        # >= 2 s after the chart is on screen
    info = page.evaluate(PTS_JS, cid)
    if not info or not info['pts']:
        return None
    img = Image.open(io.BytesIO(loc.screenshot())).convert('RGB')
    w, h = img.size
    px = img.load()
    bg = Counter(px[x, y] for y in range(min(h, 6)) for x in range(0, w, 3)).most_common(1)[0][0]
    inked = lambda p: abs(p[0] - bg[0]) + abs(p[1] - bg[1]) + abs(p[2] - bg[2]) > 90
    sx, sy = w / info['css'][0], h / info['css'][1]
    hit = 0
    for x, y in info['pts']:
        X, Y = int(x * sx), int(y * sy)
        hit += any(inked(px[min(w - 1, max(0, X + dx)), min(h - 1, max(0, Y + dy))])
                   for dy in range(-6, 7, 2) for dx in range(-6, 7, 2))
    # y labels: column left of the chart area; the tallest run of inked rows is one label's height
    x1 = max(1, int(info['left'] * sx) - 4)
    rows = [any(inked(px[x, y]) for x in range(0, x1, 2)) for y in range(int(info['top'] * sy), min(h, int(info['bottom'] * sy)))]
    run = best = 0
    for r in rows:
        run = run + 1 if r else 0
        best = max(best, run)
    res = hit / len(info['pts']), best / (info['font'] * sy)
    out = os.environ.get('EV_CHART_SHOTS')
    if out and (res[0] < 0.8 or res[1] > 1.6):
        os.makedirs(out, exist_ok=True)
        img.save(os.path.join(out, f'{cid}-{time.time():.0f}.png'))
    return res


def _cold_dashboard(p, base, theme, width=390):
    b = _launch(p)
    c = b.new_context(locale='de-DE', viewport={'width': width, 'height': 844 if width < 800 else 900},
                      device_scale_factor=3, is_mobile=width < 800, has_touch=True)
    c.route('**/tiles/**', lambda route: route.abort())
    c.add_init_script("try{localStorage.setItem('ev_theme','%s')}catch(e){}" % theme)
    page = c.new_page()
    page.set_default_timeout(120000)
    page.goto(base + '/', wait_until='domcontentloaded')
    page.goto(base + '/?open=all', wait_until='load')
    _draw_last_chart(page)
    return b, page


def _assert_pictures(page, tag):
    bad = {}
    for cid in CHART_IDS:
        r = picture_check(page, cid)
        if r is None:
            continue
        curve, label = r
        if curve < 0.8 or label > 1.6:
            bad[cid] = (round(curve, 2), round(label, 2))
    assert not bad, (tag, bad)


def test_cold_phone_loads_draw_every_chart_on_screen(demo_app):
    """Repeated cold starts (fresh browser each), WebKit 390 at DPR 3: line visible, labels phone-sized.
    EV_CHART_REPEAT=20 for the full stand; the default keeps the suite short."""
    runs = int(os.environ.get('EV_CHART_REPEAT', '2'))
    with sync_api.sync_playwright() as p:
        for i in range(runs):
            for theme in ('light', 'dark'):
                b, page = _cold_dashboard(p, demo_app, theme)
                try:
                    _assert_pictures(page, f'load {i} {theme}')
                    page.reload(wait_until='load')
                    _assert_pictures(page, f'reload {i} {theme}')
                    page.evaluate("() => document.getElementById('btnTheme').click()")
                    _assert_pictures(page, f'theme switch {i} {theme}')
                finally:
                    b.close()


def test_turned_and_restored_page_draws_every_chart_on_screen(demo_app):
    with sync_api.sync_playwright() as p:
        b, page = _cold_dashboard(p, demo_app, 'dark')
        try:
            page.set_viewport_size({'width': 1440, 'height': 900})
            _assert_pictures(page, 'turned wide')
            page.set_viewport_size({'width': 390, 'height': 844})
            _assert_pictures(page, 'turned back')
            page.goto(demo_app + '/settings', wait_until='load')
            page.go_back(wait_until='load')
            _draw_last_chart(page)
            _assert_pictures(page, 'back')
        finally:
            b.close()
