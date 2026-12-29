# -*- coding: utf-8 -*-
"""The origin check with real browsers, in copies of the ways the app is used.

* ``lan``    — http://<address>:<port>, a plain address in the network. The
  browser sends no ``Sec-Fetch-Site`` there, only ``Origin``.
* ``https``  — an HTTPS front that keeps the host name, adds
  ``X-Forwarded-*`` and talks HTTP to the app (what ``tailscale serve`` does).
* ``home``   — the installed app: the service worker controls the page and
  every request passes through it, phone profile.
* ``proxy``  — plain HTTP proxy that replaces the host name and forwards the
  original one.

In each of them the app's own page saves a setting, keeps a chart range and
reads the car, and a page of another site tries the same (form, form without a
referrer, background request, picture and link without a referrer) and
changes nothing.

The certificate is self-signed and made here. Set OG_SHOTS=<folder> for
screenshots of the refusal. Skips where Playwright or a browser is missing.
"""
import http.client
import ipaddress
import os
import select
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
SHOTS = os.environ.get('OG_SHOTS')
WAYS = ('lan', 'https', 'home', 'proxy')
#: a caller in the shared range a tailnet uses
TAILNET_PEER = str(ipaddress.ip_network('100.64.0.0/10')[7])
#: reads that used to do more than read
READS = ('/api/vehicle/history?days=7&persist=1', '/api/vehicle/status', '/api/vehicle/status?force=1',
         '/api/vehicle/token/status', '/logout')


def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class _Wire(BaseHTTPRequestHandler):
    """The network cable: the browser is told to use this as its proxy, so
    ``http://192.0.2.10:<port>`` ends at ``127.0.0.1:<port>``. The headers stay
    as the browser wrote them, and the browser sees a plain address that is
    not its own machine. Works in a test container without a network."""
    protocol_version = 'HTTP/1.1'

    def _pass(self):
        to = urllib.parse.urlsplit(self.path)
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in ('connection', 'proxy-connection', 'accept-encoding', 'content-length')}
        _relay(self, to.port or 80, to._replace(scheme='', netloc='').geturl() or '/', headers)

    do_GET = do_POST = _pass

    def do_CONNECT(self):
        with socket.create_connection(('127.0.0.1', int(self.path.rsplit(':', 1)[1])), timeout=30) as up:
            self.send_response(200)
            self.end_headers()
            pair = [self.connection, up]
            while True:
                ready, _, _ = select.select(pair, [], [], 60)
                if not ready:
                    break
                try:
                    for s in ready:
                        data = s.recv(65536)
                        if not data:
                            raise OSError('closed')
                        (up if s is self.connection else self.connection).sendall(data)
                except OSError:
                    break
        self.close_connection = True

    def log_message(self, *a):
        pass


def _relay(handler, port, path, headers):
    body = handler.rfile.read(int(handler.headers.get('Content-Length') or 0))
    con = http.client.HTTPConnection('127.0.0.1', port, timeout=60)
    try:
        con.request(handler.command, path, body=body or None, headers=headers)
        r = con.getresponse()
        data = r.read()
        handler.send_response(r.status)
        for k, v in r.getheaders():
            if k.lower() not in ('connection', 'transfer-encoding', 'content-length', 'server', 'date'):
                handler.send_header(k, v)
        handler.send_header('Content-Length', str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
    except OSError:
        handler.close_connection = True
    finally:
        con.close()


def _front(app_port, *, keep_host, proto):
    class Front(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def _pass(self):
            asked = self.headers.get('Host', '')
            headers = {k: v for k, v in self.headers.items()
                       if k.lower() not in ('host', 'connection', 'accept-encoding', 'content-length')}
            headers.update({'Host': asked if keep_host else '127.0.0.1:%d' % app_port,
                            'X-Forwarded-Host': asked, 'X-Forwarded-Proto': proto,
                            'X-Forwarded-For': TAILNET_PEER})
            _relay(self, app_port, self.path, headers)

        do_GET = do_POST = _pass

        def log_message(self, *a):
            pass
    return Front


class _Other(BaseHTTPRequestHandler):
    """The page of another site: ``/<form|quiet|fetch>?<address of the app>``."""

    def do_GET(self):
        kind, _, target = self.path.lstrip('/').partition('?')
        reads = ''.join('<img src="%s%s" alt="" referrerpolicy="no-referrer">' % (target, p) for p in READS)
        html = ('<!doctype html><title>other</title><meta name="referrer" content="no-referrer">'
                + reads + '<a href="%s%s" rel="noreferrer">go</a>' % (target, READS[0])) \
            if kind == 'read' else ('<!doctype html><title>other</title>%s<form method="post" action="%s/settings">'
                '<input name="action" value="save_units"><input name="currency" value="USD">'
                '<input name="distance_unit" value="km"><button>go</button></form>%s') % (
            '<meta name="referrer" content="no-referrer">' if kind == 'quiet' else '', target,
            '<script>fetch("%s/settings",{method:"POST",mode:"no-cors",credentials:"include",'
            'body:new URLSearchParams({action:"save_units",currency:"USD",distance_unit:"km"})})'
            '.finally(()=>{document.title="sent"})</script>' % target if kind == 'fetch' else '')
        data = html.encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture(scope='module')
def ways():
    pytest.importorskip('playwright.sync_api')
    data_dir = tempfile.mkdtemp(prefix='evct-origin-')
    port = _free_port()
    env = dict(os.environ, EV_DATA_DIR=data_dir, SECRET_KEY='origin-browser-test',
               APP_HOST='127.0.0.1', APP_PORT=str(port))
    env.pop('EV_ALLOWED_ORIGINS', None)
    env.pop('EV_TRUSTED_PROXIES', None)
    log = open(os.path.join(data_dir, 'app.log'), 'w+')
    proc = subprocess.Popen([sys.executable, 'app.py'], cwd=ROOT, env=env, stdout=log, stderr=log)
    servers = []

    def serve(handler, tls=None):
        srv = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        srv.daemon_threads = True
        if tls:
            srv.socket = tls.wrap_socket(srv.socket, server_side=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv.server_address[1]

    try:
        for _ in range(240):
            if proc.poll() is not None:
                break
            try:
                urllib.request.urlopen('http://127.0.0.1:%d/api/health' % port, timeout=2).read()
                break
            except OSError:
                time.sleep(0.5)
        if proc.poll() is not None:
            log.seek(0)
            pytest.fail('app did not start: ' + log.read()[-1500:])
        from services.ssl_service import _ensure_self_signed_cert
        cert, key = _ensure_self_signed_cert(Path(data_dir) / 'front')
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(str(cert), str(key))
        yield {
            'lan': 'http://192.0.2.10:%d' % port,
            'https': 'https://tracker.example.test:%d' % serve(_front(port, keep_host=True, proto='https'), tls),
            'home': 'http://localhost:%d' % port,
            'proxy': 'http://192.0.2.10:%d' % serve(_front(port, keep_host=False, proto='http')),
            'other': 'http://198.51.100.7:%d' % serve(_Other),
            'wire': 'http://127.0.0.1:%d' % serve(_Wire),
            'db': os.path.join(data_dir, 'ev_tracker.db'), 'log': log.name}
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        shutil.rmtree(data_dir, ignore_errors=True)


def _config(db, key, value=None):
    con = sqlite3.connect(db, timeout=20)
    try:
        if value is not None:
            con.execute('DELETE FROM app_config WHERE key=?', (key,))
            con.execute('INSERT INTO app_config (key, value) VALUES (?, ?)', (key, value))
            con.commit()
        row = con.execute('SELECT value FROM app_config WHERE key=?', (key,)).fetchone()
        return row[0] if row else None
    finally:
        con.close()


def _traces(db):
    con = sqlite3.connect(db, timeout=20)
    try:
        out = dict(con.execute("SELECT key, value FROM app_config WHERE key LIKE 'vehicle_api_%'"
                               " OR key = 'dash_history_days'").fetchall())
        out['syncs'] = con.execute('SELECT COUNT(*) FROM vehicle_syncs').fetchone()[0]
        return out
    finally:
        con.close()


def _context(p, engine, way, wire):
    try:
        browser = getattr(p, engine).launch(proxy={'server': wire, 'bypass': 'localhost'})
    except Exception:
        pytest.skip('no %s available' % engine)
    kw = {'viewport': {'width': 1440, 'height': 900}}
    if way == 'home':
        kw = {k: v for k, v in p.devices['iPhone 13'].items() if k != 'default_browser_type'}
    ctx = browser.new_context(ignore_https_errors=True, locale='de-DE', **kw)
    ctx.route('**/tiles/**', lambda route: route.abort())
    return browser, ctx


@pytest.mark.parametrize('way', WAYS)
@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_own_page_saves_and_another_page_does_not(ways, engine, way):
    from playwright.sync_api import sync_playwright
    base = ways[way]
    _config(ways['db'], 'app_language', 'de')
    _config(ways['db'], 'currency', 'EUR')
    with sync_playwright() as p:
        browser, ctx = _context(p, engine, way, ways['wire'])
        try:
            page = ctx.new_page()
            sent = []
            page.on('request', lambda r: sent.append(r) if r.method == 'POST' else None)
            page.goto(base + '/settings', wait_until='load', timeout=90000)
            if way == 'home':
                state = page.evaluate("""async () => {
                    if (!('serviceWorker' in navigator)) return 'none';
                    await navigator.serviceWorker.register('/sw.js');
                    await navigator.serviceWorker.ready; return 'ready'; }""")
                if engine == 'chromium':
                    assert state == 'ready'
                page.reload(wait_until='load')
                if state == 'ready':
                    page.wait_for_function('navigator.serviceWorker.controller !== null', timeout=30000)

            # a form of the app
            with page.expect_navigation(timeout=90000):
                page.evaluate("""() => { const s = document.getElementById('currency');
                    s.value = 'CHF'; s.form.submit(); }""")
            assert '/settings' in page.url and _config(ways['db'], 'currency') == 'CHF'
            # a button that sends in the background
            code = page.evaluate("""() => fetch('/api/logs/clear', {method: 'POST'}).then(r => r.status)""")
            assert code == 200
            # asking the car gets past the check (no car here: 400)
            code = page.evaluate("""() => fetch('/api/vehicle/status', {method: 'POST'}).then(r => r.status)""")
            assert code == 400
            code = page.evaluate("""() => fetch('/api/vehicle/history?days=30', {method: 'POST'}).then(r => r.status)""")
            assert code == 200 and _config(ways['db'], 'dash_history_days') == '30'
            # the older way to send in the background, and a form a script builds
            code = page.evaluate("""() => new Promise(done => { const x = new XMLHttpRequest();
                x.open('POST', '/api/logs/clear'); x.onload = () => done(x.status); x.send(); })""")
            assert code == 200
            h = sent[0].all_headers()
            if way in ('lan', 'proxy'):
                assert 'sec-fetch-site' not in h, 'this way should show a browser that only sends Origin'
            print('%s %s: origin=%s site=%s' % (engine, way, h.get('origin'), h.get('sec-fetch-site')))

            # another site, open in the same browser: reading leaves no trace
            stored = _traces(ways['db'])
            foreign, answers = ctx.new_page(), []
            foreign.on('request', lambda r: answers.append(r) if '/api/vehicle/' in r.url else None)
            foreign.goto('%s/read?%s' % (ways['other'], base), wait_until='load', timeout=60000)
            assert len(answers) >= 4 and not any(r.headers.get('referer') for r in answers)
            with foreign.expect_navigation(timeout=60000) as nav:
                foreign.click('a', no_wait_after=True)
            assert nav.value.status == 200
            assert _traces(ways['db']) == stored and stored['dash_history_days'] == '30'
            foreign.close()

            for kind in ('form', 'quiet', 'fetch'):
                foreign = ctx.new_page()
                foreign.goto('%s/%s?%s' % (ways['other'], kind, base), wait_until='load', timeout=60000)
                if kind == 'fetch':
                    foreign.wait_for_function("document.title === 'sent'", timeout=30000)
                else:
                    with foreign.expect_navigation(timeout=60000) as nav:
                        foreign.click('button', no_wait_after=True)
                    assert nav.value.status == 403, (kind, nav.value.status)
                    assert foreign.locator('h1').inner_text() == 'Nicht ausgeführt'
                    assert foreign.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    if SHOTS and kind == 'form':
                        os.makedirs(SHOTS, exist_ok=True)
                        foreign.screenshot(path=os.path.join(SHOTS, 'refused-%s-%s.png' % (engine, way)))
                assert _config(ways['db'], 'currency') == 'CHF', kind
                foreign.close()
        finally:
            browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_a_refused_background_request_is_said_out_loud(ways, engine):
    """The person sits at a proxy that hides the name: the button must not
    just seem dead. The answer is made up here, the page is real."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser, ctx = _context(p, engine, 'home', ways['wire'])
        try:
            page = ctx.new_page()
            page.add_init_script("""const real = window.fetch;
                window.fetch = (url, init) => url !== '/api/logs/clear' ? real(url, init) : Promise.resolve(new Response(
                    '{"ok": false, "code": "cross_origin", "error": "Sent from http://a.example, app at b"}',
                    {status: 403, headers: {'X-EV-Refused': 'cross_origin', 'Content-Type': 'application/json'}}));""")
            page.goto(ways['home'] + '/logs', wait_until='load', timeout=90000)
            page.evaluate("() => { fetch('/api/logs/clear', {method: 'POST'}); }")
            box = page.locator('#origin-notice')
            box.wait_for(state='visible', timeout=15000)
            assert 'http://a.example' in box.inner_text()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            size = box.locator('button').bounding_box()
            assert size['width'] >= 44 and size['height'] >= 44, size
            if SHOTS:
                os.makedirs(SHOTS, exist_ok=True)
                page.screenshot(path=os.path.join(SHOTS, 'notice-%s.png' % engine))
            box.locator('button').click()
            assert box.count() == 0
        finally:
            browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_signing_in_and_out_and_a_page_from_before(ways, engine):
    """The sign-in form carries the mark without a script, the sign-out link
    sends a POST, and a page still open from before says "reload"."""
    from playwright.sync_api import sync_playwright
    _config(ways['db'], 'app_language', 'de')
    base, word = ways['lan'], 'a-long-password-1'
    with sync_playwright() as p:
        browser, ctx = _context(p, engine, 'lan', ways['wire'])
        try:
            old = ctx.new_page()
            old.goto(base + '/settings', wait_until='load', timeout=90000)
            page = ctx.new_page()
            page.goto(base + '/settings', wait_until='load', timeout=90000)
            code = page.evaluate("""w => fetch('/api/auth/enable', {method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({username: 'owner', password: w, password_confirm: w})}).then(r => r.status)""", word)
            assert code == 200
            # reading the address signs nobody out, the link does
            page.goto(base + '/logout', wait_until='load', timeout=60000)
            assert '/login' not in page.url
            page.goto(base + '/settings', wait_until='load', timeout=90000)
            with page.expect_navigation(url='**/login*', timeout=60000):
                page.evaluate("() => document.querySelector('.btn[href=\"/logout\"]').click()")
            page.fill('[name=username]', 'owner')
            page.fill('[name=password]', word)
            with page.expect_navigation(timeout=60000):
                page.click('button[type=submit]')
            assert '/login' not in page.url

            before = _config(ways['db'], 'currency')
            with old.expect_navigation(timeout=60000) as nav:
                old.evaluate("""() => { const s = document.getElementById('currency');
                    s.value = 'SEK'; s.form.submit(); }""")
            assert nav.value.status == 403 and 'neu' in old.locator('main p').first.inner_text()
            assert _config(ways['db'], 'currency') == before
            assert old.evaluate('document.documentElement.scrollWidth <= innerWidth')
        finally:
            _config(ways['db'], 'auth_enabled', 'false')
            browser.close()
