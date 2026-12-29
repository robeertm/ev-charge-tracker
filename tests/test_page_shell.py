# -*- coding: utf-8 -*-
"""Every page uses the same page shell and the same edges as the dashboard (v3.0.283).

Before, each tab picked its own width: the energy report and the XPENG
assistant 1100 px, the data-export import 920 px, settings 1280/900 px, OBD
a Bootstrap .container, the edit form half the width — on a wide screen
every tab started at a different place. Now one shell (<main class="ev-page">,
width and side margins in CSS variables) holds every page.

Two layers:

  * static, always: every template that extends base.html is listed below
    (a new tab cannot slip past), none of them brings its own centred box
    (.container, a wrapper with max-width and margin auto, a centred column),
    and the shell variables exist in custom.css.
  * browser, where Playwright is available: a demo instance, every page at
    1440, 2000, 2400 and 390 px (from 2200 px one centred column of at most
    2000 px). The left and right edge of the content (the union
    of everything visible in <main>, clipped to scroll containers) equal the
    dashboard's within 1 px, and no page scrolls sideways.
"""
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TPL = os.path.join(ROOT, 'templates')

# Every template that extends base.html -> the URL that shows it with the
# demo data, or None with the reason it cannot be opened there.
PAGES = {
    'dashboard.html': '/',
    'input.html': '/input',
    'history.html': '/history',
    'trips.html': '/trips',
    'report.html': '/report',
    'energy_days.html': '/report/energy',
    'year_review.html': '/report/year',
    'maintenance.html': '/maintenance',
    'pricing.html': '/pricing',
    'obd.html': '/obd',
    'logs.html': '/logs',
    'settings.html': '/settings',
    'data_act.html': '/data-act',
    'xpeng_connect.html': '/xpeng/connect',
    'vehicle_raw.html': '/vehicle/raw',
    'edit.html': '/edit/1',
    'vehicle_code.html': None,   # only for a car waiting for an e-mail code; static checks cover it
}
WIDTHS = (1440, 2000, 2400, 390)   # 2400: the ultra-wide centred column (>= 2200 px)

EDGE_JS = r"""() => {
  const main = document.querySelector('main');
  if (!main) return {nomain: true};
  const mb = main.getBoundingClientRect(), ms = getComputedStyle(main);
  const inner = {l: mb.left + parseFloat(ms.paddingLeft), r: mb.right - parseFloat(ms.paddingRight)};
  let l = Infinity, r = -Infinity;
  const skip = '.modal, .dropdown-menu, .leaflet-container, .table-responsive *, .tr-wrap *, script, style, template, .visually-hidden, .tooltip, .popover, .toast';
  main.querySelectorAll('*').forEach(e => {
    if (e.closest(skip) && !e.matches('.table-responsive, .tr-wrap')) return;
    const s = getComputedStyle(e);
    if (s.display === 'none' || s.visibility === 'hidden' || s.position === 'fixed' || s.position === 'absolute') return;
    const b = e.getBoundingClientRect();
    if (b.width < 1 || b.height < 1) return;
    if (e.matches('.row, [class^="col"], [class*=" col"], form, fieldset')) return;
    let p = e.parentElement, hidden = false, bl = b.left, br = b.right;
    while (p && p !== main) { const ps = getComputedStyle(p); if (ps.display === 'none' || ps.visibility === 'hidden') { hidden = true; break; }
      if (ps.overflowX !== 'visible') { const pb = p.getBoundingClientRect(); bl = Math.max(bl, pb.left); br = Math.min(br, pb.right); }
      p = p.parentElement; }
    if (hidden || br - bl < 1) return;
    l = Math.min(l, bl); r = Math.max(r, br);
  });
  return {cls: main.className, main_l: inner.l, main_r: inner.r, l: l, r: r,
          overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth};
}"""

HIDE_MODALS_JS = r"""() => {
  document.querySelectorAll('.modal.show').forEach(m => { m.classList.remove('show'); m.style.display = 'none'; });
  document.querySelectorAll('.modal-backdrop').forEach(b => b.remove());
  document.body.classList.remove('modal-open');
}"""


def _read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def _page_templates():
    out = []
    for name in sorted(os.listdir(TPL)):
        if name.endswith('.html') and re.search(r'{%\s*extends\s+["\']base\.html["\']', _read(os.path.join(TPL, name))):
            out.append(name)
    return out


def test_every_page_template_is_listed():
    found = set(_page_templates())
    assert found, 'no template extends base.html?'
    missing = sorted(found - set(PAGES))
    gone = sorted(set(PAGES) - found)
    assert not missing, f'new page template(s) not in PAGES of this test: {missing}'
    assert not gone, f'PAGES lists templates that no longer exist: {gone}'


def test_base_has_one_shell():
    base = _read(os.path.join(TPL, 'base.html'))
    assert re.search(r'<main class="ev-page"', base), 'base.html: <main> must be the shared .ev-page shell'
    css = _read(os.path.join(ROOT, 'static', 'css', 'custom.css'))
    for var in ('--ev-page-max', '--ev-page-pad-x'):
        assert var + ':' in css, f'custom.css: {var} missing'
    assert re.search(r'\.ev-page\s*\{[^}]*max-width:\s*var\(--ev-page-max\)', css)


def _style_blocks(src):
    return re.findall(r'<style[^>]*>(.*?)</style>', src, flags=re.S)


@pytest.mark.parametrize('name', sorted(PAGES))
def test_page_brings_no_own_width(name):
    src = _read(os.path.join(TPL, name))
    problems = []
    if re.search(r'class="container(?:\s|")', src):
        problems.append('uses Bootstrap .container (fixed max-width) — the page shell sets the width')
    for css in _style_blocks(src):
        for sel, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css):
            m = re.search(r'max-width:\s*(\d+)(px|rem|em)', body)
            if not m:
                continue
            px = int(m.group(1)) * (16 if m.group(2) != 'px' else 1)
            if px >= 600 or re.search(r'margin:\s*0\s+auto', body):
                problems.append(f'{sel.strip()} sets max-width {m.group(0)} — a page wrapper must not narrow the page')
    content = src.split('{% block content %}', 1)[-1]
    lead = content.lstrip()[:400]
    if re.match(r'(?:{#.*?#}\s*)*<div class="row justify-content-center">', lead, flags=re.S):
        problems.append('opens with a centred row — the page edges must stay at the shell')
    if re.search(r'class="[^"]*\bcol-[a-z]{2}-\d+[^"]*\b(?:mx-auto|offset-[a-z]{2}-\d)', content):
        problems.append('centred / offset column narrows the page')
    assert not problems, f'{name}: ' + '; '.join(problems)


# ---- browser ---------------------------------------------------------------

@pytest.fixture(scope='module')
def demo_app():
    pytest.importorskip('playwright.sync_api', reason='Playwright not installed')
    data_dir = tempfile.mkdtemp(prefix='evct-shell-')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = dict(os.environ, EV_DATA_DIR=data_dir, SECRET_KEY='shell-test-only',
               APP_HOST='127.0.0.1', APP_PORT=str(port), EV_SEED_DAYS='120')
    seed = subprocess.run([sys.executable, 'tools/seed_demo.py'], cwd=ROOT, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    if seed.returncode != 0:
        pytest.skip('demo data could not be seeded here')
    proc = subprocess.Popen([sys.executable, 'app.py'], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f'http://127.0.0.1:{port}'
    try:
        for _ in range(180):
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


def _browser(p):
    for kind in ('webkit', 'chromium'):
        try:
            return getattr(p, kind).launch()
        except Exception:
            continue
    pytest.skip('no browser available')


def test_every_page_has_the_dashboard_edges(demo_app):
    from playwright.sync_api import sync_playwright
    base = demo_app
    urls = [(n, u) for n, u in sorted(PAGES.items()) if u]
    problems = []
    table = []
    with sync_playwright() as p:
        browser = _browser(p)
        for width in WIDTHS:
            phone = width < 600
            ctx = browser.new_context(viewport={'width': width, 'height': 900}, has_touch=phone)
            ctx.route('**://*.tile.openstreetmap.org/**', lambda route: route.abort())
            page = ctx.new_page()
            page.goto(base + '/', wait_until='load', timeout=90000)   # first visit may open the wizard
            ref = None
            for name, url in [('dashboard.html', '/')] + [x for x in urls if x[0] != 'dashboard.html']:
                page.goto(base + url, wait_until='load', timeout=90000)
                page.wait_for_timeout(300)
                page.evaluate(HIDE_MODALS_JS)
                m = page.evaluate(EDGE_JS)
                if m.get('nomain'):
                    problems.append(f'{width} {url}: no <main>')
                    continue
                table.append(f'{width:>5} {url:<16} {m["l"]:7.1f} {m["r"]:7.1f}')
                if 'ev-page' not in m['cls'].split():
                    problems.append(f'{width} {url}: <main> is not the .ev-page shell')
                if m['overflow'] > 1:
                    problems.append(f'{width} {url}: page scrolls sideways by {m["overflow"]} px')
                if ref is None:
                    ref = m
                    if width >= 2200 and (m['r'] - m['l'] > 2000 + 1
                                          or abs(m['l'] - (width - m['r'])) > 1):
                        problems.append(f'{width} /: content {m["l"]:.0f}/{m["r"]:.0f} is not '
                                        'one centred column of at most 2000 px')
                    continue
                if abs(m['l'] - ref['l']) > 1 or abs(m['r'] - ref['r']) > 1:
                    problems.append(f'{width} {url}: content edges {m["l"]:.0f}/{m["r"]:.0f}, '
                                    f'dashboard {ref["l"]:.0f}/{ref["r"]:.0f}')
            ctx.close()
        browser.close()
    assert not problems, '\n'.join(problems) + '\n\n' + '\n'.join(table)
