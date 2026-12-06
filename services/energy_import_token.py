# -*- coding: utf-8 -*-
"""Create, revoke and inspect the token of the daily energy-report import.

    python3 -m services.energy_import_token new      # prints the token, once
    python3 -m services.energy_import_token off      # switches the import off
    python3 -m services.energy_import_token status   # 'on' or 'off'

In a container: ``docker exec <container> python3 -m services.energy_import_token new``.
Same rules as ``services.readonly_token``: only the SHA-256 is stored, ``new``
writes the token to stdout and nothing else, a new token replaces the old one.
The token can only feed ``POST /api/energy-days/import``.
"""
from __future__ import annotations

import secrets
import sys
from datetime import datetime

from services.energy_days import TOKEN_CREATED_KEY, TOKEN_HASH_KEY
from services.readonly_api import hash_token
from services.readonly_token import _connect, _err, _set, resolve_db_path


def cmd_new(conn) -> int:
    token = secrets.token_urlsafe(32)
    with conn:
        _set(conn, TOKEN_HASH_KEY, hash_token(token))
        _set(conn, TOKEN_CREATED_KEY, datetime.now().isoformat(timespec='seconds'))
    sys.stdout.write(token + '\n')
    sys.stdout.flush()
    _err("energy import token created; the previous one (if any) no longer works")
    return 0


def cmd_off(conn) -> int:
    with conn:
        conn.execute("DELETE FROM app_config WHERE key IN (?, ?)",
                     (TOKEN_HASH_KEY, TOKEN_CREATED_KEY))
    print('off')
    return 0


def cmd_status(conn) -> int:
    row = conn.execute("SELECT value FROM app_config WHERE key = ?",
                       (TOKEN_HASH_KEY,)).fetchone()
    print('on' if row and (row[0] or '').strip() else 'off')
    return 0


COMMANDS = {'new': cmd_new, 'off': cmd_off, 'status': cmd_status}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1 or argv[0] not in COMMANDS:
        _err("usage: python3 -m services.energy_import_token new|off|status")
        return 2
    conn = _connect(resolve_db_path())
    try:
        return COMMANDS[argv[0]](conn)
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())
