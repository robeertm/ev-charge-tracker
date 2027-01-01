#!/usr/bin/env python3
"""Renew the README screenshots from a demo instance (v3.0.283).

    EV_DATA_DIR=/tmp/ev-demo python tools/seed_demo.py
    EV_DATA_DIR=/tmp/ev-demo python tools/readme_screenshots.py [--out docs/screenshots] [--only trips,history]
    python tools/readme_screenshots.py --empty        the start page, from a new installation without data

Starts the app on a free local port against EV_DATA_DIR (seeded demo data,
never a real database), opens every view in a headless browser and writes
docs/screenshots/<name>.png (1920 x 1080) and docs/screenshots/mobile/<name>.png
(390 x 844 at 2x). Map tiles are not loaded: a screenshot in a public
repository shows no real place names. Needs Playwright with WebKit or Chromium.
"""
import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DESKTOP = [
    ('dashboard', '/', 'light'), ('dashboard-dark', '/', 'dark'),
    ('vehicle', '/vehicle/raw', 'light'), ('vehicle-dark', '/vehicle/raw', 'dark'),
    ('trips', '/trips', 'light'), ('input', '/input', 'light'), ('history', '/history', 'light'),
    ('report', '/report', 'light'), ('report-fuel', '/report?range=all', 'light'),
    ('report-energy', '/report/energy', 'light'), ('maintenance', '/maintenance', 'light'), ('discounts', '/pricing?tab=discounts', 'light'),
    ('obd', '/obd', 'light'), ('logs', '/logs', 'light'), ('settings', '/settings', 'light'),
]
MOBILE = [
    ('dashboard', '/', 'light'), ('dashboard-dark', '/', 'dark'), ('input', '/input', 'light'),
    ('history', '/history', 'light'), ('trips', '/trips', 'light'), ('vehicle', '/vehicle/raw', 'light'),
    ('vehicle-dark', '/vehicle/raw', 'dark'), ('report', '/report', 'light'),
    ('report-fuel', '/report?range=all', 'light'),
    ('report-energy', '/report/energy', 'light'), ('maintenance', '/maintenance', 'light'),
    ('settings', '/settings', 'light'), ('obd', '/obd', 'light'), ('logs', '/logs', 'light'),
    ('discounts', '/pricing?tab=discounts', 'light'),
]
EMPTY = [('start', '/', 'light')]
# one section of a page instead of the window: name -> element id, charts inside it
SECTION = {'report-fuel': ('fcmp', ('plotFuelPrice', 'plotFuelPer100', 'plotFuelSaved'))}
CLEAN_JS = """() => {
  document.querySelectorAll('.modal.show').forEach(m => { m.classList.remove('show'); m.style.display = 'none'; });
  document.querySelectorAll('.modal-backdrop').forEach(b => b.remove());
  document.body.classList.remove('modal-open'); document.body.style.overflow = '';
}"""
NO_TILES_CSS = ('.leaflet-container { background: var(--ev-surface-2, #eef1f4) !important; }'
                '.leaflet-tile-pane { display: none !important; }'
                '#updateBanner { display: none !important; }')  # the check asks the live release feed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(ROOT, 'docs', 'screenshots'))
    ap.add_argument('--lang', default='en')
    ap.add_argument('--only', default='', help='comma-separated names, e.g. trips,history')
    ap.add_argument('--empty', action='store_true', help='the start page, from an empty data folder of its own')
    a = ap.parse_args()
    only = {n for n in a.only.split(',') if n}
    data = tempfile.mkdtemp(prefix='ev-empty-') if a.empty else os.environ.get('EV_DATA_DIR')
    desktop, mobile = (EMPTY, EMPTY) if a.empty else (DESKTOP, MOBILE)
    if not data:
        sys.exit('EV_DATA_DIR must point at a seeded demo data folder')
    from playwright.sync_api import sync_playwright
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = dict(os.environ, EV_DATA_DIR=data, APP_HOST='127.0.0.1', APP_PORT=str(port),
               SECRET_KEY=os.environ.get('SECRET_KEY', 'screenshots-only'))
    proc = subprocess.Popen([sys.executable, 'app.py'], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f'http://127.0.0.1:{port}'
    try:
        for _ in range(240):
            try:
                urllib.request.urlopen(base + '/api/health', timeout=2).read()
                break
            except Exception:
                time.sleep(0.5)
        os.makedirs(os.path.join(a.out, 'mobile'), exist_ok=True)
        with sync_playwright() as p:
            browser = None
            for kind in ('webkit', 'chromium'):
                try:
                    browser = getattr(p, kind).launch()
                    break
                except Exception:
                    continue
            if browser is None:
                sys.exit('no browser for Playwright')
            for shots, size, scale, sub in ((desktop, (1920, 1080), 1, ''), (mobile, (390, 844), 2, 'mobile')):
                for theme in ('light', 'dark'):
                    todo = [s for s in shots if s[2] == theme and (not only or s[0] in only)]
                    if not todo:
                        continue
                    ctx = browser.new_context(viewport={'width': size[0], 'height': size[1]},
                                              device_scale_factor=scale, has_touch=size[0] < 600,
                                              locale='en-IE', service_workers='block')
                    ctx.add_init_script(f"try{{localStorage.setItem('ev_theme','{theme}')}}catch(e){{}}")
                    ctx.route(re.compile(r'tile\.openstreetmap\.org'), lambda r: r.abort())
                    page = ctx.new_page()
                    page.goto(base + '/', wait_until='load', timeout=90000)
                    for name, url, _ in todo:
                        page.goto(base + url, wait_until='load', timeout=90000)
                        try:                    # figures and charts come after the page
                            page.wait_for_load_state('networkidle', timeout=20000)
                        except Exception:
                            pass
                        page.wait_for_timeout(2500)
                        page.evaluate(CLEAN_JS)
                        page.add_style_tag(content=NO_TILES_CSS)
                        page.wait_for_timeout(300)
                        fn = os.path.join(a.out, sub, name + '.png')
                        if name in SECTION:
                            box, charts = SECTION[name]
                            # the bars that stick to the window would lie across the section
                            page.add_style_tag(content='.ev-topbar, .ev-tabbar { display: none !important; }'
                                                       f'#{box} {{ padding: 16px !important; margin: 0 !important; }}')
                            for cid in charts:      # charts are drawn near the screen
                                page.evaluate(f"document.getElementById('{cid}').scrollIntoView({{block: 'center'}})")
                                page.wait_for_function(f"!!Chart.getChart(document.getElementById('{cid}'))",
                                                       timeout=30000)
                                page.wait_for_timeout(800)
                            page.locator('#' + box).screenshot(path=fn)
                        else:
                            page.screenshot(path=fn)
                        print(fn, flush=True)
                    ctx.close()
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except Exception:
            proc.kill()
        if a.empty:
            shutil.rmtree(data, ignore_errors=True)


if __name__ == '__main__':
    main()
