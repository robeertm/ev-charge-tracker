# -*- coding: utf-8 -*-
"""One push per auto-detected charge, sent when the charge is over (v3.0.297).

The detectors used to push the moment they filed a charge. The SoC-jump
detector files a fast charge at its FIRST step (23.12.2026: "29 → 45 %" at
13:30, while the car went on to 99 %), and the steps after that only extend
the same row — so the one message that went out was the wrong one, and a
charge split into pieces by a pause or a silence pushed once per piece.

Now a detector only *queues* its charge. After every poll ``release`` looks at
the queue and sends a charge once it is over, with the figures it ended up
with:

* the car is not charging and its SoC is no higher than the charge's top, and
  the charge ended at least ``QUIET`` ago — or the car has driven on;
* a piece that was folded into another charge (deleted row) is dropped; the
  charge it went into carries the message;
* a charge somebody already confirmed is dropped — they were there;
* ``MAX_WAIT`` after queueing it goes out regardless (a car that stopped
  answering must not swallow the message).

The queue lives next to the other notification state (``notify_state.json``)
so a restart neither loses nor repeats a message. Never raises.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Callable, Optional

logger = logging.getLogger(__name__)

#: The charge's end must lie this far back before it counts as over: a slow
#: charge can show the same SoC on two polls ten minutes apart.
QUIET = timedelta(minutes=30)
#: A queued charge goes out after this at the latest.
MAX_WAIT = timedelta(hours=6)

KEY = 'charge_pending'
SENT_KEY = 'charge_sent'
SENT_KEEP = 200


def _state():
    from services import notify_service
    return notify_service._state()


def _write(st) -> None:
    from services import notify_service
    notify_service._state_write(st)


def queue(c) -> bool:
    """Remember an auto charge for one message at its end."""
    try:
        if c is None or c.id is None:
            return False
        st = _state()
        key = str(c.id)
        if key in [str(x) for x in (st.get(SENT_KEY) or [])]:
            return False
        pend = st.get(KEY) if isinstance(st.get(KEY), dict) else {}
        if key not in pend:
            pend[key] = int(time.time())
            st[KEY] = pend
            _write(st)
        return True
    except Exception as e:      # noqa: BLE001 — a message must not cost a charge
        logger.debug(f"charge notice not queued: {e}")
        return False


def finished(c, latest, now: datetime, queued_at: Optional[datetime] = None) -> bool:
    """The charge is over: nothing a later poll could still add to it."""
    if queued_at is not None and now - queued_at >= MAX_WAIT:
        return True
    if latest is None:
        return False
    if getattr(latest, 'is_charging', False):
        return False
    top = getattr(c, 'soc_to', None)
    soc = getattr(latest, 'soc_percent', None)
    if top is not None and soc is not None and soc > top:
        return False      # still rising — the detector extends the same row
    odo, c_odo = getattr(latest, 'odometer_km', None), getattr(c, 'odometer', None)
    if odo is not None and c_odo is not None and odo > c_odo:
        return True       # the car drove on
    from services.charge_kind import charge_window
    end = charge_window(c)[1]
    return end is not None and now - end >= QUIET


def release(vehicle_id, latest, push: Callable, now: Optional[datetime] = None) -> int:
    """Send the queued charges of this car that are over. Returns how many."""
    try:
        from models.database import db, Charge
        st = _state()
        pend = st.get(KEY) if isinstance(st.get(KEY), dict) else {}
        if not pend:
            return 0
        now = now or datetime.now()
        sent = [str(x) for x in (st.get(SENT_KEY) or [])]
        n = 0
        changed = False
        for key, since in list(pend.items()):
            try:
                c = db.session.get(Charge, int(key))
            except (TypeError, ValueError):
                c = None
            if c is None:
                pend.pop(key, None)       # folded into another charge, or deleted
                changed = True
                continue
            if vehicle_id is not None and c.vehicle_id != vehicle_id:
                continue
            if not c.needs_review:
                pend.pop(key, None)       # a person confirmed it — they know
                changed = True
                continue
            try:
                queued_at = datetime.fromtimestamp(int(since))
            except (TypeError, ValueError, OSError):
                queued_at = None
            if not finished(c, latest, now, queued_at):
                continue
            pend.pop(key, None)
            changed = True
            if key in sent:
                continue
            push(c)
            sent.append(key)
            n += 1
        if changed:
            st = _state()             # re-read: another key may have moved meanwhile
            st[KEY] = pend
            st[SENT_KEY] = sent[-SENT_KEEP:]
            _write(st)
        return n
    except Exception as e:      # noqa: BLE001
        logger.debug(f"charge notices not released: {e}")
        return 0
