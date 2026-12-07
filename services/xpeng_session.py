# -*- coding: utf-8 -*-
"""Hand an existing XPENG web session to the tracker — from the shell.

    python3 -m services.xpeng_session import --vehicle-id 2 < cookies.json
    python3 -m services.xpeng_session list
    python3 -m services.xpeng_session run --vehicle-id 2      # fetch soon
    python3 -m services.xpeng_session remove --vehicle-id 2

In a container: ``docker exec -i <container> python3 -m services.xpeng_session
import --vehicle-id 2 < cookies.json``. The session document
(``xpeng-web-cookies/1``, as written by a browser sign-in tool) is read from
STDIN — never from the command line, where every user of the machine could
read it. It is checked, reduced to the vendor's cookies, sealed with the
install's key (``services.session_vault``) and stored; the running app picks
it up within a minute and fetches.

Like ``services.readonly_token`` this talks to the database the running app
has open, without starting the app (which would start its background sync).
Nothing is ever printed of the session itself.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

from services import session_vault, xpeng_web
from services.readonly_token import _connect, _err, resolve_db_path

SOURCE = 'xpeng_web'


def _ts(d: datetime) -> str:
    return d.isoformat(sep=' ', timespec='microseconds')


def _has_table(conn) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                             "AND name='vendor_accounts'").fetchone())


def cmd_import(conn, a, data_dir) -> int:
    raw = sys.stdin.read(2_000_000)
    try:
        doc = xpeng_web.clean_doc(json.loads(raw))
    except (ValueError, xpeng_web.BadSession) as exc:
        _err(f"error: not a usable session document ({exc})")
        return 2
    if not conn.execute("SELECT 1 FROM vehicles WHERE id = ?", (a.vehicle_id,)).fetchone():
        _err(f"error: no vehicle with id {a.vehicle_id}")
        return 2
    sealed = session_vault.seal(json.dumps(doc), data_dir=data_dir)
    now = datetime.now()
    with conn:
        row = conn.execute("SELECT id FROM vendor_accounts WHERE vehicle_id = ? AND source = ?",
                           (a.vehicle_id, SOURCE)).fetchone()
        if row:
            conn.execute(
                "UPDATE vendor_accounts SET session_enc = ?, enabled = 1, last_session = 'new', "
                "last_detail = NULL, expired_since = NULL, run_requested_at = ?, updated_at = ? "
                "WHERE id = ?", (sealed, _ts(now), _ts(now), row[0]))
        else:
            conn.execute(
                "INSERT INTO vendor_accounts (vehicle_id, source, session_enc, enabled, "
                "last_session, run_requested_at, created_at, updated_at) "
                "VALUES (?, ?, ?, 1, 'new', ?, ?, ?)",
                (a.vehicle_id, SOURCE, sealed, _ts(now), _ts(now), _ts(now)))
    _err(f"session stored for vehicle {a.vehicle_id} ({len(doc['cookies'])} cookies); "
         "the app fetches within a minute")
    return 0


def cmd_list(conn, a, data_dir) -> int:
    rows = conn.execute(
        "SELECT vehicle_id, last_session, last_run_at, last_ok_at, enabled, "
        "session_enc IS NOT NULL FROM vendor_accounts WHERE source = ? ORDER BY vehicle_id",
        (SOURCE,)).fetchall()
    for r in rows:
        print(json.dumps({'vehicle_id': r[0], 'session': r[1], 'last_run_at': r[2],
                          'last_ok_at': r[3], 'enabled': bool(r[4]), 'has_session': bool(r[5])}))
    return 0


def cmd_run(conn, a, data_dir) -> int:
    with conn:
        n = conn.execute("UPDATE vendor_accounts SET run_requested_at = ? "
                         "WHERE vehicle_id = ? AND source = ? AND session_enc IS NOT NULL",
                         (_ts(datetime.now()), a.vehicle_id, SOURCE)).rowcount
    if not n:
        _err(f"error: no stored session for vehicle {a.vehicle_id}")
        return 2
    _err("run requested; the app fetches within a minute")
    return 0


def cmd_remove(conn, a, data_dir) -> int:
    with conn:
        n = conn.execute("DELETE FROM vendor_accounts WHERE vehicle_id = ? AND source = ?",
                         (a.vehicle_id, SOURCE)).rowcount
    print('removed' if n else 'none')
    return 0


COMMANDS = {'import': cmd_import, 'list': cmd_list, 'run': cmd_run, 'remove': cmd_remove}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='python3 -m services.xpeng_session',
                                 description=__doc__.split('\n\n')[0])
    ap.add_argument('command', choices=sorted(COMMANDS))
    ap.add_argument('--vehicle-id', type=int)
    a = ap.parse_args(argv)
    if a.command in ('import', 'run', 'remove') and not a.vehicle_id:
        _err('error: --vehicle-id is required')
        return 2
    path = resolve_db_path()
    conn = _connect(path)
    try:
        if not _has_table(conn):
            _err("error: this database has no vendor_accounts table yet — "
                 "start the app once on v3.0.221 or newer")
            return 2
        return COMMANDS[a.command](conn, a, os.path.dirname(os.path.abspath(path)))
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())
