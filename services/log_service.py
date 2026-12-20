"""In-memory log ring buffer + custom handler.

Captures the last N log records so a live log viewer can render them
without reading a file or tailing stdout. Thread-safe.
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
import threading
from collections import deque
from typing import Optional

RING_SIZE = 2000

_buffer: deque = deque(maxlen=RING_SIZE)
_lock = threading.Lock()
_seq = 0  # monotonic id so the UI can do efficient "give me records > last_id"
_handler: Optional['RingBufferHandler'] = None

# v3.0.280: which car a log line is about. Set around per-car work (the
# background sync, the trip backfill) so the log page can show one car's
# lines — an archived car's page used to show the active car's live log.
# Lines written outside such work are about the app, not a car (None).
_current_vehicle: contextvars.ContextVar = contextvars.ContextVar(
    'ev_log_vehicle', default=None)


@contextlib.contextmanager
def vehicle_context(vehicle_id):
    """Tag every log line written inside the block with ``vehicle_id``."""
    token = _current_vehicle.set(vehicle_id if isinstance(vehicle_id, int) else None)
    try:
        yield
    finally:
        _current_vehicle.reset(token)


class RingBufferHandler(logging.Handler):
    """Logging handler that stores records in a bounded deque."""

    def emit(self, record: logging.LogRecord) -> None:
        global _seq
        try:
            msg = self.format(record)
        except Exception:
            msg = record.getMessage()
        with _lock:
            _seq += 1
            vid = getattr(record, 'vehicle_id', None)
            if vid is None:
                vid = _current_vehicle.get()
            _buffer.append({
                'id': _seq,
                'ts': record.created,
                'level': record.levelname,
                'logger': record.name,
                'message': msg,
                'vid': vid,
            })


def install(level: int = logging.INFO) -> RingBufferHandler:
    """Attach the ring buffer handler to the root logger (idempotent)."""
    global _handler
    if _handler is not None:
        return _handler
    h = RingBufferHandler()
    h.setLevel(level)
    h.setFormatter(logging.Formatter('%(message)s'))
    logging.getLogger().addHandler(h)
    _handler = h
    return h


def get_entries(after_id: int = 0, level: Optional[str] = None,
                include_requests: bool = True, limit: int = 500,
                vehicle_id: Optional[int] = None, only_vehicle: bool = False):
    """Return log entries with id > after_id.

    - level: only entries with this level or above (optional)
    - include_requests: include werkzeug access logs (if False, filter them out)
    - limit: cap the number of entries returned
    - vehicle_id: one car's view — lines about another car are left out,
      lines about the app itself (no car) stay
    - only_vehicle: with ``vehicle_id``, keep only lines about that car
    """
    min_level = None
    if level:
        try:
            min_level = logging.getLevelName(level.upper())
            if not isinstance(min_level, int):
                min_level = None
        except Exception:
            min_level = None

    out = []
    with _lock:
        snapshot = list(_buffer)
    for e in snapshot:
        if e['id'] <= after_id:
            continue
        if not include_requests and e['logger'] == 'werkzeug':
            continue
        if vehicle_id is not None:
            ev = e.get('vid')
            if ev is not None and ev != vehicle_id:
                continue
            if only_vehicle and ev != vehicle_id:
                continue
        if min_level is not None:
            try:
                if logging.getLevelName(e['level']) < min_level:
                    continue
            except Exception:
                pass
        out.append(e)
    if limit and len(out) > limit:
        out = out[-limit:]
    return out


def clear() -> None:
    """Wipe the ring buffer."""
    with _lock:
        _buffer.clear()


def set_request_logging(enabled: bool) -> None:
    """Toggle werkzeug access-log noise on/off by flipping its level."""
    wlogger = logging.getLogger('werkzeug')
    wlogger.setLevel(logging.INFO if enabled else logging.WARNING)
