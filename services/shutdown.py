# -*- coding: utf-8 -*-
"""Ending the app cleanly when it is told to stop (SIGTERM, SIGINT).

In a container the app is PID 1, and the kernel drops a SIGTERM for PID 1
unless the process handles it. Without a handler every stop and every update
waited for the whole grace period and then killed the app in the middle of
whatever it was writing.

What happens on the signal:

1. New requests get a 503, background threads may not start another write.
2. Requests that are already running and write transactions that are already
   open are finished (at most ``WRITE_GRACE_S``).
3. The write-ahead log is folded into the database file. Skipping or
   interrupting this loses nothing: SQLite reads the log on the next start.
4. ``os._exit(0)``. A normal interpreter exit would join the worker threads of
   the vehicle connectors, and one hanging download would hold everything up.

A second thread ends the process after ``HARD_LIMIT_S`` whatever happens.
Docker's default grace period is 10 seconds, so this fits without any setting
in the user's compose file.

The signal is read from a pipe by a thread of its own (``set_wakeup_fd``): a
Python signal handler only runs once the main thread returns from C code, and
at start-up that can be a long wait for a database lock.

Imports nothing but the standard library, so ``app.py`` can install the
handler before its own, slow imports.
"""
from __future__ import annotations

import logging
import os
import signal
import sqlite3
import sys
import threading
import time

logger = logging.getLogger(__name__)

WRITE_GRACE_S = 5.0        # running requests and open write transactions
CHECKPOINT_BUSY_S = 1.0    # how long the checkpoint waits for a reader
HARD_LIMIT_S = 7.5         # the process is gone by then, always

_READ_ONLY = ('SELECT', 'PRAGMA', 'EXPLAIN')

_stop = threading.Event()
_lock = threading.Lock()
_begun = False
_requests: dict[int, int] = {}      # thread id -> running requests in it
_writing: dict[int, object] = {}    # id(connection) -> connection that wrote
_db_path: str | None = None
_wakeup_fds = None                  # keeps the pipe open


def stopping() -> bool:
    return _stop.is_set()


def wait_for_stop(seconds: float) -> bool:
    """Wait up to ``seconds`` for a stop signal; True when there is one."""
    return _stop.wait(seconds)


# ── signals ───────────────────────────────────────────────────────────────

def install() -> None:
    """Handle SIGTERM and SIGINT. Main thread only, as early as possible."""
    global _wakeup_fds
    handler = _on_signal if os.name == 'nt' else _noop
    handled = []
    for name in ('SIGTERM', 'SIGINT'):
        sig = getattr(signal, name, None)
        # Ignored on purpose by whoever started us (``nohup … &``): keep it.
        if sig is None or signal.getsignal(sig) == signal.SIG_IGN:
            continue
        signal.signal(sig, handler)
        handled.append(int(sig))
    if os.name == 'nt' or not handled:
        return                       # Windows: no pipe, the handler does it
    r, w = os.pipe()
    os.set_blocking(w, False)
    signal.set_wakeup_fd(w, warn_on_full_buffer=False)
    _wakeup_fds = (r, w)
    threading.Thread(target=_read_signals, args=(r, handled), daemon=True,
                     name='stop-signal').start()


def _noop(_signum, _frame) -> None:
    """The pipe carries the signal. Doing the work here could deadlock: the
    code this interrupts may hold any lock."""


def _on_signal(signum, _frame) -> None:
    threading.Thread(target=begin, args=(signum,), daemon=True).start()


def _read_signals(fd: int, handled: list) -> None:
    while True:
        try:
            data = os.read(fd, 64)
        except OSError:
            return
        for signum in data:
            if signum in handled:
                begin(signum)


# ── what is still running ─────────────────────────────────────────────────

def watch_database() -> None:
    """Follow the write transactions of every SQLAlchemy engine. Before
    ``create_app()``, whose migrations write already."""
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    @event.listens_for(Engine, 'before_cursor_execute')
    def _before(conn, _cursor, statement, _params, _context, _many):
        if statement.lstrip()[:7].upper().startswith(_READ_ONLY):
            return
        dbapi = conn.connection.dbapi_connection
        if _stop.is_set():
            with _lock:
                known = id(dbapi) in _writing or threading.get_ident() in _requests
            if not known:
                _park()              # a new write of a background thread
        with _lock:
            _writing[id(dbapi)] = dbapi

    # A connection goes back to the pool AFTER its commit or rollback.
    def _done(dbapi, *_):
        with _lock:
            _writing.pop(id(dbapi), None)

    for name in ('checkin', 'invalidate', 'soft_invalidate', 'close'):
        event.listen(Engine, name, _done)


def _park() -> None:
    """Hold this thread until the process ends. An exception instead would
    be taken for a failed job, logged, and in places retried."""
    while True:
        time.sleep(60)


def guard(app, db) -> None:
    """Count the running requests of ``app`` and refuse new ones while
    stopping. After ``create_app()``, so this is the outermost layer."""
    global _db_path
    from werkzeug.wsgi import ClosingIterator
    with app.app_context():
        url = db.engine.url
    if url.get_backend_name() == 'sqlite' and url.database:
        _db_path = url.database
    inner = app.wsgi_app

    def _wsgi(environ, start_response):
        me = threading.get_ident()
        with _lock:
            refused = _stop.is_set()
            if not refused:
                _requests[me] = _requests.get(me, 0) + 1
        if refused:
            start_response('503 Service Unavailable',
                           [('Content-Type', 'text/plain'), ('Retry-After', '10')])
            return [b'stopping\n']

        released = []

        def _release():
            with _lock:
                if released:
                    return
                released.append(True)
                left = _requests.get(me, 1) - 1
                if left > 0:
                    _requests[me] = left
                else:
                    _requests.pop(me, None)

        try:
            # closed by the server after the last byte went out
            return ClosingIterator(inner(environ, start_response), _release)
        except BaseException:
            _release()
            raise

    app.wsgi_app = _wsgi


def _busy() -> tuple[int, int]:
    """(running requests, open write transactions)"""
    with _lock:
        n = sum(_requests.values())
        open_tx = 0
        for con in _writing.values():
            try:
                open_tx += bool(con.in_transaction)
            except Exception:        # closed meanwhile
                pass
    return n, open_tx


# ── the end ───────────────────────────────────────────────────────────────

def begin(signum: int = 0) -> None:
    """Stop the app. The first call does it, later ones return at once."""
    global _begun
    with _lock:
        if _begun:
            return
        _begun = True
        _stop.set()                  # with the lock: no request slips in
    t0 = time.monotonic()
    threading.Thread(target=_hard_limit, args=(t0,), daemon=True,
                     name='stop-limit').start()
    try:
        logger.info('stopping (signal %s): finishing what is being written', signum)
        sync = sys.modules.get('services.vehicle.sync_service')
        if sync is not None:
            sync.stop_sync()
        while True:
            requests, writes = _busy()
            if not (requests or writes):
                break
            if time.monotonic() - t0 >= WRITE_GRACE_S:
                logger.warning('stopping: %d request(s) and %d write(s) did not '
                               'finish in %.0f s', requests, writes, WRITE_GRACE_S)
                break
            time.sleep(0.02)
        _checkpoint()
        logger.info('stopped after %.1f s', time.monotonic() - t0)
    except Exception as e:
        logger.warning('stopping: %s', e)
    _exit()


def _checkpoint() -> None:
    if not _db_path or not os.path.exists(_db_path):
        return
    try:
        con = sqlite3.connect(_db_path, timeout=CHECKPOINT_BUSY_S)
        try:
            con.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall()
        finally:
            con.close()
    except sqlite3.Error as e:       # the log stays and is read on the next start
        logger.info('stopping: checkpoint skipped (%s)', e)


def _hard_limit(t0: float) -> None:
    time.sleep(max(0.0, HARD_LIMIT_S - (time.monotonic() - t0)))
    os._exit(0)                      # no flush: a blocked stream could hang


def _exit() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    os._exit(0)
