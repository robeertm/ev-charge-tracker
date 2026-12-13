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


def _open(browser, base, **ctx):
    c = browser.new_context(locale='de-DE', **ctx)
    c.route('**://*.tile.openstreetmap.org/**', lambda route: route.abort())
    page = c.new_page()
    page.set_default_timeout(90000)
    page.goto(base + '/', wait_until='domcontentloaded')        # first visit goes to the wizard once
    page.goto(base + '/', wait_until='domcontentloaded')
    page.wait_for_function("() => window.Chart && document.getElementById('chartCumulativeCo2') && "
                           "Chart.getChart(document.getElementById('chartCumulativeCo2'))")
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
