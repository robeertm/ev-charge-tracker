# -*- coding: utf-8 -*-
"""The live SQLite file: copy it without breaking it, and heal the
connection pool when its files were taken away underneath it.

WHY THIS EXISTS
---------------
SQLite guards a database in WAL mode with POSIX advisory locks. Those locks
belong to the *process*, and POSIX drops every one of them on a file as soon
as the process closes *any* descriptor of that file. ``shutil.copy2(db, …)``
opens the live database with plain ``open()`` and closes it again — and from
that moment the app's own connections hold no lock any more, although SQLite
inside the app still believes they do.

The next process that opens the database read-write and closes it again then
finds no other user, concludes it was the last connection, checkpoints and
DELETES ``-wal`` and ``-shm``. The app keeps working on its old pooled
connections (they write into a WAL file nobody else can see), but every NEW
connection it opens fails with ``sqlite3.OperationalError: disk I/O error``
(``SQLITE_IOERR_SHORT_READ``). Requests start new connections all the time, so
the web interface answers 500 to everything until the process restarts.

Measured with the published image (SQLite 3.46.1): copy + a read-write
open/close from a second process → the sidecars are gone and new
connections fail; the same without the copy, or with a ``mode=ro`` reader,
leaves everything intact. Closing EVERY connection of the process heals it:
the last one folds the orphaned WAL into the database file (nothing written
meanwhile is lost) and the next connection starts with fresh sidecars.

So:

* :func:`copy_live_db` copies through SQLite's online backup API — no
  ``open()``/``close()`` of the live file in this process, and a consistent
  snapshot including what still sits in the WAL.
* :func:`install` makes a "disk I/O error" count as a lost connection
  (SQLAlchemy then invalidates the whole pool, so every old connection is
  closed on its next use), drops the pool and the session, and repeats a
  failed GET/HEAD request once. A "database disk image is malformed" is
  only logged and counted — a new connection does not repair a broken file.
* :func:`probe` is what ``/api/health`` asks: a real read of the database,
  healed and repeated once, else 503 so the container health check turns
  ``unhealthy``.

No push message anywhere: the log and the counters in ``/api/health`` are the
record (standing rule: heal silently, report only when healing fails).
"""
from __future__ import annotations

import gc
import logging
import os
import sqlite3
import threading
import time

logger = logging.getLogger(__name__)

IO_ERROR = 'io_error'
MALFORMED = 'malformed'

_IO_TEXT = 'disk i/o error'
_MALFORMED_TEXT = 'database disk image is malformed'

# WSGI environ keys of the one-shot retry.
_ENV_RETRY = 'ev.db_guard.retry'
_ENV_RETRIED = 'ev.db_guard.retried'

_lock = threading.Lock()
_stats = {
    'io_errors': 0,        # disk I/O errors seen (any connection, any thread)
    'heals': 0,            # pool + session dropped because of one
    'malformed': 0,        # "database disk image is malformed" seen (not healed)
    'retried': 0,          # GET/HEAD requests repeated after a heal
    'last_io_error': None,  # epoch seconds
    'last_heal': None,
}
_last_log = {IO_ERROR: 0.0, MALFORMED: 0.0}
_LOG_EVERY_S = 60.0


# ── classification ────────────────────────────────────────────────────────

def classify(exc) -> str | None:
    """``'io_error'``, ``'malformed'`` or ``None`` for any exception chain
    (SQLAlchemy wraps the driver error in ``.orig`` / ``__cause__``)."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        text = str(exc).lower()
        if _IO_TEXT in text:
            return IO_ERROR
        if _MALFORMED_TEXT in text:
            return MALFORMED
        exc = getattr(exc, 'orig', None) or exc.__cause__ or exc.__context__
    return None


def stats() -> dict:
    with _lock:
        return dict(_stats)


def _reset_stats_for_tests() -> None:
    with _lock:
        for k in _stats:
            _stats[k] = None if k.startswith('last_') else 0
        _last_log[IO_ERROR] = _last_log[MALFORMED] = 0.0


def _note(kind: str, exc) -> None:
    now = time.time()
    with _lock:
        if kind == IO_ERROR:
            _stats['io_errors'] += 1
            _stats['last_io_error'] = now
        else:
            _stats['malformed'] += 1
        loud = now - _last_log[kind] >= _LOG_EVERY_S
        if loud:
            _last_log[kind] = now
        count = _stats['io_errors' if kind == IO_ERROR else 'malformed']
    if not loud:
        return
    if kind == IO_ERROR:
        logger.warning('database: disk I/O error (#%d) — dropping the connection '
                       'pool to reopen the file: %s', count, exc)
    else:
        logger.error('database: "disk image is malformed" (#%d) — not healed '
                     'automatically, the file needs a check: %s', count, exc)


# ── copying the live database ─────────────────────────────────────────────

def copy_live_db(src, dst) -> str:
    """Copy the live SQLite database ``src`` to ``dst`` and return ``dst``.

    Uses SQLite's online backup API instead of a file copy: the snapshot is
    consistent (it includes commits still in the WAL, so no checkpoint is
    needed first) and the live file is never opened with ``open()`` — which
    would drop this process's locks on it, see the module text. The copy is
    written next to ``dst`` and moved into place, so a half-written backup
    never carries the final name.
    """
    src = os.fspath(src)
    dst = os.fspath(dst)
    tmp = dst + '.part'
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    try:
        source = sqlite3.connect(src, timeout=30.0)
        try:
            target = sqlite3.connect(tmp)
            try:
                source.backup(target)
                # A standalone copy: one file, no WAL sidecars next to it.
                target.execute('PRAGMA journal_mode = DELETE')
            finally:
                target.close()
        finally:
            source.close()
        os.replace(tmp, dst)
    except BaseException:
        for leftover in (tmp, tmp + '-journal', tmp + '-wal', tmp + '-shm'):
            try:
                os.unlink(leftover)
            except OSError:
                pass
        raise
    try:
        st = os.stat(src)
        os.utime(dst, (st.st_atime, st.st_mtime))
    except OSError:
        pass
    return dst


# ── healing ───────────────────────────────────────────────────────────────

def heal(db) -> None:
    """Drop the session and every pooled connection of ``db``.

    Connections other threads still hold are closed when they come back
    (the pool was invalidated by the error handler below), so the orphaned
    file handles disappear and the next connection opens fresh sidecars.
    """
    try:
        db.session.rollback()
    except Exception:
        pass
    try:
        db.session.remove()
    except Exception:
        pass
    try:
        db.engine.dispose()
    except Exception as e:                     # never make it worse
        logger.warning('database: dropping the connection pool failed: %s', e)
    # A connection another thread held during an earlier heal went back
    # into the pool that was dropped then; that pool lives on in a
    # reference cycle and keeps its file handles — and with them the
    # orphaned sidecars — until the cycle collector runs. Run it now.
    gc.collect()
    with _lock:
        _stats['heals'] += 1
        _stats['last_heal'] = time.time()


def probe(db) -> tuple[bool, str | None]:
    """Read the database for real. ``(True, None)`` when it answers,
    ``(False, kind)`` when it does not even after one heal.

    ``select 1`` alone never touches the file; the app_config read does,
    exactly like the before-request hook that failed on every request.
    """
    from sqlalchemy import text

    def _read():
        db.session.execute(text('SELECT 1')).scalar()
        db.session.execute(text('SELECT value FROM app_config LIMIT 1')).first()
        db.session.rollback()

    kind, err = 'error', None
    for attempt in (1, 2):
        try:
            _read()
            return True, None
        except Exception as e:
            kind, err = classify(e) or 'error', e
            try:
                db.session.rollback()
            except Exception:
                pass
            if kind != IO_ERROR or attempt == 2:
                break                         # only an I/O error is healed
            heal(db)
    logger.warning('database: health probe failed (%s): %s', kind, err)
    return False, kind


# ── wiring ────────────────────────────────────────────────────────────────

class _RetryOnce:
    """WSGI wrapper: a GET/HEAD whose handler hit a disk I/O error (and
    healed the pool) runs once more. Nothing was written by a GET, and the
    session was rolled back, so repeating it is safe. Other methods get
    the 503 from the error handler — a write must not happen twice."""

    def __init__(self, inner):
        self.inner = inner

    def __call__(self, environ, start_response):
        if environ.get('REQUEST_METHOD', 'GET') not in ('GET', 'HEAD'):
            return self.inner(environ, start_response)
        held = []

        def _hold(status, headers, exc_info=None):
            held.append((status, headers, exc_info))
            return lambda _data: None           # Flask never uses write()

        body = self.inner(environ, _hold)
        if environ.pop(_ENV_RETRY, False) and not environ.get(_ENV_RETRIED):
            close = getattr(body, 'close', None)
            if close:
                close()
            environ[_ENV_RETRIED] = True
            with _lock:
                _stats['retried'] += 1
            return self.inner(environ, start_response)
        if held:
            status, headers, exc_info = held[-1]
            if exc_info is not None:
                start_response(status, headers, exc_info)
            else:
                start_response(status, headers)
        return body


def install(app, db) -> None:
    """Hook the guard into ``app`` (once the engine exists)."""
    from flask import request, jsonify
    from sqlalchemy import event
    from sqlalchemy.exc import DBAPIError

    with app.app_context():
        engine = db.engine

    if not str(engine.url).startswith('sqlite'):
        return

    @event.listens_for(engine, 'handle_error')
    def _on_error(ctx):                       # noqa: ANN001
        kind = classify(ctx.original_exception)
        if kind is None:
            return
        _note(kind, ctx.original_exception)
        if kind == IO_ERROR:
            # Treat it like a dropped server connection: SQLAlchemy closes
            # this connection and invalidates the pool, so every other one
            # is replaced on its next checkout instead of failing again.
            ctx.is_disconnect = True

    @app.errorhandler(DBAPIError)
    def _db_error(e):                         # noqa: ANN001
        kind = classify(e)
        if kind is None:
            raise e                           # Flask's usual 500 + log
        if kind == IO_ERROR:
            heal(db)
            if (request.method in ('GET', 'HEAD')
                    and not request.environ.get(_ENV_RETRIED)):
                request.environ[_ENV_RETRY] = True
        resp = jsonify({'ok': False, 'error': 'database_unavailable', 'db': kind})
        resp.status_code = 503
        resp.headers['Retry-After'] = '5'
        return resp

    app.wsgi_app = _RetryOnce(app.wsgi_app)
