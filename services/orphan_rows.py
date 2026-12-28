# -*- coding: utf-8 -*-
"""Give rows without a car to the primary car, on every start.

A row without ``vehicle_id`` (written before the car existed, by an old
import or an older app) is missing from every per-car view and shows up only
when all cars are selected.

``vehicle_trips`` is unique per (car, start time). When the same day was
fetched once without and once with a car, one plain UPDATE hits that
constraint and SQLite undoes the whole statement: a single duplicate kept
ALL trips of that installation without a car, on every start, for good. So
the duplicates are merged first: the row with a car keeps its values and
takes over only what it lacks, the copy without a car goes. Every removed
row is written to ``data_heal_log`` before.
"""
from __future__ import annotations

import json
import logging

from sqlalchemy import text

logger = logging.getLogger(__name__)

#: Tables with a unique (car, start time); the value is the time column.
_UNIQUE_TIME = {'vehicle_trips': 'start_time'}

#: Columns that identify a row rather than describe it.
_KEYS = ('id', 'vehicle_id', 'start_time', 'trip_date', 'source', 'fetched_at')


def _merge_duplicates(db, table: str, vehicle_id: int) -> int:
    """Merge rows without a car into the row of ``vehicle_id`` (or the first
    row without a car) that starts at the same moment. Number removed."""
    from services.vehicle_data_heal import _ensure_log, _log_change

    when = _UNIQUE_TIME[table]
    rows = db.session.execute(text(
        f'SELECT * FROM {table} WHERE {when} IN ('
        f' SELECT {when} FROM {table} WHERE vehicle_id IS NULL OR vehicle_id = :vid'
        f' GROUP BY {when} HAVING COUNT(*) > 1)'
        f' AND (vehicle_id IS NULL OR vehicle_id = :vid)'
        f' ORDER BY {when}, vehicle_id IS NULL, id'), {'vid': vehicle_id}).mappings().all()
    if not rows:
        return 0
    _ensure_log(db)
    removed, keep = 0, None
    for r in rows:
        if keep is None or keep[when] != r[when]:
            keep = dict(r)
            continue
        fill = {k: v for k, v in r.items()
                if k not in _KEYS and v is not None and keep.get(k) is None}
        for col, val in fill.items():
            db.session.execute(text(f'UPDATE {table} SET {col} = :v WHERE id = :id'),
                               {'v': val, 'id': keep['id']})
            _log_change(db, 'orphan_merge', table, keep['id'], col, None, val)
            keep[col] = val
        _log_change(db, 'orphan_duplicate', table, r['id'], '*',
                    json.dumps(dict(r), default=str), None)
        db.session.execute(text(f'DELETE FROM {table} WHERE id = :id'), {'id': r['id']})
        removed += 1
    return removed


def adopt(db, vehicle_id: int, tables) -> dict:
    """Assign all rows without a car to ``vehicle_id``, table by table. A
    failure in one table leaves that table as it was. Returns what changed."""
    changed = {}
    for table in tables:
        try:
            orphans = db.session.execute(text(
                f'SELECT COUNT(*) FROM {table} WHERE vehicle_id IS NULL')).scalar()
            if not orphans:
                continue
            merged = (_merge_duplicates(db, table, vehicle_id)
                      if table in _UNIQUE_TIME else 0)
            res = db.session.execute(text(
                f'UPDATE {table} SET vehicle_id = :vid WHERE vehicle_id IS NULL'),
                {'vid': vehicle_id})
            db.session.commit()
            changed[table] = {'assigned': res.rowcount, 'merged': merged}
        except Exception as e:  # noqa: BLE001 - the app must start either way
            db.session.rollback()
            logger.warning('orphan-row backfill on %s skipped: %s', table, e)
    if changed:
        logger.info('rows without a car assigned to vehicle %s: %s', vehicle_id, changed)
    return changed
