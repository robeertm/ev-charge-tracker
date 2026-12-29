# -*- coding: utf-8 -*-
"""Writing requests are only taken from the app's own pages.

One check in front of every route (``app.before_request``), so a new route
is covered without anybody thinking of it. It answers one question: did a
page of *this* app send the request, or a page of somebody else's?

What the browser says, strongest first:

1. ``Sec-Fetch-Site`` — the browser's own verdict. Every current browser
   sends it on HTTPS and on localhost; no page can set it. ``same-origin``
   and ``none`` (the person, not a page) pass, whatever a proxy did to the
   host name.
2. ``Origin`` — sent with every form and script POST, also over plain HTTP
   to an address in the home network, where 1. is missing. Compared with
   the address the app was called by.
3. ``Referer`` — for old browsers without 1. and 2., and for an ``Origin``
   of ``null``.

On top of that every request carries a mark only a page of this app can add:
the header ``X-EV-Request`` (a page of another site cannot send a header of
its own without the server's consent, which this app never gives) or, for a
plain form, a hidden field with a value read from the page itself.
static/js/own_page.js adds both, so no template has to think of it. A
request without the mark is refused, also when 1. to 3. say nothing at all;
a script or a home automation simply sends the header.

Reading requests are not checked, because they have no effect: whatever
changes something, wakes the car or asks its maker is a POST.
tests/test_reads_have_no_effect.py goes through every one of them.

The address the app was called by is the ``Host`` header, plus
``X-Forwarded-Host`` when the direct peer is a trusted proxy: this machine
or a private network, or exactly what ``EV_TRUSTED_PROXIES`` lists. The
scheme is not compared, because behind a proxy that does the HTTPS the app
only sees HTTP.

``EV_ALLOWED_ORIGINS`` names further own addresses, for a proxy that
replaces the host name and does not forward the original one.

Paths in ``TOKEN_PATHS`` check a credential of their own that no browser
adds by itself, so there is nothing a foreign page could borrow. They are
compared for equality, never as a prefix.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import threading
import time
import urllib.parse
from functools import lru_cache

from flask import current_app, jsonify, make_response, render_template, request
from flask.testing import FlaskClient

logger = logging.getLogger(__name__)

SAFE_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS', 'TRACE'})

#: Routes that answer only to their own bearer token (401/404 without it).
TOKEN_PATHS = frozenset({'/api/energy-days/import',
                         '/api/import/charging-invoice',
                         '/api/readonly/vehicle'})

#: The mark of a request from the app's own pages: header (any value) or
#: form field (``page_token()``).
OWN_HEADER = 'X-EV-Request'
OWN_FIELD = '_own_page'
_ENVIRON_KEY = 'HTTP_' + OWN_HEADER.upper().replace('-', '_')

ENV_ALLOWED = 'EV_ALLOWED_ORIGINS'
ENV_PROXIES = 'EV_TRUSTED_PROXIES'

#: Response header on a refusal; static/js/own_page.js reads it.
REFUSED_HEADER = 'X-EV-Refused'

# This machine, home and container networks, the VPN range of 100.64/10.
_DEFAULT_PROXIES = ('127.0.0.0/8', '::1/128', '10.0.0.0/8', '172.16.0.0/12',
                    '192.168.0.0/16', '169.254.0.0/16', '100.64.0.0/10',
                    'fc00::/7', 'fe80::/10')
_FORWARD_HEADERS = ('X-Forwarded-Host', 'X-Forwarded-Proto',
                    'X-Forwarded-For', 'X-Real-IP', 'Forwarded')
_DEFAULT_PORT = {'http': 80, 'https': 443}


# ── addresses ─────────────────────────────────────────────────────────
def _split(netloc):
    """``host[:port]`` → ``(host, port or None)``; ``None`` if unusable."""
    netloc = (netloc or '').strip()
    if not netloc or '@' in netloc or '/' in netloc:
        return None
    try:
        parts = urllib.parse.urlsplit('//' + netloc)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    host = (host or '').rstrip('.').lower()
    return (host, port) if host else None


def _origin(value):
    """An ``Origin`` or ``Referer`` → ``(host, port)`` with the port filled
    in; ``None`` for ``null``, other schemes and anything malformed."""
    try:
        parts = urllib.parse.urlsplit((value or '').strip())
    except ValueError:
        return None
    default = _DEFAULT_PORT.get(parts.scheme.lower())
    addr = _split(parts.netloc) if default else None
    return (addr[0], addr[1] or default) if addr else None


@lru_cache(maxsize=8)
def _allowed(raw):
    out = set()
    for item in raw.replace(',', ' ').split():
        variants = [item] if '://' in item else ['http://' + item, 'https://' + item]
        found = {o for o in map(_origin, variants) if o}
        if not found:
            logger.warning('%s: %r is not an address like https://ev.example.org',
                           ENV_ALLOWED, item[:100])
        out |= found
    return frozenset(out)


@lru_cache(maxsize=8)
def _networks(raw):
    out = []
    for item in raw.replace(',', ' ').split():
        try:
            out.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            logger.warning('%s: %r is not an address or network', ENV_PROXIES, item[:100])
    return tuple(out)


def _peer_is_trusted(remote_addr):
    try:
        ip = ipaddress.ip_address((remote_addr or '').split('%')[0])
    except ValueError:
        return False
    ip = getattr(ip, 'ipv4_mapped', None) or ip
    nets = _networks(os.environ.get(ENV_PROXIES, '').strip() or ' '.join(_DEFAULT_PROXIES))
    return any(ip.version == n.version and ip in n for n in nets)


def _is_own(origin, req):
    """Is ``origin`` (host, port) an address this app was called by?"""
    if origin is None:
        return False
    if origin in _allowed(os.environ.get(ENV_ALLOWED, '')):
        return True
    hosts, proxied = [req.headers.get('Host')], False
    if _peer_is_trusted(req.remote_addr):
        proxied = any(req.headers.get(h) for h in _FORWARD_HEADERS)
        # A chain of proxies appends; the first entry is what the browser asked.
        hosts.append((req.headers.get('X-Forwarded-Host') or '').split(',')[0])
    for addr in filter(None, map(_split, hosts)):
        if addr[0] != origin[0]:
            continue
        if addr[1] is not None:
            if addr[1] == origin[1]:
                return True
        # Without a port the default one was meant — except behind a proxy:
        # a common configuration passes the bare host name on and drops the
        # port the browser used. There the name alone has to do.
        elif proxied or origin[1] in _DEFAULT_PORT.values():
            return True
    return False


# ── the decision ──────────────────────────────────────────────────────
def origin_is_own(req) -> bool:
    """Only the ``Origin`` header, and it has to be there (WebSocket)."""
    return _is_own(_origin(req.headers.get('Origin')), req)


def is_foreign(req) -> bool:
    """Does the browser say that a page of another site sent this request?"""
    origin, referer = req.headers.get('Origin'), req.headers.get('Referer')
    site = (req.headers.get('Sec-Fetch-Site') or '').strip().lower()
    if site in ('same-origin', 'none'):
        return False
    if site in ('cross-site', 'same-site'):
        # The browser is sure. Only an address the owner listed outranks it.
        return _origin(origin or referer) not in _allowed(os.environ.get(ENV_ALLOWED, ''))
    if origin and origin.strip().lower() != 'null':
        return not _is_own(_origin(origin), req)
    if referer:
        return not _is_own(_origin(referer), req)
    return bool(origin)             # "null" and nothing else to go by


def _token(signed_in: bool) -> str:
    key = current_app.secret_key or ''
    return hmac.new(key.encode() if isinstance(key, str) else key,
                    b'own page, signed in' if signed_in else b'own page',
                    hashlib.sha256).hexdigest()


def page_token() -> str:
    """What the forms of a page carry. Needs no cookie. The one behind the
    web login differs from the one on the sign-in page, which anybody who
    reaches the app can read."""
    from services.auth_service import is_logged_in
    return _token(is_logged_in())


def has_own_mark(req) -> bool:
    if req.headers.get(OWN_HEADER):
        return True
    if req.mimetype not in ('application/x-www-form-urlencoded', 'multipart/form-data'):
        return False
    sent = (req.form.get(OWN_FIELD) or '').encode()
    good = [page_token()]
    if req.path == '/login':        # opened before a sign-in in another tab
        good.append(_token(False))
    return any(hmac.compare_digest(sent, g.encode()) for g in good)


def applies_to(req) -> bool:
    """Is this a request that changes something and has no own token?"""
    return req.method not in SAFE_METHODS and (req.path or '/') not in TOKEN_PATHS


# ── the answer ────────────────────────────────────────────────────────
_said: dict = {}
_said_lock = threading.Lock()


def _log(shown, host, code):
    """One line per sender and path a minute; the Logs page shows it."""
    key, now = (shown, request.path), time.monotonic()
    with _said_lock:
        if now - _said.get(key, -60.0) < 60:
            return
        if len(_said) > 200:
            _said.clear()
        _said[key] = now
    if code == 'no_mark':
        logger.warning('refused %s %r: not sent by a current page of this app '
                       '(a script has to send the header %s)',
                       request.method, request.path[:200], OWN_HEADER)
    else:
        logger.warning('refused %s %r: sent by a page of %r, this app is %r',
                       request.method, request.path[:200], shown, host)


def _refuse(code):
    from services.i18n import apply_request_language, t
    apply_request_language()        # this runs before the language is set
    sender = request.headers.get('Origin') or ''
    if sender.lower() in ('', 'null'):
        try:
            ref = urllib.parse.urlsplit(request.headers.get('Referer') or '')
            sender = f'{ref.scheme}://{ref.netloc}' if ref.netloc else ''
        except ValueError:
            sender = ''
    shown = sender[:120] or '?'
    host = (request.headers.get('Host') or '?')[:120]
    _log(shown, host, code)
    text = t('guard.reload') if code == 'no_mark' else t('guard.text', origin=shown, host=host)
    if ('text/html' in (request.headers.get('Accept') or '')
            and not request.headers.get('X-Requested-With')):
        resp = make_response(render_template(
            'refused.html', text=text, env_name='' if code == 'no_mark' else ENV_ALLOWED))
    else:
        body = {'ok': False, 'code': code, 'error': text}
        if code == 'no_mark':
            body['header'] = OWN_HEADER         # for whoever wrote the script
        resp = jsonify(body)
    resp.status_code = 403
    resp.headers[REFUSED_HEADER] = code
    return resp


class OwnPageClient(FlaskClient):
    """``app.test_client()`` stands for a page of the app and marks its
    requests like one. The server knows nothing of it."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.environ_base[_ENVIRON_KEY] = '1'


def init_app(app):
    """Register before every other ``before_request`` that can answer."""
    app.jinja_env.globals.update(own_page_token=page_token, OWN_FIELD=OWN_FIELD)
    app.test_client_class = OwnPageClient

    @app.before_request
    def _origin_guard():
        if not applies_to(request):
            return None
        if is_foreign(request):
            return _refuse('cross_origin')
        if not has_own_mark(request):
            return _refuse('no_mark')
        return None
