# -*- coding: utf-8 -*-
"""The report section "comparison with the fuel car" in a browser (plan S6):
demo data with several countries, WebKit (Chromium where there is none) at
390 px (phone) and 1512 px, light and dark. Visible, nothing past the page,
tap targets of at least 44 px, the three charts drawn (their canvases are
measured), no raw key. With ``FUEL_SECTION_SHOTS=<folder>`` the section is
photographed for the eye.
"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_mobile_390 import _set_language, phone_app, sync_api  # noqa: E402,F401

MEASURE_JS = r"""() => {
  const box = document.getElementById('fcmp');
  if (!box) return {missing: true};
  const vis = e => e.getBoundingClientRect().height > 0;
  const canv = [...box.querySelectorAll('canvas')].map(c => {
    const r = c.getBoundingClientRect(), card = c.closest('.card').getBoundingClientRect();
    return {id: c.id, w: r.width, h: r.height, inside: r.left >= card.left - 1 && r.right <= card.right + 1,
            drawn: !!window.Chart && !!Chart.getChart(c)};
  });
  const cards = [...box.querySelectorAll('.card')].filter(vis).map(c => {
    const r = c.getBoundingClientRect();
    return {top: r.top, bottom: r.bottom, left: r.left, right: r.right, sw: c.scrollWidth, cw: c.clientWidth};
  });
  const small = [...box.querySelectorAll('a,button,input,select')].filter(vis)
    .filter(e => e.getBoundingClientRect().height < 43.5).map(e => e.outerHTML.slice(0, 120));
  return {shown: vis(box), canv, cards, small, text: box.innerText,
          prices: (window.Chart && Chart.getChart(document.getElementById('plotFuelPrice')) || {data: {datasets: [{data: []}]}})
                  .data.datasets[0].data.filter(v => typeof v === 'number' && v > 0).length,
          rows: box.querySelectorAll('#fcmpRegions tr').length,
          legend: box.querySelectorAll('#fcmpLegend li').length,
          sources: box.querySelectorAll('#fcmpSources li').length,
          docW: document.documentElement.scrollWidth, vw: window.innerWidth};
}"""


@pytest.fixture(scope='module')
def browser(phone_app):  # noqa: F811
    base, data_dir = phone_app
    _set_language(data_dir, 'de')
    con = sqlite3.connect(os.path.join(data_dir, 'ev_tracker.db'))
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


@pytest.mark.parametrize('width,theme', [(390, 'light'), (390, 'dark'), (1512, 'light')])
def test_the_section_fits_and_draws(browser, width, theme):
    base, b = browser
    ctx = b.new_context(viewport={'width': width, 'height': 900}, has_touch=width < 600,
                        device_scale_factor=2 if width < 600 else 1, service_workers='block')
    ctx.add_init_script(f"try{{localStorage.setItem('ev_theme','{theme}')}}catch(e){{}}")
    ctx.route('**/tile.openstreetmap.org/**', lambda route: route.abort())
    page = ctx.new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    try:
        page.goto(base + '/report?range=all', wait_until='load', timeout=90000)
        page.wait_for_function("(() => { const b = document.getElementById('fcmp');"
                               " return b && !b.classList.contains('d-none'); })()", timeout=60000)
        # charts are built when they come near the screen
        for cid in ('plotFuelPrice', 'plotFuelPer100', 'plotFuelSaved'):
            page.evaluate(f"document.getElementById('{cid}').scrollIntoView({{block: 'center'}})")
            page.wait_for_function(f"!!Chart.getChart(document.getElementById('{cid}'))", timeout=30000)
        # the price chart above the section still draws beside the new rows
        page.evaluate("document.getElementById('plotPrice').scrollIntoView({block: 'center'})")
        page.wait_for_function("(() => { const c = Chart.getChart(document.getElementById('plotPrice'));"
                               " return !!c && c.data.datasets.some(d => d.data.length > 12) && c.height > 150; })()",
                               timeout=30000)
        page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        m = page.evaluate(MEASURE_JS)
        shots = os.environ.get('FUEL_SECTION_SHOTS')
        if shots:
            os.makedirs(shots, exist_ok=True)
            page.locator('#fcmp').screenshot(path=os.path.join(shots, f'fcmp-{width}-{theme}.png'))
    finally:
        ctx.close()
    assert not errors, errors
    assert m.get('shown'), m
    assert len(m['canv']) == 3
    for c in m['canv']:
        assert c['drawn'] and c['w'] > 200 and c['h'] > 150 and c['inside'], c
    assert m['docW'] <= m['vw'] + 1, (m['docW'], m['vw'])
    for c in m['cards']:
        assert c['sw'] <= c['cw'] + 1, c
    assert not m['small'], m['small']
    assert m['prices'] > 12, m['prices']
    assert 'undefined' not in m['text'] and 'NaN' not in m['text'] and '_' not in m['text'], m['text']
    assert m['rows'] >= 4 and m['legend'] >= 1 and m['sources'] >= 1, m
    for name in ('Deutschland', 'Frankreich', 'Super E5'):
        assert name in m['text'], name
    assert 'report.fcmp' not in m['text'] and 'fuel.' not in m['text'] and '{' not in m['text']
    if width >= 992:
        # two charts side by side, same height; full-width cards line up
        price, per100 = m['cards'][0 + 0], m['cards'][1]
        assert abs(price['top'] - per100['top']) < 1 and abs(price['bottom'] - per100['bottom']) < 1
        lefts = sorted({round(c['left']) for c in m['cards']})
        rights = sorted({round(c['right']) for c in m['cards']})
        assert len(lefts) == 2 and len(rights) == 2, (lefts, rights)


SAID_JS = r"""() => {
  const t = id => (document.getElementById(id) || {innerText: ''}).innerText.trim();
  const label = id => document.getElementById(id).querySelector('.kpi-label').innerText.trim().toLowerCase();
  return {topLabel: label('hlCostSavedTile'), top: t('hlCostSaved'), label: label('fcmpDiffTile'), value: t('fcmpDiff'),
          basis: t('fcmpBasis'), title: t('fcmpPriceTitle'), sources: t('fcmpSources'),
          count: t('kpiAvgPriceSub'), paid: t('booksPaid'),
          active: [...document.querySelectorAll('[data-preset].active')].map(b => b.dataset.preset)};
}"""


@pytest.mark.parametrize('dearer', [False, True])
def test_both_tiles_say_the_same(browser, phone_app, dearer):  # noqa: F811
    base, b = browser
    con = sqlite3.connect(os.path.join(phone_app[1], 'ev_tracker.db'))
    old = con.execute("SELECT charge_id, price_app FROM charge_fuel_ref").fetchall()
    if dearer:      # fuel for next to nothing: the electric car costs more
        con.execute("UPDATE charge_fuel_ref SET price_app = 0.01")
        con.commit()
    ctx = b.new_context(viewport={'width': 1440, 'height': 900}, service_workers='block')
    page = ctx.new_page()
    try:
        page.goto(base + '/report?range=all', wait_until='load', timeout=90000)
        page.wait_for_function("(() => { const x = document.getElementById('fcmp');"
                               " return x && !x.classList.contains('d-none'); })()", timeout=60000)
        m = page.evaluate(SAID_JS)
    finally:
        ctx.close()
        con.executemany("UPDATE charge_fuel_ref SET price_app = ? WHERE charge_id = ?",
                        [(price, cid) for cid, price in old])
        con.commit()
        con.close()
    assert m['top'] == m['value'] and '0,00' != m['value'].split()[0], m
    assert m['topLabel'].startswith('teurer' if dearer else 'gespart'), m
    assert m['label'].startswith('teurer' if dearer else 'gespart'), m
    assert m['active'] == ['all'], m
    assert m['title'].startswith('Spritpreis'), m
    assert 'Source' not in m['sources'] and 'European Commission' in m['sources'], m
    assert '×' not in m['count'] and 'Ladungen' in m['count'], m
    assert '×' not in m['paid'].split('\n')[1] if len(m['paid'].split('\n')) > 1 else True, m
    assert 'Ladungen' in m['paid'], m
