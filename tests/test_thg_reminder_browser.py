# -*- coding: utf-8 -*-
"""The GHG quota reminder in a real browser: it fits at 390 and 1440 px in every language, can be hit with a finger, and one tap on
"applied for" makes it stay away. Demo data, no network. EV_THG_PHOTO=1 prints the pictures (base64) for the review.
"""
import base64
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request

import pytest

import test_i18n_overflow_390 as O

sync_api = pytest.importorskip('playwright.sync_api', reason='Playwright not installed')
START = ("import runpy, services.thg_reminder as r; r.LAST_MONTH = 12; runpy.run_path('app.py', run_name='__main__')")   # asks in every month
BANNER = 'form[action="/thg/reminder"]:not(.ev-thg-open)'


def _db(d, *sql):
    con = sqlite3.connect(os.path.join(d, 'ev_tracker.db'), timeout=20)
    for s in sql:
        con.execute(s)
    con.commit()
    con.close()


@pytest.fixture(scope='module')
def app_url():
    import socket
    d = tempfile.mkdtemp(prefix='evct-thgb-')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='thg-test-only', APP_HOST='127.0.0.1', APP_PORT=str(port), PYTHONPATH=O.ROOT)
    if subprocess.run([sys.executable, 'tools/seed_demo.py'], cwd=O.ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300).returncode:
        pytest.skip('demo data could not be seeded here')
    _db(d, 'DELETE FROM thg_quotas')
    proc = subprocess.Popen([sys.executable, '-c', START], cwd=O.ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f'http://127.0.0.1:{port}'
    try:
        for _ in range(240):
            assert proc.poll() is None, 'the app did not start'
            try:
                urllib.request.urlopen(base + '/api/health', timeout=2).read()
                break
            except OSError:
                time.sleep(0.5)
        yield base, d
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def _photo(page, name):
    if os.environ.get('EV_THG_PHOTO'):
        page.evaluate("document.querySelectorAll('.modal.show,.modal-backdrop').forEach(e => e.remove())")
        print('PHOTO', name, base64.b64encode(page.screenshot(type='jpeg', quality=70)).decode())


def test_the_reminder_fits_and_one_tap_ends_it(app_url):
    base, d = app_url
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception:
            pytest.skip('no Chromium available')
        problems = []
        for width in (1440, 390):
            ctx = browser.new_context(viewport={'width': width, 'height': 844}, has_touch=width < 500, is_mobile=width < 500, device_scale_factor=2)
            ctx.route(lambda url: not url.startswith(base), lambda route: route.abort())
            page = ctx.new_page()
            page.set_default_timeout(60000)
            for lang in O.LANGS:
                O._set_language(d, lang)
                page.goto(base + '/history', wait_until='load')
                O._settle(page)
                m = page.evaluate("""s => { const f = document.querySelector(s), a = f.closest('.alert'), A = a.getBoundingClientRect();
                  return {w: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                    b: [...f.querySelectorAll('button,a')].map(e => { const r = e.getBoundingClientRect(); return [e.className, r.width, r.height, r.left - A.left, A.right - r.right]; })} }""", BANNER)
                if m['w'] > 1:
                    problems.append(f'{lang} {width}: page scrolls sideways by {m["w"]}')
                problems += [f'{lang} {width}: {b}' for b in m['b'] if b[2] < 43.5 or b[3] < 0 or b[4] < 0]
                if lang == 'de':
                    _photo(page, f'banner-{width}')
            ctx.close()
        assert not problems, problems
        O._set_language(d, 'de')
        ctx = browser.new_context(viewport={'width': 390, 'height': 844}, has_touch=True, is_mobile=True, device_scale_factor=2)
        ctx.route(lambda url: not url.startswith(base), lambda route: route.abort())
        page = ctx.new_page()
        page.set_default_timeout(60000)
        page.goto(base + '/history', wait_until='load')
        page.evaluate("document.querySelectorAll('.modal.show,.modal-backdrop').forEach(e => e.remove())")
        with page.expect_navigation(wait_until='load'):
            page.locator(BANNER + ' button[value=applied]').click()
        assert page.url.endswith('/history') and page.locator(BANNER).count() == 0
        _photo(page, 'after')
        page.goto(base + '/', wait_until='load')
        assert page.locator(BANNER).count() == 0
        page.goto(base + '/settings#sec-thg', wait_until='load')
        assert page.locator('.ev-thg-open').count() >= 1
        page.evaluate("document.querySelector('.ev-thg-open').scrollIntoView({block: 'center'})")
        O._settle(page)
        _photo(page, 'settings-390')
        assert page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth') <= 1
        browser.close()
