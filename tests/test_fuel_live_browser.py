# -*- coding: utf-8 -*-
"""The fuel line of a running charge on the dashboard, in a browser (plan S5).

A demo instance whose car is connected; the answer of ``/api/fuel/live`` is a
charge in progress (invented figures). At 390 px (phone) and 1440 px, light
and dark: the line is shown, nothing runs past its edge or the page, the
estimate badge follows the dark theme, no raw key shows. With
``FUEL_LIVE_SHOTS=<folder>`` the hero card is photographed for the eye.
"""
import json
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_mobile_390 import _set_language, phone_app, sync_api  # noqa: E402,F401

LIVE = {'state': 'charging', 'vehicle_id': 1, 'estimate': True, 'fuel': 'petrol',
        'l_per_100km': 7.4, 'currency': 'EUR', 'kwh_per_100km': 18.5, 'since': '2026-12-30T10:05',
        'soc_start': 22, 'soc_now': 64, 'kwh': 31.7, 'price': 1.739, 'level': 'region',
        'source': 'eu_oil_bulletin', 'source_title': 'Weekly Oil Bulletin', 'source_link': None,
        'accuracy': 'measured', 'km': 171.4, 'litres': 12.68, 'ice_cost': 22.05,
        'el_price': 0.31, 'el_estimated': False, 'fuel_estimated': False, 'el_cost': 9.83,
        'saved': 12.22}

MEASURE_JS = r"""() => {
  const box = document.getElementById('fuelLive');
  if (!box) return {missing: true};
  const cs = getComputedStyle(box), r = box.getBoundingClientRect();
  const kids = [...box.children].map(k => {
    const b = k.getBoundingClientRect(), s = getComputedStyle(k);
    return {id: k.id, text: k.textContent, left: b.left, right: b.right, w: b.width,
            sw: k.scrollWidth, cw: k.clientWidth, display: s.display, bg: s.backgroundColor,
            color: s.color};
  });
  return {shown: cs.display !== 'none' && r.height > 0, left: r.left, right: r.right,
          sw: box.scrollWidth, cw: box.clientWidth, title: box.title, kids,
          docW: document.documentElement.scrollWidth, vw: window.innerWidth,
          theme: document.documentElement.getAttribute('data-bs-theme')};
}"""


def _lum(css):
    nums = [float(x) for x in css[css.index('(') + 1:css.index(')')].split(',')[:3]]
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in nums)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.fixture(scope='module')
def browser(phone_app):  # noqa: F811
    base, data_dir = phone_app
    _set_language(data_dir, 'de')
    con = sqlite3.connect(os.path.join(data_dir, 'ev_tracker.db'))
    # a connected car (the live part of the dashboard is for those); the
    # address points nowhere, nothing is ever asked
    con.execute("UPDATE vehicles SET api_brand='homeassistant', api_username='http://127.0.0.1:9', "
                "auto_sync=0")
    # kilometres and euro, whatever language the browser sends
    for k, v in (('distance_unit', 'km'), ('currency', 'EUR')):
        con.execute("DELETE FROM app_config WHERE key=?", (k,))
        con.execute("INSERT INTO app_config (key, value) VALUES (?, ?)", (k, v))
    con.commit()
    con.close()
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
        yield base, b
        b.close()


@pytest.mark.parametrize('width,theme', [(390, 'light'), (390, 'dark'), (1440, 'light'), (1440, 'dark')])
def test_fuel_line_of_a_running_charge(browser, width, theme):
    base, b = browser
    ctx = b.new_context(viewport={'width': width, 'height': 900}, has_touch=width < 600,
                        device_scale_factor=2 if width < 600 else 1, service_workers='block')
    ctx.add_init_script(f"try{{localStorage.setItem('ev_theme','{theme}')}}catch(e){{}}")
    ctx.route('**/api/fuel/live*', lambda route: route.fulfill(
        status=200, content_type='application/json', body=json.dumps(LIVE)))
    ctx.route('**/tile.openstreetmap.org/**', lambda route: route.abort())
    page = ctx.new_page()
    try:
        page.goto(base + '/', wait_until='load', timeout=90000)
        page.wait_for_function("(() => { const b = document.getElementById('fuelLive');"
                               " return b && !b.classList.contains('d-none'); })()", timeout=30000)
        page.evaluate("document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))")
        m = page.evaluate(MEASURE_JS)
        shots = os.environ.get('FUEL_LIVE_SHOTS')
        if shots:
            os.makedirs(shots, exist_ok=True)
            card = page.locator('section.ev-hero')
            card.screenshot(path=os.path.join(shots, f'fuel-live-{width}-{theme}.png'))
            page.screenshot(path=os.path.join(shots, f'dashboard-{width}-{theme}.png'))
    finally:
        ctx.close()
    assert m.get('shown'), m
    assert m['theme'] == theme
    kids = {k['id']: k for k in m['kids']}
    main = kids['fuelLiveMain']['text']
    assert '22,05' in main and '{' not in main, main
    detail = kids['fuelLiveDetail']['text']
    assert '171' in detail and '1,74' in detail and '{' not in detail, detail
    assert '12,22' in kids['fuelLiveSaved']['text']
    assert kids['fuelLiveEst']['text'].strip()
    assert 'Weekly Oil Bulletin' in m['title'] and '{' not in m['title']
    # nothing past the edge of the line, nor of the page
    assert m['sw'] <= m['cw'] + 1, m
    assert m['docW'] <= m['vw'] + 1, m
    for k in m['kids']:
        if k['w'] > 0:
            assert k['left'] >= m['left'] - 1 and k['right'] <= m['right'] + 1, k
            assert k['sw'] <= k['cw'] + 1 or k['display'] == 'inline', k
    # the badge follows the theme: a dark pill in the dark, a light one in the light
    est = kids['fuelLiveEst']
    if theme == 'dark':
        assert _lum(est['bg']) < 0.2 and _lum(est['color']) > 0.3, est
    else:
        assert _lum(est['bg']) > 0.7 and _lum(est['color']) < 0.4, est
