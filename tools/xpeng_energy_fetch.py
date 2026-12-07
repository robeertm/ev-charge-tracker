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

Since v3.0.220 the tracker can hold the session itself and fetch on its own
(Settings → "Add XPENG"); this helper stays as the path for installs that
keep the session outside. The report client lives in ``services/xpeng_web.py``
— install both files side by side (or run from a checkout).

Standard library only. Never logs cookie values, the VIN or positions.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
try:  # flat install: xpeng_web.py next to this file
    sys.path.insert(0, _HERE)
    import xpeng_web  # type: ignore
except ImportError:  # checkout: tools/ next to services/
    sys.path[0] = os.path.dirname(_HERE)
    from services import xpeng_web  # type: ignore

FORMAT = xpeng_web.FORMAT
APP_ID = xpeng_web.APP_ID
SessionExpired = xpeng_web.SessionExpired
ReportError = xpeng_web.ReportError
Report = xpeng_web.Report
to_day = xpeng_web.to_day
num = xpeng_web.num
categories = xpeng_web.categories
cookie_value = xpeng_web.cookie_value
jar_to_list = xpeng_web.jar_to_list
CATEGORY_KEYS = xpeng_web.CATEGORY_KEYS
REFETCH_DAYS = xpeng_web.REFETCH_DAYS


def log(msg: str) -> None:
    stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f'{stamp} {msg}', file=sys.stderr, flush=True)


# ── cookie file ───────────────────────────────────────────────────────
def load_session(path: str):
    with open(path, encoding='utf-8') as fh:
        doc = json.load(fh)
    if doc.get('format') != FORMAT:
        raise SystemExit(f'error: {path} is not {FORMAT}')
    return doc, xpeng_web.jar_from_doc(doc)


def save_session(path: str, doc: dict, jar=None) -> None:
    if jar is not None:
        doc = xpeng_web.doc_with_jar(doc, jar)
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

    doc, _jar = load_session(a.cookies)
    state = {} if a.probe else load_state(a.state)
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    session, new_doc, info, preview, days, detail, calls = xpeng_web.run(
        doc, state.get('known_days') or [], want_type=a.vehicle_type,
        everything=a.all or a.probe, tz=a.tz)
    if detail:
        log(f'report error: {detail}')
    if not a.probe:
        try:
            save_session(a.cookies, new_doc)
        except OSError as exc:
            log(f'could not write cookies back: {type(exc).__name__}')

    log(f'session={session} calls={calls} listed={len(preview)} fetched={len(days)}')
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
