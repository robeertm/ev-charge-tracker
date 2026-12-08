# -*- coding: utf-8 -*-
"""The tracker reads the XPENG web energy report itself (v3.0.221).

Until v3.0.218 a helper outside the container held the web session and
posted the days to ``/api/energy-days/import``. Now the session can live in
the tracker (sealed, see ``services.session_vault``) and a loop in the app
fetches twice a day — new days plus the last three, which the vendor
corrects when the car uploads late — and stores them through the same
``energy_days.apply_import`` the import endpoint uses, so both paths write
identical rows.

When the session has expired the run tries one silent renewal (the stored
sign-in cookie of the vendor's sign-in service). If that fails too the
account says "expired": the energy page and the account card show "please
sign in again" with a button to the assistant. Nothing else — no repeated
alarm; the loop keeps trying quietly at the normal times.

Only reads. Nothing here sends anything to the car.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta

from services import xpeng_web

logger = logging.getLogger(__name__)

SOURCE = 'xpeng_web'
#: Local times of the daily runs (hour, minute); each account is shifted
#: by up to ±10 minutes so several installs do not knock at the same second.
#: v3.0.225: the vendor's day ends at midnight China time (17:00 here in
#: winter, 18:00 in summer) and is written in China's early morning —
#: observed 20:40–22:20 local. 21:40 catches most days, 23:20 the late
#: ones the same evening (a local day is complete only with the next
#: vendor day), 07:40 anything the car uploaded during the night.
SLOTS = ((7, 40), (21, 40), (23, 20))
JITTER_MIN = 10
TICK_S = 60
#: A requested run (new sign-in, button) waits this long at most.
REQUEST_GRACE = timedelta(seconds=5)

_run_lock = threading.Lock()
_loop_started = False
#: Tests replace this with a factory returning a fake opener for a jar.
OPENER_FACTORY = None


def _jitter(acc_id: int) -> int:
    return ((acc_id or 0) * 7) % (2 * JITTER_MIN + 1) - JITTER_MIN


def last_slot(acc_id: int, now: datetime) -> datetime:
    """The most recent scheduled time at or before ``now`` for this account."""
    shift = timedelta(minutes=_jitter(acc_id))
    cands = []
    for back in (0, 1):
        d = (now - timedelta(days=back)).date()
        for h, m in SLOTS:
            t = datetime(d.year, d.month, d.day, h, m) + shift
            if t <= now:
                cands.append(t)
    return max(cands)


def is_due(acc, now: datetime | None = None) -> bool:
    now = now or datetime.now()
    if not acc.enabled or not acc.session_enc:
        return False
    if acc.run_requested_at is not None and now - acc.run_requested_at >= REQUEST_GRACE:
        return True
    if acc.last_run_at is None:
        return True
    return acc.last_run_at < last_slot(acc.id, now)


# ── storing a session ─────────────────────────────────────────────────
def save_session(vehicle_id: int, doc: dict, car: dict | None = None):
    """Seal and store a session for a tracker vehicle; a run follows soon.

    ``doc`` is checked by ``xpeng_web.clean_doc`` (raises ``BadSession``);
    ``car`` is an entry of ``xpeng_web.check_session`` when the account has
    several cars and one was picked."""
    from models.database import Vehicle, VendorAccount, db
    from services import session_vault
    if db.session.get(Vehicle, int(vehicle_id)) is None:
        raise xpeng_web.BadSession('unknown_vehicle')
    clean = xpeng_web.clean_doc(doc)
    sealed = session_vault.seal(json.dumps(clean))
    acc = VendorAccount.query.filter_by(vehicle_id=int(vehicle_id), source=SOURCE).first()
    now = datetime.now()
    if acc is None:
        acc = VendorAccount(vehicle_id=int(vehicle_id), source=SOURCE, created_at=now)
        db.session.add(acc)
    acc.session_enc = sealed
    acc.enabled = True
    acc.last_session = 'new'
    acc.last_detail = None
    acc.expired_since = None
    acc.run_requested_at = now - REQUEST_GRACE
    acc.updated_at = now
    if car:
        acc.report_vehicle_key = str(car.get('key') or '')[:32] or None
        acc.report_vehicle_type = str(car.get('type') or '')[:64] or None
        acc.report_vin_tail = str(car.get('vin_tail') or '')[:8] or None
    db.session.commit()
    return acc


def remove(vehicle_id: int) -> bool:
    from models.database import VendorAccount, db
    acc = VendorAccount.query.filter_by(vehicle_id=int(vehicle_id), source=SOURCE).first()
    if acc is None:
        return False
    db.session.delete(acc)
    db.session.commit()
    return True


def request_run(vehicle_id: int) -> bool:
    from models.database import VendorAccount, db
    acc = VendorAccount.query.filter_by(vehicle_id=int(vehicle_id), source=SOURCE).first()
    if acc is None or not acc.session_enc:
        return False
    acc.run_requested_at = datetime.now() - REQUEST_GRACE
    db.session.commit()
    return True


# ── one run ───────────────────────────────────────────────────────────
def run_account(acc_id: int, *, everything: bool = False, pause_s: float | None = None) -> str:
    """Fetch one account now. Returns ``ok``, ``expired``, ``error`` or ``busy``."""
    if not _run_lock.acquire(blocking=False):
        return 'busy'
    try:
        return _run_account(acc_id, everything, pause_s)
    finally:
        _run_lock.release()


def _run_account(acc_id, everything, pause_s):
    from models.database import VendorAccount, db
    from services import energy_days, session_vault
    acc = db.session.get(VendorAccount, acc_id)
    if acc is None or not acc.session_enc:
        return 'error'
    now = datetime.now()
    acc.run_requested_at = None
    acc.last_run_at = now
    try:
        doc = json.loads(session_vault.open_(acc.session_enc))
    except (session_vault.VaultError, ValueError):
        # Key file gone or replaced (e.g. a restored backup from another
        # install): the session is unusable, which for the user is the same
        # as an expired one — sign in again.
        _mark(acc, 'expired', 'vault', now)
        db.session.commit()
        _report_state(acc.vehicle_id, 'expired')
        return 'expired'
    try:
        known = json.loads(acc.known_days or '[]')
    except ValueError:
        known = []
    session, new_doc, _info, preview, days, detail, calls = xpeng_web.run(
        doc, known, key=acc.report_vehicle_key or None,
        everything=everything or not known, opener_factory=OPENER_FACTORY,
        pause_s=xpeng_web.PAUSE_S if pause_s is None else pause_s)
    # Cookies the server refreshed are kept even when the run failed later:
    # the newest cookies are the ones with the best chance next time.
    try:
        acc.session_enc = session_vault.seal(json.dumps(new_doc))
    except Exception:  # noqa: BLE001 — keep the old sealed copy
        logger.warning('xpeng report: could not seal the refreshed session')
    _mark(acc, session, detail, now)
    if session == 'ok':
        merged = sorted(set(known) | {d['day'] for d in days if d.get('day')})[-400:]
        acc.known_days = json.dumps(merged)
    db.session.commit()
    try:
        counts = energy_days.apply_import({'source': SOURCE, 'vehicle_id': acc.vehicle_id,
                                           'session': session, 'days': days})
    except energy_days.ImportError_ as exc:
        db.session.rollback()
        acc = db.session.get(VendorAccount, acc_id)
        _mark(acc, 'error', f'import {exc.code}', now)
        db.session.commit()
        logger.warning('xpeng report: vehicle=%s import refused (%s)', acc.vehicle_id, exc.code)
        return 'error'
    logger.info('xpeng report: vehicle=%s session=%s calls=%s listed=%s fetched=%s %s',
                acc.vehicle_id, session, calls, len(preview), len(days), counts)
    return session


def _mark(acc, session, detail, now):
    acc.last_session = session
    acc.last_detail = (detail or None) and str(detail)[:200]
    acc.updated_at = now
    if session == 'ok':
        acc.last_ok_at = now
        acc.expired_since = None
    elif session == 'expired' and acc.expired_since is None:
        acc.expired_since = now


def _report_state(vehicle_id, session):
    from services import energy_days
    try:
        energy_days.apply_import({'source': SOURCE, 'vehicle_id': vehicle_id,
                                  'session': session, 'days': []})
    except Exception:  # noqa: BLE001
        logger.debug('report state not written', exc_info=True)


# ── the loop ──────────────────────────────────────────────────────────
def tick(now: datetime | None = None) -> list:
    """Run every account that is due; returns ``[(vehicle_id, result)]``."""
    from models.database import VendorAccount
    now = now or datetime.now()
    out = []
    for acc in VendorAccount.query.filter_by(source=SOURCE, enabled=True).all():
        if is_due(acc, now):
            out.append((acc.vehicle_id, run_account(acc.id)))
    return out


def start_loop(app, first_delay_s: int = 120):
    """Background loop, started once per process. Sleeps when nothing is set up."""
    global _loop_started
    if _loop_started:
        return False
    _loop_started = True

    def _loop():
        time.sleep(first_delay_s)
        while True:
            try:
                with app.app_context():
                    tick()
            except Exception:  # noqa: BLE001
                logger.debug('xpeng report loop', exc_info=True)
            time.sleep(TICK_S)

    threading.Thread(target=_loop, daemon=True, name='xpeng-report-loop').start()
    return True


# ── for the pages ─────────────────────────────────────────────────────
def accounts():
    """All accounts as plain dicts for templates (no session, no VIN)."""
    from models.database import Vehicle, VendorAccount, db
    out = []
    for acc in VendorAccount.query.filter_by(source=SOURCE).order_by(VendorAccount.id).all():
        v = db.session.get(Vehicle, acc.vehicle_id)
        out.append({
            'vehicle_id': acc.vehicle_id,
            'vehicle_name': (v.name if v and v.name else None),
            'car_type': acc.report_vehicle_type,
            'vin_tail': acc.report_vin_tail,
            'session': acc.last_session or 'new',
            'detail': acc.last_detail,
            'last_run_at': acc.last_run_at,
            'last_ok_at': acc.last_ok_at,
            'expired_since': acc.expired_since,
            'enabled': bool(acc.enabled),
            'pending': acc.run_requested_at is not None,
        })
    return out


def account_for(vehicle_id) -> dict | None:
    if not isinstance(vehicle_id, int):
        return None
    return next((a for a in accounts() if a['vehicle_id'] == vehicle_id), None)
