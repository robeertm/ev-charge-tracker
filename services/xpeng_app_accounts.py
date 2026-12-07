# -*- coding: utf-8 -*-
"""XPENG app sessions for live values — stored sealed, one per tracker car.

A session (``xpeng-app-session/1``, see :mod:`services.xpeng_app_api`) is the
sign-in of the driver's *second* XPENG account (XPENG allows one active app
session per account, so the driver's own phone keeps the main account). It is
sealed with :mod:`services.session_vault` into a ``VendorAccount`` row with
``source = 'xpeng_app'``; the car's credential field holds only a random
handle (``xpa-…``) that points at that row. No token in the database in
plain, none in a log, none in an export.

When XPENG ends the session for good (signed in elsewhere, or retired), the
account is marked ``expired`` **once** — ``expired_since`` is set the first
time and left alone afterwards — and the XPENG settings card shows "please
sign in again" with a button to the assistant. No repeated alarm.

Today a session arrives by import (``python3 -m services.xpeng_app_accounts``):

* ``import-xpengtoolkit`` — a tar on stdin with ``xpeng_tokens.json``,
  ``xpeng_tenant.json`` and optionally ``device_id.txt`` (the files the
  open-source xpengtoolkit onboarding writes), or
* ``import-ha`` — Home Assistant's ``core.config_entries`` on stdin; the entry
  of the xpengtoolkit integration is read (nothing in Home Assistant changes).

**Only one client may use a session.** Importing the session of a running
Home Assistant integration means *moving* it: stop that integration first, or
both fight over the same session and XPENG signs both out. The import says so
and needs ``--move`` to go ahead.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import re
import secrets
import sys
from datetime import datetime

log = logging.getLogger(__name__)

SOURCE = 'xpeng_app'
FORMAT = 'xpeng-app-session/1'
TOKEN_FILES = {'xpeng_tokens.json': 'tokens', 'xpeng_tenant.json': 'tenant',
               'device_id.txt': 'device_id'}


class BadSession(ValueError):
    """``str(exc)`` is a short word for the UI."""


# ── documents ─────────────────────────────────────────────────────────
def _obj(text_or_obj, word):
    if isinstance(text_or_obj, dict):
        return text_or_obj
    text = str(text_or_obj or '').strip()
    at = text.find('{')
    if at < 0:
        raise BadSession(word)
    try:
        val = json.loads(text[at:])
    except ValueError:
        raise BadSession(word) from None
    if not isinstance(val, dict):
        raise BadSession(word)
    return val


def _tokens(raw) -> dict:
    raw = _obj(raw, 'bad_tokens')
    inner = raw
    for field in ('json', 'jsonText'):
        cand = raw.get(field)
        if isinstance(cand, dict):
            inner = cand
            break
        if isinstance(cand, str) and '{' in cand:
            inner = _obj(cand, 'bad_tokens')
            break
    if not inner.get('accessToken') or not inner.get('refreshToken'):
        raise BadSession('bad_tokens')
    return inner


def _vin(tokens: dict, *more) -> str:
    cands = [tokens.get('vin'), tokens.get('VIN'), *more]
    for f in ('vehicle', 'vehicleInfo', 'data'):
        n = tokens.get(f)
        if isinstance(n, dict):
            cands += [n.get('vin'), n.get('VIN')]
    for c in cands:
        v = str(c or '').strip().upper()
        if len(v) == 17 and v.isascii() and v.isalnum():
            return v
    return ''


def _tenant(raw, device_id: str) -> dict:
    from services import xpeng_app_api
    raw = _obj(raw, 'bad_tenant')
    keys = raw.get('keys')
    if not (isinstance(keys, dict) and keys) and raw.get('secreteKey') and device_id:
        try:
            pool = xpeng_app_api.keys_from_secret(str(raw['secreteKey']), device_id)
        except ValueError:
            raise BadSession('bad_tenant') from None
        keys = {str(i): base64.b64encode(k).decode('ascii') for i, k in pool.items()}
    if not isinstance(keys, dict) or len(keys) != 10:
        raise BadSession('bad_tenant')
    out = {}
    for k, v in keys.items():
        try:
            if base64.b64encode(base64.b64decode(str(v), validate=True)).decode('ascii') != str(v).strip():
                raise ValueError
            out[str(int(k))] = str(v).strip()
        except (ValueError, TypeError):
            raise BadSession('bad_tenant') from None
    tee = str(raw.get('teeId') or '')
    if not re.fullmatch(r'[\x21-\x7e]{1,64}', tee):
        raise BadSession('bad_tenant')
    return {'teeId': tee, 'version': int(raw.get('version') or 2), 'keys': out}


def clean(doc: dict) -> dict:
    """Validate and normalise a session document."""
    if not isinstance(doc, dict):
        raise BadSession('bad_format')
    dev = str(doc.get('device_id') or '').strip().lower()
    if not re.fullmatch(r'[0-9a-f]{32}', dev):
        raise BadSession('bad_device_id')
    uid = str(doc.get('uid') or '').strip()
    if not re.fullmatch(r'[0-9A-Za-z_-]{1,40}', uid):
        raise BadSession('bad_uid')
    if not doc.get('access_token') or not doc.get('refresh_token'):
        raise BadSession('bad_tokens')
    tenant = _tenant(doc.get('tenant') or {}, dev)
    vin = str(doc.get('vin') or '').strip().upper()
    if vin and not (len(vin) == 17 and vin.isalnum()):
        raise BadSession('bad_vin')
    return {'format': FORMAT, 'uid': uid, 'device_id': dev, 'tenant': tenant,
            'access_token': str(doc['access_token']), 'refresh_token': str(doc['refresh_token']),
            'vin': vin or None,
            'vehicle_type_code': (str(doc.get('vehicle_type_code') or '')[:64] or None),
            'refreshed_at': doc.get('refreshed_at')}


def from_xpengtoolkit(files: dict, *, device_id: str | None = None) -> dict:
    """A session from xpengtoolkit's token + tenant files."""
    tokens = _tokens(files.get('tokens') or '')
    tenant_raw = _obj(files.get('tenant') or '', 'bad_tenant')
    dev = (device_id or str(files.get('device_id') or '').strip()
           or str(tenant_raw.get('deviceId') or '').strip())
    t_dev = str(tenant_raw.get('deviceId') or '').strip()
    if t_dev and dev and t_dev.lower() != dev.lower():
        # A tenant only works under the device id it was fetched with.
        raise BadSession('device_mismatch')
    return clean({'uid': tokens.get('uid'), 'device_id': dev, 'tenant': tenant_raw,
                  'access_token': tokens.get('accessToken'),
                  'refresh_token': tokens.get('refreshToken'),
                  'vin': _vin(tokens)})


def from_ha_config_entries(text: str) -> list[dict]:
    """Sessions of every xpengtoolkit entry in HA's ``core.config_entries``."""
    doc = _obj(text, 'bad_config_entries')
    entries = ((doc.get('data') or {}).get('entries') or []) if 'data' in doc else doc.get('entries') or []
    out = []
    for e in entries:
        if not isinstance(e, dict) or e.get('domain') != 'xpeng':
            continue
        data, opts = e.get('data') or {}, e.get('options') or {}
        try:
            tokens = _tokens(data.get('login_tokens') or '')
            tenant_raw = _obj(data.get('tenant_data') or '', 'bad_tenant')
            dev = (str(opts.get('configured_device_id') or '').strip()
                   or str(tenant_raw.get('deviceId') or '').strip())
            out.append(clean({'uid': tokens.get('uid'), 'device_id': dev, 'tenant': tenant_raw,
                              'access_token': tokens.get('accessToken'),
                              'refresh_token': tokens.get('refreshToken'),
                              'vin': _vin(tokens, data.get('vin'))}))
        except BadSession as exc:
            log.info('xpeng app import: entry skipped (%s)', exc)
    return out


# ── storage ───────────────────────────────────────────────────────────
def _new_handle() -> str:
    return 'xpa-' + secrets.token_hex(6)


def save(vehicle_id: int, doc: dict, *, use_for_car: bool = False):
    """Seal and store a session for a tracker car.

    ``use_for_car`` switches the car to the live access (brand
    ``xpeng_app``); without it the car keeps its current source — the
    session waits until the owner switches (a way back stays open: the
    previous brand and user name are remembered on the account).
    """
    from models.database import Vehicle, VendorAccount, db
    from services import session_vault
    v = db.session.get(Vehicle, int(vehicle_id))
    if v is None:
        raise BadSession('unknown_vehicle')
    clean_doc = clean(doc)
    acc = VendorAccount.query.filter_by(vehicle_id=v.id, source=SOURCE).first()
    now = datetime.now()
    if acc is None:
        acc = VendorAccount(vehicle_id=v.id, source=SOURCE, created_at=now,
                            report_vehicle_key=_new_handle())
        db.session.add(acc)
    acc.session_enc = session_vault.seal(json.dumps(clean_doc, separators=(',', ':')))
    acc.enabled = True
    acc.last_session = 'new'
    acc.last_detail = None
    acc.expired_since = None
    acc.updated_at = now
    acc.report_vehicle_type = clean_doc.get('vehicle_type_code')
    acc.report_vin_tail = (clean_doc.get('vin') or '')[-4:] or None
    if use_for_car:
        switch_car(v, acc)
    db.session.commit()
    try:
        # A fresh sign-in ends any pause a refused one started.
        from services.vehicle import login_state
        login_state.lift_pause(v.id)
    except Exception:  # noqa: BLE001
        pass
    return acc


def switch_car(v, acc) -> None:
    """Point the car at the live access, remembering the way back.

    The previous source is kept in ``known_days`` — for the report rows that
    column lists fetched days, a live-access row has no days, and a brand
    name is no secret.
    """
    if (v.api_brand or '') != SOURCE:
        acc.known_days = json.dumps({'previous': {'brand': v.api_brand or '',
                                                'username': v.api_username or ''}})
    v.api_brand = SOURCE
    v.api_username = acc.report_vehicle_key


def switch_back(vehicle_id: int) -> bool:
    """Undo :func:`switch_car`: the car returns to the source it had before."""
    from models.database import Vehicle, VendorAccount, db
    v = db.session.get(Vehicle, int(vehicle_id))
    acc = VendorAccount.query.filter_by(vehicle_id=int(vehicle_id), source=SOURCE).first()
    if v is None or acc is None or (v.api_brand or '') != SOURCE:
        return False
    try:
        prev = (json.loads(acc.known_days or '{}') or {}).get('previous') or {}
    except ValueError:
        prev = {}
    if not prev.get('brand'):
        return False
    v.api_brand, v.api_username = prev['brand'], prev.get('username') or ''
    db.session.commit()
    return True


def by_handle(handle: str):
    from models.database import VendorAccount
    handle = (handle or '').strip()
    if not handle.startswith('xpa-'):
        return None
    return VendorAccount.query.filter_by(source=SOURCE, report_vehicle_key=handle).first()


def load(acc) -> dict:
    from services import session_vault
    if acc is None or not acc.session_enc:
        raise BadSession('no_session')
    try:
        return clean(json.loads(session_vault.open_(acc.session_enc)))
    except (session_vault.VaultError, ValueError):
        raise BadSession('unreadable') from None


def store_tokens(acc_id: int, session: dict) -> None:
    """Write a refreshed sign-in back (called after every refresh)."""
    from models.database import VendorAccount, db
    from services import session_vault
    acc = db.session.get(VendorAccount, int(acc_id))
    if acc is None:
        return
    acc.session_enc = session_vault.seal(json.dumps(clean(session), separators=(',', ':')))
    acc.updated_at = datetime.now()
    db.session.commit()


def mark(acc_id: int, state: str, detail: str | None = None) -> bool:
    """Record ``ok`` / ``expired`` / ``error``. Returns True when the state
    changed — the caller tells the owner only then, once."""
    from models.database import VendorAccount, db
    acc = db.session.get(VendorAccount, int(acc_id))
    if acc is None:
        return False
    now = datetime.now()
    changed = (acc.last_session or 'new') != state
    acc.last_session = state
    acc.last_detail = (detail or None) and str(detail)[:200]
    acc.last_run_at = now
    if state == 'ok':
        acc.last_ok_at = now
        acc.expired_since = None
    elif state == 'expired' and acc.expired_since is None:
        acc.expired_since = now
    acc.updated_at = now
    db.session.commit()
    return changed


def remove(vehicle_id: int) -> bool:
    from models.database import VendorAccount, db
    from services import xpeng_app_live
    acc = VendorAccount.query.filter_by(vehicle_id=int(vehicle_id), source=SOURCE).first()
    if acc is None:
        return False
    switch_back(int(vehicle_id))
    xpeng_app_live.drop_feed(acc.report_vehicle_key or '')
    db.session.delete(acc)
    db.session.commit()
    return True


def accounts() -> list[dict]:
    """For the pages: state per car, no session, no VIN."""
    from models.database import Vehicle, VendorAccount, db
    from services import xpeng_app_live
    out = []
    for acc in VendorAccount.query.filter_by(source=SOURCE).order_by(VendorAccount.id).all():
        v = db.session.get(Vehicle, acc.vehicle_id)
        feed = xpeng_app_live.get_feed(acc.report_vehicle_key or '')
        out.append({
            'vehicle_id': acc.vehicle_id,
            'vehicle_name': (v.name if v and v.name else None),
            'car_type': acc.report_vehicle_type,
            'vin_tail': acc.report_vin_tail,
            'in_use': bool(v and (v.api_brand or '') == SOURCE),
            'session': acc.last_session or 'new',
            'last_ok_at': acc.last_ok_at,
            'expired_since': acc.expired_since,
            'live': bool(feed and feed.connected),
        })
    return out


# ── command line ──────────────────────────────────────────────────────
def _read_tar(stream) -> dict:
    from services.xpeng_app_profile import read_tar
    return read_tar(stream, TOKEN_FILES)


MOVE_NOTE = ('Only one client can use an XPENG session. Stop the Home Assistant '
             'integration (or whatever else uses this session) first, then run '
             'this again with --move.')


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog='python3 -m services.xpeng_app_accounts',
                                 description='XPENG live access sessions of this install.')
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name in ('import-xpengtoolkit', 'import-ha'):
        p = sub.add_parser(name)
        p.add_argument('--vehicle-id', type=int, required=True)
        p.add_argument('--move', action='store_true',
                       help='confirm the other client using this session is stopped')
        p.add_argument('--use-for-car', action='store_true',
                       help='switch the car to the live access now')
        p.add_argument('--vin', help='with import-ha: which entry, if there are several')
    sub.add_parser('list')
    p = sub.add_parser('switch-back')
    p.add_argument('--vehicle-id', type=int, required=True)
    p = sub.add_parser('remove')
    p.add_argument('--vehicle-id', type=int, required=True)
    args = ap.parse_args(argv)

    from app import app as flask_app
    with flask_app.app_context():
        if args.cmd == 'list':
            print(json.dumps(accounts(), default=str))
            return 0
        if args.cmd == 'switch-back':
            print(json.dumps({'ok': switch_back(args.vehicle_id)}))
            return 0
        if args.cmd == 'remove':
            print(json.dumps({'removed': remove(args.vehicle_id)}))
            return 0
        if not args.move:
            print(json.dumps({'ok': False, 'error': 'move_not_confirmed', 'note': MOVE_NOTE}))
            return 3
        try:
            raw = sys.stdin.buffer.read(8_000_001)
            if args.cmd == 'import-xpengtoolkit':
                doc = from_xpengtoolkit(_read_tar(io.BytesIO(raw)))
            else:
                docs = from_ha_config_entries(raw.decode('utf-8'))
                if args.vin:
                    docs = [d for d in docs if (d.get('vin') or '') == args.vin.upper()]
                if len(docs) != 1:
                    raise BadSession('no_entry' if not docs else 'several_entries')
                doc = docs[0]
            acc = save(args.vehicle_id, doc, use_for_car=args.use_for_car)
        except (BadSession, UnicodeDecodeError) as exc:
            print(json.dumps({'ok': False, 'error': str(exc) or type(exc).__name__}))
            return 2
        print(json.dumps({'ok': True, 'vehicle_id': acc.vehicle_id,
                          'in_use': args.use_for_car, 'vin_tail': acc.report_vin_tail}))
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
