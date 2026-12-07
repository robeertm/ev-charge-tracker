# -*- coding: utf-8 -*-
"""Test helpers: a stand-in for XPENG's app cloud, built from nothing.

No real XPENG certificate, key, secret or app id is used anywhere. Everything
below is generated when the tests run:

* a throw-away CA (EC P-256), a server certificate for 127.0.0.1 / localhost
  and a client certificate, both signed by that CA;
* an RSA-2048 public key as the profile's ``password_key``;
* a random signing secret, a random tenant (tee id, ten AES-128 keys) and
  random tokens.

``FakeXpengCloud`` is a real HTTPS server on 127.0.0.1 that *requires* a
client certificate and checks every request the way the real cloud does:
the outer signature, and for signed-in paths the encrypted authorization block
(inner signature, access and refresh token bytes).
``FakeMqttClient`` replaces the paho client of the live feed.
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import http.server
import ipaddress
import json
import os
import secrets
import ssl
import threading
import time
import uuid

from services import xpeng_app_api as api

PATH_TENANT = api.PATH_TENANT
PATH_REFRESH = api.PATH_REFRESH
PATH_VEHICLES = api.PATH_VEHICLES
PATH_STATE = api.PATH_STATE
PATH_MQTT = api.PATH_MQTT


# ── generated material ────────────────────────────────────────────────
def _pem_key(key) -> str:
    from cryptography.hazmat.primitives import serialization
    return key.private_bytes(serialization.Encoding.PEM,
                             serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode('ascii')


def _pem_cert(cert) -> str:
    from cryptography.hazmat.primitives import serialization
    return cert.public_bytes(serialization.Encoding.PEM).decode('ascii')


def _name(cn):
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


#: Throw-away certs valid over a window wide enough that a held test clock
#: (a run paused across midnight, a month rollover, a DST step) can never
#: push the TLS handshake outside the cert's validity. The fake server is
#: created fresh per test, so the window only needs to bracket "whenever
#: this test runs" — not to express any real expiry.
_VALID_FROM = _dt.datetime(2000, 1, 1, tzinfo=_dt.timezone.utc)
_VALID_TO = _dt.datetime(2100, 1, 1, tzinfo=_dt.timezone.utc)


def _issue(subject_cn, pub, ca_key, ca_cert, *, ca=False, san=None, eku=None):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    b = (x509.CertificateBuilder()
         .subject_name(_name(subject_cn))
         .issuer_name(ca_cert.subject if ca_cert is not None else _name(subject_cn))
         .public_key(pub)
         .serial_number(x509.random_serial_number())
         .not_valid_before(_VALID_FROM)
         .not_valid_after(_VALID_TO)
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if san:
        b = b.add_extension(x509.SubjectAlternativeName(san), critical=False)
    if eku:
        b = b.add_extension(x509.ExtendedKeyUsage(eku), critical=False)
    return b.sign(ca_key, hashes.SHA256())


def make_material(tmpdir) -> dict:
    """Throw-away TLS material and a valid ``xpeng-app-profile/1`` document.

    ``hosts.api`` carries port 0 until :meth:`FakeXpengCloud.profile_doc`
    fills in the real one.
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID

    tmpdir = str(tmpdir)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_cert = _issue('Test Root CA', ca_key.public_key(), ca_key, None, ca=True)
    srv_key = ec.generate_private_key(ec.SECP256R1())
    srv_cert = _issue('localhost', srv_key.public_key(), ca_key, ca_cert,
                      san=[x509.IPAddress(ipaddress.ip_address('127.0.0.1')),
                           x509.DNSName('localhost')],
                      eku=[ExtendedKeyUsageOID.SERVER_AUTH])
    cli_key = ec.generate_private_key(ec.SECP256R1())
    cli_cert = _issue('Test Client', cli_key.public_key(), ca_key, ca_cert,
                      eku=[ExtendedKeyUsageOID.CLIENT_AUTH])
    rsa_pub = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    password_key = base64.b64encode(rsa_pub.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()

    ca_pem, srv_pem, cli_pem = _pem_cert(ca_cert), _pem_cert(srv_cert), _pem_cert(cli_cert)
    paths = {}
    for name, text in (('server.crt', srv_pem), ('server.key', _pem_key(srv_key))):
        p = os.path.join(tmpdir, name)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as fh:
            fh.write(text)
        paths[name] = p
    secret = secrets.token_hex(16)
    doc = {
        'format': 'xpeng-app-profile/1',
        'app': {
            'secret': secret,
            'password_key': password_key,
            'app_id': 'test_app',
            'brand': 'TESTBRAND',
            'client': 've=1.0;br=x;t=0',
            'user_agent': 'testapp/1.0 (1; model; Android; 16; maker; {device_id}; store)',
        },
        'tls': {'ca_chain': ca_pem, 'client_cert': cli_pem, 'client_key': _pem_key(cli_key)},
        'hosts': {'api': 'https://127.0.0.1:0', 'mqtt': '127.0.0.1:8885'},
        'source': {'kind': 'test', 'sha256': hashlib.sha256(secret.encode()).hexdigest()},
    }
    return {'ca_pem': ca_pem, 'server_cert': paths['server.crt'],
            'server_key': paths['server.key'], 'client_cert_pem': cli_pem,
            'client_key_pem': doc['tls']['client_key'], 'profile': doc,
            'secret': secret, 'ca_key': ca_key, 'ca_cert': ca_cert}


def new_vin() -> str:
    return 'TEST' + ''.join(secrets.choice('0123456789') for _ in range(13))


def _token_payload() -> bytes:
    # Looks like a JWT start on purpose (the client searches for it) but is random.
    return ('eyJ' + 'test.' + secrets.token_hex(24)).encode('ascii')


# ── the fake cloud ────────────────────────────────────────────────────
class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):          # quiet: handshakes may fail
        pass


class _Handler(http.server.BaseHTTPRequestHandler):
    server_version = 'FakeCloud/1'

    def setup(self):
        self.request.do_handshake()                             # inside the worker thread
        super().setup()

    def log_message(self, *a):                                  # no output
        pass

    def do_POST(self):                                          # noqa: N802
        n = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(n).decode('utf-8') if n else ''
        status, doc = self.server.cloud.handle(self.path, dict(self.headers.items()), body)
        raw = json.dumps(doc).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class FakeXpengCloud:
    """HTTPS server on 127.0.0.1 that demands a client certificate."""

    def __init__(self, material: dict, *, uid: str = '4242', vin: str | None = None):
        self.material = material
        self.secret = material['profile']['app']['secret']
        self.uid = uid
        self.vin = vin or new_vin()
        self.vehicle_type_code = 'TESTTYPE'
        self.device_id = secrets.token_hex(16)
        self.tee_id = secrets.token_hex(32)                      # 64 chars
        self.keys = {i: os.urandom(16) for i in range(10)}
        self.mode = 'ok'                                         # or 'ended'
        self.access_expired = False
        self.requests: list[dict] = []
        self.bodies: dict[str, str] = {}
        self.widget = {
            'charge': {'battery_soc': 55, 'charging_state': 0, 'max_range_charge': 80},
            'odometer': {'total_mileage': 12000, 'avalible_driving_distance': 300,
                         'range_type': 1},
            'door': {'frontLeft': 0},
            'ext': {'vehicleMode': 1},
        }
        self.lock = threading.Lock()
        self.access_block, self.access_payload = self._issue_token()
        self.refresh_block, self.refresh_payload = self._issue_token()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(material['server_cert'], material['server_key'])
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.load_verify_locations(cadata=material['ca_pem'])
        self._server = _Server(('127.0.0.1', 0), _Handler)
        self._server.cloud = self
        self._server.socket = ctx.wrap_socket(self._server.socket, server_side=True,
                                              do_handshake_on_connect=False)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        kwargs={'poll_interval': 0.05}, daemon=True)
        self._thread.start()

    # .. life cycle ....................................................
    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    # .. documents handed to the code under test .......................
    def profile_doc(self) -> dict:
        doc = json.loads(json.dumps(self.material['profile']))
        doc['hosts']['api'] = f'https://127.0.0.1:{self.port}'
        return doc

    def tenant_doc(self) -> dict:
        return {'teeId': self.tee_id, 'version': 2,
                'keys': {str(i): base64.b64encode(k).decode() for i, k in self.keys.items()}}

    def session_doc(self) -> dict:
        return {'format': 'xpeng-app-session/1', 'uid': self.uid, 'device_id': self.device_id,
                'tenant': self.tenant_doc(), 'access_token': self.access_block,
                'refresh_token': self.refresh_block, 'vin': self.vin,
                'vehicle_type_code': self.vehicle_type_code}

    # .. knobs and counters ............................................
    def expire_access(self) -> None:
        self.access_expired = True

    def count(self, path: str) -> int:
        return sum(1 for r in self.requests if r['path'] == path)

    def failures(self) -> list[dict]:
        return [r for r in self.requests if not r['ok']]

    # .. internals .....................................................
    def _seal(self, plain: bytes) -> str:
        idx = secrets.choice(sorted(self.keys))
        return api.seal_block(self.tee_id, self.device_id, idx, self.keys[idx],
                              str(uuid.uuid4()).encode('ascii') + plain)

    def _issue_token(self) -> tuple[str, bytes]:
        payload = _token_payload()
        return self._seal(payload), payload

    def _record(self, path, ok, reason=''):
        with self.lock:
            self.requests.append({'path': path, 'ok': ok, 'reason': reason, 't': time.time()})

    def _check_auth(self, path, headers, body) -> str:
        """'' when the authorization block is right, else the reason."""
        lower = {k.lower(): v for k, v in headers.items()}
        block = lower.get('xp-authorization')
        if not block:
            return 'no_authorization'
        try:
            info = api.parse_block(block)
            plain = api.open_block(block, self.keys)
        except Exception:                                        # noqa: BLE001
            return 'block_unreadable'
        if info['device_id'] != self.device_id or info['tee_id'] != self.tee_id:
            return 'block_identity'
        rest = plain[36:]
        try:
            uuid.UUID(plain[:36].decode('ascii'))
        except ValueError:
            return 'bad_nonce'
        a = rest.find(b'&accessToken=')
        r = rest.find(b'&refreshToken=')
        if a < 0 or r < a:
            return 'bad_layout'
        inner_b64 = rest[:a]
        access = rest[a + len(b'&accessToken='):r]
        refresh = rest[r + len(b'&refreshToken='):]
        try:
            inner = json.loads(base64.b64decode(inner_b64))['xpSign']
        except Exception:                                        # noqa: BLE001
            return 'bad_inner'
        stripped = {k: v for k, v in headers.items()
                    if k.lower() not in ('xp-authorization', 'xp-signature')}
        want = api.sign(self.secret, api.canonical('POST', path, stripped, body))
        if inner != want:
            return 'inner_signature'
        if refresh != self.refresh_payload:
            return 'refresh_bytes'
        if access != self.access_payload:
            return 'access_bytes'
        return ''

    def handle(self, path, headers, body) -> tuple[int, dict]:
        bare = path.split('?', 1)[0]
        lower = {k.lower(): v for k, v in headers.items()}
        want = api.sign(self.secret, api.canonical('POST', path, headers, body))
        if lower.get('xp-signature') != want:
            self._record(bare, False, 'outer_signature')
            return 400, {'code': 400, 'data': None}
        self.bodies[bare] = body
        if bare == PATH_TENANT:
            self._record(bare, True)
            return 200, {'code': 200, 'data': self._tenant_answer(lower)}
        why = self._check_auth(path, headers, body)
        if why:
            self._record(bare, False, why)
            return 401, {'code': 401, 'data': None}
        if bare == PATH_REFRESH:
            return self._refresh(bare, body)
        if self.access_expired:
            self._record(bare, True, 'expired_answered')
            return 403, {'code': 12010101, 'data': None}
        self._record(bare, True)
        if bare == PATH_VEHICLES:
            return 200, {'code': 200, 'data': [{
                'vin': self.vin, 'vehicleTypeCode': self.vehicle_type_code,
                'seriesName': 'TestSeries', 'nickName': 'Testcar'}]}
        if bare == PATH_STATE:
            return 200, {'code': 200, 'data': self.widget}
        if bare == PATH_MQTT:
            return 200, {'code': 200, 'data': {
                'clientId': f'xmart:app:{self.uid}:{self.device_id}',
                'password': 'pw-' + secrets.token_hex(8),
                'serverSsl': '127.0.0.1:8885',
                'expireTime': int((time.time() + 3600) * 1000)}}
        return 404, {'code': 404, 'data': None}

    def _tenant_answer(self, lower) -> dict:
        from cryptography.hazmat.primitives import padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        di = ''
        for part in (lower.get('xp-client') or '').split(';'):
            if part.strip().startswith('di='):
                di = part.strip()[3:]
        text = ','.join(
            f'{i}:' + json.dumps({'index': i, 'key': base64.b64encode(k).decode()},
                                 separators=(',', ':'))
            for i, k in sorted(self.keys.items()))
        padder = padding.PKCS7(128).padder()
        data = padder.update(text.encode()) + padder.finalize()
        enc = Cipher(algorithms.AES(hashlib.md5(di.encode()).digest()), modes.ECB()).encryptor()
        return {'teeId': self.tee_id, 'version': 2,
                'secreteKey': base64.b64encode(enc.update(data) + enc.finalize()).decode()}

    def _refresh(self, bare, body):
        if self.mode == 'ended':
            self._record(bare, True, 'ended_answered')
            return 401, {'code': 12010202, 'data': None}
        try:
            sent = json.loads(body)['refreshToken'] if body else ''
        except (ValueError, KeyError):
            sent = ''
        if sent.encode() != self.refresh_payload:
            self._record(bare, False, 'refresh_body')
            return 400, {'code': 400, 'data': None}
        new_a, pa = self._issue_token()
        new_r, pr = self._issue_token()
        with self.lock:
            self.access_block, self.access_payload = new_a, pa
            self.refresh_block, self.refresh_payload = new_r, pr
            self.access_expired = False
        self._record(bare, True)
        inner = json.dumps({'accessToken': new_a, 'refreshToken': new_r, 'uid': self.uid})
        return 200, {'code': 200, 'data': {'sData': self._seal(inner.encode())}}


# ── the fake live feed ────────────────────────────────────────────────
class _Msg:
    def __init__(self, topic, payload):
        self.topic = topic
        self.payload = payload


class FakeMqttClient:
    """Stands in for the paho client; delivers queued frames from ``loop``."""

    def __init__(self, client_id, frames=()):
        self.client_id = client_id
        self.frames = list(frames)
        self.subscribed: list[tuple] = []
        self.published: list[tuple] = []
        self.connected_to = None
        self.credentials = None
        self.tls_context = None
        self.disconnected = False
        self.on_connect = self.on_message = self.on_disconnect = None
        self._connected_sent = False

    def username_pw_set(self, username, password=None):
        self.credentials = (username, password)

    def tls_set_context(self, ctx=None):
        self.tls_context = ctx

    def connect(self, host, port=1883, keepalive=60):
        self.connected_to = (host, port, keepalive)

    def subscribe(self, topic, qos=0):
        self.subscribed.append((topic, qos))
        return (0, 1)

    def publish(self, topic, payload=None, qos=0, retain=False):   # shadowed in production
        self.published.append((topic, payload, qos, retain))

    def disconnect(self):
        self.disconnected = True

    def loop(self, timeout=1.0):
        if not self._connected_sent:
            self._connected_sent = True
            if self.on_connect:
                self.on_connect(self, None, {}, 0, None)
            return 0
        if self.frames:
            item = self.frames.pop(0)
            topic = None
            if isinstance(item, tuple):
                topic, item = item
            if topic is None:
                topic = self.subscribed[0][0] if self.subscribed else ''
            payload = item if isinstance(item, bytes) else (
                item.encode() if isinstance(item, str) else json.dumps(item).encode())
            if self.on_message:
                self.on_message(self, None, _Msg(topic, payload))
            return 0
        time.sleep(0.01)
        return 0


class factory:                                                  # noqa: N801
    """A broker-client factory for ``LiveFeed(factory=...)``.

    A callable object, not a function: assigned as a class attribute
    (``XpengAppConnector.MQTT_FACTORY``) a plain function would be bound to
    the instance and get ``self`` as its first argument.

    The first client gets the frames; a reconnect gets none (so nothing is
    delivered twice). ``clients`` lists every client created.
    """

    def __init__(self, frames=()):
        self._pending = [list(frames)]
        self.clients: list[FakeMqttClient] = []

    def __call__(self, client_id):
        c = FakeMqttClient(client_id, self._pending.pop() if self._pending else [])
        self.clients.append(c)
        return c


def state_frame(vin, *, instant=None, interval=None, service_type=19, msg_type=1,
                code=200, extra=None) -> dict:
    """One feed message in the shape the broker pushes."""
    content = {'code': code}
    if instant is not None:
        content['instant'] = instant
    if interval is not None:
        content['interval'] = interval
    doc = {'service_type': service_type, 'msg_type': msg_type, 'target_id': vin,
           'msg_content': content}
    doc.update(extra or {})
    return doc
