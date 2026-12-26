# -*- coding: utf-8 -*-
"""A backup is only worth something if it can be read back.

Round trip through the app's own backup path (``services.db_guard.
copy_live_db``: SQLite's online backup API, never a file copy):

  1. boot a real instance, fill EVERY table with rows;
  2. back up the live database while the app still holds it open (WAL);
  3. restore into a fresh instance folder and compare table by table
     (row count and the full content);
  4. an old backup (newest tables and columns removed, as a release a few
     versions back would have written it) is restored, the newest app
     version is booted on it, its migrations run, no row is lost.

Everything lives in temporary folders; no live instance is touched.
Run with:  python3 -m pytest tests/test_sicherung_rund.py
"""
import os
import sqlite3
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

ROWS = 3
# Tables/columns added in the latest releases: an older backup lacks them.
NEW_TABLES = ('fuel_prices', 'fx_rates', 'charge_fuel_ref')
NEW_CHARGE_COLUMNS = ('charge_start_min', 'charge_end_min')


def _boot(fresh_app_modules, data_dir):
    fresh_app_modules(('app', 'config'), EV_DATA_DIR=str(data_dir),
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'sicherung-test')
    from app import create_app
    return create_app()


def _tables(con):
    return [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def _fill(con):
    """Give every table ROWS rows of invented data (foreign keys are not
    enforced on this connection, uniqueness is met by per-row values)."""
    for t in _tables(con):
        cols = con.execute(f'PRAGMA table_info("{t}")').fetchall()
        con.execute(f'DELETE FROM "{t}"')
        for i in range(1, ROWS + 1):
            names, vals = [], []
            for _cid, name, ctype, _nn, _dflt, pk in cols:
                ct = (ctype or '').upper()
                names.append(f'"{name}"')
                if pk and 'INT' in ct:
                    vals.append(i)
                elif 'INT' in ct or 'BOOL' in ct:
                    vals.append(i)
                elif any(k in ct for k in ('REAL', 'FLOAT', 'NUMERIC', 'DOUBLE')):
                    vals.append(i + 0.5)
                elif 'DATETIME' in ct or 'TIMESTAMP' in ct:
                    vals.append('2026-01-%02d 10:00:00.000000' % i)
                elif ct == 'DATE':
                    vals.append('2026-01-%02d' % i)
                elif 'BLOB' in ct:
                    vals.append(b'blob%d' % i)
                else:
                    vals.append(f'{t}.{name}.{i}')
            con.execute(
                f'INSERT INTO "{t}" ({",".join(names)}) VALUES ({",".join("?" * len(vals))})',
                vals)
    con.commit()


def _dump(path):
    con = sqlite3.connect(path)
    try:
        out = {}
        for t in _tables(con):
            out[t] = sorted(con.execute(f'SELECT * FROM "{t}"').fetchall(), key=repr)
        return out
    finally:
        con.close()


def _table_report(label, before, after):
    lines = ['%-40s %8s %8s' % (label, 'before', 'after')]
    for t in sorted(before):
        lines.append('%-40s %8d %8d' % (t, len(before[t]), len(after.get(t, []))))
    print('\n'.join(lines))


def test_backup_restore_roundtrip_every_table(fresh_app_modules, tmp_path):
    from services.db_guard import copy_live_db
    live_dir = tmp_path / 'live'
    live_dir.mkdir()
    app = _boot(fresh_app_modules, live_dir)
    live = live_dir / 'ev_tracker.db'
    with app.app_context():
        from models.database import db
        con = db.engine.raw_connection()
        try:
            _fill(sqlite3.connect(live))
        finally:
            con.close()
        before = _dump(live)
        assert before and all(len(r) == ROWS for r in before.values()), \
            'every table must be filled before the backup'

        # the app's own path, while the app still has the database open
        backup = copy_live_db(live, tmp_path / 'sicherung.db')

    assert not os.path.exists(str(backup) + '.part')
    for side in ('-wal', '-shm'):
        assert not os.path.exists(str(backup) + side), 'a backup is one file'
    chk = sqlite3.connect(backup)
    try:
        assert chk.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    finally:
        chk.close()

    # fresh instance folder: restore = put the file in place, start the app
    fresh_dir = tmp_path / 'fresh'
    fresh_dir.mkdir()
    os.replace(backup, fresh_dir / 'ev_tracker.db')
    # the restored file itself is identical, table by table
    restored = _dump(fresh_dir / 'ev_tracker.db')
    for t, rows in before.items():
        assert restored.get(t) == rows, f'{t}: restored file differs'
    app2 = _boot(fresh_app_modules, fresh_dir)
    with app2.app_context():
        from models.database import db
        db.session.remove()
        db.engine.dispose()
    after = _dump(fresh_dir / 'ev_tracker.db')
    _table_report('round trip', before, after)

    # after the start of a fresh instance on it: no row lost (the start adds
    # default settings and its self-heal may correct values, so only the
    # count is compared here; the content was compared on the file above)
    for t, rows in before.items():
        assert t in after, f'table {t} lost'
        assert len(after[t]) >= len(rows), f'{t}: rows lost'


def test_old_backup_migrates_without_losing_rows(fresh_app_modules, tmp_path):
    from services.db_guard import copy_live_db
    live_dir = tmp_path / 'live'
    live_dir.mkdir()
    app = _boot(fresh_app_modules, live_dir)
    live = live_dir / 'ev_tracker.db'
    with app.app_context():
        from models.database import db
        db.session.remove()
        db.engine.dispose()
    con = sqlite3.connect(live)
    _fill(con)
    con.close()
    old = copy_live_db(live, tmp_path / 'alt.db')

    # turn the copy into an older release's backup
    con = sqlite3.connect(old)
    for t in NEW_TABLES:
        con.execute(f'DROP TABLE IF EXISTS "{t}"')
    for c in NEW_CHARGE_COLUMNS:
        con.execute(f'ALTER TABLE charges DROP COLUMN {c}')
    con.execute("DELETE FROM app_config WHERE key LIKE '%fuel%'") if 'app_config' in _tables(con) and \
        'key' in [r[1] for r in con.execute('PRAGMA table_info(app_config)')] else None
    con.commit()
    con.close()
    before = _dump(old)
    assert not set(NEW_TABLES) & set(before)

    restored_dir = tmp_path / 'restored'
    restored_dir.mkdir()
    os.replace(old, restored_dir / 'ev_tracker.db')
    app3 = _boot(fresh_app_modules, restored_dir)
    with app3.app_context():
        from models.database import db
        db.session.remove()
        db.engine.dispose()
    path = restored_dir / 'ev_tracker.db'
    after = _dump(path)
    _table_report('old backup + migrations', before, after)

    for t, rows in before.items():
        assert t in after, f'table {t} lost by the migration'
        # migrations may add columns/rows (new defaults); old rows stay
        assert len(after[t]) >= len(rows), f'{t}: rows lost by the migration'
    con = sqlite3.connect(path)
    try:
        cols = [r[1] for r in con.execute('PRAGMA table_info(charges)')]
        assert all(c in cols for c in NEW_CHARGE_COLUMNS)
        assert all(t in _tables(con) for t in NEW_TABLES)
        assert con.execute('SELECT COUNT(*) FROM charges').fetchone()[0] >= ROWS
        assert con.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    finally:
        con.close()
