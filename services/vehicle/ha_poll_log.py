# -*- coding: utf-8 -*-
"""A small log of failed Home Assistant reads that survives a restart.

Why: the container log is gone whenever a container is recreated (every
rollout), and a failed read of Home Assistant used to leave only one line
there. Whether the fault was a one-off, a daily window or a slow Home
Assistant could not be told afterwards. This file lives in the data folder
(``<data>/homeassistant/poll_errors.log``), one JSON object per line,
rotated at 256 KB with one older generation kept.

One line per failed *attempt* and one closing line per read that needed
more than one attempt (``recovered``) or never got through (``gave_up``).
After a ``gave_up`` the first read that works again writes one ``resumed``
line, so a run of failed polls has a known end (``services.poll_gaps`` turns
such runs into the grey "no data" line of the driving log).
No address, no token, no entity name is written: the reason text is
scrubbed of anything that looks like a URL or an IP address.

Count per day: ``python3 -m services.vehicle.ha_poll_log [days]``.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
from datetime import datetime, timedelta

MAX_BYTES = 256 * 1024
_LOCK = threading.Lock()
_FILE = 'poll_errors.log'

_URL = re.compile(r'[a-z][a-z0-9+.-]*://\S+', re.I)
_IP = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b')
_HOST = re.compile(r'\b[\w-]+(?:\.[\w-]+)*\.(?:ts\.net|local|lan|home|internal)\b', re.I)


def scrub(text, limit: int = 120) -> str:
    s = str(text or '')
    s = _URL.sub('<url>', s)
    s = _IP.sub('<ip>', s)
    s = _HOST.sub('<host>', s)
    return s[:limit]


def _dir() -> str:
    # looked up at call time so a test (or the connector module) can point it elsewhere
    from . import connector_homeassistant as H
    return H.STATE_DIR


def path() -> str:
    return os.path.join(_dir(), _FILE)


def _write(rec: dict) -> None:
    try:
        d = _dir()
        os.makedirs(d, mode=0o700, exist_ok=True)
        p = os.path.join(d, _FILE)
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


def _stamp() -> str:
    return datetime.now().isoformat(timespec='seconds')


def attempt_failed(path_: str, n: int, of: int, kind: str, seconds: float, reason) -> None:
    _write({'t': _stamp(), 'ev': 'attempt', 'path': path_, 'try': n, 'of': of,
            'kind': kind, 's': round(float(seconds), 1), 'why': scrub(reason)})


def finished(path_: str, outcome: str, attempts: int, seconds: float) -> None:
    """``outcome``: 'recovered' (a later attempt got through) or 'gave_up'."""
    global _failing
    if outcome == 'gave_up':
        _failing = True
    _write({'t': _stamp(), 'ev': outcome, 'path': path_, 'tries': attempts,
            's': round(float(seconds), 1)})


_failing = None            # None = not looked up yet; True after a gave_up, False after a resumed


def note_success(path_: str) -> None:
    """A read worked. Writes one ``resumed`` line, and only after a ``gave_up``."""
    global _failing
    if _failing is None:
        _failing = False
        for rec in _lines():
            if rec.get('ev') == 'gave_up':
                _failing = True
            elif rec.get('ev') == 'resumed':
                _failing = False
    if _failing:
        _failing = False
        _write({'t': _stamp(), 'ev': 'resumed', 'path': path_})


def _lines():
    p = path()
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


def per_day(days: int = 7) -> list:
    """``[{'day', 'attempts_failed', 'recovered', 'gave_up'}]``, oldest first, one row per day."""
    since = (datetime.now() - timedelta(days=days - 1)).date()
    rows = {}
    for i in range(days):
        d = (since + timedelta(days=i)).isoformat()
        rows[d] = {'day': d, 'attempts_failed': 0, 'recovered': 0, 'gave_up': 0}
    for rec in _lines():
        row = rows.get(str(rec['t'])[:10])
        if not row:
            continue
        ev = rec.get('ev')
        if ev == 'attempt':
            row['attempts_failed'] += 1
        elif ev in ('recovered', 'gave_up'):
            row[ev] += 1
    return list(rows.values())


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    days = int(argv[0]) if argv and argv[0].isdigit() else 7
    print('day         failed_attempts  recovered  gave_up')
    for r in per_day(days):
        print(f"{r['day']}  {r['attempts_failed']:>15}  {r['recovered']:>9}  {r['gave_up']:>7}")
    return 0


if __name__ == '__main__':          # pragma: no cover
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    raise SystemExit(main())
