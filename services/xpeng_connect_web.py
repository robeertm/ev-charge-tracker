# -*- coding: utf-8 -*-
""""Add XPENG": the sign-in assistant and its routes (v3.0.221).

The driver signs in on XPENG's own page inside the tracker, through the
optional sign-in helper (``login_helper/``, compose profile
``signin-helper``): a browser on a virtual screen, shown here with noVNC.
The tracker never sees the password — it only collects the resulting web
session once, seals it (``services.session_vault``) and from then on fetches
the energy report itself (``services.xpeng_accounts``).

The helper listens only on the internal container network. Its remote
screen reaches the driver exclusively through this module:

* ``/xpeng/connect/vnc/<file>`` — the noVNC client files (JavaScript only),
* ``/xpeng/connect/vnc-ws?t=<token>`` — the screen itself, a WebSocket that
  is passed through only with the short-lived token of the running sign-in
  (and from the tracker's own origin).

The helper starts on demand: when the driver taps the sign-in
button and the helper is not running, the tracker drops a fixed marker into
the updater's shared inbox (``signin-helper.request``, see
``deploy/updater.sh``) and the updater starts the helper container. The
marker is a trigger, never an instruction — it carries no data. When the
sign-in is over (finished, cancelled, timed out) the tracker drops
``signin-helper.stop``. An install whose updater does not know these markers
(it never wrote ``signin-helper.status``) keeps the fallback: the manual
command, or a session file from a browser sign-in tool, uploaded here (or
piped into ``python3 -m services.xpeng_session import``).

Everything here sits behind the tracker's normal web login.
"""
from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import re
import secrets
import select
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import Response, jsonify, render_template, request

from services import container_update

logger = logging.getLogger(__name__)

HELPER_URL = os.environ.get('EV_SIGNIN_HELPER_URL', 'http://ev-signin-helper:7700').rstrip('/')
HELPER_VNC_PORT = int(os.environ.get('EV_SIGNIN_HELPER_VNC_PORT', '6080'))
LOGIN_TTL_S = 15 * 60
#: A collected session waits this long for the driver to pick a car.
PENDING_TTL_S = 10 * 60
_VNC_FILE = re.compile(r'^(core|vendor)/[A-Za-z0-9_./-]{1,200}\.js$')

_lock = threading.Lock()
#: The running sign-in (one at a time — the helper has one screen).
_login: dict | None = None
#: Sessions waiting for the driver to pick one of several cars: id -> entry.
_pending: dict[str, dict] = {}
_vnc_cache: dict[str, bytes] = {}
#: Tests replace these.
HELPER_OPEN = None          # callable(req, timeout) -> response
CHECK_SESSION = None        # callable(doc) -> cars


#: True while the helper runs because THIS app asked the updater for it.
_helper_ours = False
HELPER_START_MARKER = 'signin-helper.request'
HELPER_STOP_MARKER = 'signin-helper.stop'
HELPER_STATUS_FILE = 'signin-helper.status'


# ── on-demand start through the updater ───────────────────────────────
def updater_can_start() -> bool:
    """Does the updater next to us start the helper on demand?

    Same test as ``container_update.available()``, plus the helper's own
    status file: an older updater never writes it.
    """
    try:
        return (container_update.INBOX.is_dir()
                and (container_update.INBOX / HELPER_STATUS_FILE).is_file())
    except OSError:
        return False


def updater_state() -> dict:
    """What the updater last reported about the helper ({} = nothing)."""
    try:
        data = json.loads((container_update.INBOX / HELPER_STATUS_FILE)
                          .read_text(encoding='utf-8') or '{}')
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _drop_marker(name: str) -> bool:
    """Atomic, fixed content: the file is a trigger and carries no data."""
    if not updater_can_start():
        return False
    try:
        tmp = container_update.INBOX / (name + '.tmp')
        tmp.write_text('1\n', encoding='utf-8')
        tmp.replace(container_update.INBOX / name)
        return True
    except OSError as exc:
        logger.warning('could not write %s: %s', name, exc)
        return False


def request_helper_start() -> bool:
    global _helper_ours
    if _drop_marker(HELPER_START_MARKER):
        _helper_ours = True
        return True
    return False


def release_helper():
    """Stop the helper again, but only if this app started it."""
    global _helper_ours
    if _helper_ours:
        _helper_ours = False
        _drop_marker(HELPER_STOP_MARKER)


# ── helper calls ──────────────────────────────────────────────────────
def _helper_call(method: str, path: str, body: dict | None = None,
                 secret: str | None = None, timeout: float = 5.0):
    """(status, json) from the helper, or (0, {}) when it does not answer."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(HELPER_URL + path, data=data, method=method)
    req.add_header('Content-Type', 'application/json')
    if secret:
        req.add_header('X-Helper-Secret', secret)
    opener = HELPER_OPEN or (lambda r, timeout: urllib.request.urlopen(r, timeout=timeout))
    try:
        with opener(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b'{}')
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b'{}')
        except ValueError:
            return exc.code, {}
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return 0, {}


def helper_info() -> dict:
    """{"present", "version", "outdated", "busy"} — never raises."""
    from config import Config
    code, body = _helper_call('GET', '/health', timeout=2.5)
    if code != 200 or not body.get('ok'):
        return {'present': False, 'version': None, 'outdated': False, 'busy': False}
    ver = str(body.get('version') or '')
    return {'present': True, 'version': ver or None,
            'outdated': bool(ver and ver != 'unknown' and ver != Config.APP_VERSION),
            'busy': bool(body.get('busy'))}


def _check_session(doc):
    from services import xpeng_web
    return (CHECK_SESSION or xpeng_web.check_session)(doc)


def _drop_login(keep_helper: bool = False):
    global _login
    cur = _login
    _login = None
    if cur:
        _helper_call('POST', '/session/stop', {}, secret=cur['secret'])
        if not keep_helper:
            release_helper()


def _current_login(login_id: str | None):
    cur = _login
    if not cur or not login_id or not hmac.compare_digest(cur['id'], str(login_id)):
        return None
    if time.time() > cur['expires']:
        _drop_login()
        return None
    return cur


def _same_origin() -> bool:
    """JSON posts must come from the tracker's own pages."""
    origin = request.headers.get('Origin')
    if not origin:
        return True
    return urllib.parse.urlparse(origin).netloc == request.host


def _json_body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _store_pending(vehicle_id: int, doc: dict, cars: list) -> str:
    now = time.time()
    for k in [k for k, v in _pending.items() if now - v['at'] > PENDING_TTL_S]:
        _pending.pop(k, None)
    pid = secrets.token_urlsafe(16)
    _pending[pid] = {'vehicle_id': vehicle_id, 'doc': doc, 'cars': cars, 'at': now}
    return pid


def _finish(vehicle_id: int, doc: dict, cars: list, car_key: str | None):
    """Store the session, or ask which car when the account has several."""
    from services import xpeng_accounts
    car = None
    if len(cars) > 1:
        car = next((c for c in cars if c.get('key') == car_key), None)
        if car is None:
            return {'choose': [{k: c.get(k) for k in ('key', 'type', 'vin_tail')} for c in cars],
                    'pending': _store_pending(vehicle_id, doc, cars)}
    elif cars:
        car = cars[0]
    xpeng_accounts.save_session(vehicle_id, doc, car)
    return {'ok': True, 'vehicle_id': vehicle_id}


# ── WebSocket pass-through ────────────────────────────────────────────
class _Detached(Response):
    """Ends a request whose socket was taken over (as flask-sock does):
    the development server treats ConnectionError as "client went away"
    and writes nothing more to the socket."""

    def __call__(self, environ, start_response):
        raise ConnectionError('websocket closed')


def _pipe(a: socket.socket, b: socket.socket, deadline: float):
    socks = [a, b]
    try:
        while time.time() < deadline:
            r, _, x = select.select(socks, [], socks, 30)
            if x:
                return
            for s in r:
                data = s.recv(65536)
                if not data:
                    return
                (b if s is a else a).sendall(data)
    except OSError:
        return


def _ws_passthrough(client: socket.socket, deadline: float) -> bool:
    host = urllib.parse.urlparse(HELPER_URL).hostname or 'localhost'
    key = request.headers.get('Sec-WebSocket-Key', '')
    if not re.fullmatch(r'[A-Za-z0-9+/=]{16,64}', key):
        return False
    try:
        up = socket.create_connection((host, HELPER_VNC_PORT), timeout=5)
    except OSError:
        return False
    lines = ['GET /websockify HTTP/1.1', f'Host: {host}:{HELPER_VNC_PORT}',
             'Upgrade: websocket', 'Connection: Upgrade',
             f'Sec-WebSocket-Key: {key}', 'Sec-WebSocket-Version: 13']
    proto = request.headers.get('Sec-WebSocket-Protocol', '')
    if proto and re.fullmatch(r'[A-Za-z0-9, ._-]{1,100}', proto):
        lines.append(f'Sec-WebSocket-Protocol: {proto}')
    try:
        up.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode())
        head = b''
        while b'\r\n\r\n' not in head and len(head) < 8192:
            chunk = up.recv(4096)
            if not chunk:
                up.close()
                return False
            head += chunk
        if not head.startswith(b'HTTP/1.1 101'):
            up.close()
            return False
        up.settimeout(None)
        client.settimeout(None)
        client.sendall(head)        # the 101 answer, accept key matches the client's key
    except OSError:
        up.close()
        return False
    try:
        _pipe(client, up, deadline)
    finally:
        for s in (up, client):
            try:
                s.close()
            except OSError:
                pass
    return True


# ── routes ────────────────────────────────────────────────────────────
def register(app, *, active_vehicle_id):
    from services import xpeng_accounts, xpeng_web

    @app.context_processor
    def _xpeng_accounts_ctx():
        # Lazily evaluated by the templates that use it (settings, energy).
        from services import xpeng_app_accounts

        def live_accounts():
            try:
                return xpeng_app_accounts.accounts()
            except Exception:  # noqa: BLE001 — a card must not break Settings
                return []
        return {'xpeng_accounts': xpeng_accounts.accounts,
                'xpeng_live_accounts': live_accounts}

    @app.route('/xpeng/connect')
    def xpeng_connect_page():
        from models.database import Vehicle
        vehicles = [v for v in Vehicle.query.order_by(Vehicle.id).all()
                    if not getattr(v, 'is_archived', False)]
        want = request.args.get('vehicle', type=int)
        if want is None:
            picked = active_vehicle_id()
            want = picked if isinstance(picked, int) else None
        if want not in {v.id for v in vehicles}:
            xp = next((v for v in vehicles
                       if 'xpeng' in ' '.join(str(x or '') for x in (
                           v.brand, v.api_brand, v.name, v.model)).lower()), None)
            want = (xp or (vehicles[0] if vehicles else None))
            want = want.id if want else None
        from services import runtime_env
        helper = helper_info()
        # The updater reports "absent" when the owner removed the sign-in
        # window from the compose file: say so instead of offering a button.
        switched_off = updater_can_start() and updater_state().get('state') == 'absent'
        return render_template('xpeng_connect.html', vehicles=vehicles, picked=want,
                               helper=helper,
                               can_start=updater_can_start() and not switched_off,
                               helper_off=switched_off,
                               in_container=runtime_env.in_container(),
                               updater_present=container_update.available(),
                               accounts=xpeng_accounts.accounts())

    @app.route('/api/xpeng/connect/helper')
    def xpeng_connect_helper():
        info = helper_info()
        if not info['present'] and updater_can_start():
            info['updater'] = str(updater_state().get('state') or '')
        return jsonify(info)

    @app.route('/api/xpeng/connect/start', methods=['POST'])
    def xpeng_connect_start():
        global _login
        from models.database import Vehicle, db
        if not _same_origin():
            return jsonify({'error': 'origin'}), 403
        try:
            vid = int(_json_body().get('vehicle_id'))
        except (TypeError, ValueError):
            return jsonify({'error': 'bad_vehicle'}), 400
        if db.session.get(Vehicle, vid) is None:
            return jsonify({'error': 'bad_vehicle'}), 400
        with _lock:
            if _login:
                _drop_login(keep_helper=True)
            secret = secrets.token_urlsafe(32)
            code, body = _helper_call('POST', '/session/start', {'secret': secret}, timeout=10)
            if code == 0:
                # Not running: ask the updater to start it, the page polls
                # and starts the sign-in by itself once it answers.
                if request_helper_start():
                    return jsonify({'preparing': True}), 202
                return jsonify({'error': 'helper_missing'}), 503
            if code == 409:
                return jsonify({'error': 'helper_busy'}), 409
            if code != 200 or not body.get('vnc_password'):
                return jsonify({'error': 'helper_failed'}), 502
            _login = {'id': secrets.token_urlsafe(16), 'secret': secret,
                      'token': secrets.token_urlsafe(24), 'vehicle_id': vid,
                      'expires': time.time() + LOGIN_TTL_S}
            return jsonify({'login': _login['id'], 'token': _login['token'],
                            'password': body['vnc_password'],
                            'width': body.get('width'), 'height': body.get('height'),
                            'ttl': LOGIN_TTL_S})

    @app.route('/api/xpeng/connect/status')
    def xpeng_connect_status():
        cur = _current_login(request.args.get('login'))
        if not cur:
            return jsonify({'state': 'gone'})
        code, body = _helper_call('GET', '/session/status', secret=cur['secret'])
        if code != 200:
            return jsonify({'state': 'gone' if code == 404 else 'helper_missing'})
        return jsonify({'state': body.get('state') or 'starting',
                        'detail': body.get('detail') or '',
                        'blocked': body.get('blocked') or []})

    @app.route('/api/xpeng/connect/finish', methods=['POST'])
    def xpeng_connect_finish():
        if not _same_origin():
            return jsonify({'error': 'origin'}), 403
        data = _json_body()
        car_key = data.get('car') or None
        with _lock:
            pid = data.get('pending')
            if pid:
                entry = _pending.pop(str(pid), None)
                if not entry or time.time() - entry['at'] > PENDING_TTL_S:
                    return jsonify({'error': 'gone'}), 410
                try:
                    out = _finish(entry['vehicle_id'], entry['doc'], entry['cars'], car_key)
                except xpeng_web.BadSession as exc:
                    return jsonify({'error': str(exc)}), 400
                return jsonify(out)
            cur = _current_login(data.get('login'))
            if not cur:
                return jsonify({'error': 'gone'}), 410
            code, body = _helper_call('POST', '/session/result', {}, secret=cur['secret'],
                                      timeout=10)
            if code != 200 or not isinstance(body.get('doc'), dict):
                return jsonify({'error': 'not_ready'}), 409
            doc, vid = body['doc'], cur['vehicle_id']
            _drop_login()
        try:
            doc = xpeng_web.clean_doc(doc)
            cars = _check_session(doc)
        except xpeng_web.BadSession as exc:
            return jsonify({'error': str(exc)}), 400
        except xpeng_web.SessionExpired:
            return jsonify({'error': 'session_not_accepted'}), 400
        except xpeng_web.ReportError:
            cars = []           # report slow right now: store, the first run will tell
        with _lock:
            try:
                return jsonify(_finish(vid, doc, cars, car_key))
            except xpeng_web.BadSession as exc:
                return jsonify({'error': str(exc)}), 400

    @app.route('/api/xpeng/connect/cancel', methods=['POST'])
    def xpeng_connect_cancel():
        if not _same_origin():
            return jsonify({'error': 'origin'}), 403
        with _lock:
            data = _json_body()
            if _current_login(data.get('login')):
                _drop_login()
            elif data.get('preparing'):
                release_helper()        # gave up while the window was starting
        return jsonify({'ok': True})

    @app.route('/api/xpeng/connect/upload', methods=['POST'])
    def xpeng_connect_upload():
        """Fallback without the helper: a session file from a sign-in tool."""
        from models.database import Vehicle, db
        if not _same_origin():
            return jsonify({'error': 'origin'}), 403
        try:
            vid = int(request.form.get('vehicle_id', ''))
        except ValueError:
            return jsonify({'error': 'bad_vehicle'}), 400
        if db.session.get(Vehicle, vid) is None:
            return jsonify({'error': 'bad_vehicle'}), 400
        f = request.files.get('session')
        raw = f.read(2_000_001) if f else b''
        if not raw or len(raw) > 2_000_000:
            return jsonify({'error': 'bad_format'}), 400
        try:
            doc = xpeng_web.clean_doc(json.loads(raw))
            cars = _check_session(doc)
        except (ValueError, xpeng_web.BadSession) as exc:
            word = str(exc) if isinstance(exc, xpeng_web.BadSession) else 'bad_format'
            return jsonify({'error': word}), 400
        except xpeng_web.SessionExpired:
            return jsonify({'error': 'session_not_accepted'}), 400
        except xpeng_web.ReportError:
            return jsonify({'error': 'report_unreachable'}), 502
        with _lock:
            return jsonify(_finish(vid, doc, cars, request.form.get('car') or None))

    @app.route('/api/xpeng/live/import', methods=['POST'])
    def xpeng_live_import():
        """Live values: take over an xpengtoolkit set-up picked in the page.

        Same checks as the command lines; nothing is stored unless the whole
        set fits and the driver confirmed the other client is stopped.
        """
        from services import xpeng_app_import as takeover
        if not _same_origin():
            return jsonify({'ok': False, 'error': 'origin'}), 403
        # A browser always states the size of a form upload; without it the
        # body could not be bounded before it is read.
        if request.content_length is None:
            return jsonify({'ok': False, 'error': 'failed'}), 411
        if request.content_length > takeover.MAX_UPLOAD:
            return jsonify({'ok': False, 'error': 'file_too_large'}), 413
        parts = []
        for f in request.files.getlist('files'):
            name = f.filename or ''
            if takeover.is_wanted(name):
                parts.append((name, f.read(takeover.MAX_ARCHIVE + 1)))
        try:
            found = takeover.collect(parts)
            out = takeover.take_over(found, request.form.get('vehicle_id'),
                                     moved=request.form.get('moved') == '1')
        except takeover.TakeoverError as exc:
            return jsonify(exc.as_dict()), 400
        try:
            from services.vehicle.sync_service import request_force_refresh
            request_force_refresh('xpeng_live_import', out['vehicle_id'])
        except Exception:  # noqa: BLE001 — the next regular sync picks it up
            pass
        return jsonify(out)

    @app.route('/api/xpeng/accounts/<int:vid>/run', methods=['POST'])
    def xpeng_account_run(vid):
        if not _same_origin():
            return jsonify({'error': 'origin'}), 403
        return jsonify({'ok': xpeng_accounts.request_run(vid)})

    @app.route('/api/xpeng/accounts/<int:vid>/remove', methods=['POST'])
    def xpeng_account_remove(vid):
        if not _same_origin():
            return jsonify({'error': 'origin'}), 403
        return jsonify({'ok': xpeng_accounts.remove(vid)})

    @app.route('/xpeng/connect/vnc/<path:name>')
    def xpeng_connect_vnc_file(name):
        """noVNC client files from the helper (JavaScript only)."""
        if not _login or not _VNC_FILE.match(name) or '..' in name:
            return jsonify({'error': 'not_found'}), 404
        data = _vnc_cache.get(name)
        if data is None:
            host = urllib.parse.urlparse(HELPER_URL).hostname or 'localhost'
            url = f'http://{host}:{HELPER_VNC_PORT}/{name}'
            opener = HELPER_OPEN or (lambda r, timeout: urllib.request.urlopen(r, timeout=timeout))
            try:
                with opener(urllib.request.Request(url), timeout=5) as resp:
                    data = resp.read(3_000_000)
            except (urllib.error.URLError, OSError, ValueError):
                return jsonify({'error': 'not_found'}), 404
            if len(_vnc_cache) < 200:
                _vnc_cache[name] = data
        resp = Response(data, mimetype='text/javascript')
        resp.headers['Cache-Control'] = 'private, max-age=3600'
        return resp

    # websocket=True: the router matches upgrade requests only to rules that
    # say so (anything else would answer 400 before reaching this view).
    @app.route('/xpeng/connect/vnc-ws', websocket=True)
    def xpeng_connect_vnc_ws():
        """The remote screen: WebSocket pass-through with the sign-in's token."""
        cur = _login
        token = request.args.get('t', '')
        if (not cur or time.time() > cur['expires'] or not token
                or not hmac.compare_digest(cur['token'], token)):
            return jsonify({'error': 'forbidden'}), 403
        if not _same_origin() or not request.headers.get('Origin'):
            return jsonify({'error': 'origin'}), 403
        if (request.headers.get('Upgrade') or '').lower() != 'websocket':
            return jsonify({'error': 'upgrade_required'}), 426
        sock = request.environ.get('werkzeug.socket')
        if sock is None:
            return jsonify({'error': 'server_without_websocket'}), 501
        if not _ws_passthrough(sock, cur['expires']):
            return jsonify({'error': 'helper_missing'}), 502
        return _Detached()


def ws_accept(key: str) -> str:
    """RFC 6455 accept value (used by the tests' fake screen)."""
    import hashlib
    return base64.b64encode(hashlib.sha1(
        (key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
