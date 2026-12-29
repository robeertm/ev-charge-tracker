# -*- coding: utf-8 -*-
"""The version history window in real browsers (Chromium and WebKit): a click on the version opens it, Esc / x / a tap
outside close it, the keyboard reaches it, it fits a phone (390) and a wide screen, in light and dark.

Set WN_SHOTS=<folder> to also write screenshots. Skips where Playwright, a browser or the demo data is unavailable."""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sync_api = pytest.importorskip('playwright.sync_api', reason='Playwright not installed')
SHOTS = os.environ.get('WN_SHOTS')


@pytest.fixture(scope='module')
def live():
    data_dir = tempfile.mkdtemp(prefix='evct-whatsnew-')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = dict(os.environ, EV_DATA_DIR=data_dir, SECRET_KEY='whatsnew-test-only',
               APP_HOST='127.0.0.1', APP_PORT=str(port))
    seed = subprocess.run([sys.executable, 'tools/seed_demo.py'], cwd=ROOT, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    if seed.returncode != 0:
        pytest.skip('demo data could not be seeded here')
    proc = subprocess.Popen([sys.executable, 'app.py'], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = 'http://127.0.0.1:%d' % port
    try:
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


def _language(data_dir, lang):
    con = sqlite3.connect(os.path.join(data_dir, 'ev_tracker.db'))
    con.execute("DELETE FROM app_config WHERE key='app_language'")
    con.execute("INSERT INTO app_config (key, value) VALUES ('app_language', ?)", (lang,))
    con.commit()
    con.close()


def _page(p, engine, width, height, theme='light', touch=False):
    try:
        browser = getattr(p, engine).launch()
    except Exception:
        pytest.skip('no %s available' % engine)
    # a phone has more than one device pixel per CSS pixel; phone mode at 1 crashes WebKit itself (tests/test_phone_profile.py)
    ctx = browser.new_context(viewport={'width': width, 'height': height}, has_touch=touch, is_mobile=touch and engine != 'firefox',
                              device_scale_factor=2 if touch else 1)
    ctx.add_init_script("try { localStorage.setItem('ev_theme', '%s'); } catch (e) {}" % theme)
    ctx.route('**/tiles/**', lambda route: route.abort())
    page = ctx.new_page()
    return browser, page


def _open(page, base, path='/history'):
    page.goto(base + path, wait_until='load', timeout=60000)
    page.evaluate("document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))")


def _shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.screenshot(path=os.path.join(SHOTS, name + '.png'))


def _version():
    sys.path.insert(0, ROOT)
    import config
    return config.Config.APP_VERSION


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_click_opens_esc_closes_and_focus_returns(live, engine):
    base, data_dir = live
    _language(data_dir, 'en')
    with sync_api.sync_playwright() as p:
        browser, page = _page(p, engine, 1440, 900)
        _open(page, base)
        for sel in ('footer .ver-link', 'nav .ver-link'):
            btn = page.locator(sel)
            assert btn.count() == 1 and btn.inner_text().strip() == 'v' + _version()
            btn.click()
            page.wait_for_selector('.wn-sheet:not([hidden]) .wn-ver', timeout=10000)
            assert page.locator('.wn-sheet .wn-title').inner_text() == 'Version history'
            first = page.locator('.wn-sheet .wn-ver').first
            assert first.locator('.wn-vnum').inner_text().endswith('v' + _version())      # may be a range of the day
            assert first.locator('.wn-badge').count() == 1          # the installed version is marked
            assert first.locator('li').count() >= 1
            assert page.evaluate("document.activeElement.classList.contains('wn-x')")
            page.keyboard.press('Escape')
            page.wait_for_selector('.wn-sheet', state='hidden')
            assert page.evaluate("document.activeElement.classList.contains('ver-link')")
        # the close button and a tap on the backdrop
        page.locator('footer .ver-link').click()
        page.wait_for_selector('.wn-sheet:not([hidden]) .wn-ver')
        page.locator('.wn-x').click()
        page.wait_for_selector('.wn-sheet', state='hidden')
        page.locator('footer .ver-link').click()
        page.wait_for_selector('.wn-sheet:not([hidden]) .wn-ver')
        page.mouse.click(5, 5)
        page.wait_for_selector('.wn-sheet', state='hidden')
        # keyboard: Enter on the focused version opens it
        page.locator('footer .ver-link').focus()
        page.keyboard.press('Enter')
        page.wait_for_selector('.wn-sheet:not([hidden]) .wn-ver')
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_list_pages_and_stays_inside_the_window(live, engine):
    base, data_dir = live
    _language(data_dir, 'de')
    with sync_api.sync_playwright() as p:
        browser, page = _page(p, engine, 1440, 900)
        _open(page, base)
        page.locator('footer .ver-link').click()
        page.wait_for_selector('.wn-sheet:not([hidden]) .wn-ver')
        assert page.locator('.wn-title').inner_text() == 'Versionshistorie'
        shown = page.locator('.wn-ver').count()
        assert shown == 20
        page.locator('.wn-more').click()
        total = len(json.load(open(os.path.join(ROOT, 'static', 'whatsnew', 'versions.json')))['versions'])
        assert page.locator('.wn-ver').count() == total
        assert page.locator('.wn-more').count() == 0
        # a grouped entry shows its range, and the dialog keeps its size inside the screen
        assert page.locator('.wn-vnum', has_text=' \u2013 v').count() > 0
        r = page.evaluate("""() => { const c = document.querySelector('.wn-card').getBoundingClientRect();
          const b = document.querySelector('.wn-body');
          return {top: c.top, bottom: c.bottom, left: c.left, right: c.right, vw: innerWidth, vh: innerHeight,
                  scrolls: b.scrollHeight > b.clientHeight, over: b.scrollWidth - b.clientWidth}; }""")
        assert r['top'] >= 0 and r['bottom'] <= r['vh'] and r['left'] >= 0 and r['right'] <= r['vw'], r
        assert r['scrolls'] and r['over'] <= 1, r
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_phone_390_sheet_fits_and_the_version_is_tappable(live, engine, theme):
    base, data_dir = live
    _language(data_dir, 'de')
    with sync_api.sync_playwright() as p:
        browser, page = _page(p, engine, 390, 844, theme=theme, touch=True)
        _open(page, base)
        for sel in ('footer .ver-link', 'nav .ver-link'):
            if page.locator(sel).is_visible():
                b = page.locator(sel).bounding_box()
                assert b['height'] >= 43.5 and b['width'] >= 43.5, (sel, b)
        page.locator('footer .ver-link').scroll_into_view_if_needed()
        page.locator('footer .ver-link').tap()
        page.wait_for_selector('.wn-sheet:not([hidden]) .wn-ver', timeout=10000)
        assert page.evaluate("document.documentElement.getAttribute('data-bs-theme')") == theme
        _shot(page, '%s-%s-390-de' % (engine, theme))
        r = page.evaluate("""() => { const c = document.querySelector('.wn-card').getBoundingClientRect();
          const bad = [...document.querySelectorAll('.wn-card *')].filter(e => { const b = e.getBoundingClientRect();
            return b.width > 0 && (b.right > c.right + 1 || b.left < c.left - 1); }).length;
          const x = document.querySelector('.wn-x').getBoundingClientRect();
          return {bottom: c.bottom, vh: innerHeight, left: c.left, right: c.right, vw: innerWidth, bad,
                  x: [x.width, x.height], page: document.documentElement.scrollWidth - innerWidth}; }""")
        assert r['left'] >= 0 and r['right'] <= r['vw'] and r['bottom'] <= r['vh'] + 1, r
        assert r['bad'] == 0 and r['x'][0] >= 43.5 and r['x'][1] >= 43.5 and r['page'] <= 1, r
        page.locator('.wn-x').tap()
        page.wait_for_selector('.wn-sheet', state='hidden')
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_settings_about_row_opens_it_in_every_language(live, engine):
    base, data_dir = live
    with sync_api.sync_playwright() as p:
        browser, page = _page(p, engine, 1440, 900)
        titles = {}
        for lang in ('de', 'en', 'es', 'fr', 'it', 'nl'):
            _language(data_dir, lang)
            _open(page, base, '/settings')
            # a demo install without a car opens the car wizard over the page; it is not what this test is about
            try:
                page.wait_for_selector('#carWizardModal.show', timeout=4000)
            except sync_api.TimeoutError:
                pass
            page.evaluate("document.querySelectorAll('.modal, .modal-backdrop').forEach(n => n.remove()); document.body.classList.remove('modal-open'); document.body.style.overflow = ''")
            page.locator('td .ver-link').click()
            page.wait_for_selector('.wn-sheet:not([hidden]) .wn-ver', timeout=10000)
            titles[lang] = page.locator('.wn-title').inner_text()
            text = json.load(open(os.path.join(ROOT, 'static', 'whatsnew', '%s.json' % lang), encoding='utf-8'))[_version()][0]
            assert page.locator('.wn-ver').first.locator('li').first.inner_text() == text
            if lang == 'de':
                _shot(page, '%s-light-1440-de' % engine)
            page.keyboard.press('Escape')
        assert len(set(titles.values())) == 6, titles
        browser.close()
