# -*- coding: utf-8 -*-
"""Read-only client for XPENG's app cloud — the protocol, nothing else.

How the request envelope works (signing, the encrypted authorization block,
the tenant key pool, the refresh call, the read-only endpoints) was learned
from the open-source Home Assistant integration *xpengtoolkit*
(https://github.com/xpengtoolkit/xpengtoolkit, MIT licence, see
THIRD-PARTY-NOTICES.md). This module is an independent re-implementation of
the read-only part; it contains no XPENG constant. Everything that identifies
the app — the signing key, the client certificate, the app id — comes from the
install's own profile (:mod:`services.xpeng_app_profile`).

What this client can do, deliberately and only:

* fetch a tenant (the per-device key pool every signed request needs),
* refresh the sign-in when XPENG says it has aged out,
* list the account's cars, read the cloud's last known state of one car,
* get the short-lived password for the live feed (:mod:`services.xpeng_app_live`).

It has no command, no publish, no wake. A cloud read cannot wake the car.

Session document (``xpeng-app-session/1``, sealed by
:mod:`services.xpeng_app_accounts`)::

    {"uid", "device_id", "tenant": {"teeId", "version", "keys": {"0": b64, …}},
     "access_token", "refresh_token", "vin", "vehicle_type_code"}

Tokens never appear in an exception text or a log line.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib

log = logging.getLogger(__name__)

SESSION_FORMAT = 'xpeng-app-session/1'

#: The sign-in has aged out — a refresh brings it back.
EXPIRED_CODES = frozenset({12010101, 12010104})
#: The session behind the refresh is gone (signed in elsewhere, or retired).
ENDED_CODES = frozenset({12010202})
#: XPENG wants its slider puzzle solved (only at sign-in).
PUZZLE_CODES = frozenset({12040101, 12040106})
OK_CODES = frozenset({0, 200})

PATH_TENANT = '/gateway/v1/secure/teeIndiv4OverseaApp'
PATH_REFRESH = '/sso/app/v3/token/refresh'
PATH_VEHICLES = '/biz/v5/vehicle/v2/myVehicles'
PATH_STATE = '/biz/v5/widget/vehicle/state'
PATH_MQTT = '/biz/v5/mqtt/createMqttAccount/app'


class XpengAppError(Exception):
    """Base class. ``str(exc)`` is a short word, never a server body."""

    def __init__(self, word: str, code=None, status: int | None = None):
        super().__init__(word)
        self.code = code
        self.status = status


class TransportError(XpengAppError):
    """Network, TLS or a non-JSON answer — try again later."""


class ApiError(XpengAppError):
    """XPENG answered with an error code we have no special meaning for."""


class AccessExpired(XpengAppError):
    """The sign-in aged out; :meth:`XpengAppClient.refresh` should fix it."""


class SessionEnded(XpengAppError):
    """The sign-in is gone for good — the driver has to sign in again."""


# ── small helpers ─────────────────────────────────────────────────────
def compact_json(obj) -> str:
    return json.dumps(obj, separators=(',', ':'), ensure_ascii=False)


def _b64d(text: str) -> bytes:
    text = (text or '').strip().replace('-', '+').replace('_', '/')
    return base64.b64decode(text + '=' * (-len(text) % 4))


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


_nonce_lock = threading.Lock()
_nonce_counter = [0]


def nonce_and_ts(clock=time.time) -> tuple[str, int]:
    ts_ms = int(clock() * 1000)
    with _nonce_lock:
        _nonce_counter[0] = (_nonce_counter[0] + 1) % 10000
        n = _nonce_counter[0]
    return f'{ts_ms}{n:04d}', ts_ms


def set_client_segment(client: str, key: str, value: str) -> str:
    parts = [p for p in (client or '').split(';') if p != ''] if client else []
    for i, part in enumerate(parts):
        if part.strip().startswith(key + '='):
            parts[i] = f'{key}={value}'
            return ';'.join(parts)
    parts.append(f'{key}={value}')
    return ';'.join(parts)


def canonical(method: str, url: str, headers: dict, body: str) -> str:
    """The string both signatures are computed over.

    ``METHOD&K=V&…&md5(body)`` — the query parameters of ``url`` (split as
    they are, not decoded) and every ``Xp-*`` header (name upper-cased,
    without the signature itself), sorted by name; the body hash only for a
    POST/PUT with a body.
    """
    method = (method or 'GET').upper()
    params: dict[str, str] = {}
    query = urllib.parse.urlsplit(url).query
    if query:
        for item in query.split('&'):
            k, _, v = item.partition('=')
            params[k] = v
    for k, v in headers.items():
        ku = k.upper()
        if ku.startswith('XP-') and ku != 'XP-SIGNATURE':
            params[ku] = v
    joined = '&'.join(f'{k}={v}' for k, v in sorted(params.items()))
    body_part = (hashlib.md5(body.encode('utf-8')).hexdigest()
                 if body and method in ('POST', 'PUT') else '')
    return f'{method}&{joined}&{body_part}'


def sign(secret: str, text: str) -> str:
    return hmac.new(secret.encode('utf-8'), text.encode('utf-8'), hashlib.sha256).hexdigest()


# ── the encrypted block ("OA" format) ─────────────────────────────────
def seal_block(tee_id: str, device_id: str, key_index: int, key: bytes,
               plaintext: bytes, *, version: int = 2, nonce_length: int = 36,
               ts_ms: int | None = None, iv: bytes | None = None) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    iv = iv or os.urandom(12)
    ts_ms = int(time.time() * 1000) if ts_ms is None else int(ts_ms)
    tee, dev = tee_id.encode('ascii'), device_id.encode('ascii')
    raw = bytearray([len(tee)]) + tee + b'OA' + bytes([version & 0xFF, key_index & 0xFF])
    raw += bytes([len(dev)]) + dev + bytes([nonce_length & 0xFF])
    raw += ts_ms.to_bytes(8, 'big') + bytes([len(iv)]) + iv
    raw += AESGCM(key).encrypt(iv, plaintext, None)
    return base64.b64encode(bytes(raw)).decode('ascii')


def parse_block(value: str) -> dict:
    raw = _b64d(value)
    if len(raw) < 112 or raw[0] != 0x40 or raw[65:67] != b'OA' or raw[69] != 0x20:
        raise ValueError('not a block')
    iv_len = raw[111]
    if len(raw) < 112 + iv_len + 16:
        raise ValueError('truncated block')
    return {'tee_id': raw[1:65].decode('ascii'), 'version': raw[67],
            'key_index': raw[68], 'device_id': raw[70:102].decode('ascii'),
            'nonce_length': raw[102], 'ts_ms': int.from_bytes(raw[103:111], 'big'),
            'iv': raw[112:112 + iv_len], 'ct': raw[112 + iv_len:]}


def open_block(value: str, keys: dict[int, bytes]) -> bytes:
    """Full plaintext of a block, nonce prefix included."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    item = parse_block(value)
    key = keys.get(item['key_index'])
    if key is None:
        raise ValueError('unknown key index')
    return AESGCM(key).decrypt(item['iv'], item['ct'], None)


def token_bytes(value: str, keys: dict[int, bytes]) -> bytes:
    """A stored token as the server wants it inside the authorization block."""
    try:
        item = parse_block(value)
        return open_block(value, keys)[item['nonce_length']:]
    except (ValueError, KeyError):
        return (value or '').encode('utf-8')


def token_text(value: str, keys: dict[int, bytes]) -> str:
    """A stored token as plain text from its ``eyJ`` start (refresh body)."""
    try:
        plain = open_block(value, keys).decode('utf-8', errors='replace')
    except (ValueError, KeyError):
        plain = value or ''
    at = plain.find('eyJ')
    return plain[at:] if at >= 0 else plain


def keys_from_secret(secrete_key_b64: str, device_id: str) -> dict[int, bytes]:
    """The 10 tenant keys, unwrapped with md5(device_id) (AES-ECB)."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    key = hashlib.md5(device_id.encode('utf-8')).digest()
    dec = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    pt = dec.update(_b64d(secrete_key_b64)) + dec.finalize()
    if pt and 1 <= pt[-1] <= 16 and pt[-pt[-1]:] == bytes([pt[-1]]) * pt[-1]:
        pt = pt[:-pt[-1]]
    text = pt.decode('utf-8', errors='replace')
    pool = {int(m.group(1)): _b64d(m.group(2))
            for m in re.finditer(r'(\d+):\{"index":\d+,"key":"([^"]+)"\}', text)}
    if len(pool) != 10:
        raise ValueError('bad key pool')
    return pool


def keys_of(tenant: dict) -> dict[int, bytes]:
    return {int(k): _b64d(v) for k, v in (tenant.get('keys') or {}).items()}


# ── transport ─────────────────────────────────────────────────────────
def urllib_sender(method: str, url: str, headers: dict, body: bytes | None,
                  ctx, timeout: float) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.status, dict(resp.headers.items()), resp.read(4_000_000)
    except urllib.error.HTTPError as exc:
        data = exc.read(4_000_000) if exc.fp else b''
        return exc.code, dict(exc.headers.items()) if exc.headers else {}, data


def _decode(body: bytes, headers: dict) -> str:
    enc = ''
    for k, v in headers.items():
        if k.lower() == 'content-encoding':
            enc = (v or '').lower()
    try:
        if 'gzip' in enc or body[:2] == b'\x1f\x8b':
            body = gzip.decompress(body)
        elif 'deflate' in enc:
            try:
                body = zlib.decompress(body)
            except zlib.error:
                body = zlib.decompress(body, -15)
    except (OSError, zlib.error):
        pass
    return body.decode('utf-8', errors='replace')


# ── the client ────────────────────────────────────────────────────────
class XpengAppClient:
    """One account session against XPENG's app cloud.

    ``sender(method, url, headers, body, ssl_context, timeout)`` is the
    transport (urllib by default; the test bench swaps in nothing — it runs a
    real HTTPS server). ``on_tokens(session)`` is called after a successful
    refresh so the caller can store the new pair.
    """

    def __init__(self, profile: dict, session: dict, *, sender=None, on_tokens=None,
                 clock=time.time, timeout: float = 20.0, extra_ca: str | None = None):
        self.profile = profile
        self.session = dict(session)
        self._sender = sender or urllib_sender
        self._on_tokens = on_tokens
        self._clock = clock
        self._timeout = timeout
        self._extra_ca = extra_ca
        self._refresh_lock = threading.Lock()
        self._keys = keys_of(self.session.get('tenant') or {})

    # .. headers ......................................................
    @property
    def device_id(self) -> str:
        return str(self.session.get('device_id') or '')

    def _base_headers(self) -> dict:
        app = self.profile['app']
        return {
            'Accept-Encoding': 'gzip, deflate',
            'Accept': 'application/json',
            'Content-Type': 'application/json; charset=utf-8',
            'User-Agent': app['user_agent'].replace('{device_id}', self.device_id),
            'Mockfilter': '1',
            'Language': 'de-DE',
            'Country': 'DE',
            'Client-Type': 'APP',
        }

    def _xp_headers(self, uid: str, tenant: dict | None) -> tuple[dict, int]:
        app = self.profile['app']
        nonce, ts_ms = nonce_and_ts(self._clock)
        client = set_client_segment(app['client'], 'di', self.device_id)
        client = set_client_segment(client, 't', str(ts_ms))
        h = {}
        if tenant:
            h['Xp-Tee-Id'] = tenant['teeId']
        h.update({
            'Xp-Tee-Version': str((tenant or {}).get('version', 2)),
            'Xp-Client-Type': '1',
            'Xp-Appid': app['app_id'],
            'Xp-Brand': app.get('brand') or 'XPENG',
            'Xp-Client-Encoding': 'None',
            'Xp-Uid': uid or '0',
            'Xp-Client': client,
            'Xp-Nonce': nonce,
            'Xp-Encryption-Type': '2',
        })
        return h, ts_ms

    def signed_headers(self, method: str, url: str, body: str, *, auth: bool) -> dict:
        """All headers of one request, both signatures included."""
        secret = self.profile['app']['secret']
        tenant = self.session.get('tenant')
        headers = self._base_headers()
        if method.upper() in ('POST', 'PUT') and not body:
            headers['Content-Length'] = '0'
        if not auth:
            xp, _ = self._xp_headers('0', None)
            headers.update(xp)
            headers['Xp-Signature'] = sign(secret, canonical(method, url, headers, body))
            return headers
        uid = str(self.session.get('uid') or '')
        access, refresh = self.session.get('access_token'), self.session.get('refresh_token')
        if not (tenant and uid and access and refresh and self._keys):
            raise SessionEnded('no_session')
        xp, ts_ms = self._xp_headers(uid, tenant)
        headers.update(xp)
        inner = sign(secret, canonical(method, url, headers, body))
        nonce = str(uuid.uuid4()).encode('ascii')
        plain = (nonce + base64.b64encode(compact_json({'xpSign': inner}).encode('utf-8'))
                 + b'&accessToken=' + token_bytes(access, self._keys)
                 + b'&refreshToken=' + token_bytes(refresh, self._keys))
        idx = secrets.choice(sorted(self._keys))
        headers['Xp-Authorization'] = seal_block(
            tenant['teeId'], self.device_id, idx, self._keys[idx], plain,
            version=_int(tenant.get('version')) or 2, nonce_length=len(nonce), ts_ms=ts_ms)
        headers['Xp-Signature'] = sign(secret, canonical(method, url, headers, body))
        return headers

    # .. requests .....................................................
    def _ctx(self):
        from services import xpeng_app_profile
        return xpeng_app_profile.ssl_context(self.profile, extra_ca=self._extra_ca)

    def _send(self, method: str, path: str, body: str, *, auth: bool):
        url = self.profile['hosts']['api'].rstrip('/') + '/' + path.lstrip('/')
        headers = self.signed_headers(method, url, body, auth=auth)
        try:
            status, rh, raw = self._sender(method, url, headers,
                                           body.encode('utf-8') if body else None,
                                           self._ctx(), self._timeout)
        except XpengAppError:
            raise
        except Exception as exc:  # noqa: BLE001 — network/TLS of any kind
            raise TransportError(type(exc).__name__) from None
        text = _decode(raw, rh)
        try:
            doc = json.loads(text) if text.strip() else None
        except ValueError:
            doc = None
        if not isinstance(doc, dict):
            raise TransportError(f'http_{status}', status=status)
        # The code before the HTTP status: XPENG answers an aged-out sign-in
        # on some paths with 401/403 plus the code.
        code = _int(doc.get('code'))
        if code in EXPIRED_CODES:
            raise AccessExpired('expired', code, status)
        if code in ENDED_CODES:
            raise SessionEnded('ended', code, status)
        if code in PUZZLE_CODES:
            raise ApiError('puzzle', code, status)
        if status >= 400 or (code is not None and code not in OK_CODES):
            raise ApiError('error', code, status)
        data = doc.get('data')
        if isinstance(data, dict) and data.get('sData'):
            try:
                plain = open_block(str(data['sData']), self._keys).decode('utf-8', 'replace')
            except Exception:  # noqa: BLE001
                raise ApiError('undecryptable', code, status) from None
            at = plain.find('{')
            at_list = plain.find('[')
            if at_list >= 0 and (at < 0 or at_list < at):
                at = at_list
            try:
                data = json.loads(plain[at:]) if at >= 0 else None
            except ValueError:
                raise ApiError('undecryptable', code, status) from None
        if isinstance(data, dict) and isinstance(data.get('json'), str):
            try:
                data = json.loads(data['json'])
            except ValueError:
                pass
        return data

    def call(self, path: str, body=None, *, method: str = 'POST'):
        """An authenticated read; refreshes the sign-in once if it aged out."""
        text = '' if body is None else (body if isinstance(body, str) else compact_json(body))
        used = self.session.get('access_token')
        try:
            return self._send(method, path, text, auth=True)
        except AccessExpired:
            self.refresh(only_if_access=used)
            return self._send(method, path, text, auth=True)

    def refresh(self, *, only_if_access: str | None = None) -> dict:
        """Renew the sign-in; raises SessionEnded when it cannot be renewed.

        ``only_if_access``: skip when another thread (the live feed and the
        sync share one client) has already renewed the token that failed.
        """
        with self._refresh_lock:
            if only_if_access is not None and self.session.get('access_token') != only_if_access:
                return self.session
            old = self.session.get('refresh_token') or ''
            if not old:
                raise SessionEnded('no_session')
            body_plain = token_text(old, self._keys)
            last: XpengAppError | None = None
            for body in (compact_json({'refreshToken': body_plain}), ''):
                try:
                    data = self._send('POST', PATH_REFRESH, body, auth=True)
                except (AccessExpired, SessionEnded) as exc:
                    raise SessionEnded('ended', exc.code, exc.status) from None
                except ApiError as exc:
                    last = exc
                    continue
                if isinstance(data, dict) and data.get('accessToken'):
                    self.session['access_token'] = str(data['accessToken'])
                    if data.get('refreshToken'):
                        self.session['refresh_token'] = str(data['refreshToken'])
                    if data.get('uid'):
                        self.session['uid'] = str(data['uid'])
                    self.session['refreshed_at'] = int(self._clock())
                    if self._on_tokens:
                        self._on_tokens(dict(self.session))
                    return self.session
            raise last or ApiError('refresh_failed')

    # .. the read-only endpoints ......................................
    def vehicles(self) -> list[dict]:
        data = self.call(PATH_VEHICLES, {})
        if isinstance(data, dict):
            data = data.get('vehicles') or data.get('list') or []
        return [v for v in (data or []) if isinstance(v, dict)]

    def vehicle_state(self, vin: str, vehicle_type_code: str | None = None) -> dict:
        body = {'vin': vin}
        if vehicle_type_code:
            body['vehicleTypeCode'] = vehicle_type_code
        data = self.call(PATH_STATE, body)
        return data if isinstance(data, dict) else {}

    def mqtt_account(self) -> dict:
        """Short-lived credentials for the live feed."""
        data = self.call(PATH_MQTT, None)
        if isinstance(data, dict) and isinstance(data.get('mqttAccount'), dict):
            data = data['mqttAccount']
        if not isinstance(data, dict) or not data.get('clientId') or not data.get('password'):
            raise ApiError('no_feed_account')
        exp = _int(data.get('expireTime'))
        if exp and exp > 10_000_000_000:
            exp //= 1000
        return {'client_id': str(data['clientId']),
                'username': str(data.get('username') or data['clientId']),
                'password': str(data['password']),
                'server': str(data.get('serverSsl') or self.profile['hosts']['mqtt']),
                'expires_at': exp or int(self._clock()) + 60}

    def fetch_tenant(self) -> dict:
        """A fresh tenant for this device id (before a new sign-in)."""
        data = self._send('POST', PATH_TENANT, compact_json({'version': '2'}), auth=False)
        if not isinstance(data, dict) or not data.get('teeId') or not data.get('secreteKey'):
            raise ApiError('no_tenant')
        try:
            pool = keys_from_secret(str(data['secreteKey']), self.device_id)
        except ValueError:
            raise ApiError('bad_tenant') from None
        tenant = {'teeId': str(data['teeId']), 'version': _int(data.get('version')) or 2,
                  'keys': {str(i): base64.b64encode(k).decode('ascii')
                           for i, k in sorted(pool.items())}}
        self.session['tenant'] = tenant
        self._keys = pool
        return tenant


def new_device_id() -> str:
    """32 lower-case hex characters, minted once per sign-in and kept."""
    return secrets.token_hex(16)


def pick_vehicle(vehicles: list[dict], vin: str | None = None) -> dict | None:
    if vin:
        for v in vehicles:
            if str(v.get('vin') or '').upper() == vin.upper():
                return v
        return None
    return vehicles[0] if len(vehicles) == 1 else None
