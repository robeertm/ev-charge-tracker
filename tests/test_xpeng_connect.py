# -*- coding: utf-8 -*-
""""Add XPENG": assistant, helper control, fallback upload, screen pass-through.

The app runs in a subprocess on a throwaway data folder; the sign-in helper
is a stand-in (fake responses for its control API, and a tiny WebSocket echo
server for its screen), so no browser and no vendor are involved. The pure
parts of the helper (allowed hosts, callback rewrite, session document) are
imported directly.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _helper_mod():
    spec = importlib.util.spec_from_file_location(
        'signin_helper_server', os.path.join(ROOT, 'login_helper', 'server.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _cookies():
    return [
        {'name': 'wasxuid', 'value': '777', 'domain': '.xpeng.com', 'path': '/'},
        {'name': 'wasxid-xp_car_owner_service_oversea', 'value': 'abc', 'domain': 'iot-web-eur.xpeng.com'},
        {'name': 'xp_car_owner_service_oversea', 'value': 'devid0123', 'domain': 'iot-web-eur.xpeng.com'},
        {'name': 'tracker', 'value': '1', 'domain': '.example.net'},
    ]


# ── helper, pure ──────────────────────────────────────────────────────
def test_helper_allows_only_vendor_and_puzzle_hosts():
    H = _helper_mod()
    for ok in ('https://login.xpeng.com/sso/web/loginCheck', 'https://static.xpeng.com/a.js',
               'https://f.xiaopeng.com/x', 'https://c.dun.163.com/api', 'data:image/png;base64,AA',
               'about:blank'):
        assert H.host_allowed(ok), ok
    for bad in ('https://accounts.google.com/', 'http://login.xpeng.com/', 'https://xpeng.com.evil.net/',
                'https://evilxpeng.com/', 'ftp://login.xpeng.com/'):
        assert not H.host_allowed(bad), bad


def test_helper_points_the_last_hop_at_the_report_callback():
    H = _helper_mod()
    cb = H.CALLBACK_PREFIX + '?state=mine'
    hop = H.CALLBACK_PREFIX + '?code=AbC-123&state=theirs'
    assert H.rewrite_callback(hop, cb) == cb + '&code=AbC-123'
    assert H.rewrite_callback(cb + '&code=x', cb) is None                  # already ours
    assert H.rewrite_callback(H.CALLBACK_PREFIX + '?code=a%20b', cb) is None  # odd code
    assert H.rewrite_callback('https://login.xpeng.com/?code=1', cb) is None


def test_helper_session_document_drops_foreign_cookies():
    H = _helper_mod()
    doc = H.session_doc(_cookies())
    assert doc['format'] == 'xpeng-web-cookies/1' and doc['device_id'] == 'devid0123'
    assert 'tracker' not in {c['name'] for c in doc['cookies']}


def test_helper_control_is_busy_only_for_a_live_foreign_sign_in():
    import threading
    import urllib.error
    import urllib.request
    H = _helper_mod()

    class StandIn:
        """A sign-in without screen or browser: lives until stopped."""
        def __init__(self, secret):
            self.secret, self.vnc_password = secret, 'pw'
            self.stop_event = threading.Event()
            self.thread = threading.Thread(target=self.stop_event.wait, daemon=True)
            self.state, self.result, self.result_at, self.started = 'waiting', None, None, 0

        def start(self):
            self.thread.start()

        def stop(self):
            self.stop_event.set()

        def expired(self):
            return False

    H.SignIn = StandIn
    H.HELPER = H.Helper()
    srv = H.ThreadingHTTPServer(('127.0.0.1', 0), H.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = 'http://127.0.0.1:%d' % srv.server_address[1]

    def post(path, body, secret=''):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method='POST',
                                     headers={'Content-Type': 'application/json', 'X-Helper-Secret': secret})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    a, b = 'a' * 40, 'b' * 40
    try:
        assert post('/session/start', {'secret': 'short'}) == 400
        assert post('/session/start', {'secret': a}) == 200
        assert post('/session/start', {'secret': b}) == 409          # someone else is signing in
        assert post('/session/stop', {}, secret=b) == 404            # and cannot stop it
        assert post('/session/stop', {}, secret=a) == 200
        assert post('/session/start', {'secret': b}) == 200          # a cancelled one does not block
        assert H.HELPER.current.secret == b
    finally:
        H.HELPER.current.stop()
        srv.shutdown()


# ── app ───────────────────────────────────────────────────────────────
_PREAMBLE = r"""
import io, json, sys, threading, socket, time
sys.path.insert(0, %r)
from app import create_app
from models.database import db, Vehicle, VendorAccount
from services import xpeng_connect_web as xc, xpeng_accounts as xa
app = create_app()
client = app.test_client()
COOKIES = json.loads(%r)

class R(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data); self.status = status
    def __enter__(self): return self
    def __exit__(self, *a): return False

class FakeHelper:
    def __init__(self, version):
        self.version, self.state, self.calls = version, 'waiting_login', []
    def __call__(self, req, timeout=None):
        import urllib.error
        path = req.full_url.split('7700', 1)[-1]
        self.calls.append((req.get_method(), path, req.get_header('X-helper-secret')))
        if self.version is None:
            raise urllib.error.URLError('down')
        if path == '/health':
            return R(json.dumps({'ok': True, 'version': self.version, 'busy': False}).encode())
        if path == '/session/start':
            body = json.loads(req.data)
            self.secret = body['secret']
            return R(json.dumps({'ok': True, 'vnc_password': 'pw123456', 'width': 1024, 'height': 720}).encode())
        if req.get_header('X-helper-secret') != getattr(self, 'secret', None):
            raise urllib.error.HTTPError(req.full_url, 404, 'no', {}, io.BytesIO(b'{}'))
        if path == '/session/status':
            return R(json.dumps({'state': self.state, 'detail': ''}).encode())
        if path == '/session/result':
            return R(json.dumps({'doc': {'format': 'xpeng-web-cookies/1', 'device_id': 'd1',
                                         'cookies': COOKIES}}).encode())
        return R(b'{"ok": true}')

def page(path):
    r = client.get(path)
    return r.status_code, r.get_data(as_text=True)
def post(path, body, origin=None):
    h = {'Origin': origin} if origin else {}
    r = client.post(path, json=body, headers=h)
    return r.status_code, r.get_json(silent=True) or {}
""" % (ROOT, json.dumps(_cookies()))


def _run(d, script, timeout=180):
    script += "\nsys.stdout.flush()\nimport os\nos._exit(0)\n"
    env = dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='xpeng-connect-test')
    p = subprocess.run([sys.executable, '-c', _PREAMBLE + script], cwd=ROOT,
                       env=env, capture_output=True, text=True, timeout=timeout)
    assert p.returncode == 0, p.stderr[-3000:]
    last = [ln for ln in p.stdout.splitlines() if ln.startswith('{')]
    assert last, p.stdout[-1500:] + p.stderr[-1500:]
    return json.loads(last[-1])


def test_assistant_without_helper_and_without_vehicle():
    d = tempfile.mkdtemp(prefix='evct-xpc-')
    try:
        res = _run(d, r"""
xc.HELPER_OPEN = FakeHelper(None)
# The native case on purpose: the test itself may run inside a container
# (the NAS test image does), where the page rightly shows another case.
from services import runtime_env
runtime_env._cached = False         # as on a native install
out = {}
with app.app_context():
    for v in Vehicle.query.all(): db.session.delete(v)
    db.session.commit()
out['novehicle'] = page('/xpeng/connect')
with app.app_context():
    db.session.add(Vehicle(name='Family car')); db.session.commit()
out['nohelper'] = page('/xpeng/connect')
out['start'] = post('/api/xpeng/connect/start', {'vehicle_id': 1})
out['settings'] = page('/settings')
print(json.dumps(out))
""")
        code, html = res['novehicle']
        assert code == 200 and 'xpc.' not in html
        code, html = res['nohelper']
        # Not in a container: no window, no command, the fallback in words.
        assert code == 200 and 'data-case="native"' in html and 'docker compose' not in html
        assert 'id="xpc-open"' not in html and 'xpc-upload-form' in html
        # The fallback stays folded: it is a fallback, not the way in.
        assert '<details class="card mb-3 xpc-more" id="xpc-upload">' in html
        assert res['start'][0] == 503 and res['start'][1]['error'] == 'helper_missing'
        code, html = res['settings']
        assert code == 200 and 'id="sec-xpeng"' in html and 'href="/xpeng/connect"' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_sign_in_through_the_helper_stores_a_sealed_session():
    d = tempfile.mkdtemp(prefix='evct-xpc-')
    try:
        res = _run(d, r"""
from config import Config
fake = FakeHelper(Config.APP_VERSION)
xc.HELPER_OPEN = fake
xc.CHECK_SESSION = lambda doc: [{'key': 'k1', 'type': 'G6', 'vin_tail': '1234'}]
out = {}
with app.app_context():
    v = Vehicle.query.first(); v.name = 'XPENG G6'; db.session.commit()
code, html = page('/xpeng/connect')
out['page'] = [code, 'id="xpc-open"' in html, 'xpc.' in html, 'helper_outdated' in html]
out['foreign'] = post('/api/xpeng/connect/start', {'vehicle_id': 1}, origin='https://evil.example')[0]
code, s = post('/api/xpeng/connect/start', {'vehicle_id': 1})
out['start'] = [code, sorted(s)]
out['status'] = client.get('/api/xpeng/connect/status?login=' + s['login']).get_json()
out['status_wrong'] = client.get('/api/xpeng/connect/status?login=nope').get_json()
out['ws_bad_token'] = client.get('/xpeng/connect/vnc-ws?t=wrong', headers={'Origin': 'http://localhost', 'Upgrade': 'websocket', 'Connection': 'Upgrade'}).status_code
out['ws_no_origin'] = client.get('/xpeng/connect/vnc-ws?t=' + s['token'], headers={'Upgrade': 'websocket', 'Connection': 'Upgrade'}).status_code
out['vnc_traversal'] = client.get('/xpeng/connect/vnc/core/../../etc/passwd').status_code
out['vnc_html'] = client.get('/xpeng/connect/vnc/vnc.html').status_code
fake.state = 'done'
out['finish'] = post('/api/xpeng/connect/finish', {'login': s['login']})
out['finish_again'] = post('/api/xpeng/connect/finish', {'login': s['login']})[0]
out['stopped'] = any(c[1] == '/session/stop' for c in fake.calls)
with app.app_context():
    acc = VendorAccount.query.first()
    out['acc'] = [acc.vehicle_id, acc.report_vehicle_key, acc.report_vin_tail, 'abc' in acc.session_enc,
                  xa.is_due(acc)]
code, html = page('/xpeng/connect')
out['listed'] = 'data-xpc-run="1"' in html and 'G6' in html
out['run'] = post('/api/xpeng/accounts/1/run', {})
out['remove'] = post('/api/xpeng/accounts/1/remove', {})
with app.app_context():
    out['left'] = VendorAccount.query.count()
print(json.dumps(out))
""")
        assert res['page'] == [200, True, False, False]
        assert res['foreign'] == 403
        assert res['start'][0] == 200 and res['start'][1] == ['height', 'login', 'password', 'token', 'ttl', 'width']
        assert res['status']['state'] == 'waiting_login'
        assert res['status_wrong']['state'] == 'gone'
        assert res['ws_bad_token'] == 403 and res['ws_no_origin'] == 403
        assert res['vnc_traversal'] == 404 and res['vnc_html'] == 404
        assert res['finish'] == [200, {'ok': True, 'vehicle_id': 1}]
        assert res['finish_again'] == 410
        assert res['stopped'] is True
        assert res['acc'] == [1, 'k1', '1234', False, True]
        assert res['listed'] is True
        assert res['run'] == [200, {'ok': True}] and res['remove'] == [200, {'ok': True}]
        assert res['left'] == 0
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_helper_starts_on_demand_through_the_updater_markers():
    d = tempfile.mkdtemp(prefix='evct-xpc-')
    try:
        res = _run(d, r"""
import pathlib
from services import container_update
from config import Config
inbox = pathlib.Path(%r); inbox.mkdir()
container_update.INBOX = inbox
fake = FakeHelper(None)
xc.HELPER_OPEN = fake
xc.CHECK_SESSION = lambda doc: [{'key': 'k1', 'type': 'G6', 'vin_tail': '1234'}]
out = {}
def markers(): return sorted(f.name for f in inbox.iterdir())
from services import runtime_env
runtime_env._cached = True          # as inside the container
def folded(html, cmd):
    # the command exists, but only inside the closed "advanced" part
    at = html.find(cmd)
    adv = html.find('id="xpc-nohelper-adv"')
    return 0 <= adv < at and '<details class="xpc-more xpc-adv mt-1" id="xpc-nohelper-adv">' in html
# 1. no updater next to us: no marker, the case in words, commands folded
out['old_start'] = post('/api/xpeng/connect/start', {'vehicle_id': 1})
out['old_markers'] = markers()
code, html = page('/xpeng/connect')
out['old_page'] = ['data-case="off"' in html, 'id="xpc-open"' in html,
                   folded(html, 'docker-install.sh'), folded(html, 'docker compose up -d ev-signin-helper')]
# 1b. an updater older than the on-demand start: "refresh the installation once"
(inbox / 'update.status').write_text('{"state":"idle"}')
code, html = page('/xpeng/connect')
out['older_page'] = ['data-case="old"' in html, 'id="xpc-open"' in html, folded(html, 'docker-install.sh')]
(inbox / 'update.status').unlink()
# 2. updater supports it: one tap writes the marker, answers "preparing"
(inbox / 'signin-helper.status').write_text('{"state":"idle","detail":"","at":""}')
code, html = page('/xpeng/connect')
out['new_page'] = ['id="xpc-open"' in html, 'id="xpc-prepare"' in html, 'docker compose --profile' in html]
out['foreign'] = post('/api/xpeng/connect/start', {'vehicle_id': 1}, origin='https://evil.example')[0]
out['foreign_markers'] = markers()
code, j = post('/api/xpeng/connect/start', {'vehicle_id': 1})
out['start'] = [code, j]
out['markers'] = markers()
out['marker_text'] = (inbox / 'signin-helper.request').read_text()
(inbox / 'signin-helper.status').write_text('{"state":"pulling","detail":"","at":""}')
out['poll'] = client.get('/api/xpeng/connect/helper').get_json()
# 3. the helper is up: the page starts the sign-in, finish stops it again
(inbox / 'signin-helper.request').unlink()
fake.version = Config.APP_VERSION
out['up'] = client.get('/api/xpeng/connect/helper').get_json()['present']
code, s = post('/api/xpeng/connect/start', {'vehicle_id': 1})
out['signin'] = code
out['stop_during'] = 'signin-helper.stop' in markers()
fake.state = 'done'
out['finish'] = post('/api/xpeng/connect/finish', {'login': s['login']})[0]
out['stop_after_finish'] = 'signin-helper.stop' in markers()
out['stop_text'] = (inbox / 'signin-helper.stop').read_text()
# 4. cancel: stop marker as well (the app started the helper again first)
(inbox / 'signin-helper.stop').unlink()
fake.version = None
post('/api/xpeng/connect/start', {'vehicle_id': 1})
(inbox / 'signin-helper.request').unlink()
fake.version = Config.APP_VERSION
code, s = post('/api/xpeng/connect/start', {'vehicle_id': 1})
out['stop_before_cancel'] = 'signin-helper.stop' in markers()
post('/api/xpeng/connect/cancel', {'login': s['login']})
out['stop_after_cancel'] = 'signin-helper.stop' in markers()
# 5. a helper the owner started by hand is never stopped by the app
(inbox / 'signin-helper.stop').unlink()
code, s = post('/api/xpeng/connect/start', {'vehicle_id': 1})
post('/api/xpeng/connect/cancel', {'login': s['login']})
out['manual_helper_stop'] = 'signin-helper.stop' in markers()
# 6. gave up while preparing
fake.version = None
post('/api/xpeng/connect/start', {'vehicle_id': 1})
post('/api/xpeng/connect/cancel', {'preparing': True})
out['stop_after_preparing_cancel'] = 'signin-helper.stop' in markers()
# 7. the owner removed the window from the compose file: said in words, no button
(inbox / 'signin-helper.status').write_text('{"state":"absent","detail":"","at":""}')
code, html = page('/xpeng/connect')
out['absent_page'] = ['data-case="off"' in html, 'id="xpc-open"' in html]
print(json.dumps(out))
""" % os.path.join(d, 'inbox'))
        assert res['old_start'][0] == 503 and res['old_markers'] == []
        assert res['old_page'] == [True, False, True, True]
        assert res['older_page'] == [True, False, True]
        assert res['absent_page'] == [True, False]
        assert res['new_page'] == [True, True, False]
        assert res['foreign'] == 403 and res['foreign_markers'] == ['signin-helper.status']
        assert res['start'] == [202, {'preparing': True}]
        assert res['markers'] == ['signin-helper.request', 'signin-helper.status']
        assert res['marker_text'].strip() == '1'            # a trigger, no request data
        assert res['poll']['present'] is False and res['poll']['updater'] == 'pulling'
        assert res['up'] is True and res['signin'] == 200
        assert res['stop_during'] is False
        assert res['finish'] == 200 and res['stop_after_finish'] is True
        assert res['stop_text'].strip() == '1'
        assert res['stop_before_cancel'] is False and res['stop_after_cancel'] is True
        assert res['manual_helper_stop'] is False
        assert res['stop_after_preparing_cancel'] is True
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_several_cars_ask_which_one_and_upload_fallback():
    d = tempfile.mkdtemp(prefix='evct-xpc-')
    try:
        res = _run(d, r"""
fake = FakeHelper('0.0.1')
xc.HELPER_OPEN = fake
cars = [{'key': 'k1', 'type': 'G6', 'vin_tail': '1111'}, {'key': 'k2', 'type': 'G9', 'vin_tail': '2222'}]
xc.CHECK_SESSION = lambda doc: cars
out = {}
code, html = page('/xpeng/connect')
out['outdated'] = '0.0.1' in html
code, s = post('/api/xpeng/connect/start', {'vehicle_id': 1})
fake.state = 'done'
code, j = post('/api/xpeng/connect/finish', {'login': s['login']})
out['choose'] = [code, [c['key'] for c in j.get('choose', [])], bool(j.get('pending'))]
code, j2 = post('/api/xpeng/connect/finish', {'pending': j['pending'], 'car': 'k2'})
out['picked'] = [code, j2]
with app.app_context():
    out['key'] = VendorAccount.query.first().report_vehicle_key
# fallback: a session file
def up(raw, vid='1'):
    r = client.post('/api/xpeng/connect/upload', data={'vehicle_id': vid, 'car': 'k1',
                    'session': (io.BytesIO(raw), 'cookies.json')}, content_type='multipart/form-data')
    return [r.status_code, r.get_json()]
out['up_bad'] = up(b'not json')
out['up_nocookies'] = up(json.dumps({'format': 'xpeng-web-cookies/1', 'cookies': []}).encode())
out['up_ok'] = up(json.dumps({'format': 'xpeng-web-cookies/1', 'cookies': COOKIES}).encode())
with app.app_context():
    out['key2'] = VendorAccount.query.first().report_vehicle_key
print(json.dumps(out))
""")
        assert res['outdated'] is True
        assert res['choose'] == [200, ['k1', 'k2'], True]
        assert res['picked'] == [200, {'ok': True, 'vehicle_id': 1}]
        assert res['key'] == 'k2'
        assert res['up_bad'][0] == 400 and res['up_bad'][1]['error'] == 'bad_format'
        assert res['up_nocookies'][1]['error'] == 'no_cookies'
        assert res['up_ok'] == [200, {'ok': True, 'vehicle_id': 1}]
        assert res['key2'] == 'k1'
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_screen_websocket_is_passed_through_with_the_token():
    """A real development server, a real socket: the upgrade goes through to
    a stand-in screen, bytes flow both ways, a wrong token gets nothing."""
    d = tempfile.mkdtemp(prefix='evct-xpc-')
    try:
        res = _run(d, r"""
from werkzeug.serving import make_server
from config import Config

# stand-in for websockify: answers the upgrade, then echoes upper-cased
srv = socket.socket(); srv.bind(('127.0.0.1', 0)); srv.listen(2)
def screen():
    while True:
        c, _ = srv.accept()
        head = b''
        while b'\r\n\r\n' not in head:
            head += c.recv(1024)
        key = [l.split(b': ', 1)[1] for l in head.split(b'\r\n') if l.lower().startswith(b'sec-websocket-key')][0].decode()
        c.sendall(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                   'Sec-WebSocket-Accept: %s\r\n\r\n' % xc.ws_accept(key)).encode())
        data = c.recv(1024)
        c.sendall(data.upper()); c.close()
threading.Thread(target=screen, daemon=True).start()

fake = FakeHelper(Config.APP_VERSION)
xc.HELPER_OPEN = fake
xc.HELPER_URL = 'http://127.0.0.1:7700'
xc.HELPER_VNC_PORT = srv.getsockname()[1]
code, s = post('/api/xpeng/connect/start', {'vehicle_id': 1})
web = make_server('127.0.0.1', 0, app, threaded=True)
port = web.server_port
threading.Thread(target=web.serve_forever, daemon=True).start()

def ws(token, origin=True):
    c = socket.create_connection(('127.0.0.1', port), timeout=10)
    req = ('GET /xpeng/connect/vnc-ws?t=%s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nUpgrade: websocket\r\n'
           'Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n'
           'Sec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: binary\r\n' % (token, port))
    if origin:
        req += 'Origin: http://127.0.0.1:%d\r\n' % port
    c.sendall((req + '\r\n').encode())
    head = b''
    while b'\r\n\r\n' not in head:
        chunk = c.recv(1024)
        if not chunk: break
        head += chunk
    status = head.split(b'\r\n', 1)[0].decode()
    echo = ''
    if '101' in status:
        c.sendall(b'hello screen')
        echo = c.recv(1024).decode()
    c.close()
    return [status, echo, 's3pPLMBiTxaQ9kYGzzhZRbK+xOo=' in head.decode()]
out = {'ok': ws(s['token']), 'bad': ws('nope'), 'noorigin': ws(s['token'], origin=False)}
out['again'] = ws(s['token'])       # the server survived the detached request
print(json.dumps(out))
""")
        assert res['ok'][0].startswith('HTTP/1.1 101') and res['ok'][1] == 'HELLO SCREEN' and res['ok'][2]
        assert ' 403 ' in res['bad'][0] + ' ' and res['bad'][1] == ''
        assert ' 403 ' in res['noorigin'][0] + ' '
        assert res['again'][1] == 'HELLO SCREEN'
    finally:
        shutil.rmtree(d, ignore_errors=True)
