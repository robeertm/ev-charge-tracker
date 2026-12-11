# -*- coding: utf-8 -*-
"""Query gaps for the driving log: stretches in which the car's source could not be read.

Why: one failed read at the wrong minute left a hole in the driving log (a
stop that was never seen), and nothing on the page said that no query got
through in that window. This module turns the failure records into a short
list of gaps the page can show as a quiet grey line between the stops.

Where the facts come from (no table, no migration):

* Home Assistant: ``<data>/homeassistant/poll_errors.log`` (``ha_poll_log``) —
  one ``gave_up`` line per poll that never got through and, since the gap
  line exists, one ``resumed`` line for the first read that worked again.
* Cloud sources (Kia/Hyundai, Skoda, ...): ``<data>/poll_failures.log``, the
  same shape, one line per failed poll of one car and one ``resumed`` line.
  Written by the background sync (``note_cloud_failed`` / ``note_cloud_ok``).
  Only an error *kind* is stored, never the text of the error.

Both files rotate (256 KB plus one older generation), so a gap older than the
file is simply no longer shown: the line is a hint for recent days, not an
archive. Sources that are not polled (XPENG live/push feeds, imports, typed-in
data) write nothing and therefore never get a gap line.

A gap is a run of at least two failed polls in a row (no successful read in
between) in which the car cannot be proven to have stood still: when the whole
window lies inside one stop of the car, nothing can have been missed and no
line is shown.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta

MAX_BYTES = 256 * 1024
_FILE = 'poll_failures.log'
_LOCK = threading.Lock()

MIN_FAILED_POLLS = 2
# Records from before the ``resumed`` marker existed cannot say where a run
# ended: two failures further apart than this are two separate runs.
LEGACY_SPLIT = timedelta(minutes=45)
# A run whose last failure is younger than this and has no ``resumed`` yet is
# still going on.
ONGOING_FOR = timedelta(hours=2)

_failing: dict = {}                 # vehicle id -> True while the last record is a failure


def _data_dir() -> str:
    # the data folder, found through the Home Assistant state folder (<data>/homeassistant)
    # so a test that points that one elsewhere moves this file with it
    from services.vehicle import connector_homeassistant as H
    return os.path.dirname(H.STATE_DIR)


def path() -> str:
    return os.path.join(_data_dir(), _FILE)


def _stamp() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _write(rec: dict) -> None:
    try:
        p = path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        line = json.dumps(rec, ensure_ascii=False, separators=(',', ':')) + '\n'
        with _LOCK:
            try:
                if os.path.getsize(p) > MAX_BYTES:
                    os.replace(p, p + '.1')
            except OSError:
                pass
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, 'a', encoding='utf-8') as f:
                f.write(line)
    except Exception:                      # a log must never break a poll
        pass


def _read_json_lines(p: str):
    for name in (p + '.1', p):
        try:
            with open(name, encoding='utf-8') as f:
                for line in f:
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(rec, dict) and rec.get('t'):
                        yield rec
        except OSError:
            continue


def _last_state(vehicle_id) -> bool:
    """True when the newest record of this car in the file is a failure."""
    state = False
    for rec in _read_json_lines(path()):
        if rec.get('vid') == vehicle_id:
            state = rec.get('ev') == 'failed'
    return state


def note_cloud_failed(vehicle_id, kind: str = '') -> None:
    """A poll of this car's cloud source did not get through."""
    _failing[vehicle_id] = True
    _write({'t': _stamp(), 'ev': 'failed', 'vid': vehicle_id,
            'kind': str(kind or '')[:40]})


def note_cloud_ok(vehicle_id) -> None:
    """A poll worked. Writes one ``resumed`` line, and only after a failure."""
    if vehicle_id not in _failing:
        _failing[vehicle_id] = _last_state(vehicle_id)
    if _failing[vehicle_id]:
        _failing[vehicle_id] = False
        _write({'t': _stamp(), 'ev': 'resumed', 'vid': vehicle_id})


# ── reading ───────────────────────────────────────────────────────────

def _parse(ts):
    try:
        return datetime.fromisoformat(str(ts))
    except ValueError:
        return None


def _events():
    """``(key, 'fail'|'ok', start, end)`` from both files, oldest first.

    ``key`` is ``'ha'`` for Home Assistant (the log carries no car) or the
    vehicle id of a cloud source."""
    out = []
    from services.vehicle import ha_poll_log
    for rec in ha_poll_log._lines():
        ev = rec.get('ev')
        t = _parse(rec['t'])
        if t is None:
            continue
        if ev == 'gave_up':
            try:
                start = t - timedelta(seconds=float(rec.get('s') or 0))
            except (TypeError, ValueError):
                start = t
            out.append(('ha', 'fail', start, t))
        elif ev == 'resumed':
            out.append(('ha', 'ok', t, t))
    for rec in _read_json_lines(path()):
        ev = rec.get('ev')
        t = _parse(rec['t'])
        vid = rec.get('vid')
        if t is None or vid is None:
            continue
        if ev == 'failed':
            out.append((vid, 'fail', t, t))
        elif ev == 'resumed':
            out.append((vid, 'ok', t, t))
    out.sort(key=lambda e: e[3])
    return out


def runs(now=None) -> list:
    """Every run of failed polls, ``[{'key','start','end','polls','ongoing'}]``.

    ``end`` is the first good read after the run, or the last failure while
    none has been seen yet."""
    now = now or datetime.now()
    by_key: dict = {}
    for key, what, start, end in _events():
        by_key.setdefault(key, []).append((what, start, end))
    found = []
    for key, evs in by_key.items():
        cur = None
        for what, start, end in evs:
            if what == 'fail':
                if cur is not None and start - cur['last'] > LEGACY_SPLIT:
                    found.append(cur)
                    cur = None
                if cur is None:
                    cur = {'key': key, 'start': start, 'last': end, 'polls': 0, 'closed': None}
                cur['polls'] += 1
                cur['last'] = end
            elif cur is not None:
                cur['closed'] = start
                found.append(cur)
                cur = None
        if cur is not None:
            found.append(cur)
    result = []
    for r in found:
        end = r['closed'] or r['last']
        result.append({'key': r['key'], 'start': r['start'], 'end': end, 'polls': r['polls'],
                       'ongoing': r['closed'] is None and now - r['last'] < ONGOING_FOR})
    return result


def _inside_one_stop(vehicle_id, start, end) -> bool:
    """The car stood at one place for the whole window: nothing can have been missed."""
    from models.database import ParkingEvent
    q = ParkingEvent.query.filter(ParkingEvent.arrived_at <= start)
    if vehicle_id is not None:
        q = q.filter(ParkingEvent.vehicle_id == vehicle_id)
    q = q.order_by(ParkingEvent.arrived_at.desc())
    for pe in q.limit(1):
        if pe.label == 'unknown':
            continue
        if pe.departed_at is None or pe.departed_at >= end:
            return True
    return False


def _scope(key, ha_ids):
    return list(ha_ids) if key == 'ha' else [key]


def gaps(vehicle_ids=None, ha_vehicle_ids=(), since=None, now=None) -> list:
    """Gaps to show, newest first: ``[{'start','end','ongoing','polls'}]`` (naive local times).

    ``vehicle_ids``: the cars on screen (``None`` = the whole fleet).
    ``ha_vehicle_ids``: every car whose source is Home Assistant (the log
    cannot tell them apart, a failure of that source hits all of them)."""
    out = []
    for r in runs(now):
        if r['polls'] < MIN_FAILED_POLLS:
            continue
        if since is not None and r['end'] < since:
            continue
        cars = _scope(r['key'], ha_vehicle_ids)
        if vehicle_ids is not None:
            cars = [c for c in cars if c in vehicle_ids]
        if not cars:
            continue
        if all(_inside_one_stop(c, r['start'], r['end']) for c in cars):
            continue
        out.append({'start': r['start'], 'end': r['end'], 'ongoing': r['ongoing'],
                    'polls': r['polls']})
    out.sort(key=lambda g: g['start'], reverse=True)
    return out


def describe(g: dict) -> dict:
    """Display parts: ``{'sort','date','from','to'}``. The date is shown only when the gap crosses midnight."""
    s, e = g['start'], g['end']
    same = s.date() == e.date()
    return {
        'sort': s.isoformat(timespec='seconds'),
        'date': s.strftime('%Y-%m-%d'),
        'from': s.strftime('%H:%M') if same else s.strftime('%Y-%m-%d %H:%M'),
        'to': e.strftime('%H:%M') if same else e.strftime('%Y-%m-%d %H:%M'),
        'ongoing': bool(g['ongoing']),
    }
