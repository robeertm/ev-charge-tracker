# -*- coding: utf-8 -*-
"""Longest translations at 390 px: nothing is clipped or pushed out of view.

A real instance with the demo dataset, opened in WebKit (iPhone-sized viewport)
in every language of the app. For each label-heavy page (navigation, charge
form, statistics filters, settings, reports, maintenance) and for every modal
dialog on it:

  * the page does not scroll sideways,
  * no element reaches past the right edge of the viewport (except inside a
    deliberate scroll container or a map),
  * no text is cut off: an element that clips its content (overflow hidden or
    ellipsis) shows all of it.

Skips where Playwright, WebKit or the CDN stylesheet is unavailable.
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

sync_api = pytest.importorskip(
    'playwright.sync_api', reason='Playwright not installed')

LANGS = ('de', 'en', 'fr', 'es', 'it', 'nl')
PAGES = ('/', '/input', '/history', '/trips', '/report', '/report/energy', '/report/year', '/maintenance',
         '/settings', '/obd', '/xpeng/connect')

AUDIT_JS = """(scope) => {
  const root = scope ? document.querySelector(scope) : document.body;
  const vw = document.documentElement.clientWidth;
  const vis = e => { const s = getComputedStyle(e), b = e.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' && b.width > 0 && b.height > 0; };
  const name = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') +
    (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\\s+/).slice(0, 2).join('.') : '') +
    ' "' + (e.innerText || e.value || '').trim().replace(/\\s+/g, ' ').slice(0, 40) + '"';
  const inScroller = e => { for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (/(auto|scroll)/.test(s.overflowX) && p.scrollWidth > p.clientWidth) return true;
      if (p.matches('.leaflet-container,.table-responsive,pre,object,iframe,canvas')) return true; }
    return false; };
  const out = [], clipped = [];
  const list = Array.from(root.querySelectorAll('*'));
  for (const e of list) {
    if (!vis(e) || e.closest('.leaflet-container,svg,canvas,object,iframe,.modal:not(.show)') && root === document.body && e.closest('.modal:not(.show)')) continue;
    if (e.closest('.leaflet-container')) continue;
    const b = e.getBoundingClientRect(), s = getComputedStyle(e);
    if (e.matches('option,optgroup,script,style,br,.visually-hidden,.sr-only')) continue;
    if (b.right > vw + 1 && !inScroller(e) && !e.closest('.modal-backdrop')) out.push(name(e) + ' right=' + Math.round(b.right));
    const hides = /(hidden|clip)/.test(s.overflowX) || s.textOverflow === 'ellipsis';
    if (hides && e.scrollWidth > e.clientWidth + 1 && !e.matches('body,html') && !/(auto|scroll)/.test(s.overflowX)
        && !e.matches('.modal,.modal-dialog,.modal-content,.card,.card-body'))
      clipped.push(name(e) + ' ' + e.scrollWidth + '>' + e.clientWidth);
  }
  return {overflow: document.documentElement.scrollWidth - vw, out, clipped,
          styled: !!getComputedStyle(document.body).getPropertyValue('--bs-body-font-size')};
}"""

SHOW_MODAL_JS = """async (id) => {
  const el = document.getElementById(id);
  if (el.classList.contains('show')) return true;  // already open (e.g. first-run wizard)
  el.classList.remove('fade');
  const m = bootstrap.Modal.getOrCreateInstance(el, {backdrop: false, focus: false});
  await new Promise((r, j) => { const t = setTimeout(() => j(new Error('timeout')), 5000);
    el.addEventListener('shown.bs.modal', () => { clearTimeout(t); r(); }, {once: true}); m.show(); });
  return true;
}"""
HIDE_MODAL_JS = """async (id) => {
  const el = document.getElementById(id);
  const m = bootstrap.Modal.getInstance(el);
  if (!m) return;
  await new Promise(r => { const t = setTimeout(r, 3000); el.addEventListener('hidden.bs.modal', () => { clearTimeout(t); r(); }, {once: true}); m.hide(); });
}"""


@pytest.fixture(scope='module')
def phone_app():
    data_dir = tempfile.mkdtemp(prefix='evct-i18n390-')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = dict(os.environ, EV_DATA_DIR=data_dir, SECRET_KEY='i18n390-test-only',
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
        yield base, data_dir
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


def _set_language(data_dir, lang):
    con = sqlite3.connect(os.path.join(data_dir, 'ev_tracker.db'))
    con.execute("DELETE FROM app_config WHERE key='app_language'")
    con.execute("INSERT INTO app_config (key, value) VALUES ('app_language', ?)", (lang,))
    con.commit()
    con.close()


def _settle(page):
    page.evaluate("document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))")


def _report(where, r, problems):
    if r['overflow'] > 1:
        problems.append(f'{where} page scrolls sideways by {r["overflow"]} px')
    problems += [f'{where} past right edge: {x}' for x in r['out'][:6]]
    problems += [f'{where} text cut off: {x}' for x in r['clipped'][:6]]


def test_longest_translations_fit_at_390(phone_app):
    base, data_dir = phone_app
    problems = []
    with sync_api.sync_playwright() as p:
        try:
            browser = p.webkit.launch()
        except Exception:
            pytest.skip('no WebKit available')
        ctx = browser.new_context(viewport={'width': 390, 'height': 844}, has_touch=True, is_mobile=True,
                                  device_scale_factor=2)      # never 1: tests/test_phone_profile.py
        # Never wait on the network: everything the app needs is served locally.
        ctx.route(lambda url: not url.startswith(base), lambda route: route.abort())
        page = ctx.new_page()
        page.set_default_timeout(30000)
        page.goto(base + '/', wait_until='load', timeout=30000)
        for lang in [l for l in LANGS if l in os.environ.get('EV_I18N_LANGS', ','.join(LANGS)).split(',')]:
            _set_language(data_dir, lang)
            for path in PAGES:
                if os.environ.get('EV_I18N_VERBOSE'):
                    print(lang, path, flush=True)
                page.goto(base + path, wait_until='load', timeout=30000)
                _settle(page)
                r = page.evaluate(AUDIT_JS, None)
                if not r['styled']:
                    pytest.skip('Bootstrap stylesheet (CDN) not reachable')
                _report(f'[{lang} {path}]', r, problems)
                ids = page.evaluate("Array.from(document.querySelectorAll('.modal[id]')).map(m => m.id)")
                for mid in ids:
                    try:
                        page.evaluate(SHOW_MODAL_JS, mid)
                    except Exception as exc:
                        problems.append(f'[{lang} {path} #{mid}] dialog did not open: {str(exc)[:80]}')
                        continue
                    _settle(page)
                    _report(f'[{lang} {path} #{mid}]', page.evaluate(AUDIT_JS, '#' + mid), problems)
                    page.evaluate(HIDE_MODAL_JS, mid)
        browser.close()
    assert not problems, '\n'.join(sorted(set(problems))[:60])
