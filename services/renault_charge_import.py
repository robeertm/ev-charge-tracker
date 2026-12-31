# -*- coding: utf-8 -*-
"""Files the charging sessions Renault / Dacia recorded into the tracker.

The connector asks Renault for the car's own charging log (``get_charges``)
when a sync tells it to (``prepare``), the sync hands the sessions over
afterwards (``collect``). Rules:

* **Asked rarely.** At most every ``ASK_EVERY_H`` hours per car; the first
  time ``FIRST_DAYS`` days back, afterwards ``NEXT_DAYS``. "Sync now" always
  asks. Not every model keeps such a log — then nothing changes and the
  tracker goes on finding charges from what it sees itself. That is why the
  connector does not claim ``records_own_charges``.
* **One session, one row.** A filed session carries
  ``renault-charge:<start>-<end>`` in its notes and its start is remembered
  apart from the row: a session the owner corrected stays corrected, one they
  deleted stays deleted.
* **The owner's entry wins.** A session that meets an entry somebody typed
  or confirmed, one with a wallbox reading or with an invoice, is left out —
  also every part of it, when Renault split one charge into several sessions.
  Only an open entry the app guessed itself takes Renault's figures.
* **New rows wait for review** — Renault knows neither price nor place.

The energy is the figure Renault reports, never recomputed from the SoC.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta

from services.leapmotor_mate_import import KWH_CAP_FACTOR, clock_text

logger = logging.getLogger(__name__)

MARK = 'renault-charge:'
MARK_RE = re.compile(r'renault-charge:(\d+)-(\d+)')
ASK_EVERY_H = 6
FIRST_DAYS = 90
NEXT_DAYS = 30
SEEN_MAX = 1000
TOL_S = 300                     # slack against an entry's rounded clock times
INSIDE_S = 15 * 60              # an absorbed guess may stick out this much


def _key(what, vehicle_id) -> str:
    return 'renault_charges_%s_%s' % (what, vehicle_id)


# ── when to ask ───────────────────────────────────────────────────────

def days_to_ask(vehicle_id, force=False):
    """How many days of the log to ask for now, or None: not yet."""
    from models.database import AppConfig
    if vehicle_id is None:
        return None
    if not force:
        try:
            asked = float(AppConfig.get(_key('asked', vehicle_id), '') or 0)
        except ValueError:
            asked = 0.0
        if 0 <= time.time() - asked < ASK_EVERY_H * 3600:
            return None
    return NEXT_DAYS if AppConfig.get(_key('ok', vehicle_id), '') else FIRST_DAYS


def mark_asked(vehicle_id, ok) -> None:
    from models.database import AppConfig
    now = str(int(time.time()))
    AppConfig.set(_key('asked', vehicle_id), now)
    if ok:
        AppConfig.set(_key('ok', vehicle_id), now)


def prepare(connector, vehicle_id, force=False) -> None:
    """Before ``get_status``: ask for the charging log with this read, when
    the car's source has one and it is time. Never raises."""
    if not getattr(connector, 'offers_charge_history', False):
        return
    try:
        connector.charge_days = days_to_ask(vehicle_id, force=force)
    except Exception as e:
        from models.database import db
        db.session.rollback()
        logger.warning('Renault charging log not asked for: %s', e)


def collect(connector, vehicle_id, battery_kwh=None, efficiency=None):
    """After the sync was stored: file what the read brought. Never raises.

    ``efficiency`` may be a function (only called when there is something to
    file). Returns the counts of ``import_sessions`` or None."""
    if (not getattr(connector, 'offers_charge_history', False)
            or not getattr(connector, 'charge_days', None)):
        return None
    from models.database import db
    try:
        sessions = getattr(connector, 'charge_sessions', None)
        mark_asked(vehicle_id, isinstance(sessions, list))
        if not sessions:
            return None
        return import_sessions(vehicle_id, sessions, battery_kwh,
                               efficiency() if callable(efficiency) else efficiency)
    except Exception as e:
        db.session.rollback()
        logger.warning('Renault charge import failed: %s', e)
        return None


# ── what is already there ─────────────────────────────────────────────

def is_renault_charge(c) -> bool:
    """A row filed from Renault's log (its kWh are not the app's guess)."""
    return MARK in (c.notes or '')


def _seen(vehicle_id) -> list:
    from models.database import AppConfig
    try:
        got = json.loads(AppConfig.get(_key('seen', vehicle_id), '') or '[]')
        return [int(x) for x in got] if isinstance(got, list) else []
    except (ValueError, TypeError):
        return []


def _window(c):
    """(start, end) of a row as epochs, or None when it has no clock time.

    A filed session's own marker is exact. A row that only knows whole hours
    covers them to the end, so a charge typed as "13 to 15" meets a session
    that ran 13:40–15:20."""
    m = MARK_RE.search(c.notes or '')
    if m:
        return int(m.group(1)), int(m.group(2))
    from services.charge_kind import charge_window
    start, end = charge_window(c)
    if start is None:
        return None
    if c.charge_end_hour is None or c.charge_end_min is None:
        end = max(end, end.replace(minute=59, second=59))
    return int(start.timestamp()), int(end.timestamp())


def _earliest(c, start) -> int:
    """The earliest moment the charge behind row ``c`` can have begun.

    An entry the app found itself starts at the first poll that SAW the car
    charging. The charge began before that, at any time since the poll
    before: on an hourly read car the entry said 12:46, Renault's log said
    11:49 — in four sessions, three of them over by 12:46. Taken by the
    entry's clock they looked like three other charges."""
    from models.database import VehicleSync
    from services.charge_kind import AUTO_NOTE_PREFIX
    if not (c.notes or '').startswith(AUTO_NOTE_PREFIX):
        return start
    before = (VehicleSync.query
              .filter(VehicleSync.vehicle_id == c.vehicle_id,
                      VehicleSync.is_charging.isnot(True),
                      # (the entry keeps minutes, the poll seconds)
                      VehicleSync.timestamp < datetime.fromtimestamp(start + 60))
              .order_by(VehicleSync.timestamp.desc()).first())
    if before is None:
        return start
    # (never more than a day: a silence that long says nothing)
    return min(start, max(int(before.seen_until.timestamp()), start - 86400))


def _meets(c, t0, t1) -> bool:
    w = _window(c)
    if w is not None and w[0] > t1:
        w = (_earliest(c, w[0]), w[1])
    if w is None:
        # Only a date: it may be this charge.
        return c.date in (datetime.fromtimestamp(t0).date(),
                          datetime.fromtimestamp(t1).date())
    # Two sessions of Renault's log are told apart by Renault: a charge
    # resumed after two minutes is a second session, not the same one.
    tol = 0 if is_renault_charge(c) else TOL_S
    return w[0] < t1 + tol and t0 < w[1] + tol


def _may_take_over(c) -> bool:
    """An open entry the app guessed itself, with nothing measured, typed or
    billed behind it."""
    from services.charge_kind import is_auto_charge
    return bool(c.needs_review and is_auto_charge(c)
                and c.wallbox_charge_id is None and not c.invoice_mark)


def covered(vehicle_id, start, end, soc_from, soc_to, days) -> bool:
    """For the app's own detectors: does a row from Renault's log already
    stand for the charge between ``start`` and ``end``?

    By time (also a session that began the evening before), or by SoC range
    on one of the ``days`` the detector looks at — a cloud that lags shifts
    the clock, not the percentages."""
    from models.database import Charge
    t0, t1 = start.timestamp(), end.timestamp()
    rows = Charge.query.filter(
        Charge.vehicle_id == vehicle_id,
        Charge.date >= start.date() - timedelta(days=2),
        Charge.date <= end.date() + timedelta(days=1),
        Charge.notes.contains(MARK)).all()
    for c in rows:
        w = _window(c)
        if w is not None and w[0] <= t1 and t0 <= w[1]:
            return True
        if (c.date in days and c.soc_from is not None and c.soc_to is not None
                and not (c.soc_to <= soc_from or c.soc_from >= soc_to)):
            return True
    return False


# ── filing ────────────────────────────────────────────────────────────

def _note(s) -> str:
    return '%s%d-%d · %s · %s kWh from Renault' % (
        MARK, s['start'], s['end'], clock_text(s), s['kwh'])


def _derive(vehicle_id, s, battery_kwh, exclude_id=None):
    """(type, reasons, place) of a session. Read-only: looking up a place may
    take a moment and must not happen while a changed row is pending."""
    from services import charge_kind as ck
    t0, t1 = datetime.fromtimestamp(s['start']), datetime.fromtimestamp(s['end'])
    kind, reasons = 'AC', []
    if s.get('soc_from') is not None and s.get('soc_to') is not None and battery_kwh:
        stop = ck.charging_stop(vehicle_id, t0, t1)
        limit = ck.ac_limit_kw(vehicle_id)
        dc_place = ck.known_dc_place(stop)
        cls = ck.classify(s['soc_from'], s['soc_to'], battery_kwh,
                          (s['end'] - s['start']) / 60.0,
                          place_label=stop.label if stop else None,
                          ac_place=ck.known_ac_place(stop),
                          ac_limit=limit, bracketed=False,
                          dc_place=dc_place)
        kind, reasons = cls['type'], cls['reasons']
        # The battery level can jump without energy behind it (an LFP pack
        # corrects itself near full). DC by power needs Renault's kWh to say
        # so as well; otherwise it stays AC, with the doubt noted.
        kw = s['kwh'] * 3600.0 / (s['end'] - s['start'])
        if kw <= limit * ck.DC_FACTOR and not dc_place and any(
                r.split(':')[0] in ('dc_power', 'dc_over_car', 'dc_unsure') for r in reasons):
            kind, reasons = 'AC', ['power_unsure:%d' % round(cls['avg_kw'])]
    return kind, reasons, ck.charge_place(vehicle_id, t0, t1, kind, exclude_id=exclude_id)


def import_sessions(vehicle_id, sessions, battery_kwh=None, efficiency=None) -> dict:
    """File ``sessions`` for ``vehicle_id``. Returns counts. Commits per
    session, so the database is never locked for the whole list."""
    from models.database import db, AppConfig, Charge
    from services import charge_kind as ck

    n = {'new': 0, 'taken_over': 0, 'known': 0, 'overlap': 0, 'implausible': 0}
    if not sessions or vehicle_id is None:
        return n
    cap = battery_kwh * KWH_CAP_FACTOR if battery_kwh else None
    seen = _seen(vehicle_id)
    known = set(seen)
    for c in Charge.query.filter(Charge.vehicle_id == vehicle_id,
                                 Charge.notes.contains(MARK)).all():
        m = MARK_RE.search(c.notes or '')
        if m:
            known.add(int(m.group(1)))

    for s in sorted(sessions, key=lambda x: x['start']):
        if s['start'] in known:
            n['known'] += 1
            continue
        if cap and s['kwh'] > cap:
            n['implausible'] += 1
            continue
        t0, t1 = datetime.fromtimestamp(s['start']), datetime.fromtimestamp(s['end'])
        hits = [c for c in Charge.query.filter(
                    Charge.vehicle_id == vehicle_id,
                    Charge.date >= t0.date() - timedelta(days=2),
                    Charge.date <= t1.date() + timedelta(days=2)).all()
                if _meets(c, s['start'], s['end'])]
        if not all(_may_take_over(c) for c in hits):
            n['overlap'] += 1
            continue

        # The guess that covers most of the session becomes this session;
        # further ones that lie inside it are pieces of the same charge.
        def shared(c):
            w = _window(c) or (s['start'], s['start'])
            return min(w[1], s['end']) - max(w[0], s['start'])
        hits.sort(key=lambda c: (-shared(c), c.id))
        row = hits[0] if hits else None
        pieces = [c for c in hits[1:]
                  if (_window(c) or (0, 0))[0] >= s['start'] - INSIDE_S
                  and (_window(c) or (0, 0))[1] <= s['end'] + INSIDE_S]
        kind, reasons, place = _derive(vehicle_id, s, battery_kwh,
                                       exclude_id=row.id if row is not None else None)

        for c in pieces:
            db.session.delete(c)
        if row is None:
            row = Charge(vehicle_id=vehicle_id, needs_review=True)
            db.session.add(row)
            n['new'] += 1
        else:
            n['taken_over'] += 1
        row.date = t0.date()
        row.charge_hour, row.charge_start_min = t0.hour, t0.minute
        row.charge_end_hour, row.charge_end_min = t1.hour, t1.minute
        if s.get('soc_from') is not None and s.get('soc_to') is not None:
            row.soc_from, row.soc_to = s['soc_from'], s['soc_to']
        row.kwh_loaded = s['kwh']
        row.loss_kwh = row.loss_pct = None      # belonged to the guessed kWh
        row.notes = _note(s)
        ck.apply(row, kind=kind, place=place, reasons=reasons,
                 battery_kwh=battery_kwh, efficiency=efficiency, measured=True)
        known.add(s['start'])
        seen = sorted(set(seen) | {s['start']})[-SEEN_MAX:]
        AppConfig.set(_key('seen', vehicle_id), json.dumps(seen))   # commits both
    if n['new'] or n['taken_over']:
        logger.info('Renault charge import for vehicle %s: %s', vehicle_id, n)
    return n
