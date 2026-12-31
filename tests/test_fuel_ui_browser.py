# -*- coding: utf-8 -*-
"""The one-time window about fuel prices, the report's line and the section in
Settings, in a browser (plan S7).

A demo instance made to look like one that just updated, without any position
on its charges, so the window asks for everything it can (car, country, key).
The background run is a stub: nothing is fetched or worked out. At 390 px
(phone) and 1440 px: the window fits, its controls are tappable, the progress
is shown, closing it does not stop the run, "Later" leaves the line in the
report, and no raw key shows. With ``FUEL_UI_SHOTS=<folder>`` the states are
photographed for the eye.
"""
import json
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_mobile_390 import _set_language, phone_app, sync_api  # noqa: E402,F401

RUNNING = {'ok': True, 'running': True, 'phase': 'compute', 'total': 120, 'done': 42, 'percent': 35,
           'env_disabled': False, 'stopped_by_user': False, 'stop_requested': False,
           'finished_at': None, 'last_error': None}

#: what must fit: nothing wider than its box, nothing past the screen; on the phone controls 44 px (boxes 24)
FIT_JS = r"""(sel) => {
  const root = document.querySelector(sel);
  if (!root) return {missing: true};
  const vw = document.documentElement.clientWidth;
  const vis = e => { const s = getComputedStyle(e), b = e.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' && b.width > 0 && b.height > 0; };
  const small = [], wide = [];
  root.querySelectorAll('button, input:not([type=hidden]), select, a.fuel-link').forEach(e => {
    if (!vis(e)) return;
    const b = e.getBoundingClientRect();
    const min = e.matches('[type=checkbox],[type=radio]') ? 24 : 43.5;
    if (b.height < min && !e.closest('label.form-check-tap')) small.push((e.id || e.textContent.trim()) + ' ' + Math.round(b.height));
  });
  root.querySelectorAll('*').forEach(e => {
    if (!vis(e) || e.closest('svg, datalist')) return;
    const b = e.getBoundingClientRect();
    if (b.right > vw + 1 || b.left < -1) wide.push(e.tagName + '.' + e.className);
  });
  return {small, wide, overflow: document.documentElement.scrollWidth - vw,
          inner: root.scrollWidth - root.clientWidth, text: root.innerText};
}"""


def _db(data_dir):
    return sqlite3.connect(os.path.join(data_dir, 'ev_tracker.db'))


def _as_just_updated(data_dir):
    con = _db(data_dir)
    con.execute("UPDATE charges SET location_lat=NULL, location_lon=NULL")
    con.execute("DELETE FROM app_config WHERE key IN ('home_country', 'home_region', "
                "'fuel_backfill_consent', 'fuel_backfill_consent_at', 'fuel_backfill_state', "
                "'fuel_backfill_user', 'tankerkoenig_key', 'tankerkoenig_enabled', 'fuel_intro_v1')")
    con.execute("INSERT INTO app_config (key, value) VALUES ('fuel_intro_v1', 'due')")
    con.commit()
    con.close()


@pytest.fixture(scope='module')
def browser(phone_app):  # noqa: F811
    base, data_dir = phone_app
    _set_language(data_dir, 'de')
    with sync_api.sync_playwright() as p:
        b = None
        for kind in ('webkit', 'chromium'):
            try:
                b = getattr(p, kind).launch()
                break
            except Exception:
                continue
        if b is None:
            pytest.skip('no browser available')
        yield base, data_dir, b
        b.close()


def _open(b, width, calls):
    ctx = b.new_context(viewport={'width': width, 'height': 844 if width < 600 else 900},
                        has_touch=width < 600, device_scale_factor=2 if width < 600 else 1,
                        locale='de-DE', service_workers='block')

    def stub(route):
        calls.append(route.request.url.split('/api/fuel/', 1)[1])
        route.fulfill(status=200, content_type='application/json', body=json.dumps(RUNNING))

    ctx.route('**/api/fuel/intro/start', stub)
    ctx.route('**/api/fuel/backfill', stub)
    ctx.route('**/api/fuel/backfill/*', stub)
    ctx.route('**/tile.openstreetmap.org/**', lambda route: route.abort())
    return ctx


def _fits(page, sel, width):
    page.evaluate("document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))")
    m = page.evaluate(FIT_JS, sel)
    assert not m.get('missing'), sel
    assert width >= 600 or not m['small'], m['small']
    assert not m['wide'], m['wide']
    assert m['overflow'] <= 1 and m['inner'] <= 1, m
    assert 'fuelui.' not in m['text'] and 'fuelset.' not in m['text'] and '{' not in m['text'], m['text']
    return m


def _shot(page, name):
    folder = os.environ.get('FUEL_UI_SHOTS')
    if folder:
        os.makedirs(folder, exist_ok=True)
        page.wait_for_timeout(400)          # the sheet has slid in
        page.screenshot(path=os.path.join(folder, name + '.png'))


@pytest.mark.parametrize('width', [390, 1440])
def test_window_after_the_update(browser, width):
    base, data_dir, b = browser
    _as_just_updated(data_dir)
    calls = []
    ctx = _open(b, width, calls)
    page = ctx.new_page()
    try:
        page.goto(base + '/', wait_until='load', timeout=90000)
        page.wait_for_selector('.wn-body .fuel-intro', timeout=30000)
        m = _fits(page, '.wn-body .fuel-intro', width)
        assert page.is_visible('#fuelCountry') and page.input_value('#fuelCountry') == 'DE'
        assert page.is_visible('#fuelKey') and page.get_attribute('#fuelKey', 'type') == 'password'
        assert page.locator('[data-fuel-car]').count() >= 1, m['text']
        # both buttons are in sight without scrolling to the end of the form
        for sel in ('[data-fuel-go]', '.wn-body form [data-fuel-later]'):
            box = page.locator(sel).bounding_box()
            assert box and box['y'] + box['height'] <= page.viewport_size['height'] + 1, (sel, box)
        _shot(page, f'window-{width}')

        page.click('[data-fuel-go]')
        page.wait_for_function("(document.querySelector('.wn-body [data-fuel-status]') || {}).textContent"
                               " === '42 von 120 Ladungen'", timeout=15000)
        _fits(page, '.wn-body .fuel-intro', width)
        _shot(page, f'progress-{width}')
        page.click('.wn-body [data-fuel-run] [data-fuel-later]')
        page.wait_for_function("!window.WhatsNew.isOpen()", timeout=10000)
        assert 'intro/start' in calls and 'backfill/stop' not in calls, calls

        # never a second time
        page.goto(base + '/', wait_until='load', timeout=90000)
        page.wait_for_timeout(1500)
        assert not page.locator('.wn-body .fuel-intro').count()
    finally:
        ctx.close()


@pytest.mark.parametrize('width', [390, 1440])
def test_later_leaves_a_line_in_the_report(browser, width):
    base, data_dir, b = browser
    _as_just_updated(data_dir)
    calls = []
    ctx = _open(b, width, calls)
    page = ctx.new_page()
    try:
        page.goto(base + '/report', wait_until='load', timeout=90000)
        page.wait_for_selector('.wn-body .fuel-intro', timeout=30000)
        page.click('.wn-body form [data-fuel-later]')
        page.wait_for_function("!window.WhatsNew.isOpen()", timeout=10000)
        page.goto(base + '/report', wait_until='load', timeout=90000)
        page.wait_for_timeout(1500)
        assert not page.locator('.wn-body .fuel-intro').count()      # no pop-up again
        m = _fits(page, '#fuelLine', width)
        assert 'Spritpreise noch nicht nachgerechnet' in m['text'], m['text']
        _shot(page, f'line-{width}')
        page.click('#fuelLineStart')                                 # nothing confirmed yet: the window
        page.wait_for_selector('.wn-body .fuel-intro', timeout=10000)
    finally:
        ctx.close()


@pytest.mark.parametrize('width', [390, 1440])
def test_settings_section_fits(browser, width):
    base, data_dir, b = browser
    _as_just_updated(data_dir)
    ctx = _open(b, width, [])
    page = ctx.new_page()
    try:
        page.goto(base + '/settings#sec-fuel', wait_until='load', timeout=90000)
        page.wait_for_selector('#fuelRunStop', state='visible', timeout=30000)   # the stub runs
        page.locator('#sec-fuel').scroll_into_view_if_needed()
        _fits(page, '#sec-fuel', width)
        folder = os.environ.get('FUEL_UI_SHOTS')
        if folder:
            os.makedirs(folder, exist_ok=True)
            page.locator('#sec-fuel').screenshot(path=os.path.join(folder, f'settings-{width}.png'))
    finally:
        ctx.close()
