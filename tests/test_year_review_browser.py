# -*- coding: utf-8 -*-
"""Year in review in a browser at 390 px: three report tabs in one line, what
paper shows, no colour that calls more kilometres a problem, no unit alone on
a line, unknown kilometres, the empty state. Invented figures."""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_mobile_390 import _set_language, phone_app, sync_api  # noqa: E402,F401

YEAR = {
    'years': [2025, 2026], 'year': 2026, 'empty': False, 'as_of': '2026-12-29',
    'totals': {'km': 800, 'km_from': '2026-01-01', 'kwh': 140.0, 'co2': 14.0, 'count': 4, 'cost': 67.68,
               'fees': 9.68, 'estimated_cost': 16.0, 'cost_per_kwh': 0.4834},
    'months': [20, 0, 0, 0, 0, 0, 50, 0, 0, 40, 0, 30], 'cost_other_currencies': {'CHF': 12.5},
    'cheapest': {'date': '2026-12-20', 'eur_per_kwh': 0.3, 'kwh': 30.0, 'type': 'AC', 'place': 'Home'},
    'dearest': {'date': '2026-07-01', 'eur_per_kwh': 0.5, 'kwh': 50.0, 'type': 'DC',
                'place': 'A charging park with a rather long name, north side'},
    'places': [{'place': 'Ladepark at the northern ring road', 'count': 25, 'kwh': 594.0},
               {'place': 'Home', 'count': 18, 'kwh': 453.0}],
    'previous': {'year': 2025, 'start': '2025-01-01', 'end': '2025-12-29', 'km': 400, 'kwh': 70.0, 'cost': 21.0,
                 'co2': 15.0, 'count': 3, 'estimated_cost': 0},
    'previous_from': None,
    'delta': {'km': 100.0, 'kwh': 100.0, 'cost': 222.3, 'co2': -6.7, 'count': 33.3},
}
EMPTY = {'years': [], 'year': None, 'empty': True}

# every line of text inside the page body, as the eye reads it
LINES_JS = r"""() => {
  const out = [], w = document.createTreeWalker(document.getElementById('yrBody'), NodeFilter.SHOW_TEXT);
  const rows = {};
  while (w.nextNode()) {
    const n = w.currentNode, box = n.parentElement.closest('.ev-tile-sub');
    if (!box || !n.data.trim()) continue;
    if (!box.dataset.no) box.dataset.no = 'b' + Object.keys(rows).length + '-' + Math.random();
    for (const m of n.data.matchAll(/\S+/g)) {
      const r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
      const key = box.dataset.no + '@' + Math.round(r.getClientRects()[0].top);
      rows[key] = (rows[key] ? rows[key] + ' ' : '') + m[0];
    }
  }
  return Object.values(rows);
}"""


@pytest.fixture(scope='module')
def phone(phone_app):  # noqa: F811
    base, data_dir = phone_app
    _set_language(data_dir, 'de')
    with sync_api.sync_playwright() as p:
        browser = None
        for kind in ('webkit', 'chromium'):
            try:
                browser = getattr(p, kind).launch()
                break
            except Exception:
                continue
        if browser is None:
            pytest.skip('no browser available')
        page = browser.new_context(viewport={'width': 390, 'height': 844}, has_touch=True,
                                   device_scale_factor=2, service_workers='block').new_page()
        page.goto(base + '/', wait_until='load')
        yield base, data_dir, page, p
        browser.close()


def _open(phone, answer):
    base, _, page = phone[:3]
    page.unroute('**/api/report/year*')
    page.route('**/api/report/year*', lambda route: route.fulfill(
        status=200, content_type='application/json', body=json.dumps(answer)))
    page.goto(base + '/report/year', wait_until='load')
    page.wait_for_function("!document.getElementById('yrBody').hidden || !document.getElementById('yrEmpty').hidden")
    return page


def test_three_tabs_stand_in_one_line(phone):
    base, data_dir, page = phone[:3]
    page.unroute('**/api/report/year*')
    try:
        for lang in ('de', 'en', 'fr', 'es', 'it', 'nl'):
            _set_language(data_dir, lang)
            for path in ('/report', '/report/energy', '/report/year'):
                page.goto(base + path, wait_until='load')
                m = page.evaluate("""() => { const a = [...document.querySelectorAll('.report-tabs .nav-link')];
                    const act = document.querySelector('.report-tabs .active').getBoundingClientRect();
                    return {tops: a.map(e => Math.round(e.getBoundingClientRect().top)),
                            h: a.map(e => e.getBoundingClientRect().height),
                            seen: act.left >= -1 && act.right <= innerWidth + 1,
                            wide: document.documentElement.scrollWidth - document.documentElement.clientWidth}; }""")
                assert len(m['tops']) == 3 and len(set(m['tops'])) == 1, (lang, path, m)
                assert min(m['h']) >= 44 and max(m['h']) < 60 and m['seen'] and m['wide'] <= 1, (lang, path, m)
    finally:
        _set_language(data_dir, 'de')


def test_figures_colours_and_lines(phone):
    page = _open(phone, YEAR)
    cls = {k: page.locator(f'#yr-{k}-sub .ev-delta').get_attribute('class').split()[-1]
           for k in ('km', 'kwh', 'cost', 'co2', 'count')}
    assert cls == {'km': 'ev-delta-flat', 'kwh': 'ev-delta-flat', 'count': 'ev-delta-flat',
                   'cost': 'ev-delta-up', 'co2': 'ev-delta-down'}
    assert '≈' in page.inner_text('#yr-cost') and '68' in page.inner_text('#yr-cost')
    assert 'davon geschätzt' in page.inner_text('#yrEstimated') and '16' in page.inner_text('#yrEstimated')
    assert '29.12.' in page.inner_text('#yrNote') and '29.12.2025' in page.inner_text('#yrNote')
    alone = [x for x in page.evaluate(LINES_JS) if x.strip(' ·') in ('kWh', 'km', '%', '≈')]
    assert not alone, alone
    assert '−6,7' in page.inner_text('#yr-co2-sub')
    small = page.evaluate("""() => [...document.querySelectorAll('.yr-links a, #yrActions button, #yrYear')]
        .map(e => [e.textContent.trim(), e.getBoundingClientRect()]).filter(([t, b]) => b.width < 44 || b.height < 44)
        .map(([t, b]) => t + ' ' + b.width + 'x' + b.height)""")
    assert not small, small


def test_paper_has_the_title_with_the_year(phone):
    page = _open(phone, YEAR)
    assert not page.locator('#yrHeadYear').is_visible()
    page.emulate_media(media='print')
    try:
        assert page.inner_text('.yr-head h4').strip().endswith('2026') and page.locator('.yr-head h4').is_visible()
        assert page.locator('#yrNote').is_visible() and page.locator('#yr-cost').is_visible()
        # the months as a drawing over the whole card, not the canvas of the window
        assert page.locator('#yrSheet').is_visible() and not page.locator('#yrChart').is_visible()
        assert page.locator('#yrSheet rect').count() == 12
        card, sheet = page.locator('#yrMonths').bounding_box(), page.locator('#yrSheet').bounding_box()
        assert sheet['width'] > card['width'] - 50 and sheet['x'] + sheet['width'] <= card['x'] + card['width']
        for sel in ('#yrYear', '#yrPng', '#yrPdf', '.report-tabs', '.ev-topbar', '.ev-tabbar'):
            assert not page.locator(sel).first.is_visible(), sel
    finally:
        page.emulate_media(media='screen')


def test_unknown_kilometres_are_a_dash_on_page_and_image(phone):
    r = json.loads(json.dumps(YEAR))
    r['totals'].update(km=None, km_from=None)
    r['delta']['km'] = None
    page = _open(phone, r)
    assert page.inner_text('#yr-km').strip() == '–' and not page.locator('#yr-km-sub .ev-delta').count()
    drawn = page.evaluate("""() => { const out = [], f = CanvasRenderingContext2D.prototype.fillText;
        CanvasRenderingContext2D.prototype.fillText = function(s){ out.push(s); return f.apply(this, arguments); };
        HTMLCanvasElement.prototype.toBlob = function(){};
        document.getElementById('yrPng').click(); return out; }""")
    assert '–' in drawn and not any('0 km' in s or s == 'km' for s in drawn), drawn
    assert any('davon geschätzt' in s for s in drawn) and any('2026' in s for s in drawn)


def test_the_empty_state_offers_no_image_and_no_pdf(phone):
    page = _open(phone, EMPTY)
    assert page.locator('#yrEmpty').is_visible() and not page.locator('#yrBody').is_visible()
    for sel in ('#yrPng', '#yrPdf', '#yrYear'):
        assert not page.locator(sel).is_visible(), sel


def test_the_pdf_is_one_sheet(phone):
    """Chromium only: WebKit cannot write a PDF without a print dialog."""
    base = phone[0]
    r = json.loads(json.dumps(YEAR))
    r['places'] = [dict(p, count=p['count'] - i) for i in range(3) for p in YEAR['places']][:5]
    try:
        browser = phone[3].chromium.launch()
    except Exception:
        pytest.skip('no Chromium available')
    try:
        for width, theme in ((1440, 'dark'), (390, 'light')):
            page = browser.new_context(viewport={'width': width, 'height': 844}, device_scale_factor=2,
                                       service_workers='block').new_page()
            page.add_init_script(f"localStorage.setItem('ev_theme', '{theme}')")
            page = _open((base, None, page), r)
            pdf = page.pdf(format='A4', margin={k: '12mm' for k in ('top', 'bottom', 'left', 'right')})
            assert len(re.findall(rb'/Type\s*/Page\b', pdf)) == 1, (width, theme)
            assert page.evaluate("document.documentElement.getAttribute('data-bs-theme')") == theme
    finally:
        browser.close()
