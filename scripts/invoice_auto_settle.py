#!/usr/bin/env python3
"""Dry run (default) or run of the self-settling of open invoice lines.

The tracker does this by itself at start and after every invoice import
(``services/invoice_import.auto_settle``). This script shows what it would do
on a database before an update — how many lines settle, how many stay open and
why, and the sums per year before and after — and can run it with a backup. It opens the models only (no migration, no
background services); the database must already be on the current schema.

    python scripts/invoice_auto_settle.py --data-dir /path/to/data           # dry run
    python scripts/invoice_auto_settle.py --data-dir /path/to/data --apply   # backup, then write

``--data-dir`` holds ``ev_tracker.db``. Work on a copy if you only want to look.
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--data-dir', required=True)
    ap.add_argument('--apply', action='store_true',
                    help='write (a database backup comes first); default is a dry run')
    ap.add_argument('--lines', action='store_true', help='list every settled line')
    args = ap.parse_args(argv)
    os.environ['EV_DATA_DIR'] = os.path.abspath(args.data_dir)
    os.environ.setdefault('SECRET_KEY', 'invoice-auto-settle')
    sys.path.insert(0, ROOT)
    # No ``create_app()``: it would migrate the database and start the
    # background services (vehicle sync and more). Only the models are needed.
    from flask import Flask
    from app import _get_battery_kwh, _get_charge_efficiency
    from config import Config
    from models.database import db
    app = Flask(__name__)
    app.config.from_object(Config)
    db.init_app(app)
    with app.app_context():
        from sqlalchemy import func
        from models.database import Charge, db
        from services import invoice_import as II

        def totals():
            rows = (db.session.query(func.strftime('%Y', Charge.date),
                                     func.count(), func.sum(Charge.total_cost))
                    .group_by(func.strftime('%Y', Charge.date)).all())
            return {y: {'charges': n, 'total_cost': round(float(s or 0), 2)}
                    for y, n, s in rows}
        before = totals()
        from import_gsheet import _backup_db_before_replace
        out = II.auto_settle(dry_run=not args.apply, backup_fn=_backup_db_before_replace,
                             backup_from=1,
                             battery_kwh_fn=lambda v: _get_battery_kwh(vehicle_id=v),
                             efficiency_fn=lambda v: _get_charge_efficiency(vehicle_id=v))
        after = totals()
        if not args.lines:
            out.pop('lines', None)
        out['totals_before'] = before
        out['totals_after'] = after
        print(json.dumps(out, indent=2, default=str, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
