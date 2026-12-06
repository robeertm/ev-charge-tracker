#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch the daily energy report of an XPENG car and hand it to the tracker.

The XPENG app shows "energy consumption data" (per day: km, kWh/100 km, total
kWh, driving vs. parked energy, recovered energy, average speed, average
outside temperature). That page is a web page of the vendor's own car-owner
service, read with the owner's *web* session (cookies from a normal browser
sign-in). This tool reads that page's JSON endpoints, read-only, and posts
the per-day figures to the tracker's import endpoint
(``POST /api/energy-days/import``, own bearer token).

It is meant to run OUTSIDE the tracker container, on a machine that holds the
web session — the cookies never go into the tracker or its database.

    xpeng_energy_fetch.py --cookies FILE --token-file FILE --tracker URL \
        --vehicle-id 2 [--state FILE] [--probe]

``--probe`` only reads and prints a summary (no VIN, no cookie, no address),
nothing is posted and no state is written.

Session file (``xpeng-web-cookies/1``)::

    {"format": "xpeng-web-cookies/1", "device_id": "...",
     "cookies": [{"name", "value", "domain", "path", "expires", ...}, ...]}

Cookies the server refreshes on the way are written back to the same file
(atomically, mode 0600). When the report session has expired the tool tries
one silent renewal through the sign-in service with the stored sign-in
cookies; if that fails too it reports ``session: expired`` to the tracker and
(once per episode) runs ``--notify-cmd``.

Standard library only. Never logs cookie values, the VIN or positions.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

FORMAT = 'xpeng-web-cookies/1'
WEB_BASE = 'https://iot-web-eur.xpeng.com'
APP_ID = 'xp_car_owner_service_oversea'
API = WEB_BASE + '/api/energy'
REPORT_PAGE = WEB_BASE + '/car-service/energy_report'
CODE_OK = 200
CODE_SESSION_INVALID = 12150008
CODE_RELOAD = 12051102
#: Days at the end of the list that are always fetched again: the vendor's
#: cloud receives late uploads from the car and corrects the last days.
REFETCH_DAYS = 3
#: Pause between two detail calls (seconds) — a person scrolling the list.
PAUSE_S = 1.5
USER_AGENT = ('Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36')

CATEGORY_KEYS = ('__evSys', '__hvac', '__seatHeat', '__seatVentilator',
                 '__wirelessCharging', '__winWiper', '__sentryMode',
                 '__battRecharging', '__discharging', '__others')


class SessionExpired(Exception):
    """The web session is not (or no longer) accepted."""


class ReportError(Exception):
    """The report answered with something we cannot use."""


def log(msg: str) -> None:
    stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f'{stamp} {msg}', file=sys.stderr, flush=True)


# ── cookie file ───────────────────────────────────────────────────────
def load_session(path: str):
    with open(path, encoding='utf-8') as fh:
        doc = json.load(fh)
    if doc.get('format') != FORMAT:
        raise SystemExit(f'error: {path} is not {FORMAT}')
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
    return doc, jar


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


def save_session(path: str, doc: dict, jar) -> None:
    doc = dict(doc)
    doc['cookies'] = jar_to_list(jar)
    doc['aktualisiert'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix='.cookies-', suffix='.tmp')
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(doc, fh, indent=1)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def cookie_value(jar, name: str) -> str:
    for c in jar:
        if c.name == name and 'iot-web' in (c.domain or ''):
            return c.value
    for c in jar:
        if c.name == name:
            return c.value
    return ''


# ── report client ─────────────────────────────────────────────────────
class Report:
    def __init__(self, doc: dict, jar, tz: str):
        self.doc, self.jar, self.tz = doc, jar, tz
        self.opener = urllib.request.build_opener(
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

    def post(self, path: str, body: dict, page: str) -> dict:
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
                payload = json.loads(resp.read() or b'{}')
        except urllib.error.HTTPError as exc:
            raise ReportError(f'HTTP {exc.code} from {path}') from None
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise ReportError(f'{type(exc).__name__} from {path}') from None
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
        if not auth or not auth.startswith('https://'):
            return False
        req = urllib.request.Request(auth, headers={'User-Agent': USER_AGENT})
        try:
            with self.opener.open(req, timeout=30) as resp:
                final = resp.geturl()
        except (urllib.error.URLError, TimeoutError):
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


# ── state ─────────────────────────────────────────────────────────────
def load_state(path: str | None) -> dict:
    if not path:
        return {}
    try:
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_state(path: str | None, state: dict) -> None:
    if not path:
        return
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(state, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)


# ── tracker ───────────────────────────────────────────────────────────
def post_tracker(url: str, token: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url.rstrip('/') + '/api/energy-days/import',
        data=json.dumps(payload).encode(),
        headers={'Authorization': f'Bearer {token}',
                 'Content-Type': 'application/json'},
        method='POST')
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read() or b'{}')
    except urllib.error.HTTPError as exc:
        raise SystemExit(f'error: tracker answered HTTP {exc.code}') from None
    except urllib.error.URLError as exc:
        raise SystemExit(f'error: tracker not reachable ({type(exc).__name__})') from None


def notify(cmd: str | None, title: str, text: str) -> None:
    if not cmd:
        return
    try:
        subprocess.run([*cmd.split(), '--titel', title, '--text', text],
                       timeout=60, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        log(f'notify failed: {type(exc).__name__}')


# ── main ──────────────────────────────────────────────────────────────
def pick_vehicle(rep: Report, want_type: str | None) -> tuple[str, dict]:
    cars = rep.vehicles_all()
    if not cars:
        raise SessionExpired({})
    if want_type:
        cars = [c for c in cars if (c.get('vehicleTypeName') or '') == want_type] or cars
    vin = cars[0].get('vin') or ''
    if not vin:
        raise ReportError('vehicle list without VIN')
    info = rep.vehicle(vin)
    if not info:
        raise ReportError('vehicle not in the report list')
    if info.get('supported') is False:
        raise ReportError('report not supported for this vehicle')
    return vin, info


def fetch(rep: Report, state: dict, want_type: str | None, everything: bool):
    vin, info = pick_vehicle(rep, want_type)
    valid_end = info.get('validEndTime') or int(time.time() * 1000)
    preview = rep.day_list(vin, valid_end)
    preview = [p for p in preview if isinstance(p, dict) and p.get('date')]
    preview.sort(key=lambda p: p['date'])
    known = set(state.get('known_days') or [])
    recent = {p['date'] for p in preview[-REFETCH_DAYS:]}
    days = []
    for p in preview:
        if not everything and p['date'] in known and p['date'] not in recent:
            continue
        if days:
            time.sleep(PAUSE_S)
        detail = rep.day_detail(vin, p['date'])
        days.append(to_day(p, detail))
    return info, preview, days


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--cookies', required=True)
    ap.add_argument('--state')
    ap.add_argument('--tracker', default=os.environ.get('EV_TRACKER_URL'))
    ap.add_argument('--token-file')
    ap.add_argument('--vehicle-id', type=int)
    ap.add_argument('--vehicle-type', help="report vehicleTypeName to pick, if several")
    ap.add_argument('--tz', default='Europe/Berlin')
    ap.add_argument('--all', action='store_true', help='fetch every listed day again')
    ap.add_argument('--probe', action='store_true', help='read only, print a summary')
    ap.add_argument('--notify-cmd', default=os.environ.get('XPENG_NOTIFY_CMD'))
    a = ap.parse_args(argv)

    doc, jar = load_session(a.cookies)
    rep = Report(doc, jar, a.tz)
    state = {} if a.probe else load_state(a.state)
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    session = 'ok'
    info, preview, days = {}, [], []
    try:
        try:
            info, preview, days = fetch(rep, state, a.vehicle_type, a.all or a.probe)
        except SessionExpired as exc:
            log('report session not accepted, trying one silent renewal')
            if not rep.renew(exc.args[0] if exc.args else {}):
                raise
            info, preview, days = fetch(rep, state, a.vehicle_type, a.all or a.probe)
    except SessionExpired:
        session = 'expired'
    except ReportError as exc:
        log(f'report error: {exc}')
        session = 'error'
    finally:
        if not a.probe:
            try:
                save_session(a.cookies, doc, jar)
            except OSError as exc:
                log(f'could not write cookies back: {type(exc).__name__}')

    log(f'session={session} calls={rep.calls} listed={len(preview)} fetched={len(days)}')
    if a.probe:
        print(json.dumps({
            'session': session,
            'listed_days': [p.get('date') for p in preview],
            'valid_from': info.get('validStartTime'),
            'days': days,
        }, ensure_ascii=False, indent=1))
        return 0 if session == 'ok' else 3

    if not (a.tracker and a.token_file and a.vehicle_id):
        raise SystemExit('error: --tracker, --token-file and --vehicle-id are required')
    with open(a.token_file, encoding='utf-8') as fh:
        token = fh.read().strip()
    res = post_tracker(a.tracker, token, {
        'source': 'xpeng_web', 'vehicle_id': a.vehicle_id,
        'session': session, 'checked_at': now, 'days': days,
    })
    log(f"tracker: inserted={res.get('inserted')} updated={res.get('updated')} "
        f"unchanged={res.get('unchanged')}")

    if session == 'ok':
        known = set(state.get('known_days') or []) | {d['day'] for d in days if d.get('day')}
        state.update(known_days=sorted(known)[-400:], last_ok=now,
                     expired_since=None, reported=False)
    else:
        if not state.get('expired_since'):
            state['expired_since'] = now
        if session == 'expired' and not state.get('reported'):
            notify(a.notify_cmd, 'XPENG-Energiebericht: Anmeldung abgelaufen',
                   'Die Web-Anmeldung für den XPENG-Energiebericht ist abgelaufen. '
                   'Die Tageswerte im EV-Tracker bleiben stehen, bis sich Robert '
                   'einmal neu anmeldet (Mac-Werkzeug für den Web-Bericht).')
            state['reported'] = True
    state['last_run'] = now
    state['last_session'] = session
    save_state(a.state, state)
    return 0 if session == 'ok' else 3


if __name__ == '__main__':
    sys.exit(main())
