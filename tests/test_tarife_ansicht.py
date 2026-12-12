# -*- coding: utf-8 -*-
"""The tariff card in Settings and the tag in the history, in a real browser (v3.0.245).

A real instance with the demo dataset, opened in WebKit (iPhone profile at
390 px, and wide at 1440). Checks: no sideways scrolling, nothing tappable
below 44 px in the card on the phone, the tag is visible next to a price that
came from a tariff. Light and dark. When ``EV_SHOTS`` (or ``RUNDGANG_OUT``) names a
folder, the screenshots are written there. Skips where Playwright, its WebKit
or the app cannot start.
"""
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sync_api = pytest.importorskip('playwright.sync_api', reason='Playwright not installed')

SHOTS = os.environ.get('EV_SHOTS') or os.environ.get('RUNDGANG_OUT') or ''

SEED = """
import os, sys
sys.path.insert(0, os.getcwd())
from datetime import date, timedelta
from app import create_app
from models.database import db, Charge, Vehicle
from services import operator_tariffs as tar
app = create_app()
with app.app_context():
    v = Vehicle.query.order_by(Vehicle.id.asc()).first()
    today = date.today()
    tar.add('Beispielnetz', (today - timedelta(days=400)).isoformat(), '0,5070',
            bis=(today - timedelta(days=1)).isoformat(), note='old plan')
    tar.add('Beispielnetz', today.isoformat(), '0,39', note='new plan')
    tar.add('Zuhause', (today - timedelta(days=30)).isoformat(), '0,2800')
    c = Charge(vehicle_id=v.id, date=today, charge_hour=8, kwh_loaded=22.0,
               operator='Beispielnetz', charge_type='AC', needs_review=True,
               review_reason='price_unknown', location_name='Teststrasse')
    db.session.add(c)
    db.session.commit()
    tar.fill_open_charges()
"""


@pytest.fixture(scope='module')
def live():
    data_dir = tempfile.mkdtemp(prefix='evct-tarife-')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = dict(os.environ, EV_DATA_DIR=data_dir, SECRET_KEY='tariff-ui-test-only',
               APP_HOST='127.0.0.1', APP_PORT=str(port))
    for cmd in ([sys.executable, 'tools/seed_demo.py'], [sys.executable, '-c', SEED]):
        r = subprocess.run(cmd, cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=300)
        if r.returncode != 0:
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
        yield base, data_dir
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


def _config(data_dir, key, value):
    con = sqlite3.connect(os.path.join(data_dir, 'ev_tracker.db'))
    con.execute('DELETE FROM app_config WHERE key=?', (key,))
    con.execute('INSERT INTO app_config (key, value) VALUES (?, ?)', (key, value))
    con.commit()
    con.close()


AUDIT = """(sel) => {
  const vw = document.documentElement.clientWidth;
  const root = sel ? document.querySelector(sel) : document;
  const vis = e => { const s = getComputedStyle(e), b = e.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' && b.width > 0 && b.height > 0; };
  const small = [];
  root.querySelectorAll('a,button,input:not([type=hidden]),select,textarea,summary').forEach(e => {
    if (!vis(e)) return;
    const b = e.getBoundingClientRect();
    if (e.matches('input[type=checkbox],input[type=radio]')) {
      // Same rule as the layout checker: a checkbox inside a label is tapped
      // through the label, which must reach 44 px in height.
      const l = e.closest('label'), t = (l || e).getBoundingClientRect();
      if (t.height < 43.5) small.push('checkbox#' + e.id + ' ' + Math.round(t.width) + 'x' + Math.round(t.height));
      return; }
    if (b.height < 43.5 || b.width < 43.5) small.push(e.tagName + '#' + e.id + '[' + e.type + ',' + e.name + '].' + String(e.className).slice(0, 40) + ' ' + Math.round(b.width) + 'x' + Math.round(b.height));
  });
  const card = root.getBoundingClientRect ? root.getBoundingClientRect() : null;
  const cut = [...(sel ? root.querySelectorAll('*') : [])].filter(e => vis(e) && e.getBoundingClientRect().right > vw + 1)
    .map(e => e.tagName + '.' + String(e.className).slice(0, 30)).slice(0, 5);
  return {overflow: document.documentElement.scrollWidth - vw, small, cut,
          styled: !!getComputedStyle(document.body).getPropertyValue('--bs-body-font-size')};
}"""


CLOSE_WIZARD = """() => {
  // the demo car is not connected, so the car wizard opens by itself on every page
  document.querySelectorAll('.modal').forEach(m => {
    const i = window.bootstrap && bootstrap.Modal.getInstance(m);
    if (i) { i.hide(); }
    m.classList.remove('show'); m.style.display = 'none';
  });
  document.querySelectorAll('.modal-backdrop').forEach(b => b.remove());
  document.body.classList.remove('modal-open'); document.body.style.overflow = '';
}"""


def _shot(page, name, anchor=None, full=True):
    """Whole page when it is short enough for the engine (32 767 device px);
    on the phone a viewport shot around ``anchor``."""
    if not SHOTS:
        return
    os.makedirs(SHOTS, exist_ok=True)
    path = os.path.join(SHOTS, name + '.png')
    if full:
        page.screenshot(path=path, full_page=True)
    else:
        if anchor:
            page.locator(anchor).first.scroll_into_view_if_needed()
        page.screenshot(path=path)


@pytest.mark.parametrize('theme', ['light', 'dark'])
@pytest.mark.parametrize('width', [390, 1440])
def test_tariff_card_and_tag_in_webkit(live, width, theme):
    base, data_dir = live
    _config(data_dir, 'app_language', 'de')
    with sync_api.sync_playwright() as p:
        try:
            browser = p.webkit.launch()
        except Exception:
            pytest.skip('no WebKit available')
        kw = dict(p.devices['iPhone 13']) if width == 390 else {'viewport': {'width': 1440, 'height': 900}}
        ctx = browser.new_context(color_scheme=theme, reduced_motion='reduce', **kw)
        ctx.route('**://*.tile.openstreetmap.org/**', lambda route: route.abort())
        page = ctx.new_page()
        page.goto(base + '/', wait_until='load')
        if theme == 'dark':
            page.evaluate("() => { localStorage.setItem('ev_theme', 'dark'); document.documentElement.setAttribute('data-bs-theme', 'dark'); }")
        page.goto(base + '/settings#sec-tariffs', wait_until='load', timeout=60000)
        page.evaluate("document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))")
        page.evaluate(CLOSE_WIZARD)
        # the closed edit/end forms count too: open them, so the audit sees their inputs
        page.evaluate("document.querySelectorAll('#sec-tariffs details').forEach(d => d.open = true)")
        r = page.evaluate(AUDIT, '#sec-tariffs')
        if not r['styled']:
            pytest.skip('Bootstrap stylesheet (CDN) not reachable')
        card = page.locator('#sec-tariffs')
        assert card.is_visible()
        text = card.inner_text()
        assert 'tar.' not in text
        assert '0,39' in text and '0,507' in text and '0,3900' not in text   # 2-4 decimals, trailing zeros trimmed
        assert '.' not in text.split('0,39')[0].split('/kWh')[-1][-3:]
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            card.screenshot(path=os.path.join(SHOTS, f'einstellungen-tarife-{width}-{theme}-karte.png'))
        _shot(page, f'einstellungen-{width}-{theme}', '#sec-tariffs', full=width != 390)
        assert r['overflow'] <= 1, r
        assert not r['cut'], r
        if width == 390:
            assert not r['small'], r
        page.goto(base + '/history', wait_until='load', timeout=60000)
        page.evaluate("document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))")
        page.evaluate(CLOSE_WIZARD)
        tag = page.locator('.price-tariff').first
        assert tag.is_visible()
        h = page.evaluate(AUDIT, None)
        assert h['overflow'] <= 1, h
        _shot(page, f'verlauf-{width}-{theme}', '.price-tariff', full=width != 390)
        browser.close()
