# -*- coding: utf-8 -*-
"""Client for the XPENG car-owner web energy report (read-only).

The XPENG app shows "energy consumption data" per day (km, kWh/100 km, total
kWh, driving vs. parked energy, recovered energy, average speed, average
outside temperature). That view is a web page of the vendor's own car-owner
service; it is read with the owner's *web* session, i.e. the cookies of a
normal browser sign-in on the vendor's sign-in page. This module reads that
page's JSON endpoints — nothing else, and never anything that acts on the car.

Used by three callers, so it depends on the standard library only:

* the tracker's own fetch loop (``services.xpeng_accounts``, v3.0.220),
* the optional sign-in helper image (``login_helper/``), which only needs
  :func:`begin_login` and :func:`check_session`,
* the stand-alone helper ``tools/xpeng_energy_fetch.py`` (v3.0.218 path,
  kept as the fallback for installs that keep the session outside).

Session document (``xpeng-web-cookies/1``)::

    {"format": "xpeng-web-cookies/1", "device_id": "...",
     "cookies": [{"name", "value", "domain", "path", "expires", ...}, ...]}

Never logs cookie values, the VIN or positions. The VIN is only held in
memory during a run; what is stored to tell several cars of one account
apart is :func:`vehicle_key` (a truncated SHA-256).
"""
from __future__ import annotations

import hashlib
import http.cookiejar
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

FORMAT = 'xpeng-web-cookies/1'
WEB_BASE = 'https://iot-web-eur.xpeng.com'
APP_ID = 'xp_car_owner_service_oversea'
API = WEB_BASE + '/api/energy'
REPORT_PAGE = WEB_BASE + '/car-service/energy_report'
CODE_OK = 200
CODE_SESSION_INVALID = 12150008
#: Days at the end of the list that are always fetched again: the vendor's
#: cloud receives late uploads from the car and corrects the last days.
REFETCH_DAYS = 3
#: Pause between two detail calls (seconds) — a person scrolling the list.
PAUSE_S = 1.5
USER_AGENT = ('Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36')
#: Cookie domains a session document may carry. Anything else is dropped on
#: import — a session file is not a place to smuggle cookies for other sites.
COOKIE_DOMAINS = ('xpeng.com', 'xiaopeng.com')
#: The two cookies the report needs; without them a document is no session.
REPORT_COOKIES = ('wasxuid', 'wasxid-' + APP_ID)
MAX_COOKIES = 200
MAX_VALUE = 8192

CATEGORY_KEYS = ('__evSys', '__hvac', '__seatHeat', '__seatVentilator',
                 '__wirelessCharging', '__winWiper', '__sentryMode',
                 '__battRecharging', '__discharging', '__others')


class SessionExpired(Exception):
    """The web session is not (or no longer) accepted."""


class ReportError(Exception):
    """The report answered with something we cannot use."""


class BadSession(ValueError):
    """A session document that cannot be used (wrong format, no cookies)."""


# ── session document ──────────────────────────────────────────────────
def _domain_ok(domain: str) -> bool:
    d = (domain or '').lstrip('.').lower()
    return any(d == base or d.endswith('.' + base) for base in COOKIE_DOMAINS)


def clean_doc(doc) -> dict:
    """Validate a session document and keep only what the report needs.

    Raises :class:`BadSession` with a short machine word. Cookies of other
    domains are dropped, values are bounded, the document is rebuilt from
    known fields so nothing else travels along."""
    if not isinstance(doc, dict) or doc.get('format') != FORMAT:
        raise BadSession('bad_format')
    raw = doc.get('cookies')
    if not isinstance(raw, list) or not raw or len(raw) > MAX_COOKIES:
        raise BadSession('no_cookies')
    cookies = []
    for c in raw:
        if not isinstance(c, dict):
            continue
        name, value = c.get('name'), c.get('value')
        if not isinstance(name, str) or not name or len(name) > 256:
            continue
        if value is None or len(str(value)) > MAX_VALUE:
            continue
        domain = str(c.get('domain') or '')
        if not _domain_ok(domain):
            continue
        exp = c.get('expires')
        cookies.append({
            'name': name, 'value': str(value), 'domain': domain,
            'path': str(c.get('path') or '/')[:256],
            'expires': exp if isinstance(exp, (int, float)) and not isinstance(exp, bool) else -1,
            'httpOnly': bool(c.get('httpOnly')), 'secure': bool(c.get('secure')),
        })
    names = {c['name'] for c in cookies}
    if not all(n in names for n in REPORT_COOKIES):
        raise BadSession('no_report_cookies')
    device = str(doc.get('device_id') or '')
    if len(device) > 128 or not all(ch.isalnum() or ch in '-_' for ch in device):
        device = ''
    return {'format': FORMAT, 'device_id': device, 'cookies': cookies}


def jar_from_doc(doc: dict):
    """A cookie jar holding the document's cookies (plus the device cookie)."""
    jar = http.cookiejar.CookieJar()
    for c in doc.get('cookies') or []:
        name, value = c.get('name'), c.get('value')
        if not name or value is None:
            continue
        domain = c.get('domain') or ''
        exp = c.get('expires')
        exp = int(exp) if isinstance(exp, (int, float)) and exp > 0 else None
        jar.set_cookie(http.cookiejar.Cookie(
            version=0, name=name, value=str(value), port=None,
            port_specified=False, domain=domain,
            domain_specified=bool(domain), domain_initial_dot=domain.startswith('.'),
            path=c.get('path') or '/', path_specified=True,
            secure=bool(c.get('secure')), expires=exp, discard=exp is None,
            comment=None, comment_url=None,
            rest={'HttpOnly': None} if c.get('httpOnly') else {}, rfc2109=False))
    dev = doc.get('device_id') or ''
    if dev and not any(c.name == APP_ID for c in jar):
        # The page keeps its device id in a cookie named after the app id
        # and sends the same value as XP-DeviceId.
        jar.set_cookie(http.cookiejar.Cookie(
            version=0, name=APP_ID, value=dev, port=None, port_specified=False,
            domain='iot-web-eur.xpeng.com', domain_specified=False,
            domain_initial_dot=False, path='/', path_specified=True,
            secure=False, expires=None, discard=True, comment=None,
            comment_url=None, rest={}, rfc2109=False))
    return jar


def jar_to_list(jar) -> list:
    out = []
    for c in jar:
        out.append({
            'name': c.name, 'value': c.value, 'domain': c.domain,
            'path': c.path, 'expires': c.expires if c.expires else -1,
            'httpOnly': c.has_nonstandard_attr('HttpOnly'),
            'secure': bool(c.secure),
        })
    return out


def doc_with_jar(doc: dict, jar) -> dict:
    """The document with the jar's current cookies (refreshed on the way)."""
    out = dict(doc)
    out['cookies'] = jar_to_list(jar)
    out['aktualisiert'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
    return out


def cookie_value(jar, name: str) -> str:
    for c in jar:
        if c.name == name and 'iot-web' in (c.domain or ''):
            return c.value
    for c in jar:
        if c.name == name:
            return c.value
    return ''


def vehicle_key(vin: str) -> str:
    """Stable, non-reversible handle for one car of an account."""
    return hashlib.sha256(('xpeng-report:' + (vin or '')).encode()).hexdigest()[:16]


# ── report client ─────────────────────────────────────────────────────
class Report:
    def __init__(self, doc: dict, jar, tz: str = 'Europe/Berlin', opener=None):
        self.doc, self.jar, self.tz = doc, jar, tz
        self.opener = opener or urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        self.calls = 0

    def uid(self) -> str:
        return cookie_value(self.jar, 'wasxuid_r') or cookie_value(self.jar, 'wasxuid') or '-1'

    def _headers(self) -> dict:
        return {
            'XP-Appid': APP_ID,
            'XP-Uid': self.uid(),
            'XP-DeviceId': self.doc.get('device_id') or '',
            'XP-Xid': '',
            'XP-Nonce': str(int(time.time() * 1000)),
            'Content-Type': 'application/json',
            'Accept': 'application/json, text/plain, */*',
            'Origin': WEB_BASE,
            'User-Agent': USER_AGENT,
        }

    def raw_post(self, path: str, body: dict, page: str) -> dict:
        """POST like the page does: ``redirectUrl`` in the query AND the body."""
        body = dict(body)
        body['redirectUrl'] = page
        # The backend wants the signed-in uid as ``preUid`` (the page adds it
        # in its embedded mode); without it: "missing parameter".
        body['preUid'] = self.uid()
        # Like the page's HTTP client: every parameter also in the query.
        url = f'{API}{path}?' + urllib.parse.urlencode(
            {k: v for k, v in body.items() if isinstance(v, (str, int, float))})
        headers = self._headers()
        headers['Referer'] = page
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                     headers=headers, method='POST')
        self.calls += 1
        try:
            with self.opener.open(req, timeout=30) as resp:
                return json.loads(resp.read() or b'{}')
        except urllib.error.HTTPError as exc:
            raise ReportError(f'HTTP {exc.code} from {path}') from None
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            raise ReportError(f'{type(exc).__name__} from {path}') from None

    def post(self, path: str, body: dict, page: str) -> dict:
        payload = self.raw_post(path, body, page)
        code = payload.get('code')
        if code == CODE_SESSION_INVALID:
            raise SessionExpired(payload.get('data') or {})
        if code != CODE_OK:
            raise ReportError(f"{path} answered code {code} {str(payload.get('msg') or '')[:60]}")
        return payload

    def renew(self, login: dict) -> bool:
        """One silent sign-in round with the stored sign-in cookies.

        The report answers an invalid session with an ``authUrl`` on the
        sign-in service. With a still valid sign-in cookie that URL redirects
        straight to the report's callback, which sets fresh report cookies;
        the redirects are followed by the cookie-aware opener."""
        auth = (login or {}).get('authUrl')
        if not isinstance(auth, str) or not auth.startswith('https://'):
            return False
        host = urllib.parse.urlparse(auth).netloc.lower()
        if not _domain_ok(host):
            return False
        req = urllib.request.Request(auth, headers={'User-Agent': USER_AGENT})
        try:
            with self.opener.open(req, timeout=30) as resp:
                final = resp.geturl()
        except (urllib.error.URLError, TimeoutError, OSError):
            return False
        host = urllib.parse.urlparse(final).netloc
        return host.endswith('iot-web-eur.xpeng.com')

    # endpoints -------------------------------------------------------
    def vehicles_all(self) -> list:
        data = self.post('/user/vehicle/list/all', {}, REPORT_PAGE + '/home').get('data')
        return data if isinstance(data, list) else []

    def vehicle(self, vin: str) -> dict:
        page = f'{REPORT_PAGE}/home?vin={vin}'
        data = self.post('/user/vehicle/list', {'vin': vin}, page).get('data') or []
        for v in data if isinstance(data, list) else []:
            if v.get('vin') == vin:
                return v
        return {}

    def day_list(self, vin: str, valid_end) -> list:
        page = f'{REPORT_PAGE}/date-list?vin={vin}&validEndTime={valid_end}'
        data = self.post('/report/day/preview/list',
                         {'vin': vin, 'validEndTime': valid_end, 'tz': self.tz},
                         page).get('data')
        return data if isinstance(data, list) else []

    def day_detail(self, vin: str, day: str) -> dict:
        page = f'{REPORT_PAGE}/single-day?vin={vin}&date={day}'
        data = self.post('/report/day/detail',
                         {'vin': vin, 'date': day, 'tz': self.tz}, page).get('data')
        return data if isinstance(data, dict) else {}


def begin_login(opener=None) -> dict:
    """Ask the report where to sign in: ``{"authUrl", "callbackUrl"}``.

    Without a session the vehicle list answers ``12150008`` together with
    the sign-in address (``login.xpeng.com/sso/web/loginCheck…``) and the
    report's own callback. The callback's ``state`` differs from the one in
    the sign-in address, so the browser's final hop has to be pointed at the
    callback verbatim plus ``&code=…`` (see ``login_helper``)."""
    rep = Report({'device_id': ''}, http.cookiejar.CookieJar(), opener=opener)
    payload = rep.raw_post('/user/vehicle/list/all', {}, REPORT_PAGE + '/home')
    data = payload.get('data') if isinstance(payload, dict) else None
    if payload.get('code') != CODE_SESSION_INVALID or not isinstance(data, dict):
        raise ReportError(f"sign-in address not offered (code {payload.get('code')})")
    auth, cb = data.get('authUrl'), data.get('callbackUrl')
    for u in (auth, cb):
        if not isinstance(u, str) or not u.startswith('https://') or \
                not _domain_ok(urllib.parse.urlparse(u).netloc):
            raise ReportError('sign-in address outside the vendor domains')
    return {'authUrl': auth, 'callbackUrl': cb}


# ── mapping ───────────────────────────────────────────────────────────
def num(v):
    if v is None or v == '' or isinstance(v, bool):
        return None
    try:
        return round(float(v), 3)
    except (TypeError, ValueError):
        return None


def categories(items) -> list:
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        t = str(it.get('type') or '')
        val = num(it.get('value'))
        if t and val is not None:
            out.append({'type': t, 'kwh': val})
    return out


def to_day(preview: dict, detail: dict) -> dict:
    eu = detail.get('energyUsageDetail') or {}
    dp = detail.get('drivePowerDetailsByDays') or {}
    upd = detail.get('updateTime')
    upd_iso = None
    if isinstance(upd, (int, float)) and upd > 0:
        upd_iso = datetime.fromtimestamp(upd / 1000, timezone.utc).isoformat(timespec='seconds')
    per100 = num(dp.get('avgPowerOfThisCycle'))
    if per100 is None:
        per100 = num(preview.get('avgDrivePower'))
    return {
        'day': preview.get('date') or detail.get('date'),
        'km': num(detail.get('totalDriveMileage')),
        'kwh_per_100km': per100,
        'kwh_total': num(eu.get('totalConsumption')),
        'kwh_drive': num(eu.get('driveTotalConsumption')),
        'kwh_park': num(eu.get('parkingTotalConsumption')),
        'kwh_recovered': num(eu.get('recycledEnergy')),
        'avg_speed_kmh': num(detail.get('avgDriveSpeed')),
        'avg_temp_c': num(preview.get('avgCircumstanceTemperature')),
        'drive_categories': categories(eu.get('driveConsumptionThisCycle')),
        'park_categories': categories(eu.get('parkingConsumptionThisCycle')),
        'source_updated_at': upd_iso,
    }


# ── a whole run ───────────────────────────────────────────────────────
def list_cars(rep: Report) -> list:
    """Cars of the signed-in account: ``[{"key", "type", "vin_tail"}]``.

    Raises :class:`SessionExpired` when the list is empty — the report
    answers an expired session with an empty list as often as with a code."""
    cars = rep.vehicles_all()
    if not cars:
        raise SessionExpired({})
    out = []
    for c in cars:
        vin = str(c.get('vin') or '')
        if vin:
            out.append({'key': vehicle_key(vin),
                        'type': str(c.get('vehicleTypeName') or '')[:40],
                        'vin_tail': vin[-4:], '_vin': vin})
    return out


def pick_vehicle(rep: Report, key: str | None = None,
                 want_type: str | None = None) -> tuple[str, dict]:
    cars = list_cars(rep)
    chosen = None
    if key:
        chosen = next((c for c in cars if c['key'] == key), None)
        if chosen is None:
            raise ReportError('car no longer in this account')
    elif want_type:
        chosen = next((c for c in cars if c['type'] == want_type), None)
    chosen = chosen or (cars[0] if cars else None)
    if not chosen:
        raise ReportError('vehicle list without VIN')
    vin = chosen['_vin']
    info = rep.vehicle(vin)
    if not info:
        raise ReportError('vehicle not in the report list')
    if info.get('supported') is False:
        raise ReportError('report not supported for this vehicle')
    return vin, info


def fetch(rep: Report, known_days, *, key: str | None = None,
          want_type: str | None = None, everything: bool = False,
          pause_s: float = PAUSE_S):
    """Read the day list and the details of new and recent days.

    Returns ``(info, preview, days)``; ``days`` are dicts in the import
    format of ``services.energy_days``."""
    vin, info = pick_vehicle(rep, key, want_type)
    valid_end = info.get('validEndTime') or int(time.time() * 1000)
    preview = rep.day_list(vin, valid_end)
    preview = [p for p in preview if isinstance(p, dict) and p.get('date')]
    preview.sort(key=lambda p: p['date'])
    known = set(known_days or [])
    recent = {p['date'] for p in preview[-REFETCH_DAYS:]}
    days = []
    for p in preview:
        if not everything and p['date'] in known and p['date'] not in recent:
            continue
        if days and pause_s:
            time.sleep(pause_s)
        detail = rep.day_detail(vin, p['date'])
        days.append(to_day(p, detail))
    return info, preview, days


def run(doc: dict, known_days, *, key=None, want_type=None, everything=False,
        tz='Europe/Berlin', opener_factory=None, pause_s: float = PAUSE_S):
    """One complete, read-only run with one silent renewal on expiry.

    Returns ``(session, new_doc, info, preview, days, detail, calls)``:
    ``session`` is ``ok``, ``expired`` or ``error``, ``new_doc`` carries the
    cookies the server refreshed on the way (store it back, even on failure),
    ``detail`` a short reason for ``error`` and ``calls`` the request count."""
    jar = jar_from_doc(doc)
    opener = opener_factory(jar) if opener_factory else None
    rep = Report(doc, jar, tz, opener=opener)
    session, info, preview, days, detail = 'ok', {}, [], [], ''
    try:
        try:
            info, preview, days = fetch(rep, known_days, key=key, want_type=want_type,
                                        everything=everything, pause_s=pause_s)
        except SessionExpired as exc:
            if not rep.renew(exc.args[0] if exc.args else {}):
                raise
            info, preview, days = fetch(rep, known_days, key=key, want_type=want_type,
                                        everything=everything, pause_s=pause_s)
    except SessionExpired:
        session = 'expired'
    except ReportError as exc:
        session, detail = 'error', str(exc)[:160]
    return session, doc_with_jar(doc, jar), info, preview, days, detail, rep.calls


def check_session(doc: dict, opener_factory=None) -> list:
    """Cars visible with this session (without VIN), or SessionExpired."""
    jar = jar_from_doc(doc)
    rep = Report(doc, jar, opener=opener_factory(jar) if opener_factory else None)
    return [{k: v for k, v in c.items() if not k.startswith('_')} for c in list_cars(rep)]
