# -*- coding: utf-8 -*-
"""Side findings of the Kia-archive acceptance (v3.0.300), on a real instance.

* OBD page at 390 px with a stored reading of a big pack: the per-cell strip
  (one bar per cell, 2 px minimum each) was wider than the phone (50 px / 127 px
  of sideways scrolling) — the bars now shrink with the cell count.
* The driving log renders in steps of 40 trips with a "show more" button; a
  phone page of 200 trips was 13 000 px tall.
"""
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope='module')
def inst():
    data_dir = tempfile.mkdtemp(prefix='evct-obd-')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = dict(os.environ, EV_DATA_DIR=data_dir, SECRET_KEY='obd-test-only',
               APP_HOST='127.0.0.1', APP_PORT=str(port))
    seed = subprocess.run([sys.executable, 'tools/seed_demo.py'], cwd=ROOT, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    if seed.returncode != 0:
        pytest.skip('demo data could not be seeded here')
    con = sqlite3.connect(os.path.join(data_dir, 'ev_tracker.db'))
    vid = con.execute('select id from vehicles order by id limit 1').fetchone()[0]
    cells = [3.95 + (i % 7) * 0.002 for i in range(192)]       # a 192-cell pack (800 V class)
    con.execute("insert into obd_readings (vehicle_id, timestamp, source, profile, soh_pct, "
                "cell_count, cell_min_v, cell_max_v, cell_avg_v, cell_delta_mv, cell_voltages_json) "
                "values (?, datetime('now'), 'elm327', 'test', 91.5, 192, 3.95, 3.962, 3.956, 12, ?)",
                (vid, json.dumps(cells)))
    con.commit()
    con.close()
    proc = subprocess.Popen([sys.executable, 'app.py'], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f'http://127.0.0.1:{port}'
    try:
        for _ in range(240):
            if proc.poll() is not None:
                pytest.skip('app did not start in this environment')
            try:
                urllib.request.urlopen(base + '/api/health', timeout=2).read()
                break
            except Exception:
                time.sleep(0.5)
        else:
            pytest.skip('app did not become healthy in time')
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


def _get(url):
    return urllib.request.urlopen(url, timeout=60).read().decode('utf-8')


def test_driving_log_renders_in_steps(inst):
    first = _get(inst + '/trips')
    rows = len(re.findall(r'<tr data-from-id=', first))
    assert rows == 40
    assert 'id="tripsMore"' in first and '/trips?n=80' in first
    more = _get(inst + '/trips?n=80')
    assert len(re.findall(r'<tr data-from-id=', more)) == 80
    assert len(re.findall(r'<tr data-from-id=', _get(inst + '/trips?n=999'))) <= 200
    # garbage falls back to the first step instead of failing the page
    assert len(re.findall(r'<tr data-from-id=', _get(inst + '/trips?n=abc'))) == 40


def test_obd_cell_strip_fits_the_phone(inst):
    sync_api = pytest.importorskip('playwright.sync_api', reason='Playwright not installed')
    with sync_api.sync_playwright() as p:
        engines = []
        for name in ('webkit', 'chromium'):
            try:
                engines.append((name, getattr(p, name).launch()))
            except Exception:
                continue
        if not engines:
            pytest.skip('no browser available')
        problems = []
        for name, browser in engines:
            ctx = browser.new_context(viewport={'width': 390, 'height': 844}, has_touch=True)
            page = ctx.new_page()
            page.goto(inst + '/obd', wait_until='load', timeout=60000)
            page.wait_for_selector('#obdCellBars', timeout=15000)
            r = page.evaluate("""() => {
              const bars = document.querySelector('#obdCellBars');
              const strip = bars.closest('.border');
              return {overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                      n: bars.children.length,
                      inside: bars.scrollWidth <= bars.clientWidth + 1,
                      right: strip.getBoundingClientRect().right,
                      vw: document.documentElement.clientWidth,
                      styled: !!getComputedStyle(document.body).getPropertyValue('--bs-body-font-size')}; }""")
            ctx.close()
            browser.close()
            if not r['styled']:
                pytest.skip('Bootstrap stylesheet not available')
            if r['overflow'] > 1 or not r['inside'] or r['right'] > r['vw'] + 1 or r['n'] != 192:
                problems.append((name, r))
        assert not problems, problems
