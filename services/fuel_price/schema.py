"""Tables of the fuel-price cascade: a safety copy first, then the check.

``db.create_all()`` adds the three tables (``fuel_prices``, ``fx_rates``,
``charge_fuel_ref``) to an existing database. Before it does,
``backup_before_create`` takes one consistent copy of the live database with
SQLite's online backup API (``db_guard.copy_live_db``, never a file copy:
the WAL would be missing). ``finish`` runs after the other migrations and
makes sure the tables and their key exist, also on a database an older
release migrated and a newer one is booted on again.
"""
from __future__ import annotations

import logging
import os
import shutil
import sqlite3
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

TABLES = ('fuel_prices', 'fx_rates', 'charge_fuel_ref')
MARKER_KEY = 'fuel_price_schema'
MARKER_VALUE = '1'
TAG = 'spritpreise'


def _db_path(db) -> Optional[str]:
    try:
        url = db.engine.url
    except Exception:  # noqa: BLE001
        return None
    if url.get_backend_name() != 'sqlite':
        return None
    path = url.database
    if not path or path == ':memory:' or not os.path.exists(path):
        return None
    return path


def _tables(path: str) -> set:
    con = sqlite3.connect('file:%s?mode=ro' % path, uri=True, timeout=30.0)
    try:
        return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        con.close()


def backup_before_create(db, now: Optional[datetime] = None) -> Optional[str]:
    """Copy the live database once, before the fuel-price tables are added.

    Only for an existing install (it has ``charges``) that lacks one of the
    tables. Returns the path of the copy or None (fresh install, in-memory
    database, nothing to add, or the copy failed - the tables are only added,
    nothing existing is changed, so a failed copy never blocks the start)."""
    path = _db_path(db)
    if not path:
        return None
    try:
        have = _tables(path)
    except sqlite3.Error as exc:
        logger.warning('fuel-price tables: could not read the schema (%s)', exc)
        return None
    if 'charges' not in have or all(t in have for t in TABLES):
        return None
    try:
        need = os.path.getsize(path) + sum(
            os.path.getsize(path + s) for s in ('-wal',) if os.path.exists(path + s))
        free = shutil.disk_usage(os.path.dirname(os.path.abspath(path))).free
        if free < 2 * need:
            logger.warning('fuel-price tables: no safety copy, only %d MB free', free // 1048576)
            return None
        from services.db_guard import copy_live_db
        stamp = (now or datetime.now()).strftime('%Y%m%d-%H%M%S')
        dst = copy_live_db(path, '%s.vor-%s-%s.bak' % (path, TAG, stamp))
        os.chmod(dst, 0o600)
        logger.info('fuel-price tables: safety copy %s', os.path.basename(dst))
        return dst
    except Exception as exc:  # noqa: BLE001
        logger.warning('fuel-price tables: safety copy failed (%s), adding the tables anyway', exc)
        return None


def finish(db) -> list:
    """After the other migrations: create what is missing (tables and the
    key index), set the marker. Returns the names created now."""
    from sqlalchemy import inspect
    from models.database import AppConfig, ChargeFuelRef, ChargeFuelRefLog, FuelPrice, FxRate
    made = []
    insp = inspect(db.engine)
    have = set(insp.get_table_names())
    for model in (FuelPrice, FxRate, ChargeFuelRef, ChargeFuelRefLog):
        if model.__tablename__ not in have:
            model.__table__.create(db.engine, checkfirst=True)
            made.append(model.__tablename__)
    from sqlalchemy.schema import CreateIndex
    with db.engine.begin() as conn:
        for idx in FuelPrice.__table__.indexes:
            conn.execute(CreateIndex(idx, if_not_exists=True))
    if AppConfig.get(MARKER_KEY) != MARKER_VALUE:
        AppConfig.set(MARKER_KEY, MARKER_VALUE)
    return made
