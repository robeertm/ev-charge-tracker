# -*- coding: utf-8 -*-
"""Optional sign-in helper of the EV Charge Tracker (v3.0.221).

A small container next to the tracker that shows a real browser on the
vendor's own sign-in page, so a driver can sign in and solve the vendor's
slider puzzle *themselves* — through a remote screen (noVNC) embedded in the
tracker. When the sign-in is done, the tracker collects the session cookies
once and the browser is closed. There is no captcha solver here, nothing
reads the form fields, and the password is never stored: it only passes
through the browser like on any computer.

Control API (internal only — the compose file publishes no port)::

    GET  /health                       {"ok", "version", "busy"}
    POST /session/start   {"secret"}   start one sign-in; answers the screen password
    GET  /session/status  X-Helper-Secret      {"state", "detail"}
    POST /session/result  X-Helper-Secret      the session document, once; then teardown
    POST /session/stop    X-Helper-Secret      teardown

``secret`` is chosen by the tracker per sign-in; status, result and stop need
it. One sign-in at a time; it ends by itself after ``SESSION_MAX_S``. The
browser may only load the vendor's sign-in and report domains plus the
puzzle provider (see ``ALLOW``); everything else is refused and the host is
noted (no paths, no values).

Standard library plus Playwright (Chromium). Runs as an unprivileged user.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
try:  # the image copies it next to this file
    sys.path.insert(0, HERE)
    import xpeng_web  # noqa: E402
except ImportError:  # a checkout: login_helper/ next to services/
    sys.path[0] = os.path.dirname(HERE)
    from services import xpeng_web  # noqa: E402

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('login-helper')

PORT = int(os.environ.get('HELPER_PORT', '7700'))
VNC_WS_PORT = int(os.environ.get('HELPER_VNC_PORT', '6080'))
DISPLAY = os.environ.get('HELPER_DISPLAY', ':99')
WIDTH = int(os.environ.get('HELPER_WIDTH', '1024'))
HEIGHT = int(os.environ.get('HELPER_HEIGHT', '720'))
SESSION_MAX_S = int(os.environ.get('HELPER_SESSION_MAX_S', '900'))
RESULT_KEEP_S = 300
NOVNC_WEB = os.environ.get('HELPER_NOVNC_WEB', '/opt/novnc')
#: Host suffixes the browser may load. The vendor (sign-in, report, static
#: files, monitoring) and NetEase Yidun, the provider of the slider puzzle.
ALLOW = ('xpeng.com', 'xiaopeng.com', 'dun.163.com', 'dun.163yun.com', '126.net',
         'nosdn.127.net') + tuple(
    h.strip().lstrip('.').lower() for h in os.environ.get('HELPER_ALLOW_EXTRA', '').split(',')
    if h.strip())
CALLBACK_PREFIX = xpeng_web.REPORT_PAGE + '/webAuthSdk/callback'


def app_version() -> str:
    """The tracker version this image was built from (``config.py`` copy)."""
    try:
        with open(os.path.join(HERE, 'app_version.txt'), encoding='utf-8') as fh:
            return fh.read().strip() or 'unknown'
    except OSError:
        return 'unknown'


def host_allowed(url: str) -> bool:
    p = urllib.parse.urlparse(url)
    if p.scheme in ('data', 'blob', 'about'):
        return True
    if p.scheme not in ('https', 'wss'):
        return False
    host = (p.hostname or '').lower()
    return any(host == a or host.endswith('.' + a) for a in ALLOW)


def rewrite_callback(url: str, callback: str) -> str | None:
    """The sign-in's last hop, pointed at the report's own callback.

    The sign-in service redirects to ``…/webAuthSdk/callback?code=…`` with a
    ``state`` of its own; the report only accepts its callback address
    verbatim plus ``&code=``. Returns the new URL, or None to leave it."""
    if not url.startswith(CALLBACK_PREFIX) or url.startswith(callback):
        return None
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    code = (q.get('code') or [''])[0]
    if not code or not re.fullmatch(r'[A-Za-z0-9._~-]{1,512}', code):
        return None
    sep = '&' if '?' in callback else '?'
    return f'{callback}{sep}code={urllib.parse.quote(code, safe="")}'


def session_doc(cookies: list, device_hint: str = '') -> dict:
    """A ``xpeng-web-cookies/1`` document from Playwright cookies."""
    out, device = [], device_hint
    for c in cookies:
        if c.get('name') == xpeng_web.APP_ID and c.get('value'):
            device = device or c['value']
        out.append({'name': c.get('name'), 'value': c.get('value'),
                    'domain': c.get('domain'), 'path': c.get('path') or '/',
                    'expires': c.get('expires', -1), 'httpOnly': bool(c.get('httpOnly')),
                    'secure': bool(c.get('secure'))})
    return xpeng_web.clean_doc({'format': xpeng_web.FORMAT,
                                'device_id': device or uuid.uuid4().hex, 'cookies': out})


class SignIn:
    """One sign-in: screen, remote access and browser, in a worker thread."""

    def __init__(self, secret: str):
        self.secret = secret
        self.vnc_password = secrets.token_urlsafe(12)[:8]
        self.state, self.detail = 'starting', ''
        self.result, self.result_at = None, 0.0
        self.blocked: set[str] = set()
        self.started = time.time()
        self.stop_event = threading.Event()
        self.procs: list[subprocess.Popen] = []
        self.tmp = tempfile.mkdtemp(prefix='signin-')
        self.thread = threading.Thread(target=self._run, name='signin', daemon=True)

    # life cycle ------------------------------------------------------
    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def expired(self) -> bool:
        if time.time() - self.started > SESSION_MAX_S:
            return True
        return bool(self.result_at and time.time() - self.result_at > RESULT_KEEP_S)

    def _spawn(self, args, **kw):
        p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
        self.procs.append(p)
        return p

    def _screen(self):
        env = dict(os.environ, DISPLAY=DISPLAY)
        self._spawn(['Xvfb', DISPLAY, '-screen', '0', f'{WIDTH}x{HEIGHT}x24',
                     '-nolisten', 'tcp'])
        for _ in range(50):
            if os.path.exists(f'/tmp/.X11-unix/X{DISPLAY.lstrip(":")}'):
                break
            time.sleep(0.1)
        pwfile = os.path.join(self.tmp, 'vncpass')
        subprocess.run(['x11vnc', '-storepasswd', self.vnc_password, pwfile],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        os.chmod(pwfile, 0o600)
        self._spawn(['x11vnc', '-display', DISPLAY, '-localhost', '-rfbport', '5900',
                     '-rfbauth', pwfile, '-forever', '-shared', '-noxdamage', '-quiet',
                     '-nolookup'], env=env)
        web = ['--web', NOVNC_WEB] if os.path.isdir(NOVNC_WEB) else []
        self._spawn(['websockify', *web, f'0.0.0.0:{VNC_WS_PORT}', 'localhost:5900'])
        time.sleep(0.5)

    def _teardown(self):
        for p in reversed(self.procs):
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    p.kill()
                except Exception:  # noqa: BLE001
                    pass
        self.procs.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # the sign-in -----------------------------------------------------
    def _run(self):
        try:
            self._screen()
            self._browse()
        except Exception as exc:  # noqa: BLE001
            log.warning('sign-in failed: %s', type(exc).__name__)
            if self.state not in ('done',):
                self.state, self.detail = 'failed', type(exc).__name__
        finally:
            self._teardown()
            if self.state not in ('done', 'failed'):
                self.state = 'stopped'

    def _browse(self):
        from playwright.sync_api import sync_playwright
        login = xpeng_web.begin_login()
        callback = login['callbackUrl']
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=False, env=dict(os.environ, DISPLAY=DISPLAY),
                args=[f'--window-size={WIDTH},{HEIGHT}', '--window-position=0,0',
                      '--kiosk', '--no-first-run', '--disable-features=Translate',
                      '--disable-extensions', '--disable-sync'])
            ctx = browser.new_context(no_viewport=True, service_workers='block',
                                      accept_downloads=False)

            def guard(route, request):
                url = request.url
                new = rewrite_callback(url, callback)
                if new:
                    route.continue_(url=new)
                    return
                if host_allowed(url):
                    route.continue_()
                    return
                host = urllib.parse.urlparse(url).hostname or '?'
                if host not in self.blocked:
                    self.blocked.add(host)
                    log.info('blocked host: %s', host)
                route.abort('blockedbyclient')

            ctx.route('**/*', guard)
            page = ctx.new_page()
            page.on('popup', lambda p: p.close())
            page.goto(login['authUrl'], wait_until='domcontentloaded', timeout=60000)
            self.state = 'waiting_login'
            log.info('sign-in page shown, waiting for the driver')
            want = set(xpeng_web.REPORT_COOKIES)
            while not self.stop_event.is_set() and not self.expired():
                names = {c['name'] for c in ctx.cookies()}
                if want <= names:
                    break
                page.wait_for_timeout(1000)
            else:
                self.state = 'stopped' if self.stop_event.is_set() else 'timeout'
                browser.close()
                return
            self.state = 'verifying'
            try:  # open the report once, like a person would after signing in
                page.goto(xpeng_web.REPORT_PAGE + '/home', wait_until='domcontentloaded',
                          timeout=30000)
                page.wait_for_timeout(1500)
            except Exception:  # noqa: BLE001 — the cookies are what counts
                pass
            doc = session_doc(ctx.cookies())
            browser.close()
        try:
            xpeng_web.check_session(doc)
        except xpeng_web.SessionExpired:
            self.state, self.detail = 'failed', 'session_not_accepted'
            return
        except xpeng_web.ReportError:
            pass  # the report may be slow; the tracker checks again
        self.result, self.result_at = doc, time.time()
        self.state = 'done'
        log.info('sign-in done (%d cookies), waiting for the tracker', len(doc['cookies']))
        while not self.stop_event.is_set() and not self.expired():
            time.sleep(0.5)
        self.result = None


class Helper:
    def __init__(self):
        self.lock = threading.Lock()
        self.current: SignIn | None = None

    def active(self) -> SignIn | None:
        """The sign-in in progress (ends an overdue one on the way)."""
        cur = self.current
        if cur and cur.expired() and cur.thread.is_alive():
            cur.stop()
        return cur if cur and cur.thread.is_alive() else None

    def owns(self, secret: str) -> SignIn | None:
        cur = self.current
        if cur and secret and hmac.compare_digest(cur.secret, secret):
            return cur
        return None


HELPER = Helper()


class Handler(BaseHTTPRequestHandler):
    server_version = 'ev-signin-helper'
    sys_version = ''

    def log_message(self, fmt, *args):  # no paths with secrets in the log
        log.debug('%s %s', self.command, self.path.split('?')[0])

    def _json(self, code: int, body: dict):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict:
        n = int(self.headers.get('Content-Length') or 0)
        if n <= 0 or n > 10_000:
            return {}
        try:
            return json.loads(self.rfile.read(n))
        except ValueError:
            return {}

    def do_GET(self):
        if self.path == '/health':
            cur = HELPER.active()
            return self._json(200, {'ok': True, 'version': app_version(),
                                    'busy': bool(cur and cur.thread.is_alive())})
        if self.path == '/session/status':
            cur = HELPER.owns(self.headers.get('X-Helper-Secret', ''))
            if not cur:
                return self._json(404, {'error': 'no_session'})
            state = 'timeout' if cur.expired() and cur.state != 'done' else cur.state
            return self._json(200, {'state': state, 'detail': cur.detail,
                                    'blocked': sorted(cur.blocked)[:20]})
        return self._json(404, {'error': 'not_found'})

    def do_POST(self):
        if self.path == '/session/start':
            secret = str(self._body().get('secret') or '')
            if len(secret) < 32:
                return self._json(400, {'error': 'bad_secret'})
            with HELPER.lock:
                cur = HELPER.active()
                if cur:
                    # A sign-in that is already being torn down (cancelled,
                    # finished) does not block the next one: wait for it.
                    if not HELPER.owns(secret) and not cur.stop_event.is_set():
                        return self._json(409, {'error': 'busy'})
                    cur.stop()
                    cur.thread.join(timeout=15)
                    if cur.thread.is_alive():
                        return self._json(409, {'error': 'busy'})
                HELPER.current = SignIn(secret)
                HELPER.current.start()
                return self._json(200, {'ok': True, 'vnc_password': HELPER.current.vnc_password,
                                        'width': WIDTH, 'height': HEIGHT})
        cur = HELPER.owns(self.headers.get('X-Helper-Secret', ''))
        if not cur:
            return self._json(404, {'error': 'no_session'})
        if self.path == '/session/result':
            if cur.state != 'done' or not cur.result:
                return self._json(409, {'error': 'not_ready', 'state': cur.state})
            doc, cur.result = cur.result, None
            cur.stop()
            return self._json(200, {'doc': doc})
        if self.path == '/session/stop':
            cur.result = None
            cur.stop()
            return self._json(200, {'ok': True})
        return self._json(404, {'error': 'not_found'})


def main():
    # PID 1 of its container: without a handler the kernel drops SIGTERM and
    # every stop waits for the kill. Nothing here needs saving.
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    srv = ThreadingHTTPServer(('0.0.0.0', PORT), Handler)
    srv.daemon_threads = True
    log.info('login helper %s listening on %d (screen via %d)', app_version(), PORT, VNC_WS_PORT)
    srv.serve_forever()


if __name__ == '__main__':
    main()
