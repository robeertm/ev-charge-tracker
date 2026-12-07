# -*- coding: utf-8 -*-
"""The XPENG app profile of this install — live values without Home Assistant.

XPENG's car cloud only talks to XPENG's own phone app. Every request carries
the app's identity: a client certificate for mutual TLS, an app-wide signing
key, the key the password is sealed with, and the app's id strings. That is
XPENG's material, not ours, and **none of it is in this repository or in the
container image**. An install that wants live values brings its own *profile*,
assembled on the instance from a source the owner provides, and it is stored
sealed next to the database (``services.session_vault``, file
``data/.xpeng-app-profile``, mode 0600). A copy of the database alone does not
contain it.

Format ``xpeng-app-profile/1``::

    {"format": "xpeng-app-profile/1",
     "app":   {"secret", "password_key", "app_id", "brand", "client",
               "user_agent"},
     "tls":   {"ca_chain", "client_cert", "client_key"},        # PEM text
     "hosts": {"api", "mqtt"},
     "source": {"kind", "sha256", "imported_at"}}

Sources understood today:

* **xpengtoolkit** — an owner who already runs the open-source Home Assistant
  integration xpengtoolkit (MIT) has everything: its certificate folder (three
  PEM files) and its ``xpeng_api.py``, whose module constants are read with
  ``ast`` — the file is parsed, never executed.

Command line (inside the container, files arrive on stdin, never as
arguments)::

    tar -C <cert-dir> -cf - ca-chain.crt client-cert-0.pem client-key.pem \\
        -C <integration-dir> xpeng_api.py \\
      | docker exec -i <container> python3 -m services.xpeng_app_profile import-xpengtoolkit
    docker exec <container> python3 -m services.xpeng_app_profile status
    docker exec <container> python3 -m services.xpeng_app_profile remove

``status`` never prints a key, a secret or a certificate body.
"""
from __future__ import annotations

import ast
import base64
import hashlib
import io
import json
import os
import re
import shutil
import ssl
import sys
import tarfile
import tempfile
import threading
from datetime import datetime, timezone

FORMAT = 'xpeng-app-profile/1'
PROFILE_FILE = '.xpeng-app-profile'
DEFAULT_API = 'https://apps-global.xiaopeng.com'
DEFAULT_MQTT = 'iot-app-global.xiaopeng.com:8885'
#: File names of an xpengtoolkit certificate folder and integration.
XTK_FILES = {
    'ca-chain.crt': 'ca_chain',
    'client-cert-0.pem': 'client_cert',
    'client-key.pem': 'client_key',
    'xpeng_api.py': 'xpeng_api_py',
}
_MAX_FILE = 2_000_000

_lock = threading.Lock()
_ctx_cache: dict[str, ssl.SSLContext] = {}


class ProfileError(ValueError):
    """The profile is missing, incomplete or does not fit together.

    ``str(exc)`` is a short word for the UI (``no_profile``, ``bad_cert``, …).
    """


# ── storage ───────────────────────────────────────────────────────────
def _data_dir(data_dir: str | None) -> str:
    if data_dir is None:
        from config import DATA_DIR
        data_dir = DATA_DIR
    return data_dir


def _path(data_dir: str | None = None) -> str:
    return os.path.join(_data_dir(data_dir), PROFILE_FILE)


def exists(data_dir: str | None = None) -> bool:
    return os.path.isfile(_path(data_dir))


def load(data_dir: str | None = None) -> dict:
    """The stored profile (validated), or raise ProfileError('no_profile')."""
    from services import session_vault
    try:
        with open(_path(data_dir), encoding='ascii') as fh:
            token = fh.read().strip()
    except FileNotFoundError:
        raise ProfileError('no_profile') from None
    try:
        doc = json.loads(session_vault.open_(token, data_dir=_data_dir(data_dir)))
    except (session_vault.VaultError, ValueError):
        raise ProfileError('profile_unreadable') from None
    return validate(doc)


def save(doc: dict, data_dir: str | None = None) -> dict:
    """Validate, seal and store; returns the validated profile."""
    from services import session_vault
    doc = validate(doc)
    sealed = session_vault.seal(json.dumps(doc, separators=(',', ':')),
                                data_dir=_data_dir(data_dir))
    path = _path(data_dir)
    tmp = path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='ascii') as fh:
        fh.write(sealed + '\n')
    os.replace(tmp, path)
    with _lock:
        _ctx_cache.clear()
    return doc


def remove(data_dir: str | None = None) -> bool:
    with _lock:
        _ctx_cache.clear()
    try:
        os.remove(_path(data_dir))
        return True
    except FileNotFoundError:
        return False


# ── validation ────────────────────────────────────────────────────────
def _pem_certs(text: str):
    from cryptography import x509
    blobs = re.findall(r'-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----',
                       text or '', re.S)
    return [x509.load_pem_x509_certificate(b.encode('ascii')) for b in blobs]


def _spki(key) -> bytes:
    from cryptography.hazmat.primitives import serialization
    return key.public_bytes(serialization.Encoding.DER,
                            serialization.PublicFormat.SubjectPublicKeyInfo)


def validate(doc: dict) -> dict:
    """Check a profile document and return a normalised copy.

    Proves that the pieces fit together: the private key belongs to the client
    certificate, a certificate of the CA chain issued it, and the password key
    is a public key. Says nothing about whether XPENG still accepts them —
    only a request can tell.
    """
    from cryptography.hazmat.primitives import serialization
    if not isinstance(doc, dict) or doc.get('format') != FORMAT:
        raise ProfileError('bad_format')
    app, tls = doc.get('app') or {}, doc.get('tls') or {}
    hosts = doc.get('hosts') or {}
    out_app = {k: str(app.get(k) or '').strip() for k in
               ('secret', 'password_key', 'app_id', 'brand', 'client', 'user_agent')}
    out_app['brand'] = out_app['brand'] or 'XPENG'
    for k in ('secret', 'password_key', 'app_id', 'client', 'user_agent'):
        if not out_app[k]:
            raise ProfileError(f'missing_{k}')
    if not re.fullmatch(r'[\x21-\x7e]{8,128}', out_app['secret']):
        raise ProfileError('bad_secret')
    if '{device_id}' not in out_app['user_agent']:
        raise ProfileError('bad_user_agent')
    try:
        serialization.load_der_public_key(base64.b64decode(out_app['password_key']))
    except Exception:  # noqa: BLE001 — any parse failure is the same answer
        raise ProfileError('bad_password_key') from None
    try:
        chain = _pem_certs(tls.get('ca_chain', ''))
        certs = _pem_certs(tls.get('client_cert', ''))
    except Exception:  # noqa: BLE001
        raise ProfileError('bad_cert') from None
    if not chain or not certs:
        raise ProfileError('bad_cert')
    try:
        key = serialization.load_pem_private_key(
            str(tls.get('client_key') or '').encode('ascii'), password=None)
    except TypeError:
        raise ProfileError('key_encrypted') from None
    except Exception:  # noqa: BLE001
        raise ProfileError('bad_key') from None
    if _spki(key.public_key()) != _spki(certs[0].public_key()):
        raise ProfileError('key_mismatch')
    issued = False
    for ca in chain:
        try:
            certs[0].verify_directly_issued_by(ca)
            issued = True
            break
        except Exception:  # noqa: BLE001 — not this one
            continue
    if not issued:
        raise ProfileError('not_issued_by_chain')
    api = str(hosts.get('api') or DEFAULT_API).rstrip('/')
    mqtt = str(hosts.get('mqtt') or DEFAULT_MQTT)
    if not api.startswith('https://') or not re.fullmatch(r'[A-Za-z0-9.-]+:\d{2,5}', mqtt):
        raise ProfileError('bad_hosts')
    src = doc.get('source') or {}
    return {
        'format': FORMAT,
        'app': out_app,
        'tls': {k: str(tls.get(k) or '') for k in ('ca_chain', 'client_cert', 'client_key')},
        'hosts': {'api': api, 'mqtt': mqtt},
        'source': {'kind': str(src.get('kind') or 'unknown')[:32],
                   'sha256': str(src.get('sha256') or '')[:64],
                   'imported_at': str(src.get('imported_at') or '')[:40]},
    }


def summary(doc: dict) -> dict:
    """What may be shown: origin, certificate name and validity — no secrets."""
    try:
        cert = _pem_certs(doc['tls']['client_cert'])[0]
        cn = ', '.join(a.value for a in cert.subject if a.oid.dotted_string == '2.5.4.3')
        until = cert.not_valid_after_utc.date().isoformat()
    except Exception:  # noqa: BLE001
        cn, until = '', ''
    return {'source': doc.get('source', {}).get('kind', ''),
            'imported_at': doc.get('source', {}).get('imported_at', ''),
            'certificate': cn, 'valid_until': until,
            'api': doc.get('hosts', {}).get('api', ''),
            'mqtt': doc.get('hosts', {}).get('mqtt', '')}


# ── TLS ───────────────────────────────────────────────────────────────
def ssl_context(doc: dict, *, extra_ca: str | None = None) -> ssl.SSLContext:
    """A client context: XPENG's CA chain only, full verification, client cert.

    The private key has to pass through a file for ``load_cert_chain``; it is
    written into a private temporary folder (0700/0600) and removed at once.
    ``extra_ca`` (PEM) is for the test bench only.
    """
    tls = doc['tls']
    cache_key = hashlib.sha256((tls['client_cert'] + tls['ca_chain'] + (extra_ca or ''))
                               .encode('ascii')).hexdigest()
    with _lock:
        ctx = _ctx_cache.get(cache_key)
        if ctx is not None:
            return ctx
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_verify_locations(cadata=tls['ca_chain'] + (extra_ca or ''))
        tmp = tempfile.mkdtemp(prefix='xpa-')
        try:
            os.chmod(tmp, 0o700)
            cert_p, key_p = os.path.join(tmp, 'c.pem'), os.path.join(tmp, 'k.pem')
            for p, text in ((cert_p, tls['client_cert']), (key_p, tls['client_key'])):
                fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, 'w', encoding='ascii') as fh:
                    fh.write(text)
            ctx.load_cert_chain(certfile=cert_p, keyfile=key_p)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.check_hostname = True
        _ctx_cache[cache_key] = ctx
        return ctx


# ── source: xpengtoolkit ──────────────────────────────────────────────
def _module_constants(source: str) -> dict:
    """Module-level ``NAME = <literal>`` assignments, read with ``ast``.

    Parsed, never executed: only literals (strings, numbers, dicts, adjacent
    string concatenation) are taken; anything computed is skipped.
    """
    tree = ast.parse(source)
    out = {}
    for node in tree.body:
        targets, value = [], None
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        for t in targets:
            if isinstance(t, ast.Name):
                try:
                    out[t.id] = ast.literal_eval(value)
                except (ValueError, SyntaxError, TypeError):
                    pass
    return out


def _header_value(extra: str, name: str) -> str:
    for line in (extra or '').splitlines():
        k, _, v = line.partition(':')
        if k.strip().lower() == name.lower():
            return v.strip()
    return ''


def _ua_with_device(ua: str) -> str:
    """The app's user agent with a ``{device_id}`` slot before its last item.

    ``name/ver (build; model; Android; 16; maker; androidstore)`` becomes
    ``… maker; {device_id}; androidstore)`` — the shape the app sends.
    """
    if '{device_id}' in ua:
        return ua
    m = re.fullmatch(r'(.*\(.*); ([^;()]+)\)\s*', ua or '')
    if not m:
        return (ua + ' ({device_id})').strip()
    return f'{m.group(1)}; {{device_id}}; {m.group(2)})'


def from_xpengtoolkit(files: dict, *, now: datetime | None = None) -> dict:
    """A profile from an xpengtoolkit set: certificate folder + ``xpeng_api.py``.

    ``files`` maps the keys of :data:`XTK_FILES` values to text.
    """
    src = files.get('xpeng_api_py') or ''
    if not src:
        raise ProfileError('missing_xpeng_api_py')
    try:
        consts = _module_constants(src)
    except SyntaxError:
        raise ProfileError('bad_xpeng_api_py') from None
    cfg = consts.get('DEFAULT_APP_CONFIG') or {}
    if not isinstance(cfg, dict):
        cfg = {}
    ua = _header_value(cfg.get('ExtraHeaders', ''), 'User-Agent')
    client = re.sub(r';?\bdi=[^;]*', '', str(cfg.get('Client') or ''))
    doc = {
        'format': FORMAT,
        'app': {
            'secret': consts.get('APP_SECRET', ''),
            'password_key': consts.get('PROD_RSA_PUBLIC_KEY_B64', ''),
            'app_id': cfg.get('AppId', ''),
            'brand': cfg.get('Brand', 'XPENG'),
            'client': client,
            'user_agent': _ua_with_device(ua),
        },
        'tls': {k: files.get(k, '') for k in ('ca_chain', 'client_cert', 'client_key')},
        'hosts': {'api': cfg.get('LoginBaseUrl') or DEFAULT_API, 'mqtt': DEFAULT_MQTT},
        'source': {'kind': 'xpengtoolkit',
                   'sha256': hashlib.sha256(src.encode('utf-8')).hexdigest(),
                   'imported_at': (now or datetime.now(timezone.utc)).isoformat(
                       timespec='seconds')},
    }
    return validate(doc)


def read_tar(stream, names: dict = XTK_FILES) -> dict:
    """Known regular files from a tar stream: ``{key: text}``.

    Only the base names in ``names`` are taken, at most 2 MB each; links,
    devices and anything else in the archive are ignored and nothing is
    written to disk.
    """
    out = {}
    with tarfile.open(fileobj=stream, mode='r|*') as tf:
        for m in tf:
            if not m.isreg() or m.size > _MAX_FILE:
                continue
            key = names.get(os.path.basename(m.name))
            if not key:
                continue
            fh = tf.extractfile(m)
            if fh is None:
                continue
            out[key] = fh.read(_MAX_FILE).decode('utf-8', errors='strict')
    return out


def read_dir(path: str, names: dict = XTK_FILES) -> dict:
    out = {}
    for base, key in names.items():
        for cand in (os.path.join(path, base),):
            if os.path.isfile(cand) and os.path.getsize(cand) <= _MAX_FILE:
                with open(cand, encoding='utf-8') as fh:
                    out[key] = fh.read()
    return out


# ── command line ──────────────────────────────────────────────────────
def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog='python3 -m services.xpeng_app_profile',
                                 description='XPENG app profile of this install (live values).')
    sub = ap.add_subparsers(dest='cmd', required=True)
    imp = sub.add_parser('import-xpengtoolkit',
                         help='tar on stdin: ca-chain.crt, client-cert-0.pem, '
                              'client-key.pem, xpeng_api.py')
    imp.add_argument('--dir', action='append', default=[],
                     help='read the files from these folders instead of stdin')
    sub.add_parser('status')
    sub.add_parser('remove')
    args = ap.parse_args(argv)

    if args.cmd == 'status':
        if not exists():
            print(json.dumps({'profile': None}))
            return 1
        try:
            print(json.dumps({'profile': summary(load())}))
            return 0
        except ProfileError as exc:
            print(json.dumps({'profile': None, 'error': str(exc)}))
            return 2
    if args.cmd == 'remove':
        print(json.dumps({'removed': remove()}))
        return 0
    files: dict = {}
    try:
        if args.dir:
            for d in args.dir:
                files.update(read_dir(d))
        else:
            files = read_tar(io.BytesIO(sys.stdin.buffer.read(4 * _MAX_FILE + 1)))
        doc = save(from_xpengtoolkit(files))
    except (ProfileError, tarfile.TarError, UnicodeDecodeError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc) or type(exc).__name__}))
        return 2
    print(json.dumps({'ok': True, 'profile': summary(doc)}))
    return 0


if __name__ == '__main__':
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    raise SystemExit(main())
