# -*- coding: utf-8 -*-
"""Results that stay valid until the data they came from changes.

The driving log and the books of the battery are worked out from the whole
history: half a second to two seconds on a small computer, on every page, for
an answer that only changes when the car reports something or somebody edits a
row. ``get`` keeps such a result across requests.

When is it still right? Every committed write counts up a version of its
table (engine events, so ORM and plain SQL alike); a result is valid while the
versions are the ones it was worked out under. Everything counts except the
tables and settings listed below that no kept figure reads. When in doubt the
result is worked out again, and never kept:

* the transaction in hand has writes of its own that are not committed yet,
* something was committed after the request began (rows the request loaded
  before could be old).

Results are kept pickled: every caller gets its own copy and may change it.
"""
from __future__ import annotations

import logging
import pickle
import re
import threading
import time
import weakref

logger = logging.getLogger(__name__)

#: Tables no kept result reads.
#: Not here: what the estimated prices rest on (services/price_estimate.py) -
#: station data, reference rates, the country of a coordinate. The books of the
#: battery value energy with them.
UNRELATED = {'invoice_imports', 'invoice_items', 'vendor_accounts', 'maintenance_log',
             'obd_readings', 'discarded_readings', 'fuel_prices', 'charge_fuel_ref', 'thg_quotas'}
#: Settings that only note when something ran last.
_NOTES = re.compile(r'(^|_)(last|api_counter|api_count|count_date)(_|$)')
#: Another process could write as well; nothing it writes goes unseen longer.
MAX_AGE = 3600
#: ``refresh`` works out again what somebody asked for within this time.
WANTED = 24 * 3600
MAX_ENTRIES = 24

_WRITE = re.compile(r'\s*(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|'
                    r'DELETE\s+FROM)\s+["\'`\[]?(\w+)', re.I)
_HARMLESS = re.compile(r'\s*(?:SELECT|PRAGMA|SAVEPOINT|RELEASE|ROLLBACK|EXPLAIN|BEGIN|COMMIT|ANALYZE)\b', re.I)


class _State:
    def __init__(self):
        self.versions = {}
        self.entries = {}
        self.locks = {}
        self.guard = threading.Lock()

    def stamp(self):
        with self.guard:
            return tuple(sorted(self.versions.items()))


_states = weakref.WeakKeyDictionary()
_states_guard = threading.Lock()


def _is_note(params) -> bool:
    rows = params if isinstance(params, list) else [params]
    for row in rows:
        values = row.values() if isinstance(row, dict) else (row or ())
        if not any(isinstance(v, str) and len(v) <= 64 and _NOTES.search(v) for v in values):
            return False
    return bool(rows)


def _watch(engine):
    from sqlalchemy import event
    state = _State()

    @event.listens_for(engine, 'after_cursor_execute')
    def _seen(conn, _cursor, statement, params, _context, _many):
        if _HARMLESS.match(statement):
            return
        m = _WRITE.match(statement)
        table = m.group(1).lower() if m else '*'
        if table in UNRELATED or (table == 'app_config' and _is_note(params)):
            return
        conn.info.setdefault('kept_dirty', set()).add(table)

    def _count(tables):
        with state.guard:
            for table in tables:
                state.versions[table] = state.versions.get(table, 0) + 1

    # The event comes just before the database writes: a reader in between
    # would see the old rows under the new version. So it counts once more when
    # the connection goes back to the pool, after the write.
    @event.listens_for(engine, 'commit')
    def _committed(conn):
        dirty = conn.info.pop('kept_dirty', None)
        if dirty:
            conn.info.setdefault('kept_done', set()).update(dirty)
            _count(dirty)

    @event.listens_for(engine, 'checkin')
    def _returned(_dbapi, record):
        done = record.info.pop('kept_done', None)
        if done:
            _count(done)

    @event.listens_for(engine, 'rollback')
    def _rolled_back(conn):
        conn.info.pop('kept_dirty', None)

    return state


def _state():
    from models.database import db
    engine = db.engine
    with _states_guard:
        if engine not in _states:
            _states[engine] = _watch(engine)
        return _states[engine]


def begin():
    """Note the versions a request starts with (``app.before_request``)."""
    from flask import g
    try:
        g._kept_start = _state().stamp()
    except Exception as e:                      # pragma: no cover - never break a page
        logger.debug('kept: %s', e)


def _uncommitted() -> bool:
    from models.database import db
    s = db.session
    if s.new or s.dirty or s.deleted:
        return True
    return bool(s.connection().info.get('kept_dirty'))


def _epoch(epoch):
    """What a result depends on besides the rows: the language (a charging
    stop nobody named is called in words) and the caller's own clock."""
    from services.i18n import get_language
    return get_language(), epoch() if epoch else None


def get(name, key, work, epoch=None):
    """``work()``, or its result from before while nothing it read changed.
    ``epoch`` is a function of the clock for results that also depend on it
    (the day): another value, another result."""
    try:
        from flask import g, has_request_context
        state = _state()
        if _uncommitted():
            return work()
        now = state.stamp()
        when = _epoch(epoch)
        if has_request_context():
            start = g.__dict__.setdefault('_kept_start', now)
            if start != now:
                return work()
    except Exception as e:                      # pragma: no cover - never break a page
        logger.debug('kept: %s', e)
        return work()
    full = (name, key)
    with state.guard:
        lock = state.locks.setdefault(full, threading.Lock())
    with lock:                                  # a second page waits instead of working it out as well
        hit = state.entries.get(full)
        if hit and hit['stamp'] == now and hit['epoch'] == when and time.monotonic() - hit['at'] < MAX_AGE:
            hit['asked'] = time.monotonic()
            return pickle.loads(hit['data'])
        result = work()
        if state.stamp() == now:
            data = pickle.dumps(result, pickle.HIGHEST_PROTOCOL)
            with state.guard:
                state.entries[full] = {'stamp': now, 'at': time.monotonic(), 'data': data,
                                       'work': work, 'epoch': when, 'epoch_of': epoch,
                                       'asked': hit['asked'] if hit and not has_request_context() else time.monotonic()}
                while len(state.entries) > MAX_ENTRIES:
                    old = min(state.entries, key=lambda k: state.entries[k]['asked'])
                    del state.entries[old]
        return result


def refresh():
    """Work out again what pages asked for lately and what has changed since:
    called after a sync, so the next page does not have to wait. Needs an app
    context; returns how many were renewed."""
    state, n = _state(), 0
    for (name, key), e in list(state.entries.items()):
        if time.monotonic() - e['asked'] > WANTED:
            state.entries.pop((name, key), None)
        elif e['stamp'] != state.stamp() or _epoch(e['epoch_of']) != e['epoch']:
            get(name, key, e['work'], e['epoch_of'])
            n += 1
    return n
