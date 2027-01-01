"""EV Charge Tracker - Main Flask Application."""
if __name__ == '__main__':
    # First of all: the imports below take seconds, and a stop signal must
    # end the app during them too. See services/shutdown.py.
    from services import shutdown as _shutdown
    _shutdown.install()

import io
import json
import re
import os
import shutil
import subprocess
import sys
import logging
from datetime import datetime, date, timedelta
from pathlib import Path
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, send_file, session, make_response, send_from_directory

# Make stdout/stderr tolerant of Unicode (Windows cmd with legacy code pages
# would otherwise UnicodeEncodeError on our startup banner and emoji-heavy
# log lines). Python 3.7+ exposes reconfigure on TextIOWrapper.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

from models.database import (
    db, Charge, AppConfig, ThgQuota, VehicleSync,
    ParkingEvent, MaintenanceEntry,
)
from config import Config, DATA_DIR
from services.i18n import t
from services import friendly_error as _fe
from services import units as _units
from services import thg_reminder as _thg_reminder
from services.co2_backfill import missing_co2_filter as _missing_co2_filter
from services.entsoe_service import scrub as _entsoe_scrub

def mirror_primary_vehicle_to_legacy_config(v) -> bool:
    """Copy the primary vehicle's settings into the legacy AppConfig keys.

    The app reads a vehicle's brand and credentials from TWO places: the
    ``vehicles`` row, and a set of flat ``vehicle_api_*`` keys in
    AppConfig that the single-vehicle code paths still use — the
    dashboard's live status route among them.

    That is one fact in two places, and it drifted the moment something
    wrote only one of them: the Škoda changeover form updated the vehicle
    row, so the background sync correctly used the official API while the
    dashboard kept talking to the retiring one. Both looked fine on their
    own.

    So the copying happens here, once, and every caller that changes a
    vehicle's credentials calls it. Returns True when anything changed.
    """
    from models.database import AppConfig as _AC, Vehicle as _V
    if v is None:
        return False
    primary = (_V.query.filter_by(is_archived=False).order_by(_V.id.asc()).first()
               or _V.query.order_by(_V.id.asc()).first())
    if primary is None or primary.id != v.id:
        return False

    changed = False

    def _set(key, val):
        nonlocal changed
        val = '' if val is None else str(val)
        if (_AC.get(key, '') or '') != val:
            _AC.set(key, val)
            changed = True

    _set('car_model', v.name)
    _set('battery_kwh', v.battery_kwh)
    _set('battery_soh_baseline', v.battery_soh_baseline)
    _set('battery_co2_per_kwh', v.battery_co2_per_kwh)
    _set('max_ac_kw', v.max_ac_kw)
    _set('fossil_co2_per_km', v.fossil_co2_per_km)
    _set('recuperation_kwh_per_km', v.recuperation_kwh_per_km)
    _set('vehicle_api_brand', v.api_brand or '')
    _set('vehicle_api_username', v.api_username or '')
    # Only when there is one: an empty password must not erase a stored
    # credential that the form simply did not resend.
    if v.api_password:
        _set('vehicle_api_password', v.api_password)
    _set('vehicle_api_pin', v.api_pin or '')
    _set('vehicle_api_region', v.api_region or '')
    _set('vehicle_api_vin', v.api_vin or '')
    return changed


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# In-memory log ring buffer for the /logs page
from services.log_service import install as _install_log_ring, set_request_logging as _set_req_log
_install_log_ring(level=logging.INFO)
# Werkzeug access logging defaults to OFF (user can toggle on /logs page)
_set_req_log(False)

# CarConnectivity's Skoda MQTT connector repeatedly logs
# "Could not connect (Not authorized)" at ERROR level when the MQTT
# token channel is blocked by MySkoda. We poll via HTTPS and do not
# rely on MQTT push, so the failures are harmless — silence them to
# keep the live-logs page readable.
logging.getLogger('carconnectivity.connectors.skoda.mqtt').setLevel(logging.CRITICAL)
logging.getLogger('carconnectivity.connectors.volkswagen.mqtt').setLevel(logging.CRITICAL)
logging.getLogger('carconnectivity.connectors.seatcupra.mqtt').setLevel(logging.CRITICAL)
logging.getLogger('carconnectivity.connectors.audi.mqtt').setLevel(logging.CRITICAL)


def _pip_error_summary(result) -> str:
    """Pull the *meaningful* failure line out of a failed pip run.

    pip prints a cosmetic ``[notice] To update, run: pip install --upgrade
    pip`` as the very last stderr line on almost every invocation. The old
    code did ``stderr.split('\\n')[-1]`` and so surfaced exactly that notice
    to the user (seen in a user's screenshot), hiding the real cause. Here we drop
    the notice / bare-warning / blank lines from both streams and prefer the
    lines that actually name the error (ERROR:, conflict, could not, no
    matching distribution, …) so the operator sees *why* it failed.
    """
    lines = []
    for stream in (result.stderr, result.stdout):
        for ln in (stream or '').splitlines():
            s = ln.strip()
            if not s:
                continue
            low = s.lower()
            if low.startswith('[notice]') or low.startswith('warning:'):
                continue
            lines.append(s)
    signal = ('error', 'could not', 'conflict', 'no matching distribution',
              'cannot install', 'requires', 'incompatible')
    err_lines = [l for l in lines if any(k in l.lower() for k in signal)]
    picked = (err_lines or lines)[-3:]
    return ' — '.join(picked) if picked else 'pip install fehlgeschlagen'


def create_app(config_class=Config):
    # ── Update safety net (must run BEFORE anything else) ─────────
    # If the previous boot was an update and we've already crashed N
    # times, this will restore the pre-update backup and os._exit(0)
    # so the supervisor picks up the rolled-back files. Must run
    # before db.create_all() — a broken migration is exactly the kind
    # of thing that should trigger a rollback.
    try:
        from services.update_service import pre_boot_rollback_check
        pre_boot_rollback_check()
    except SystemExit:
        raise
    except Exception as _e:
        # Never let the safety net itself bring the app down.
        logger.error(f'pre_boot_rollback_check failed (continuing): {_e}')

    app = Flask(__name__)
    app.config.from_object(config_class)
    db.init_app(app)
    # Permanent sessions: cookie survives browser restarts; stays valid 30 days.
    from datetime import timedelta as _td
    app.permanent_session_lifetime = _td(days=30)
    # Session cookie: not readable by scripts, not sent on cross-site
    # sub-requests. ``Secure`` stays off on purpose: instances are served
    # over plain HTTP inside a private network as well as over HTTPS.
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

    with app.app_context():
        # v3.0.111: WAL + busy timeout BEFORE create_all() — the
        # migration block below is itself a long series of writes, and
        # it must not lock out the request threads that start serving
        # moments later.
        try:
            from config import SQLITE_BUSY_TIMEOUT_MS
            from models.database import init_sqlite_pragmas
            init_sqlite_pragmas(app, busy_timeout_ms=SQLITE_BUSY_TIMEOUT_MS)
        except Exception as _e:
            logger.warning(f'SQLite pragma setup failed (continuing): {_e}')
        # A "disk I/O error" (the -wal/-shm files were taken away under the
        # running app) heals by dropping the pool; /api/health reads the
        # database for real. See services/db_guard.py.
        try:
            from services import db_guard as _db_guard
            _db_guard.install(app, db)
        except Exception as _e:
            logger.warning(f'database guard not installed (continuing): {_e}')

        # Fuel-price tables (services/fuel_price): one consistent copy of
        # the live database before create_all() adds them to an install.
        try:
            from services.fuel_price import schema as _fp_schema
            _fp_schema.backup_before_create(db)
        except Exception as _e:
            logger.warning(f"fuel-price tables: safety copy step failed (continuing): {_e}")

        db.create_all()
        # Migrate: add charge_hour column if missing
        from sqlalchemy import inspect, text
        inspector = inspect(db.engine)
        columns = [c['name'] for c in inspector.get_columns('charges')]
        if 'charge_hour' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN charge_hour INTEGER'))
            db.session.commit()
        if 'odometer' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN odometer INTEGER'))
            db.session.commit()
        # v3.0.64: charge_end_hour — enables time-weighted CO2 across
        # the full charging window, not just the start-hour snapshot.
        if 'charge_end_hour' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN charge_end_hour INTEGER'))
            db.session.commit()
        # v3.0.200: minutes inside the charge start/end hour (NULL = :00).
        for _col in ('charge_start_min', 'charge_end_min'):
            if _col not in columns:
                db.session.execute(text(f'ALTER TABLE charges ADD COLUMN {_col} INTEGER'))
                db.session.commit()
        # v3.0.92: co2_attempts — bounds ENTSO-E backfill retries per
        # charge. Prior versions poisoned a row to co2_g_per_kwh=0 after
        # a single failed lookup ("mark as attempted"), which (a) froze a
        # physically-impossible 0 g/kWh onto grid charges and (b) meant
        # the row was never re-fetched once ENTSO-E published its data a
        # day or two later — leaving whole days without CO2. The backfill
        # now treats NULL *and* 0 as "missing" and retries up to
        # CO2_MAX_ATTEMPTS times across boots instead.
        if 'co2_attempts' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN co2_attempts INTEGER DEFAULT 0'))
            db.session.commit()
        # v3.0.116: co2_estimated — marks a value that came from the
        # fallback estimate instead of the grid platform, so the UI can
        # say so and the backfill knows the row still wants the real
        # number.
        if 'co2_estimated' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN co2_estimated BOOLEAN DEFAULT 0'))
            db.session.commit()

        # Migrate: add extended history columns to vehicle_syncs
        sync_columns = [c['name'] for c in inspector.get_columns('vehicle_syncs')]
        _new_sync_cols = [
            ('battery_12v_percent', 'INTEGER'),
            ('battery_soh_percent', 'REAL'),
            ('total_regenerated_kwh', 'REAL'),
            ('regen_cumulative_kwh', 'REAL'),
            ('consumption_30d_kwh_per_100km', 'REAL'),
            ('location_lat', 'REAL'),
            ('location_lon', 'REAL'),
            # v2.28.11: ECU-side GPS timestamp for PE staleness filter.
            # Without this, Hyundai's cached "echo" of last-known GPS
            # pollutes the ParkingEvent state machine with phantom moves.
            ('location_last_updated_at', 'DATETIME'),
            # Car-side capture time (naive local), only where the connector
            # states it; dates a stop's arrival.
            ('captured_at', 'DATETIME'),
            # v3.0.231: last poll that confirmed the row unchanged.
            ('confirmed_at', 'DATETIME'),
        ]
        for col_name, col_type in _new_sync_cols:
            if col_name not in sync_columns:
                db.session.execute(text(f'ALTER TABLE vehicle_syncs ADD COLUMN {col_name} {col_type}'))

        # v3.0.167: the BMS energy counters get their own columns.
        _obd_columns = [c['name'] for c in inspector.get_columns('obd_readings')]
        for col_name in ('cumulative_charge_kwh', 'cumulative_discharge_kwh'):
            if col_name not in _obd_columns:
                db.session.execute(text(f'ALTER TABLE obd_readings ADD COLUMN {col_name} REAL'))

        # Migrate: add location columns to charges (for Ladestationen-Memory)
        if 'location_lat' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN location_lat REAL'))
        if 'location_lon' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN location_lon REAL'))
        if 'location_name' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN location_name VARCHAR(200)'))
        # Migrate: add operator column to charges (Anbieter/CPO, v2.19.0)
        if 'operator' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN operator VARCHAR(64)'))

        # Migrate: add Zusatzkosten columns to charges (v2.28.59) — Startgebühr
        # (one-off Vorgangskosten / Grundgebühr-Anteil) and Blockiergebühr
        # (Strafgebühr für zu langes Stehen / Säulenblockade).
        if 'start_fee_eur' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN start_fee_eur REAL'))
        if 'blocking_fee_eur' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN blocking_fee_eur REAL'))
        # v3.0.245: where the price per kWh came from ('tariff' = provider tariff).
        if 'price_source' not in columns:
            db.session.execute(text('ALTER TABLE charges ADD COLUMN price_source VARCHAR(16)'))
        # Tariff tables: the tariff behind a price and where the provider of
        # the station came from (services/tariff_store.py). All nullable, an
        # existing row means "not known".
        for _col, _typ in (('tariff_id', 'INTEGER'), ('tariff_price_id', 'INTEGER'),
                           ('price_snapshot_json', 'TEXT'),
                           ('operator_source', 'VARCHAR(24)'),
                           ('operator_confidence', 'VARCHAR(8)'),
                           ('currency', 'VARCHAR(3)')):
            if _col not in columns:
                db.session.execute(text(f'ALTER TABLE charges ADD COLUMN {_col} {_typ}'))
        db.session.execute(text(
            'CREATE INDEX IF NOT EXISTS ix_charges_tariff_id ON charges (tariff_id)'))

        # Migrate: an estimated price is marked as one (services/price_estimate.py)
        for _col, _typ in (('cost_estimated', 'BOOLEAN DEFAULT 0'),
                           ('price_quality', 'VARCHAR(8)'),
                           ('price_basis_json', 'TEXT')):
            if _col not in columns:
                db.session.execute(text(f'ALTER TABLE charges ADD COLUMN {_col} {_typ}'))
                db.session.commit()

        # Migrate: needs_review flag (v3.0.18) — set on auto-detected
        # charges (car charged somewhere but the user forgot to start a
        # session in the app). The row is created from the is_charging
        # window so the user can correct/confirm it; the History view
        # highlights it red until edited+saved.
        if 'needs_review' not in columns:
            db.session.execute(text(
                'ALTER TABLE charges ADD COLUMN needs_review BOOLEAN DEFAULT 0'))
        # v3.0.231: why an auto charge wants checking (codes, translated on
        # display — see services/charge_kind.py).
        if 'review_reason' not in columns:
            db.session.execute(text(
                'ALTER TABLE charges ADD COLUMN review_reason VARCHAR(120)'))
        # v3.0.232: discounts — price before the discount and the amount
        # taken off. total_cost stays the net figure everything reads.
        for _dc in ('gross_cost', 'discount_eur'):
            if _dc not in columns:
                db.session.execute(text(f'ALTER TABLE charges ADD COLUMN {_dc} REAL'))
        # Charging-invoice import — where a price came from.
        if 'invoice_mark' not in columns:
            db.session.execute(text(
                'ALTER TABLE charges ADD COLUMN invoice_mark VARCHAR(8)'))
        if 'invoice_item_id' not in columns:
            db.session.execute(text(
                'ALTER TABLE charges ADD COLUMN invoice_item_id INTEGER'))
            db.session.execute(text(
                'CREATE INDEX IF NOT EXISTS ix_charges_invoice_item_id '
                'ON charges (invoice_item_id)'))

        # ── v3.0.127: the wallbox link ────────────────────────────────
        # charges keeps a pointer to the meter's reading of the same charge;
        # vehicles keep which wallbox they charge on. Both nullable, both
        # meaningless until someone sets up the link, so nothing needs
        # backfilling — an install that never connects a meter carries two
        # empty columns and behaves exactly as before.
        if 'wallbox_charge_id' not in columns:
            db.session.execute(text(
                'ALTER TABLE charges ADD COLUMN wallbox_charge_id INTEGER'))
            db.session.execute(text(
                'CREATE INDEX IF NOT EXISTS ix_charges_wallbox_charge_id '
                'ON charges (wallbox_charge_id)'))
            db.session.commit()
        try:
            veh_columns = [c['name'] for c in inspector.get_columns('vehicles')]
            if 'wallbox_link_enabled' not in veh_columns:
                db.session.execute(text(
                    'ALTER TABLE vehicles ADD COLUMN wallbox_link_enabled '
                    'BOOLEAN NOT NULL DEFAULT 0'))
            if 'wallbox_device_key' not in veh_columns:
                db.session.execute(text(
                    'ALTER TABLE vehicles ADD COLUMN wallbox_device_key VARCHAR(64)'))
            # v3.0.148: "nothing else charges on this box" — a statement
            # only the owner can make. Defaults to 0, so an existing install
            # behaves exactly as before until someone ticks it.
            if 'wallbox_exclusive' not in veh_columns:
                db.session.execute(text(
                    'ALTER TABLE vehicles ADD COLUMN wallbox_exclusive '
                    'BOOLEAN NOT NULL DEFAULT 0'))
            # Comparison fuel car (services/ice_suggest): the electric car's
            # power and curb weight, and the name/origin of the chosen fuel
            # car. All NULL on existing installs - nothing changes until
            # someone picks one.
            for _col, _ddl in (('power_kw', 'FLOAT'), ('curb_kg', 'FLOAT'),
                               ('fossil_ref_label', 'VARCHAR(120)'),
                               ('fossil_ref_source', 'VARCHAR(16)'),
                               ('fossil_ref_fuel', 'VARCHAR(12)'),
                               ('fossil_l_per_100km', 'FLOAT')):
                if _col not in veh_columns:
                    db.session.execute(text(
                        'ALTER TABLE vehicles ADD COLUMN %s %s' % (_col, _ddl)))
            # v3.0.129: the undo of an adopted measurement also has to put the
            # review flag and the charge type back.
            wb_columns = [c['name'] for c in inspector.get_columns('wallbox_charges')]
            if 'prev_needs_review' not in wb_columns:
                db.session.execute(text(
                    'ALTER TABLE wallbox_charges ADD COLUMN prev_needs_review BOOLEAN'))
            if 'prev_charge_type' not in wb_columns:
                db.session.execute(text(
                    'ALTER TABLE wallbox_charges ADD COLUMN prev_charge_type VARCHAR(2)'))
            if 'undone_at' not in wb_columns:
                db.session.execute(text(
                    'ALTER TABLE wallbox_charges ADD COLUMN undone_at DATETIME'))
            if 'prev_co2_g_per_kwh' not in wb_columns:
                db.session.execute(text(
                    'ALTER TABLE wallbox_charges ADD COLUMN '
                    'prev_co2_g_per_kwh INTEGER'))
            db.session.commit()
        except Exception:
            pass  # fresh install — create_all() built them correctly already

        # Tariff network (services/tariff_pricing.py): further providers whose
        # stations count as the tariff's own network. NULL = only the issuer.
        try:
            _tariff_columns = [c['name'] for c in inspector.get_columns('tariffs')]
            if _tariff_columns and 'network' not in _tariff_columns:
                db.session.execute(text('ALTER TABLE tariffs ADD COLUMN network TEXT'))
                db.session.commit()
            # Prices by time of day (minutes after midnight, NULL = all day)
            _price_columns = [c['name'] for c in inspector.get_columns('tariff_prices')]
            for _col in ('time_from', 'time_to'):
                if _price_columns and _col not in _price_columns:
                    db.session.execute(text(f'ALTER TABLE tariff_prices ADD COLUMN {_col} INTEGER'))
                    db.session.commit()
        except Exception:
            db.session.rollback()   # fresh install — create_all() built it already

        # Migrate: add last_seen_at to parking_events
        try:
            parking_columns = [c['name'] for c in inspector.get_columns('parking_events')]
            if 'last_seen_at' not in parking_columns:
                db.session.execute(text('ALTER TABLE parking_events ADD COLUMN last_seen_at DATETIME'))
        except Exception:
            pass  # table might not exist yet on a fresh install — create_all() will handle it

        # Migrate: add raw_json to geocode_cache (v2.28.17, stores full
        # Nominatim response so short address format can evolve without
        # forcing another API round-trip)
        try:
            geocode_columns = [c['name'] for c in inspector.get_columns('geocode_cache')]
            if 'raw_json' not in geocode_columns:
                db.session.execute(text('ALTER TABLE geocode_cache ADD COLUMN raw_json TEXT'))
        except Exception:
            pass  # table might not exist yet on a fresh install

        # Migrate: add regen_kwh_per_100km + consumption_kwh_per_100km
        # to vehicle_trips (v3.0.55, fed by the MySkoda daily aggregate).
        try:
            vt_columns = [c['name'] for c in inspector.get_columns('vehicle_trips')]
            if 'regen_kwh_per_100km' not in vt_columns:
                db.session.execute(text(
                    'ALTER TABLE vehicle_trips ADD COLUMN regen_kwh_per_100km REAL'))
            if 'consumption_kwh_per_100km' not in vt_columns:
                db.session.execute(text(
                    'ALTER TABLE vehicle_trips ADD COLUMN consumption_kwh_per_100km REAL'))
        except Exception:
            pass  # fresh install — create_all() handles it

        # ── v3.0.109: vehicle_trips uniqueness per vehicle ────────────
        # Old schema had a bare UNIQUE(start_time). In a multi-vehicle
        # fleet two cars can legitimately start a trip at the same second,
        # and the ingest code scopes its dedup check by vehicle_id — so the
        # second car's INSERT tripped the global constraint and rolled back
        # the whole daily reconcile ("UNIQUE constraint failed:
        # vehicle_trips.start_time"). SQLite stores a column-level UNIQUE as
        # an internal auto-index that DROP INDEX can't touch, so we rebuild
        # the table with the composite UNIQUE(vehicle_id, start_time). The
        # new constraint is strictly looser than the old one, so existing
        # rows always satisfy it — the copy can't fail on duplicates.
        if AppConfig.get('vehicle_trips_uq_composite_v3_0_109', '') != 'done':
            try:
                vt_cols = {c['name'] for c in inspector.get_columns('vehicle_trips')}
            except Exception:
                vt_cols = set()  # fresh install — create_all built it correctly already
            rebuild_ok = True
            if vt_cols:
                # Detect the old bare-start_time unique (constraint or auto-index).
                needs_rebuild = False
                try:
                    for uc in inspector.get_unique_constraints('vehicle_trips'):
                        if uc.get('column_names') == ['start_time']:
                            needs_rebuild = True
                    for ix in inspector.get_indexes('vehicle_trips'):
                        if ix.get('unique') and ix.get('column_names') == ['start_time']:
                            needs_rebuild = True
                except Exception as _e:
                    logger.warning(f"v3.0.109 vehicle_trips inspect failed: {_e}")
                if needs_rebuild:
                    try:
                        db.session.execute(text('''
                            CREATE TABLE vehicle_trips_new (
                                id INTEGER NOT NULL PRIMARY KEY,
                                vehicle_id INTEGER REFERENCES vehicles(id),
                                trip_date DATE NOT NULL,
                                start_time DATETIME NOT NULL,
                                drive_minutes INTEGER,
                                idle_minutes INTEGER,
                                distance_km FLOAT,
                                avg_speed_kmh FLOAT,
                                max_speed_kmh INTEGER,
                                regen_kwh_per_100km FLOAT,
                                consumption_kwh_per_100km FLOAT,
                                source VARCHAR(32),
                                fetched_at DATETIME,
                                CONSTRAINT uq_vehicle_trips_vehicle_start
                                    UNIQUE (vehicle_id, start_time)
                            )'''))
                        db.session.execute(text('''
                            INSERT INTO vehicle_trips_new
                                (id, vehicle_id, trip_date, start_time, drive_minutes,
                                 idle_minutes, distance_km, avg_speed_kmh, max_speed_kmh,
                                 regen_kwh_per_100km, consumption_kwh_per_100km, source, fetched_at)
                            SELECT id, vehicle_id, trip_date, start_time, drive_minutes,
                                 idle_minutes, distance_km, avg_speed_kmh, max_speed_kmh,
                                 regen_kwh_per_100km, consumption_kwh_per_100km, source, fetched_at
                            FROM vehicle_trips'''))
                        db.session.execute(text('DROP TABLE vehicle_trips'))
                        db.session.execute(text(
                            'ALTER TABLE vehicle_trips_new RENAME TO vehicle_trips'))
                        # Recreate the non-unique lookup indexes.
                        db.session.execute(text(
                            'CREATE INDEX IF NOT EXISTS ix_vehicle_trips_vehicle_id '
                            'ON vehicle_trips (vehicle_id)'))
                        db.session.execute(text(
                            'CREATE INDEX IF NOT EXISTS ix_vehicle_trips_trip_date '
                            'ON vehicle_trips (trip_date)'))
                        db.session.execute(text(
                            'CREATE INDEX IF NOT EXISTS ix_vehicle_trips_start_time '
                            'ON vehicle_trips (start_time)'))
                        db.session.commit()
                        logger.info(
                            "v3.0.109: rebuilt vehicle_trips with composite "
                            "UNIQUE(vehicle_id, start_time)")
                    except Exception as _e:
                        db.session.rollback()
                        rebuild_ok = False
                        logger.error(f"v3.0.109 vehicle_trips rebuild failed: {_e}")
            if rebuild_ok:
                AppConfig.set('vehicle_trips_uq_composite_v3_0_109', 'done')

        # Migrate: SoC + place names at both ends of a trip (v3.0.199, from
        # Leapmotor Mate's trips export). Must stay BELOW the v3.0.109
        # rebuild above: that one recreates vehicle_trips with a fixed
        # column list and would drop these columns again on the same boot.
        # A fresh inspector, because the rebuild changed the table under the
        # cached one.
        try:
            vt_columns = {c['name'] for c in inspect(db.engine).get_columns('vehicle_trips')}
            if vt_columns:
                for col_name, col_type in (('start_soc', 'REAL'), ('end_soc', 'REAL'),
                                           ('start_place', 'VARCHAR(120)'),
                                           ('end_place', 'VARCHAR(120)')):
                    if col_name not in vt_columns:
                        db.session.execute(text(
                            f'ALTER TABLE vehicle_trips ADD COLUMN {col_name} {col_type}'))
                db.session.commit()
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"v3.0.199 vehicle_trips SoC/place columns: {_e}")

        # Migrate: add Erstzulassung + gross battery capacity to vehicles
        # (v3.0.74). first_registered_at drives the certificate's calendar
        # age / degradation benchmark; battery_kwh_gross is the informational
        # brutto pack size printed alongside the usable net capacity.
        try:
            veh_columns = [c['name'] for c in inspector.get_columns('vehicles')]
            if 'first_registered_at' not in veh_columns:
                db.session.execute(text('ALTER TABLE vehicles ADD COLUMN first_registered_at DATE'))
            if 'battery_kwh_gross' not in veh_columns:
                db.session.execute(text('ALTER TABLE vehicles ADD COLUMN battery_kwh_gross REAL'))
            # v3.0.154: cell chemistry + cells in series for the battery page.
            if 'battery_chemistry' not in veh_columns:
                db.session.execute(text('ALTER TABLE vehicles ADD COLUMN battery_chemistry VARCHAR(16)'))
            if 'battery_cells_series' not in veh_columns:
                db.session.execute(text('ALTER TABLE vehicles ADD COLUMN battery_cells_series INTEGER'))
            # v3.0.155: which unit the car's cloud speaks + when its miles
            # history was converted (services/unit_history).
            if 'distance_source_unit' not in veh_columns:
                db.session.execute(text('ALTER TABLE vehicles ADD COLUMN distance_source_unit VARCHAR(2)'))
            if 'history_unit_fixed_at' not in veh_columns:
                db.session.execute(text('ALTER TABLE vehicles ADD COLUMN history_unit_fixed_at DATETIME'))
            # v3.0.121: per-vehicle remote-control opt-in for the official
            # Škoda API. NOT NULL DEFAULT 0 on purpose — an upgrade must
            # never hand an existing install a capability to move a real
            # car that nobody asked for.
            if 'remote_control_enabled' not in veh_columns:
                db.session.execute(text(
                    'ALTER TABLE vehicles ADD COLUMN remote_control_enabled '
                    'BOOLEAN NOT NULL DEFAULT 0'))
            # Pleos: the key's end date as shown in the portal (optional).
            if 'api_key_valid_until' not in veh_columns:
                db.session.execute(text(
                    'ALTER TABLE vehicles ADD COLUMN api_key_valid_until VARCHAR(10)'))
        except Exception:
            pass  # fresh install — create_all() handles it

        db.session.commit()

        # Scale fix v1 (shipped in v2.5.4): the pre-v2.5.4 code stored
        # total_regenerated_kwh as raw/10, so v1 divided existing rows by 10.
        # That was not enough — the raw API value (Kia/Hyundai) is actually
        # in Wh, so the correct divisor is /1000 end-to-end. v2 applies the
        # remaining /10 on top of v1 to reach /100 total for pre-v2.5.4 rows
        # and /10 for v2.5.4 rows, so either path lands on raw/1000 kWh.
        # v3.0.65 cleanup — supersedes v3.0.64's. Two fixes worth
        # re-running for:
        #   (a) The unit bug in _get_pv_co2 (missing kg→g conversion)
        #       wrote PV CO2 = 0 for every install with default-ish
        #       settings. Recompute every PV charge from the now-
        #       correct formula.
        #   (b) The 441 g/kWh ghost (v3.0.15 fallback to "previous
        #       charge's CO2") could land on ANY historical charge,
        #       not just recent or needs_review=True ones. Null
        #       co2_g_per_kwh on EVERY non-PV charge so the backfill
        #       thread re-queries ENTSO-E end-to-end with the new
        #       window logic. The backfill respects ENTSO-E rate
        #       limits (2 s per request) so a few-hundred-charge
        #       history will take several minutes; that's fine — it
        #       runs as a daemon and only blocks itself.
        # v3.0.200: charges filed from Leapmotor Mate / a data export carry
        # their exact window in the note — read the minutes out of it once.
        if AppConfig.get('charge_min_backfill_v3_0_200', '') != 'done':
            try:
                from services.charge_time import backfill_from_markers
                _n_min = backfill_from_markers(db)
                db.session.commit()
                AppConfig.set('charge_min_backfill_v3_0_200', 'done')
                logger.info(f"v3.0.200: minutes read from the note of {_n_min} charges")
            except Exception as _e:
                db.session.rollback()
                logger.warning(f"v3.0.200 minute backfill failed (will retry): {_e}")
        # v3.0.224: a car with a vendor energy report gets its recuperation
        # rate from it (rolling 30 days). Idempotent on every start: writes
        # only an empty setting or the value it wrote itself, never one the
        # owner typed in; nothing is stored that cannot be recomputed.
        try:
            from models.database import Vehicle as _RV
            from services.vehicle_figures import refresh_auto_recup_rate
            _changed = [v.id for v in _RV.query.all() if refresh_auto_recup_rate(v.id)]
            db.session.commit()
            if _changed:
                logger.info(f"v3.0.224: recuperation rate taken from the energy report for vehicle(s) {_changed}")
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"v3.0.224 recuperation rate from report skipped: {_e}")
        if AppConfig.get('co2_v3_0_65_cleanup', '') != 'done':
            grid = (Charge.query
                .filter(Charge.charge_type != 'PV',
                        Charge.co2_g_per_kwh.isnot(None))
                .all())
            for c in grid:
                c.co2_g_per_kwh = None
                c.co2_kg = None
            try:
                pv_co2 = _get_pv_co2()
            except Exception:
                pv_co2 = None
            pv_count = 0
            if pv_co2 is not None:
                try:
                    pv_charges = Charge.query.filter_by(charge_type='PV').all()
                    for pc in pv_charges:
                        pc.co2_g_per_kwh = pv_co2
                        pc.co2_estimated = False
                        if pc.kwh_loaded:
                            pc.co2_kg = round(pc.kwh_loaded * pv_co2 / 1000, 2)
                    pv_count = len(pv_charges)
                except Exception as _e:
                    logger.warning(f"PV CO2 recompute failed: {_e}")
            db.session.commit()
            AppConfig.set('co2_v3_0_65_cleanup', 'done')
            logger.info(
                f"Applied v3.0.65 CO2 cleanup: nulled {len(grid)} grid "
                f"entries (backfill will refresh ALL of history) + "
                f"recomputed {pv_count} PV charges at {pv_co2} g/kWh"
            )
            # Kick the backfill thread immediately so the user doesn't
            # have to click anything — it'll grind through history at
            # ~2 s per charge under ENTSO-E's rate limit.
            try:
                from services.co2_backfill import start_backfill as _sbk
                _sbk(app, force=True)
            except Exception as _e:
                logger.warning(f"Could not auto-start CO2 backfill: {_e}")

        # ── v3.0.114 one-off: unfreeze charges the retry cap wrote off ──
        # Until now nothing re-ran the backfill between restarts, so a
        # charge could burn all CO2_MAX_ATTEMPTS lookups during the few
        # runs it did see — typically while ENTSO-E had not published
        # its day yet — and was then skipped forever, silently. Now that
        # every vehicle sync kicks the backfill (and a charge from today
        # no longer costs an attempt), give those rows their budget back
        # exactly once. The self-heal below picks them straight up.
        if AppConfig.get('co2_v3_0_114_attempt_reset', '') != 'done':
            try:
                from services.co2_backfill import reset_attempts_for_missing
                unfrozen = reset_attempts_for_missing(app)
                AppConfig.set('co2_v3_0_114_attempt_reset', 'done')
                if unfrozen:
                    logger.info(
                        f"v3.0.114: gave {unfrozen} charge(s) their CO2 "
                        f"retry budget back"
                    )
            except Exception as _e:
                logger.warning(f"v3.0.114 CO2 attempt reset failed: {_e}")

        # ── v3.0.142 one-off: drop 12 V sentinel readings ────────────
        # A 12 V percentage above 100 is not a measurement. After work on
        # the 12 V battery the ECU answers 255 (0xFF, "no value") until it
        # has calibrated again — on one Kia install for nine syncs across 18
        # hours. Those rows drew a 255 % spike in the history plot, and
        # ``sync_service.is_12v_low`` reads the newest stored value, so one
        # of them would have reported a healthy battery and released the
        # force-refresh guard. Only this one column is cleared; every other
        # value of those syncs stays, and the untouched payload remains in
        # ``raw_json``, so nothing is actually lost.
        if AppConfig.get('v12v_sentinel_cleanup') != 'done':
            try:
                from models.database import VehicleSync as _VS
                _bad = (_VS.query
                        .filter(_VS.battery_12v_percent.isnot(None))
                        .filter((_VS.battery_12v_percent > 100)
                                | (_VS.battery_12v_percent < 0))
                        .all())
                for _row in _bad:
                    _row.battery_12v_percent = None
                db.session.commit()
                AppConfig.set('v12v_sentinel_cleanup', 'done')
                if _bad:
                    logger.info(
                        "v3.0.142: cleared %d implausible 12 V reading(s) "
                        "(raw payload kept)" % len(_bad)
                    )
            except Exception as _e:
                logger.warning(f"v3.0.142 12 V cleanup failed: {_e}")

        # ── v3.0.144: festsitzende Unknown-Platzhalter befreien ───────
        # Ein ``_open_unknown``-Platzhalter (Sentinel 0,0, label
        # 'unknown') wartet darauf, von einem Sync mit FRISCHEM GPS
        # aufgewertet zu werden. Bleibt das frische GPS aus — auf einer
        # Kia-Installation, weil die 12-V-Sperre jeden Force-Refresh
        # unterdrueckte — dann wartet er fuer immer, und weil er der
        # offene Parkvorgang ist, steht das ganze Fahrtenbuch. Gemessen:
        # 25 h offen, waehrenddessen 57 km gefahren.
        #
        # Der Kilometerstand beweist, dass das Auto weitergefahren ist.
        # Genau dann (und nur dann) wird der Platzhalter geschlossen —
        # mit ``last_seen_at`` als Abfahrtszeit, wie es der Odo-Zweig in
        # trips_service auch tut. Ohne Odo-Beweis bleibt er offen: ein
        # Platzhalter fuer ein Auto, das wirklich noch dort steht, darf
        # nicht abgeraeumt werden.
        #
        # 🔴 v3.0.152: dieselbe Regel, nur ohne die Einschraenkung auf
        # 'unknown' — siehe ``release_stuck_parking_events``. Das braucht eine
        # EIGENE Marke: die alte steht auf jeder Installation laengst auf
        # 'done', der Lauf kaeme sonst nie wieder vorbei. Die alte Marke bleibt
        # stehen, sie ist der Nachweis, dass der engere Lauf stattgefunden hat.
        if AppConfig.get('v3_0_152_stuck_pe_unstick') != 'done':
            try:
                from services.trips_service import (
                    release_stuck_parking_events as _release_stuck,
                )
                _befreit = _release_stuck()
                AppConfig.set('v3_0_152_stuck_pe_unstick', 'done')
                if _befreit:
                    logger.info(
                        "v3.0.152: released %d stuck parking event(s) "
                        "(odometer proved the car moved on)" % _befreit
                    )
            except Exception as _e:
                logger.warning(f"v3.0.152 stuck-PE unstick failed: {_e}")

        # ── v3.0.153: was die zweite Frischepruefung im Buch hinterlassen hat ──
        # Die Behebung in ``update_parking_from_sync`` wirkt ab dem naechsten
        # Sync. Die Halte, die der Fehler schon zusammengefaltet hat, liegen
        # weiter falsch im Buch — und die Fahrten dazu liegen vollstaendig in
        # ``vehicle_syncs``. Reparieren und Wiederherstellen sind zwei
        # Aufgaben; hier die zweite.
        #
        # Zwei getrennte Regeln, zwei getrennte Marken — damit die eine nicht
        # an der anderen haengt, wenn eine davon je erweitert werden muss. Und
        # beide Marken sind NEU: eine Regel unter einer Marke, die schon auf
        # 'done' steht, kommt nie wieder vorbei.
        if AppConfig.get('v3_0_153_halt_ohne_dauer') != 'done':
            try:
                from services.trips_service import (
                    repariere_halte_ohne_dauer as _rep_dauer,
                )
                _n = _rep_dauer()
                AppConfig.set('v3_0_153_halt_ohne_dauer', 'done')
                if _n:
                    logger.info(
                        "v3.0.153: repaired %d zero-length stay(s) from the "
                        "raw syncs that prove the car was still there" % _n
                    )
            except Exception as _e:
                logger.warning(f"v3.0.153 zero-length-stay repair failed: {_e}")

        if AppConfig.get('v3_0_153_zurueckdatierte_ankunft') != 'done':
            try:
                from services.trips_service import (
                    repariere_zurueckdatierte_ankunft as _rep_ankunft,
                )
                _n = _rep_ankunft()
                AppConfig.set('v3_0_153_zurueckdatierte_ankunft', 'done')
                if _n:
                    logger.info(
                        "v3.0.153: corrected %d ongoing stay(s) whose "
                        "location arrived hours and kilometres later" % _n
                    )
            except Exception as _e:
                logger.warning(f"v3.0.153 backdated-arrival repair failed: {_e}")

        # ── v3.0.146: die Luecke im Fahrtenbuch aus den Rohdaten fuellen ──
        # Wenn das Buch an einem Punkt stehengeblieben ist, liegen die Fahrten
        # danach trotzdem vollstaendig in ``vehicle_syncs`` — Ort, Zeit,
        # Kilometerstand. Gemessen auf einer Kia-Installation: 12 Syncs mit
        # frischem GPS, fuenf Fahrten, 61 km, die im Buch fehlten.
        #
        # 🔑 Die Signatur eines stehengebliebenen Buchs ist genau: der neueste
        # Parkvorgang ist GESCHLOSSEN und danach gibt es noch GPS-Syncs. Solange
        # er offen ist, laeuft das Buch und es gibt nichts nachzutragen — darum
        # ist das auf einer gesunden Installation ein Leerlauf.
        #
        # 🔴 Bewusst NICHT ``backfill_parking_events()``: ohne ``wipe`` spielt
        # das die ganze Historie erneut ein, mit ``wipe`` sind alle Etiketten,
        # Adressen und Favoriten weg. Hier wird nur das Fenster nach dem letzten
        # bekannten Ende wiederholt, und der Sync, der diesen Parkvorgang selbst
        # erzeugt hat, ist ausgeschlossen (sonst entstuende ein Doppel).
        if AppConfig.get('v3_0_146_pe_gap_replay') != 'done':
            try:
                from services.trips_service import replay_gap_for_every_vehicle
                _erg = replay_gap_for_every_vehicle()
                AppConfig.set('v3_0_146_pe_gap_replay', 'done')
                for _vid, _z in (_erg or {}).items():
                    _dazu = _z.get('events_after', 0) - _z.get('events_before', 0)
                    if _z.get('syncs_processed'):
                        logger.info(
                            "v3.0.146: trip-log gap replayed [vehicle %s]: "
                            "%d sync(s), %+d parking event(s)"
                            % (_vid, _z['syncs_processed'], _dazu))
            except Exception as _e:
                logger.warning(f"v3.0.146 gap replay failed: {_e}")

        # ── v3.0.196: "Unknown location" self-heal on every boot ───────
        # Placeholders whose place the raw syncs can prove (see
        # ``heal_unknown_stops``). Deliberately WITHOUT a done-flag: it is a
        # cheap, idempotent database pass, and a flag set once would never
        # pick up the next regression of the same shape.
        try:
            from services.trips_service import heal_unknown_stops
            _heil = heal_unknown_stops()
            if _heil.get('healed'):
                logger.info(
                    "v3.0.196: put a place on %d 'unknown' stop(s) from the "
                    "raw syncs (%s)" % (_heil['healed'], _heil))
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"unknown-stop self-heal failed: {_e}")

        # ── v3.0.280: data that provably belongs elsewhere ─────────────────
        # Rows of an archived car after its retirement date (moved to its
        # successor only with odometer proof) and the "SoH" that was a
        # three-month energy counter. Without a done-flag: idempotent and a
        # no-op on a clean database. Protocol + undo: table data_heal_log.
        try:
            from services import vehicle_data_heal as _vdh
            def _vdh_backup():
                from import_gsheet import _backup_db_before_replace
                return _backup_db_before_replace()
            _vdh_r = _vdh.run(backup_fn=_vdh_backup)
            if (_vdh_r['after_retirement']['moved'] or _vdh_r['derived_soh']['cleared']
                    or _vdh_r['after_retirement']['unclear']):
                logger.info("v%s data heal: %s" % (Config.APP_VERSION, _vdh_r))
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"v{Config.APP_VERSION} data heal failed: {_e}")

        # ── Charging invoices: lines that are clear settle themselves ──────
        # Open lines whose charge is unambiguous (one free charge that day,
        # energy fits) take the invoice price; the rest gets its reason. A
        # backup of the database comes first when it is more than a few
        # lines. Idempotent, a no-op without open lines.
        try:
            if os.environ.get('EV_NO_INVOICE_AUTO'):
                raise LookupError('switched off (EV_NO_INVOICE_AUTO)')
            from services import invoice_import as _inv_auto
            def _inv_backup():
                # imported only when needed: ``import_gsheet`` keeps its own
                # reference to the models and must not load at every start
                from import_gsheet import _backup_db_before_replace
                _backup_db_before_replace()
            _inv_erg = _inv_auto.auto_settle(
                backup_fn=_inv_backup,
                battery_kwh_fn=lambda vid: _get_battery_kwh(vehicle_id=vid),
                efficiency_fn=lambda vid: _get_charge_efficiency(vehicle_id=vid))
            if _inv_erg.get('auto'):
                logger.info("invoice lines settled at start: %s" % {
                    k: _inv_erg[k] for k in ('auto', 'open', 'reasons', 'years')})
        except LookupError:
            pass
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"invoice self-settle failed: {_e}")

        # ── v3.0.229: short and doubled stops (see ``consolidate_stops``) ──
        # After the unknown-stop heal, which may name stops that then turn out
        # to be the same place. Without a done-flag like the heal above: an
        # idempotent pass over the last 30 days, a no-op on a clean log.
        try:
            from services.trips_service import consolidate_stops
            _kons = consolidate_stops()
            if _kons.get('merged') or _kons.get('melted') or _kons.get('backdated'):
                logger.info(
                    "v3.0.229: driving log consolidated: %d short stop(s) "
                    "melted into drives, %d doubled stop(s) merged, %d "
                    "arrival(s) moved back" % (_kons['melted'], _kons['merged'],
                                               _kons['backdated']))
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"stop consolidation failed: {_e}")

        # ── v3.0.231: auto charges follow their stop (AC/DC, place, tariff) ──
        # Idempotent pass over the last 30 days, only charges nobody
        # confirmed (see ``heal_auto_charges``).
        try:
            _hc = heal_auto_charges()
            if _hc.get('changed') or _hc.get('stops'):
                logger.info(
                    "v3.0.231: %d open auto charge(s) re-derived (%d now DC), "
                    "%d charging stop departure SoC(s) raised"
                    % (_hc['changed'], _hc['to_dc'], _hc['stops']))
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"auto-charge healing failed: {_e}")

        # ── v3.0.306: open auto charges never run through the operator chain ──
        # ONCE per install: only needs_review charges without a price.
        try:
            if AppConfig.get('operator_backfill_v3_0_306', '') != 'done':
                from services.charge_kind import backfill_open_operators
                _bo = backfill_open_operators(_get_battery_kwh, _get_charge_efficiency)
                AppConfig.set('operator_backfill_v3_0_306', 'done')
                logger.info("v3.0.306: operator + tariff for %d open auto charge(s)" % _bo)
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"operator backfill failed (will retry): {_e}")

        # ── fuel-price cascade: tables + key, after the migrations above ──
        try:
            from services.fuel_price import schema as _fp_schema2
            _fp_made = _fp_schema2.finish(db)
            if _fp_made:
                logger.info("fuel-price tables created: %s" % ', '.join(_fp_made))
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"fuel-price tables check failed: {_e}")

        # ── v3.0.231: charges nobody filed, from SoC jumps of the last 30 days ──
        # ONCE per install (done-flag): a charge somebody deletes afterwards
        # must not come back on the next start. Only adds; anything already
        # filed near a jump stands (see ``heal_missed_charges``).
        try:
            if not AppConfig.get('heal_missed_charges_v3_0_231', ''):
                _hm = heal_missed_charges()
                AppConfig.set('heal_missed_charges_v3_0_231',
                              datetime.now().isoformat(timespec='seconds'))
                logger.info(
                    "v3.0.231: look-back over 30 days of readings: %d charge(s) "
                    "filed from SoC jumps (%d readings checked, %d car(s))"
                    % (_hm['created'], _hm['checked'], _hm['cars']))
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"missed-charge look-back failed: {_e}")

        # ── a price for every charge: estimate what nobody priced ──
        # At every start, for all cars and all years; marked as estimates and
        # never over a price somebody knows (services/price_estimate.py).
        try:
            from services import price_estimate as _pest
            _pe = _pest.refresh(_get_battery_kwh, _get_charge_efficiency)
            if _pe:
                logger.info("price estimates: %d charge(s) without a price updated" % _pe)
        except Exception as _e:
            db.session.rollback()
            logger.warning(f"price estimates failed: {_e}")

        # ── v3.0.92 CO2 self-heal on every boot ──────────────────────
        # The v3.0.65 cleanup above fires only once (guarded by its
        # AppConfig flag), so simply *deploying* a new version never
        # re-kicks the backfill — which is exactly why days kept showing
        # up without CO2 after an update. Meanwhile new charges keep
        # arriving, ENTSO-E publishes its grid mix a day or two late,
        # and the legacy poison-0 marker left whole days at
        # co2_g_per_kwh = 0. So kick the self-healing backfill on every
        # boot. It's a cheap no-op when nothing is missing (returns
        # False immediately), respects the co2_attempts cap so a
        # genuinely unfillable date is eventually dropped instead of
        # re-polled forever, and — thanks to the synchronous running
        # flag in start_backfill — won't double-spawn if the v3.0.65
        # cleanup above just kicked it.
        try:
            from services.co2_backfill import start_backfill as _sbk_heal
            if _sbk_heal(app, force=True):
                logger.info("v3.0.92 CO2 self-heal: backfill kicked on boot")
        except Exception as _e:
            logger.warning(f"CO2 self-heal boot kick failed: {_e}")

        # ── v3.0.127: the wallbox link polls quietly while the app runs ──
        # Started unconditionally; the loop itself checks whether a link is
        # configured on every tick, so switching it on in Settings takes
        # effect without a restart, and an install that never sets one up
        # runs a thread that sleeps.
        try:
            from services import shelly_link as _wl
            _wl.start_loop(app, specs=_wallbox_specs, pv_co2=_get_pv_co2)
            logger.info("Wallbox link: poll loop started")
        except Exception as _e:
            logger.warning(f"Wallbox link loop could not start: {_e}")

        # ── v3.0.221: the tracker reads the XPENG web energy report itself ──
        # Same shape as the wallbox loop: always started, sleeps while no
        # account is set up, so connecting one in Settings needs no restart.
        try:
            from services import xpeng_accounts as _xa
            if _xa.start_loop(app):
                logger.info("XPENG energy report: fetch loop started")
        except Exception as _e:
            logger.warning(f"XPENG energy report loop could not start: {_e}")

        # ── Country/region of a charge: a public border file (Natural Earth)
        # is fetched once and kept in the data folder; off in Settings or
        # with EV_GEO_BORDERS=off. Nothing about a charge is sent.
        try:
            from services import geo_region as _gr0
            if _gr0.start_loop(app):
                logger.info("Border file for charge regions: check started")
        except Exception as _e:
            logger.warning(f"Border file loop could not start: {_e}")

        # ── Exchange rates (ECB euro reference rates) for fuel prices in
        # another currency: fetched daily into fx_rates; off with
        # EV_FX_RATES=off. Nothing about a charge is sent.
        try:
            from services.fuel_price import fx as _fx0
            if _fx0.start_loop(app):
                logger.info("Exchange rates: daily check started")
        except Exception as _e:
            logger.warning(f"Exchange-rate loop could not start: {_e}")

        # ── Fuel price per charge (plan S5): the background run that gives
        # every charge its fuel price. It waits for the confirmation in the
        # dialog, or starts by itself seven days after it first waited; the
        # hooks on charges and cars and a slow loop give it its beat.
        try:
            from services.fuel_price import backfill as _fpb0, ui as _fpui
            _fpui.at_boot()            # one-time window: update or new install
            _fpb0.mark_pending()
            if _fpb0.start_loop(app):
                logger.info("Fuel price per charge: background loop started")
        except Exception as _e:
            logger.warning(f"Fuel price background loop could not start: {_e}")

        # ── Comparison fuel car: the catalogue is fetched by the app, not
        # shipped in the image. Checked monthly, downloaded only when the
        # source lists newer data; off in Settings or with EV_ICE_CATALOG=off.
        try:
            from services import ice_catalog as _ic
            if _ic.start_loop(app):
                logger.info("Fuel-car catalogue: monthly check started")
            # A car still on the EU mean gets its comparison fuel car by
            # itself (shipped table when nothing was downloaded yet).
            from services import ice_web as _iw0
            _n_auto = _iw0.auto_pick_all()
            if _n_auto:
                logger.info(f"Comparison car chosen automatically for {_n_auto} vehicle(s)")
        except Exception as _e:
            logger.warning(f"Fuel-car catalogue loop could not start: {_e}")

        # Did we come up on a different version than last time? That is
        # the only honest moment to say 'update installed': a container
        # that swapped its image left no process behind to report it.
        try:
            from services import notify_service
            _zustand = notify_service._state()
            _vorher = _zustand.get('running_version')
            if _vorher and _vorher != Config.APP_VERSION:
                notify_service.notify(
                    'update',
                    f"Now running {Config.APP_VERSION} (was {_vorher}).",
                    title='EV: update installed')
            if _vorher != Config.APP_VERSION:
                _zustand['running_version'] = Config.APP_VERSION
                notify_service._state_write(_zustand)
        except Exception as _e:
            logger.debug(f"version notice not sent: {_e}")

        # v3.0.167: the Kia/Hyundai profile stored the kWh counters as Ah.
        # The raw frames of every read are kept, so the counters are decoded
        # again from them — no guessing, no scaling of stored numbers.
        if AppConfig.get('v3_0_167_obd_zaehler_neu', '') != 'done':
            try:
                from services.battery_cert_service import obd_zaehler_neu_lesen
                _n = obd_zaehler_neu_lesen()
                AppConfig.set('v3_0_167_obd_zaehler_neu', 'done')
                if _n:
                    logger.info("v3.0.167: re-decoded the BMS counters of %d OBD read(s) "
                                "from their raw frames" % _n)
            except Exception as _e:
                db.session.rollback()
                logger.warning(f"v3.0.167 OBD counter re-decode failed: {_e}")

        if AppConfig.get('regen_scale_fix_v1', '') != 'done':
            db.session.execute(text(
                'UPDATE vehicle_syncs SET total_regenerated_kwh = total_regenerated_kwh / 10.0 '
                'WHERE total_regenerated_kwh IS NOT NULL'
            ))
            db.session.commit()
            AppConfig.set('regen_scale_fix_v1', 'done')
            logger.info("Applied regen scale fix v1: total_regenerated_kwh /= 10 on all rows")

        if AppConfig.get('regen_scale_fix_v2', '') != 'done':
            db.session.execute(text(
                'UPDATE vehicle_syncs SET total_regenerated_kwh = total_regenerated_kwh / 10.0 '
                'WHERE total_regenerated_kwh IS NOT NULL'
            ))
            # Wipe cumulative so the backfill below recomputes from the corrected series
            db.session.execute(text('UPDATE vehicle_syncs SET regen_cumulative_kwh = NULL'))
            db.session.commit()
            AppConfig.set('regen_scale_fix_v2', 'done')
            logger.info("Applied regen scale fix v2: final /10 to reach raw/1000 (Wh → kWh)")

        # Backfill regen_cumulative_kwh if any row is missing it.
        _missing = db.session.execute(text(
            'SELECT COUNT(*) FROM vehicle_syncs '
            'WHERE total_regenerated_kwh IS NOT NULL AND regen_cumulative_kwh IS NULL'
        )).scalar() or 0
        if _missing > 0:
            _backfill_regen_cumulative()
            logger.info(f"Backfilled regen_cumulative_kwh for {_missing} vehicle_syncs rows")

        # v3.0.234: the flat monthly provider fees become dated periods once
        # (idempotent; the old key stays, a copy of the database is taken).
        try:
            from services import operator_fees as _operator_fees
            _operator_fees.migrate()
        except Exception as _fee_exc:
            logger.warning("fee periods migration skipped: %s", _fee_exc)
        # Tariff tables: flat prices, price periods and fee periods move from
        # app_config into tariffs / tariff_prices / tariff_fees once (marker,
        # safety copy through the backup API, old keys stay untouched).
        try:
            from services import tariff_store as _tariff_store
            _tariff_store.migrate()
        except Exception as _tariff_exc:
            db.session.rollback()
            logger.warning("tariff tables migration skipped: %s", _tariff_exc)

        # ── v2.29.0 multi-vehicle migration ──────────────────────────
        # Goal: every Charge / VehicleSync / ParkingEvent / VehicleTrip
        # / MaintenanceEntry row carries vehicle_id; legacy installs
        # get exactly one Vehicle#1 seeded from AppConfig and all rows
        # backfilled to it. Idempotent — safe to run on every boot.
        _vehicle_migrate_inspector = inspect(db.engine)
        _vehicle_child_tables = (
            'charges', 'vehicle_syncs', 'parking_events',
            'vehicle_trips', 'maintenance_log', 'thg_quotas',
        )
        for _t in _vehicle_child_tables:
            try:
                _cols = [c['name'] for c in _vehicle_migrate_inspector.get_columns(_t)]
            except Exception:
                continue  # table doesn't exist yet — create_all already handled fresh installs
            if 'vehicle_id' not in _cols:
                db.session.execute(text(f'ALTER TABLE {_t} ADD COLUMN vehicle_id INTEGER REFERENCES vehicles(id)'))
        db.session.commit()

        # Seed Vehicle#1 from AppConfig once. Subsequent boots skip
        # this branch entirely so adding/removing vehicles via the UI
        # doesn't get clobbered.
        from models.database import Vehicle as _VehicleModel
        if _VehicleModel.query.count() == 0:
            def _f(key, default=None):
                v = AppConfig.get(key, default)
                if v is None or v == '':
                    return None
                try:
                    return float(str(v).replace(',', '.'))
                except (ValueError, TypeError):
                    return None
            # The make, not the connector key: 'homeassistant' is an
            # integration and 'kia_pleos' a route, neither is a make.
            from services.vehicle.maker import display_maker as _seed_maker
            _seed = _VehicleModel(
                name=(AppConfig.get('car_model', '') or 'Mein Auto').strip()[:64] or 'Mein Auto',
                brand=_seed_maker({'api_brand': (AppConfig.get('vehicle_api_brand', '') or '').strip(),
                                   'model': (AppConfig.get('car_model', '') or '').strip()}) or None,
                model=(AppConfig.get('car_model', '') or '').strip() or None,
                color='#0d6efd',  # Bootstrap primary; user can edit later
                battery_kwh=_f('battery_kwh'),       # nothing typed: by model
                battery_soh_baseline=_f('battery_soh_baseline', '100'),
                battery_co2_per_kwh=_f('battery_co2_per_kwh'),
                max_ac_kw=_f('max_ac_kw', '11'),
                fossil_co2_per_km=_f('fossil_co2_per_km', '164'),
                recuperation_kwh_per_km=_f('recuperation_kwh_per_km'),
                api_brand=(AppConfig.get('vehicle_api_brand', '') or '').strip() or None,
                api_username=(AppConfig.get('vehicle_api_username', '') or '').strip() or None,
                api_password=(AppConfig.get('vehicle_api_password', '') or '').strip() or None,
                api_pin=(AppConfig.get('vehicle_api_pin', '') or '').strip() or None,
                api_region=(AppConfig.get('vehicle_api_region', '') or '').strip() or None,
                api_vin=(AppConfig.get('vehicle_api_vin', '') or '').strip() or None,
                auto_sync=True,
                is_archived=False,
            )
            db.session.add(_seed)
            db.session.commit()
            logger.info(f"v2.29 migration: seeded Vehicle#{_seed.id} '{_seed.name}' from AppConfig")
            # Backfill all existing rows to the new Vehicle#1 in one
            # pass per table. Doing this with raw SQL keeps the
            # migration fast even on installs with thousands of rows
            # and avoids loading every ORM object into memory.
            for _t in _vehicle_child_tables:
                try:
                    db.session.execute(
                        text(f'UPDATE {_t} SET vehicle_id = :vid WHERE vehicle_id IS NULL'),
                        {'vid': _seed.id},
                    )
                except Exception as _e:
                    logger.warning(f"v2.29 backfill on {_t} skipped: {_e}")
            db.session.commit()
            logger.info(f"v2.29 migration: backfilled vehicle_id={_seed.id} on all child tables")

        # v3.0.123: repair installs where the vehicle row and the legacy
        # AppConfig keys disagree. The Škoda changeover form in 3.0.121
        # wrote only the row, so the background sync used the official
        # API while the dashboard's live status kept calling the old one
        # — with nothing on either screen to show that they differed.
        # Runs on every boot and does nothing once the two agree.
        try:
            from models.database import Vehicle as _MirV
            _mv = (_MirV.query.filter_by(is_archived=False)
                   .order_by(_MirV.id.asc()).first()
                   or _MirV.query.order_by(_MirV.id.asc()).first())
            if _mv is not None and mirror_primary_vehicle_to_legacy_config(_mv):
                db.session.commit()
                logger.info(
                    "Repaired legacy AppConfig keys from the primary vehicle "
                    f"(brand now '{_mv.api_brand}') — they had drifted apart")
        except Exception as _me:
            logger.warning(f"legacy AppConfig mirror check failed: {_me}")

        # v3.0 thg_quotas backfill — runs on every boot but no-ops once
        # filled. Needed for installs that already ran the v2.29 seed
        # block (so it won't fire again) but didn't yet have the
        # thg_quotas vehicle_id column.
        try:
            _primary = _VehicleModel.query.filter_by(is_archived=False).order_by(_VehicleModel.id.asc()).first()
            if _primary is not None:
                db.session.execute(
                    text('UPDATE thg_quotas SET vehicle_id = :vid WHERE vehicle_id IS NULL'),
                    {'vid': _primary.id},
                )
                db.session.commit()
        except Exception as _e:
            logger.warning(f"v3.0 thg_quotas backfill skipped: {_e}")

        # Rows that still carry no car (written by an old import or an older
        # app after the one-time seed above had already run, e.g. after a
        # rollback) would vanish from every per-car view. Give them the
        # primary car, table by table, on every boot; no-op once filled.
        try:
            if _primary is not None:
                from services.orphan_rows import adopt as _adopt_orphans
                _adopt_orphans(db, _primary.id,
                               [_t for _t in _vehicle_child_tables if _t != 'thg_quotas'])
        except Exception as _e:
            logger.warning(f"orphan-row backfill skipped: {_e}")

        # v3.0.155: a US Kia/Hyundai stored its history in miles under
        # ``_km`` columns. Convert it once, per car, before its first sync
        # under this version writes real km next to it. A failure leaves
        # everything as it was (one transaction) and is retried next boot.
        try:
            from services.unit_history import convert_miles_cars_on_start
            _conv = convert_miles_cars_on_start(db)
            if _conv:
                logger.warning(f"v3.0.155: miles history converted to km for vehicles {_conv}")
        except Exception as _e:
            db.session.rollback()
            logger.error(f"v3.0.155 miles history conversion skipped: {_e}")

        # v3.0.155: an install with data keeps the language, currency and
        # units it showed until now; only fresh ones detect from the browser.
        try:
            from services.units import settle_existing_install
            _settled = settle_existing_install(db)
            if _settled:
                logger.info(f"v3.0.155: region settings kept as they were: {_settled}")
        except Exception as _e:
            db.session.rollback()
            logger.error(f"v3.0.155 region settle skipped: {_e}")

    # Writing requests only from the app's own pages. First of all hooks, so
    # no route and no other hook runs for a refused request.
    from services.origin_guard import init_app as init_origin_guard
    init_origin_guard(app)

    register_routes(app)

    # Initialize i18n
    from services.i18n import init_app as init_i18n
    init_i18n(app)
    # v3.0.155: km or miles on every page (stored is always km)
    from services.units import init_app as init_units
    init_units(app)

    # Auto-backfill parking events from existing vehicle sync history if
    # the parking log is empty (e.g. fresh upgrade from a pre-fahrtenbuch
    # version, or a database where the hook didn't fire on most syncs).
    with app.app_context():
        try:
            from models.database import ParkingEvent, VehicleSync
            if ParkingEvent.query.count() == 0:
                if VehicleSync.query.filter(VehicleSync.location_lat.isnot(None)).count() > 0:
                    from services.trips_service import backfill_parking_events
                    summary = backfill_parking_events()
                    logger.info(f"Auto-backfilled parking events: {summary}")
        except Exception as e:
            logger.warning(f"Auto-backfill failed: {e}")

    # Set stable per-install session secret (for Flask signed session cookies).
    # Generated lazily on first call and persisted in AppConfig so sessions
    # survive restarts and updates.
    try:
        with app.app_context():
            from services.auth_service import get_or_create_session_secret
            app.secret_key = get_or_create_session_secret()
    except Exception as e:
        logger.warning(f"Session secret init failed, using Config.SECRET_KEY: {e}")
        app.secret_key = Config.SECRET_KEY

    # Auto-start vehicle sync if configured
    try:
        from services.vehicle.sync_service import start_sync
        start_sync(app)
    except Exception:
        pass

    # Background maintenance for legacy geocode cache entries (v2.28.18).
    # Trickle-converts pre-short-format addresses at ~1 per 2 s, backing
    # off to 60 s when Nominatim returns 429. Fire-and-forget.
    try:
        from services.geocode_service import start_address_maintenance
        start_address_maintenance(app)
    except Exception:
        pass

    # Honor persisted request-log toggle
    try:
        with app.app_context():
            if AppConfig.get('log_show_requests', 'false') == 'true':
                _set_req_log(True)
    except Exception:
        pass

    # v3.0.1: post-boot Tailscale kick. After a VM reboot tailscaled
    # often comes up before the LAN/DHCP is fully stable, ends up
    # cached on a stale path (DERP-only or no UPnP), and only
    # re-evaluates 30 min later on its own schedule. We trigger an
    # explicit ``tailscale netcheck`` 3× in the first 90 s after the
    # service starts so paths get re-discovered now, not after lunch.
    # All errors are swallowed so non-Tailscale deploys (Synology /
    # bare Pi without tailscale installed) ignore this silently.
    def _tailscale_kick():
        import time as _t
        import subprocess as _sp
        prev = 0
        for at_seconds in (15, 45, 90):
            _t.sleep(at_seconds - prev)
            prev = at_seconds
            try:
                _sp.run(['tailscale', 'netcheck'],
                        capture_output=True, timeout=20)
            except Exception:
                return  # tailscale not installed / not running — bail
    try:
        import threading as _th
        _th.Thread(target=_tailscale_kick, daemon=True,
                   name='tailscale-kick').start()
    except Exception:
        pass

    # v3.0.40: dynamic HTML pages must never be cached by the browser.
    # iOS Safari was holding onto a stale /input render for hours,
    # making the "tote Ladung" banner reappear after Verwerfen because
    # the user was looking at a cached page where the fix wasn't loaded
    # yet. no-store on text/html keeps dynamic state fresh — static
    # CSS/JS/images are unaffected.
    @app.after_request
    def _no_cache_dynamic_html(response):
        try:
            ct = (response.content_type or '').lower()
            if ct.startswith('text/html'):
                response.headers['Cache-Control'] = 'no-store, must-revalidate'
                response.headers['Pragma'] = 'no-cache'
                response.headers['Expires'] = '0'
        except Exception:
            pass
        return response

    from services import price_estimate_web as _price_estimate_web
    _price_estimate_web.register(app, battery_kwh_fn=_get_battery_kwh,
                                 efficiency_fn=_get_charge_efficiency)

    # Standard security headers on every response. ``setdefault`` so a
    # route that sets its own value keeps it. Framing is limited to the
    # app itself (not DENY): the OBD page shows its own certificate PDF in
    # an iframe. The referrer policy is ``same-origin`` rather than
    # ``no-referrer`` because forms are checked against their origin and a
    # POST would otherwise arrive with ``Origin: null``. The CSP is the
    # base set only (no script-src): pages rely on inline scripts.
    # ``object-src 'self'`` (not 'none'): the browser's PDF viewer inside
    # that iframe counts as a plugin, 'none' left the preview blank.
    @app.after_request
    def _security_headers(response):
        h = response.headers
        h.setdefault('X-Content-Type-Options', 'nosniff')
        h.setdefault('X-Frame-Options', 'SAMEORIGIN')
        h.setdefault('Referrer-Policy', 'same-origin')
        h.setdefault('Content-Security-Policy',
                     "frame-ancestors 'self'; base-uri 'self'; "
                     "object-src 'self'; form-action 'self'")
        return response

    return app


def _get_pv_co2():
    """Calculate PV CO2 in g/kWh from settings.

    Two input shapes are accepted:

    A. **v3.0.66 (preferred)** — the user enters their installed
       capacity ``pv_kwp`` and the system's **actual annual yield in
       kWh** (``pv_annual_yield_kwh``, total — no per-kWp arithmetic).
       Formula::

           g/kWh = prod_co2 (kg/kWp) × kwp × 1000 / (annual_yield × lifetime)

    B. **Legacy (≤ v3.0.65)** — only ``pv_yield_per_kwp`` is set
       (kWh/y per kWp). Formula::

           g/kWh = prod_co2 (kg/kWp) × 1000 / (yield_per_kwp × lifetime)

       Path B keeps installs that haven't visited Settings since the
       v3.0.66 form change working — they'll fall back here until the
       user fills in the new fields.

    Both paths return ``int(round(...))``. A zero on any required
    multiplier (kwp, annual, yield_per_kwp, lifetime) means "treat my
    PV as carbon-neutral" → return 0.
    """
    try:
        lifetime = float(AppConfig.get('pv_lifetime', '30'))
        prod_co2 = float(AppConfig.get('pv_production_co2', '700'))
        if lifetime <= 0 or prod_co2 < 0:
            return 0

        # Path A: kWp + actual annual yield (preferred new shape).
        kwp_raw = AppConfig.get('pv_kwp', '')
        annual_raw = AppConfig.get('pv_annual_yield_kwh', '')
        if kwp_raw and annual_raw:
            kwp = float(kwp_raw)
            annual = float(annual_raw)
            if kwp > 0 and annual > 0:
                return int(round(prod_co2 * kwp * 1000 / (annual * lifetime)))
            return 0  # explicit zero → carbon-neutral

        # Path B: legacy per-kWp yield. Kept so pre-v3.0.66 installs
        # keep producing sensible numbers until the user opens
        # Settings and fills in the new actual-yield field.
        legacy = AppConfig.get('pv_yield_per_kwp', '')
        if legacy:
            yp = float(legacy)
            if yp > 0:
                return int(round(prod_co2 * 1000 / (yp * lifetime)))
            return 0

        return 0
    except (ValueError, TypeError):
        return 23  # truly unparseable — modern-PV fallback


def _pv_annual_yield_for_form() -> str:
    """Pre-fill value for the v3.0.66 ``pv_annual_yield_kwh`` settings
    input. Prefers the new key; falls back to legacy values so an
    upgraded install opens Settings with their existing data visible
    in the new field instead of a blank.
    """
    new = AppConfig.get('pv_annual_yield_kwh', '')
    if new:
        return new
    kwp = AppConfig.get('pv_kwp', '')
    legacy_per_kwp = AppConfig.get('pv_yield_per_kwp', '')
    if legacy_per_kwp:
        # Both kWp + per-kWp present → user filled in both correctly.
        # Multiply to get annual total.
        try:
            if kwp:
                return str(int(round(float(kwp) * float(legacy_per_kwp))))
        except (ValueError, TypeError):
            pass
        # Only per-kWp filled in → likely the user typed their full
        # annual yield into that field (the old UI was ambiguous).
        return legacy_per_kwp
    return ''


def _get_vehicle_credentials():
    """Credentials from the legacy AppConfig mirror (primary vehicle).

    Only for installs with no vehicle rows — everything else goes
    through ``_active_vehicle_api``.
    """
    from services.vehicle.catalog import legacy_credentials
    return legacy_credentials()


def _credential_fields_for_ui():
    """Per-brand credential boxes, translated, ready for ``|tojson``.

    The connectors describe their fields in a language-neutral way — a
    ``label_key`` plus, where it helps, the manufacturer's own product
    name as ``context`` ("Bluelink", "MyŠkoda"). Proper nouns are not
    translated; everything around them is. That keeps six languages to
    about twenty keys instead of one per brand and field.
    """
    from services.vehicle.catalog import BRANDS, form_fields
    out = {}
    for b in BRANDS:
        felder = []
        for f in form_fields(b.key):
            ctx = f.get('context') or ''
            label = t(f['label_key'], context=ctx) if f.get('label_key') else f.get('label', '')
            if ctx and f.get('label_key'):
                label = f'{label} ({ctx})'
            hilfe = t(f['help_key'], context=ctx) if f.get('help_key') else (f.get('help') or '')
            felder.append({
                'column': f['column'],
                'label': label,
                'help': hilfe,
                'help_url': f.get('help_url', ''),
                'optional': bool(f.get('optional')),
                # A brand that names its choices gets a list, not a free
                # text box. Renault's region is a locale like "de_DE" and
                # MG's is lower-case "eu" — both are values nobody should
                # have to guess the spelling of.
                # Option labels are translated like field labels — the
                # hard-coded ones were German ("Frankreich") in every UI.
                'options': [dict(o, label=t(o['label_key']) if o.get('label_key') else o.get('label', ''))
                            for o in (f.get('options') or [])],
            })
        out[b.key] = felder
    return out


def _extras_context(only_service=False):
    """v3.0.270: the car's extra readings for the page in view. A single car
    gets its cards, the fleet view only the service reminders. Nothing is
    rendered for a source that delivers none of it."""
    from models.database import Vehicle
    from services.vehicle import extras as _vx
    from services.vehicle import capabilities as _caps
    out = {'vx': None, 'vx_span': {}, 'vx_banners': [], 'vx_only': 'service' if only_service else ''}
    try:
        picker = _active_vehicle_id()
        if isinstance(picker, int):
            ids = [picker]
            vw = _vx.view(picker)
        else:
            ids = [v.id for v in Vehicle.query.filter_by(is_archived=False).order_by(Vehicle.id.asc()).all()]
            vw = None
        out['vx_banners'] = _vx.banners(ids)
        if vw and only_service and not vw.get('service'):
            vw = None
        if vw:
            names = [n for n, on in (('service', vw['service']), ('tyres', vw['tyres']),
                                     ('charge', vw['charge'] or vw['aux'] or vw['battery_temp'] is not None
                                      or vw['parked_kwh'] is not None),
                                     ('system', vw['software'] or vw['data'])) if on]
            per_lg = 4 if len(names) == 4 else 3
            lg = _caps.grid_classes([1] * len(names), per_lg)
            md = _caps.grid_classes([1] * len(names), 2)
            out['vx_span'] = {n: f'col-12 col-md-{b} col-lg-{a}' for n, a, b in zip(names, lg, md)}
            out['vx'] = vw
    except Exception as e:
        logger.warning(f"vehicle extras context failed ({type(e).__name__}: {e})")
    return out


def _dashboard_cards(brand, dash_vid, vid_filter, vehicle_history, last_gps):
    """Card selection of the dashboard (v3.0.220), in one place.

    * ``caps`` — capability set of the car on the live card;
    * ``energy_cards`` — one per car in view with a vendor energy report
      (the picked car, or every active car of the fleet view);
    * ``vh_span`` / ``vh_map_span`` — the vehicle-history plots that have
      something to draw, with column widths that fill every row.
    """
    from datetime import date as _date
    from models.database import Vehicle
    from services import energy_days as _ed
    from services.vehicle import capabilities as _caps
    caps = _caps.capabilities(brand, dash_vid)
    energy_cards = []
    try:
        with_days = set(_ed.vehicles_with_days())
        if isinstance(vid_filter, int):
            vids = [vid_filter] if vid_filter in with_days else []
        else:
            vids = [v.id for v in Vehicle.query.filter(Vehicle.id.in_(with_days),
                                                       Vehicle.is_archived.is_(False))
                    .order_by(Vehicle.id.asc()).all()] if with_days else []
        for vid in vids:
            card = _ed.dashboard_card(vid)
            if card:
                v = db.session.get(Vehicle, vid)
                card['name'] = v.name if v else None
                energy_cards.append(card)
    except Exception as e:
        logger.warning(f"dashboard energy cards failed ({type(e).__name__}: {e})")
        energy_cards = []
    plots = _caps.history_plots((vehicle_history or {}).get('series')) if vehicle_history else []
    weights = [1] * len(plots) + ([2] if last_gps else [])
    lg = _caps.grid_classes(weights, 3)
    md = _caps.grid_classes(weights, 2)
    spans = [f'col-lg-{a} col-md-{b}' for a, b in zip(lg, md)]
    return {
        'caps': caps,
        'energy_cards': energy_cards,
        'vh_span': dict(zip(plots, spans)),
        'vh_map_span': spans[-1] if last_gps and spans else 'col-12',
        'today': _date.today(),
    }


def _active_vehicle_api(vehicle_id=None):
    """Which car does a dashboard request act on — and with whose key?

    Returns ``(brand, credentials, vehicle_id, vehicle)``; ``brand`` is
    ``''`` when nothing is configured.

    This exists because the picker used to decide only half the question.
    Every route that fetched live data read its brand and credentials
    from the flat ``vehicle_api_*`` keys in AppConfig — which mirror the
    **primary** vehicle and nothing else — and then stamped the row it
    got back with the id of the vehicle the picker was pointing at. So on
    a two-car install, switching to the second car showed the first car's
    battery, range and odometer under the second car's name, and wrote
    them into the second car's history. Measured on two dummy cars: with
    the picker on the Enyaq, ``/api/vehicle/status`` answered with the
    Kona's 37 750 km and stored it as the Enyaq's.

    Asking one question in two places is what made that possible, so it
    is asked once here: the connector and the stamp now come from the
    same answer and cannot disagree.

    The AppConfig fallback stays for the case it was written for — an
    install with no vehicle rows at all — and only for that.
    """
    from models.database import Vehicle
    from services.vehicle.catalog import credentials_of
    if vehicle_id is None:
        picked = _active_vehicle_id()
        vehicle_id = picked if isinstance(picked, int) else None
    v = db.session.get(Vehicle, vehicle_id) if isinstance(vehicle_id, int) else None
    if v is None:
        # Fleet view ('all') or no selection yet: act on the first
        # non-archived car, which is what the picker itself defaults to.
        v = (Vehicle.query.filter_by(is_archived=False)
             .order_by(Vehicle.id.asc()).first()
             or Vehicle.query.order_by(Vehicle.id.asc()).first())
    if v is None:
        return (AppConfig.get('vehicle_api_brand', '') or '',
                _get_vehicle_credentials(), None, None)
    return ((v.api_brand or '').strip().lower(), credentials_of(v), v.id, v)


def _vehicle_attr(vehicle_id, attr, fallback):
    """Generic helper: read a Vehicle field, falling back to a value
    when the vehicle row has it as None / missing / archived only.

    Resolution order:
      1. Explicit ``vehicle_id`` (int) → that vehicle's attr
      2. First non-archived vehicle's attr
      3. Any vehicle's attr (covers a fully-archived install)
      4. ``fallback`` value

    Used by ``_get_battery_kwh``, ``_get_max_ac_kw`` etc. so each
    helper has the same lookup semantics. ``fallback`` is the
    final defensive default when no vehicle row carries the field.
    """
    from models.database import Vehicle
    if isinstance(vehicle_id, int):
        v = db.session.get(Vehicle, vehicle_id)
        if v is not None and getattr(v, attr) is not None:
            return getattr(v, attr)
    v = (Vehicle.query.filter_by(is_archived=False)
         .order_by(Vehicle.id.asc()).first())
    if v is not None and getattr(v, attr) is not None:
        return getattr(v, attr)
    v = Vehicle.query.order_by(Vehicle.id.asc()).first()
    if v is not None and getattr(v, attr) is not None:
        return getattr(v, attr)
    return fallback


def _get_battery_kwh(vehicle_id=None):
    """Return battery capacity in kWh for the given (or active) vehicle.

    A charge is always measured against ITS OWN vehicle's battery. When that
    vehicle has no capacity yet the answer is the install-wide setting, never
    another car's value: until 06.12.2026 the XPENG row had no capacity, the
    lookup walked on to the archived Kia (64.8 kWh) and every loss on the new
    car was derived from the wrong pack (v3.0.223).

    Without a ``vehicle_id`` (page-level defaults) the first non-archived
    vehicle answers, as before. The last resort is the legacy
    ``AppConfig.battery_kwh`` and then the build-time default.
    """
    from models.database import Vehicle
    from services.vehicle_figures import primary_vehicle_id
    own = db.session.get(Vehicle, vehicle_id) if isinstance(vehicle_id, int) else None
    if own is not None:
        val = own.battery_kwh
    else:
        val = _vehicle_attr(vehicle_id, 'battery_kwh', None)
    if val:
        try:
            return float(val)
        except (ValueError, TypeError):
            pass
    # v3.0.224: the flat setting mirrors the PRIMARY car only — a second car
    # without a capacity must not inherit it (it is another car's battery).
    if own is None:
        own = db.session.get(Vehicle, primary_vehicle_id() or 0)
    # its own entry, else what its name or model says, else the build default
    from services.vehicle_figures import own_battery_kwh
    return own_battery_kwh(own)


def _wallbox_specs(vehicle_id):
    """(battery kWh, charge efficiency) for the wallbox link.

    Handed to the link as a callback rather than imported by it: both figures
    are self-calibrating and live here next to the routes that use them, and a
    service that reached back into the application would make the two import
    each other.
    """
    return _get_battery_kwh(vehicle_id=vehicle_id), _get_charge_efficiency(
        vehicle_id=vehicle_id)


def _wallbox_open_dict(o):
    """An open reading for the settings page. A fuller reading also carries
    the energy of the one it would replace, so the page can say by how much."""
    d = o.to_dict()
    if o.match_state == 'fuller' and o.charge_id:
        from models.database import WallboxCharge
        alt = (WallboxCharge.query
               .filter(WallboxCharge.id != o.id,
                       WallboxCharge.charge_id == o.charge_id,
                       WallboxCharge.match_state == 'matched').first())
        d['fuller_than_kwh'] = alt.energy_kwh if alt is not None else None
    return d


def _wallbox_settings_ctx():
    """Everything the Settings page needs about the link. Never raises.

    The token comes back masked. Showing it would put a working key into every
    screenshot of the settings page, and there is nothing to do with it here
    that requires reading it back — it is typed in once, from the analyzer.
    """
    from models.database import Vehicle, WallboxCharge
    from services import shelly_link as wl
    try:
        cfg = wl.settings()
    except Exception:
        logger.debug('wallbox settings unreadable', exc_info=True)
        return {'enabled': False, 'url': '', 'token_set': False}
    try:
        offen = (WallboxCharge.query
                 .filter(WallboxCharge.match_state != 'matched')
                 .order_by(WallboxCharge.start_ts.desc())
                 .limit(25).all())
        counts = {st: WallboxCharge.query.filter_by(match_state=st).count()
                  for st in ('matched', 'unmatched', 'ambiguous', 'conflict',
                             'fuller')}
        bound = [{'id': v.id, 'name': v.name,
                  'device_key': v.wallbox_device_key or '',
                  'linked': bool(v.wallbox_link_enabled)}
                 for v in Vehicle.query.filter_by(is_archived=False)
                 .order_by(Vehicle.id.asc()).all()]
    except Exception:
        logger.debug('wallbox state unreadable', exc_info=True)
        offen, counts, bound = [], {}, []
    return {
        'enabled': cfg['enabled'],
        'url': cfg['url'],
        'token_set': bool(cfg['token']),
        'verify_ssl': cfg['verify_ssl'],
        'tolerance_min': cfg['tolerance_min'],
        'apply_mode': cfg['apply_mode'],
        'backfill_days': cfg['backfill_days'],
        'configured': wl.configured(cfg),
        'running': wl.is_running(),
        'last': wl.last_result(),
        'counts': counts,
        'open': [_wallbox_open_dict(o) for o in offen],
        'vehicles': bound,
    }


def _get_charge_efficiency(vehicle_id=None):
    """Self-calibrating AC/PV charge efficiency for a vehicle.

    v3.0.15: median of (net ÷ gross) over the vehicle's recent *real*
    AC/PV charges — i.e. ones where the user entered a genuine metered
    ``kwh_loaded`` so the recorded loss is real (loss_pct in a sane
    2–40 % band). Used as the fallback when a new charge's loss would
    otherwise collapse to a false zero. 0.88 (≈12 % loss) when there's
    not enough history yet — matches the observed fleet average.
    """
    from models.database import Charge
    q = Charge.query.filter(
        Charge.charge_type.in_(('AC', 'PV')),
        Charge.loss_pct.isnot(None),
        Charge.loss_pct >= 2.0,
        Charge.loss_pct <= 40.0,
        # Un-reviewed auto-detected charges carry an *estimated* loss
        # (= 1 − this very efficiency); feeding them back in would let the
        # estimate drift. Only learn from reviewed/manual charges.
        Charge.needs_review.isnot(True),
    )
    if vehicle_id is not None:
        q = q.filter(Charge.vehicle_id == vehicle_id)
    rows = (q.order_by(Charge.date.desc()).limit(30).all())
    effs = []
    for c in rows:
        if c.loss_pct is not None and 0 < c.loss_pct < 100:
            effs.append(1.0 - c.loss_pct / 100.0)
    if len(effs) < 3:
        return 0.88
    effs.sort()
    mid = len(effs) // 2
    median = (effs[mid] if len(effs) % 2 == 1
              else (effs[mid - 1] + effs[mid]) / 2.0)
    # Clamp to a physically sane band so one outlier can't poison it.
    return max(0.70, min(0.97, round(median, 4)))


# Built-in Anbieter/CPO list — the common German + European operators.
# Users can add custom entries via /api/providers/custom which are stored
# in AppConfig as a JSON list and merged in.
# Default charge-operator dropdown. Real brand names are culture-neutral
# and stay as-is in every language. The three generic "labels" at the tail
# ("Home / private", "Work", "Other") are translated via `set.op_*` keys
# so an English user sees "Home / private" instead of "Zuhause / privat".
# `Stadtwerke` is left as-is because it's used in Germany as a near-brand
# tag (any of the many municipal utilities); translating to "Municipal
# utility" would be less recognisable than the German original.
_DEFAULT_OPERATOR_BRANDS = [
    'IONITY', 'EnBW mobility+', 'Aral pulse', 'Tesla Supercharger',
    'Shell Recharge', 'Allego', 'Fastned', 'Elli (VW)', 'EWE Go',
    'Maingau EinfachStromLaden', 'Lidl', 'Kaufland', 'Aldi Süd',
    'REWE', 'Mer', 'Stadtwerke',
]
_DEFAULT_OPERATOR_GENERICS = ['op_home_private', 'op_work', 'op_other']


def get_default_operators():
    """Built-in charge-operator list, localised to the user's current
    language. Returned fresh on every call because the app language
    can change at runtime via the settings page."""
    from services.i18n import t as _t
    return (_DEFAULT_OPERATOR_BRANDS
            + [_t(f'set.{key}') for key in _DEFAULT_OPERATOR_GENERICS])


# Kept for backwards-compat in case any downstream code still expects a
# list constant. Callers that need the live-localised view should use
# `get_default_operators()` instead.
DEFAULT_OPERATORS = _DEFAULT_OPERATOR_BRANDS


def _get_custom_operators():
    """Parse the stored custom-operators JSON into a Python list. Returns
    an empty list on any kind of corruption so we never brick the UI."""
    import json as _json
    try:
        raw = AppConfig.get('custom_operators', '[]') or '[]'
        custom = _json.loads(raw)
        if not isinstance(custom, list):
            return []
        return [str(n).strip() for n in custom if str(n).strip()]
    except (ValueError, TypeError):
        return []


def _get_custom_operators_text():
    """Render the stored custom-operators list as newline-separated text
    for the settings textarea."""
    return '\n'.join(_get_custom_operators())


def _get_operator_prices():
    """Return the {operator_name: eur_per_kwh_float} map used by the
    charge-input form to auto-fill the price field when the user picks a
    known provider. Unset/blank prices are omitted so the UI knows not
    to override what the user typed."""
    import json as _json
    try:
        raw = AppConfig.get('operator_prices', '{}') or '{}'
        data = _json.loads(raw)
        if not isinstance(data, dict):
            return {}
        out = {}
        for name, price in data.items():
            try:
                p = float(price)
                if p > 0:
                    out[str(name).strip()] = round(p, 4)
            except (TypeError, ValueError):
                continue
        return out
    except (ValueError, TypeError):
        return {}


def _has_energy_days():
    """v3.0.218: show the "Energy" page in the menu only once a vendor
    energy report has delivered at least one day."""
    try:
        from models.database import EnergyDay
        return db.session.query(EnergyDay.id).first() is not None
    except Exception:
        return False


def _active_vehicle_id():
    """Read the user's "currently focused" vehicle from the Flask session.

    Returns:
      - 'all' (str) when the fleet-wide aggregate view is selected
      - int when a specific vehicle is selected
      - the first non-archived vehicle's id when nothing is set yet,
        falling back to vehicle_id=1 (which the v2.29 migration always
        creates), or None if no vehicle exists at all.

    The picker stores its choice in `session['vehicle_filter']` so it
    persists across requests on the same browser without forcing a
    server-wide setting (multi-user installs may want different views
    per user later).
    """
    from flask import session
    from models.database import Vehicle
    raw = session.get('vehicle_filter')
    if raw == 'all':
        return 'all'
    if raw is not None:
        try:
            vid = int(raw)
            if db.session.get(Vehicle, vid) is not None:
                return vid
        except (ValueError, TypeError):
            pass
    # No selection yet — default to the first non-archived vehicle.
    v = (Vehicle.query.filter_by(is_archived=False)
         .order_by(Vehicle.id.asc()).first())
    if v is not None:
        return v.id
    fallback = Vehicle.query.order_by(Vehicle.id.asc()).first()
    return fallback.id if fallback else None


def _archive_info_cached(vehicle_id):
    """``services.vehicle_archive.info`` once per request."""
    from flask import g, has_request_context
    if not isinstance(vehicle_id, int):
        return None
    from services import vehicle_archive as _va
    if not has_request_context():
        return _va.info(vehicle_id)
    cache = g.setdefault('_archive_info', {})
    if vehicle_id not in cache:
        cache[vehicle_id] = _va.info(vehicle_id)
    return cache[vehicle_id]


def _picked_int():
    """The picked car's id, or ``None`` in fleet view / nothing set."""
    p = _active_vehicle_id()
    return p if isinstance(p, int) else None


def _overview_tiles(need_charge=True):
    """v3.0.283: the overview tiles (last charge, this month) for the car on
    screen — the same strip on the dashboard and the charge pages. None for
    an archived car (its card says when its data ends) or without charges
    (``need_charge=False``: the month of the dashboard, which is about driving
    first and needs none)."""
    from services.stats_service import get_overview_tiles
    vid = _picked_int()
    if _archive_info_cached(vid):
        return None
    try:
        tiles = get_overview_tiles(vehicle_id=vid)
    except Exception as e:  # a summary strip must never break the page
        logger.debug(f"overview tiles failed: {e}")
        return None
    return tiles if tiles.get('last') or not need_charge else None


def _live_state(vehicle_id):
    """charging / driving / parked from the stored syncs (services/live_state)."""
    from services.live_state import head
    try:
        return head(vehicle_id).get('state')
    except Exception as e:  # a label must never break the live answer
        logger.debug(f"live state failed: {e}")
        return None


def _picked_archive():
    """Archive info of the car picked in the navbar, or ``None`` (active
    car, fleet view, nothing configured)."""
    return _archive_info_cached(_active_vehicle_id())


def _archived_status_payload(vehicle):
    """What ``/api/vehicle/status`` answers for an archived car: the last
    stored readings, flagged ``archived`` — no vendor call, no counter."""
    from services import vehicle_archive as _va
    info = _va.info(vehicle.id) or {}
    return {
        'archived': True,
        'archived_since': info.get('since'),
        'last_data_at': info.get('last_data_at'),
        **_last_readings(vehicle.id, vehicle),
    }


def _stored_status_payload(vehicle_id, vehicle):
    """What a reading ``/api/vehicle/status`` answers for an active car."""
    from services import vehicle_archive as _va
    row = _va.last_sync(vehicle_id) if vehicle_id is not None else None
    return {
        'stored': True,
        'is_charging': row.is_charging if row is not None else None,
        'charge_power_kw': row.charge_power_kw if row is not None else None,
        'state': _live_state(vehicle_id),
        **_last_readings(vehicle_id, vehicle),
    }


def _last_readings(vehicle_id, vehicle):
    from services import vehicle_archive as _va
    vals = _va.last_values(vehicle_id)
    return {
        'soc': vals.get('soc'),
        'range_km': vals.get('range_km'),
        'odometer': vals.get('odometer_km'),
        'battery_12v': vals.get('battery_12v'),
        'battery_soh': vals.get('soh'),
        'location_lat': vals.get('lat'),
        'location_lon': vals.get('lon'),
        'last_updated': vals.get('synced_at'),
        'vehicle_name': vehicle.name if vehicle is not None else None,
        'vehicle_model': vehicle.model if vehicle is not None else None,
    }


def _resolved_vehicle_filter():
    """Returns (vehicle_id_or_None_for_all, vehicle_or_None).

    Helper for routes that need both the filter int and the actual
    Vehicle object (e.g. dashboard header showing "My Niro").
    Returns (None, None) for fleet view; (id, Vehicle) for specific.
    """
    from models.database import Vehicle
    raw = _active_vehicle_id()
    if raw == 'all':
        return None, None
    if raw is None:
        return None, None
    return raw, db.session.get(Vehicle, raw)


def _thg_open_for_picker():
    """The quotas applied for whose amount is still open, for the cars the settings page shows."""
    from models.database import Vehicle
    return _thg_reminder.open_amounts(_thg_reminder.vehicles_in_view(_active_vehicle_id(), Vehicle.query.all(), archived=True))

def _thg_quotas_for_picker():
    """Return ThgQuota rows scoped to the currently picked vehicle.

    'all' fleet view → every quota across the fleet.
    Specific vehicle → only that vehicle's quotas.
    Single-vehicle install (no picker yet) → behaves like 'specific'
    on the only vehicle, so the table is never wrongly cross-mixed.
    """
    raw = _active_vehicle_id()
    q = ThgQuota.query.order_by(ThgQuota.year_from)
    if isinstance(raw, int):
        q = q.filter(ThgQuota.vehicle_id == raw)
    return q.all()


def _fee_date_text(v):
    """ISO date -> dd.mm.yyyy for messages; everything else untouched."""
    from datetime import date as _d
    try:
        return _d.fromisoformat(str(v)).strftime('%d.%m.%Y')
    except ValueError:
        return v


def _get_last_rollback():
    """Read LAST_ROLLBACK.json if present so the settings page can
    surface a banner explaining the auto-rollback to the user. Returns
    None when nothing happened (common case)."""
    try:
        from services.update_service import read_last_rollback
        return read_last_rollback()
    except Exception:
        return None


def _json_logical_field_labels_for_ui():
    """Return {logical_field: user-visible label} for the CSV-import
    preview UI dropdowns. Keys come from import_gsheet's FIELD_ALIASES."""
    from import_gsheet import ALL_LOGICAL_FIELDS
    return {f: t(f'set.field_{f}') for f in ALL_LOGICAL_FIELDS}


def _get_operator_list(selected=None):
    """Operators for the charge-form dropdown.

    v3.0.15 behaviour (per user request):
      * The localised home / work generics ("Zuhause", "Arbeit") are
        pinned to the TOP as favourites — they're the everyday choices.
      * Third-party branded operators are HIDDEN unless they have a
        configured €/kWh price in settings (you shouldn't be able to
        pick a provider whose price isn't maintained — it would silently
        record a €0 charge). The localised generics + "Sonstiges" are
        always kept (they're location categories, legitimately €0 e.g.
        PV at home). The currently-selected operator (edit of an old
        charge) is also always kept so it never silently vanishes.
    """
    from services.i18n import t as _t
    prices = _get_operator_prices()  # only entries with price > 0
    generics = [_t(f'set.{k}') for k in _DEFAULT_OPERATOR_GENERICS]
    generic_lc = {g.lower() for g in generics}
    fav_lc = {_t('set.op_home_private').lower(), _t('set.op_work').lower()}
    sel_lc = (selected or '').strip().lower()

    seen = set()
    favs, generics_rest, priced = [], [], []
    for name in get_default_operators() + _get_custom_operators():
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        is_generic = key in generic_lc
        keep = is_generic or (name in prices) or (sel_lc and key == sel_lc)
        if not keep:
            continue
        if key in fav_lc:
            favs.append(name)
        elif is_generic:
            generics_rest.append(name)
        else:
            priced.append(name)
    return favs + generics_rest + priced


def _apply_tariff_choice(charge, form):
    """"Your tariff" of the charge form: the tariff the charge is priced
    under (empty = the one of the station's provider)."""
    from models.database import Tariff
    raw = (form.get('tariff_id') or '').strip()
    if not raw:
        return
    try:
        tid = int(raw)
    except ValueError:
        return
    if db.session.get(Tariff, tid) is not None:
        charge.tariff_id = tid


def _apply_price_choice(charge, form):
    """Tariff choice + "only this charge differs": a price that was set by
    hand through that button is kept as source ``manual``."""
    _apply_tariff_choice(charge, form)
    if form.get('price_manual') == '1' and charge.eur_per_kwh is not None:
        charge.price_source = 'manual'
        charge.tariff_price_id = None
        charge.price_snapshot_json = None


def _tariff_choices():
    """The tariffs offered in the charge forms ("Your tariff"): not archived."""
    from models.database import Tariff
    try:
        return [{'id': t_.id, 'name': t_.name, 'issuer': (t_.issuer or '')}
                for t_ in Tariff.query.filter_by(archived=False)
                .order_by(Tariff.id.asc()).all()]
    except Exception:
        return []


def _form_operators(selected=None):
    """Operators for the charge forms. With a tariff the list is the networks
    of the tariffs (plus Home/Work and the one selected); the old provider
    list is only the fallback when there is no tariff at all."""
    from models.database import Tariff
    try:
        tariffs = Tariff.query.filter_by(archived=False).all()
    except Exception:
        tariffs = []
    old = _get_operator_list(selected=selected)
    if not tariffs:
        return old
    from services import tariff_pricing as _tp
    from services.i18n import t as _t
    generic = {_t('set.op_home_private').lower(), _t('set.op_work').lower()}
    names = []
    for n in old:
        if n.lower() in generic:
            names.append(n)
    for tf in tariffs:
        for n in _tp.network_of(tf):
            if n and n.lower() not in {x.lower() for x in names}:
                names.append(n)
    sel = (selected or '').strip()
    if sel and sel.lower() not in {x.lower() for x in names}:
        names.append(sel)
    return names


def _calc_soh_percent(status, battery_kwh):
    """The car's own SoH, or None.

    v3.0.280: no longer derived from ``total_power_consumed`` when the
    vendor sends none. That counter is a rolling three-month energy sum;
    divided by the battery it read 80 → 131 % on a Kia Niro with the
    seasons — a throughput, not a state of health. Rows stored that way are
    cleared by services/vehicle_data_heal.clear_derived_soh."""
    if status.battery_soh_percent is not None:
        try:
            return round(float(status.battery_soh_percent), 1)
        except (ValueError, TypeError):
            pass
    return None


def _backfill_regen_cumulative():
    """Walk vehicle_syncs in timestamp order and (re)compute regen_cumulative_kwh.

    The raw total_regenerated_kwh is a **rolling 3-month window** (Kia/Hyundai).
    To get a monotonic lifetime-ish value we sum positive deltas between syncs
    and skip negative deltas (which mark the moment a month rolls off the window).
    First data point anchors the cumulative at 0 — so the result is
    'measured regen since tracking started', not lifetime regen.
    """
    rows = VehicleSync.query.order_by(VehicleSync.timestamp.asc()).all()
    cum = 0.0
    last_raw = None
    for r in rows:
        raw = r.total_regenerated_kwh
        if raw is None:
            # Preserve existing non-null cumulative (from previous rows)
            if last_raw is not None:
                r.regen_cumulative_kwh = round(cum, 2)
            continue
        if last_raw is not None and raw >= last_raw:
            cum += (raw - last_raw)
        # else: first reading → anchor, or rollover → skip
        last_raw = raw
        r.regen_cumulative_kwh = round(cum, 2)
    db.session.commit()


def _extract_location_last_updated(status, raw_json):
    """Return the ECU-side GPS timestamp as a naive local datetime, or None.

    Preferred source is ``status.location_last_updated_at`` which the SDK
    already parses (tz-aware or naive datetime). Falls back to the raw
    payload's ``data.vehicleLocation.time`` (``YYYYMMDDHHMMSS`` format,
    local time per the payload's ``offset`` field) when the SDK attribute
    is absent or unparsable. Kia UVO's response sometimes omits the field
    entirely when the car is deep-sleeping — we return None in that case
    and the parking-event hook treats the sync like "no usable GPS".
    """
    ts = getattr(status, 'location_last_updated_at', None)
    if isinstance(ts, datetime):
        # 🔴 v3.0.151: this used to be a bare ``replace(tzinfo=None)``. That
        # drops the LABEL without converting the clock, so an aware UTC
        # timestamp became a "local" time that is exactly the UTC offset too
        # early — two hours in summer, one in winter. Every reader downstream
        # then measured a GPS fix as that much older than it is, and the
        # freshness gate treats a fix older than half an hour as unusable:
        # the parking hook filed "unknown" at the sentinel coordinate instead
        # of the place the car was standing. Measured on three live installs
        # (Kia and Hyundai, whose SDK returns aware timestamps): the age of
        # those rows was 120.0 min to the tenth of a minute, never a real
        # spread. The car with no timestamp at all was unaffected, which is
        # why this hid for so long. ``astimezone()`` converts first, and on a
        # naive value it is a no-op, so the rows that were already right stay
        # untouched.
        return ts.astimezone().replace(tzinfo=None) if ts.tzinfo else ts
    if isinstance(ts, str) and ts:
        try:
            dt = datetime.fromisoformat(ts.replace('Z', '+00:00'))
            return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt
        except ValueError:
            pass
    # Fallback: the raw payload. 🔴 v3.0.196: the Kia/Hyundai library moved
    # every car to its newer cached-status feed (library 5.x, picked up by the
    # image build on 2026-11-10). That feed has no ``data.vehicleLocation``
    # block, so this fallback found nothing and every sync was stored without
    # a GPS time. The parking hook reads "this car normally sends one, this
    # sync does not" as a cache echo, so every drive ended at an ``unknown``
    # placeholder — the trip log showed "Unknown location" from that day on.
    # The library's own parsed value sits at the top level of the dump; it is
    # read first now (see ``services.vehicle.gps_time``).
    from services.vehicle.gps_time import location_time_from_raw
    return location_time_from_raw(raw_json)


def _extract_captured_at(status):
    """The car's own capture time as a naive LOCAL datetime, or None.

    Aware values are converted with ``astimezone()`` and never merely
    stripped of their label (see the v3.0.151 note in
    ``_extract_location_last_updated``). Anything unparsable is None.
    """
    ts = getattr(status, 'captured_at', None)
    if isinstance(ts, str) and ts:
        try:
            ts = datetime.fromisoformat(ts.strip().replace('Z', '+00:00'))
        except ValueError:
            return None
    if isinstance(ts, datetime):
        try:
            return ts.astimezone().replace(tzinfo=None) if ts.tzinfo else ts
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _obd_context(vehicle_id, profile):
    """What a profile needs to judge a doubtful reading: the car's last
    known mileage (latest OBD reading, else latest sync). None for profiles
    that do not use it — the live view must stay cheap."""
    from services.vehicle.obd_decode import wants_context
    if not wants_context(profile):
        return None
    try:
        from models.database import ObdReading
        row = (ObdReading.query.filter(ObdReading.vehicle_id == vehicle_id,
                                       ObdReading.odometer_km.isnot(None))
               .order_by(ObdReading.id.desc()).first())
        km = row.odometer_km if row else None
        if km is None:
            row = (VehicleSync.query.filter(VehicleSync.vehicle_id == vehicle_id,
                                            VehicleSync.odometer_km.isnot(None))
                   .order_by(VehicleSync.id.desc()).first())
            km = row.odometer_km if row else None
        return {'odometer_km': km} if km is not None else None
    except Exception:
        logger.warning('OBD: could not read the last known mileage', exc_info=True)
        return None


def _build_vehicle_sync(status, battery_kwh, raw_json='', vehicle_id=None):
    """Build a VehicleSync row from a connector VehicleStatus.

    ``vehicle_id`` (v2.29) stamps the row so multi-vehicle fleets keep
    each car's syncs scoped — None for legacy single-car installs.
    """
    from services.vehicle.base import plausible_percent as _plausible_percent
    regen_kwh = None
    if status.total_power_regenerated_kwh is not None:
        try:
            # Raw API value (Kia/Hyundai) is in Wh for a rolling 3-month window.
            # Divide by 1000 to get kWh.
            regen_kwh = round(float(status.total_power_regenerated_kwh) / 1000.0, 2)
        except (ValueError, TypeError):
            pass
    cons_30d = None
    if status.consumption_30d_wh_per_km is not None:
        try:
            # API returns Wh/km in 0.1 units → divide by 10 → kWh/100km
            cons_30d = round(float(status.consumption_30d_wh_per_km) / 10.0, 1)
        except (ValueError, TypeError):
            pass
    return VehicleSync(
        vehicle_id=vehicle_id,
        soc_percent=status.soc_percent,
        odometer_km=status.odometer_km,
        is_charging=status.is_charging,
        charge_power_kw=status.charge_power_kw,
        estimated_range_km=status.estimated_range_km,
        battery_12v_percent=_plausible_percent(status.battery_12v_percent),
        battery_soh_percent=_calc_soh_percent(status, battery_kwh),
        total_regenerated_kwh=regen_kwh,
        consumption_30d_kwh_per_100km=cons_30d,
        location_lat=status.location_lat,
        location_lon=status.location_lon,
        location_last_updated_at=_extract_location_last_updated(status, raw_json),
        captured_at=_extract_captured_at(status),
        raw_json=raw_json,
    )


def _poll_clock():
    """Wall-clock time of a poll (naive local). A seam so tests can steer it."""
    return datetime.now()


def _save_vehicle_sync(status, battery_kwh, raw_json='', vehicle_id=None):
    """Persist a VehicleSync row only if any tracked value differs from the
    most recent row. Returns the saved (or last existing) sync row.

    The parking-event hook is **always** invoked on the latest snapshot
    (whether freshly persisted or the existing one). This catches two
    important edge cases:
      1. A previous-session sync had GPS data but the parking hook wasn't
         installed yet (older versions of the app).
      2. A force-refresh delivers identical GPS coords to the existing row
         (car hasn't moved), which would otherwise skip the hook entirely.
    """
    # v3.0.155: the first time a car's cloud says "miles", what it stored
    # before was miles under ``_km`` names — convert that history once,
    # BEFORE the previous-row lookup below compares km against miles.
    if vehicle_id is not None and getattr(status, 'distance_unit', None):
        try:
            from services.unit_history import note_reported_unit
            from models.database import Vehicle as _UV
            _veh = db.session.get(_UV, vehicle_id)
            if _veh is not None:
                note_reported_unit(db, _veh, status.distance_unit)
        except Exception as _ue:
            db.session.rollback()
            logger.error(f"unit check for vehicle {vehicle_id} failed: {_ue}")
    _poll_time = _poll_clock()
    new_sync = _build_vehicle_sync(status, battery_kwh, raw_json=raw_json,
                                   vehicle_id=vehicle_id)
    # v2.29: scope the "previous sync" lookup per-vehicle so the
    # regen-cumulative delta-walk (and the differs_from de-dup check)
    # don't mix data across cars in a fleet.
    _last_q = VehicleSync.query
    if vehicle_id is not None:
        _last_q = _last_q.filter(VehicleSync.vehicle_id == vehicle_id)
    last = _last_q.order_by(VehicleSync.timestamp.desc()).first()
    # v3.0.18: remember the previous charging state so we can detect a
    # charge-end transition (1→0) after the new row is persisted.
    _prev_is_charging = bool(last.is_charging) if last is not None else False

    # Compute monotonic cumulative regen from the rolling 3-month raw value
    if new_sync.total_regenerated_kwh is not None:
        if last is not None and last.total_regenerated_kwh is not None:
            prev_cum = last.regen_cumulative_kwh or 0.0
            prev_raw = last.total_regenerated_kwh
            new_raw = new_sync.total_regenerated_kwh
            delta = (new_raw - prev_raw) if new_raw >= prev_raw else 0.0
            new_sync.regen_cumulative_kwh = round(prev_cum + delta, 2)
        else:
            # First ever reading — anchor at 0
            new_sync.regen_cumulative_kwh = 0.0

    if new_sync.differs_from(last):
        db.session.add(new_sync)
        db.session.commit()
        result = new_sync
    else:
        result = last
        # v3.0.231: an unchanged poll is a confirmation — keep its time on
        # the row, so "how long did this state last" has an answer. Without
        # it a car read every hour looked unobserved for 44 h, and the charge
        # inside that stretch was never filed.
        try:
            if last is not None and (last.confirmed_at is None
                                     or _poll_time > last.confirmed_at):
                last.confirmed_at = _poll_time
                db.session.commit()
        except Exception as _ce:
            db.session.rollback()
            logger.warning(f"poll confirmation not stored: {_ce}")

    # v3.0.176: remember this poll as answered — also when nothing changed
    # and no row was written — for the read-only API. Never raises.
    from services.readonly_api import note_poll
    note_poll(vehicle_id, status)

    # v3.0.270: extra readings (next service, tyres, software ...), where the
    # source delivers any. Never raises.
    from services.vehicle import extras as _vx
    _vx.record(vehicle_id, status)

    # Retroactive GPS backfill: when the sync we just saved carries a
    # GPS fix whose own timestamp (``location_last_updated_at``) is in
    # the past — common on Hyundai Bluelink after a sleep window where
    # the cloud stored the last-known-good position and replays it on
    # the next poll — stamp that position onto any earlier GPS-less
    # syncs within ± 5 min of the fix time. This fills in the
    # Fahrtenbuch for periods the cloud was too slow to report GPS
    # live. Tight window: we don't attribute a stationary fix to syncs
    # that fell during an in-progress drive.
    try:
        if result.location_lat is not None and result.location_last_updated_at is not None:
            from datetime import timedelta
            fix_ts = result.location_last_updated_at
            window = timedelta(minutes=5)
            # v2.29: per-vehicle backfill — never stamp one car's fix
            # onto another car's GPS-less syncs.
            _bf_q = (VehicleSync.query
                     .filter(VehicleSync.id != result.id)
                     .filter(VehicleSync.location_lat.is_(None))
                     .filter(VehicleSync.timestamp >= fix_ts - window)
                     .filter(VehicleSync.timestamp <= fix_ts + window))
            if result.vehicle_id is not None:
                _bf_q = _bf_q.filter(VehicleSync.vehicle_id == result.vehicle_id)
            affected = _bf_q.all()
            if affected:
                for r in affected:
                    r.location_lat = result.location_lat
                    r.location_lon = result.location_lon
                    r.location_last_updated_at = fix_ts
                db.session.commit()
                logger.info(
                    f"GPS backfill: stamped fix @ {fix_ts.isoformat()} onto "
                    f"{len(affected)} earlier GPS-less sync(s)"
                )
    except Exception as e:
        logger.warning(f"GPS backfill failed: {e}")

    # Always run parking detection on the latest snapshot.
    try:
        from services.trips_service import update_parking_from_sync
        # An unchanged poll writes no row, but it still PROVES the car stood
        # at its open stop at poll time. Hand that time to the hook — only
        # for a car with no trip source of its own (decided per vehicle, not
        # per brand): a car whose manufacturer reports trips keeps its
        # behaviour exactly.
        _seen_at = None
        if result is not None and result is last:
            try:
                from models.database import VehicleTrip
                _tq = VehicleTrip.query
                if vehicle_id is not None:
                    _tq = _tq.filter(VehicleTrip.vehicle_id == vehicle_id)
                if _tq.first() is None:
                    _seen_at = _poll_time
            except Exception as _se:
                db.session.rollback()
                logger.warning(f"trip-source check failed: {_se}")
        # v3.0.238: the unchanged poll itself says whether the car was parked
        # (``unchanged_poll_proves_until``).
        update_parking_from_sync(result, seen_at=_seen_at,
                                 seen_sync=new_sync if _seen_at is not None else None)
    except Exception as e:
        logger.warning(f"Failed to update parking event: {e}")

    # v3.0.196: every new sync may be the proof a recent ``unknown`` stop was
    # waiting for — retry those of the last days (database only, cheap).
    try:
        if result is not None:
            from services.trips_service import heal_unknown_stops
            heal_unknown_stops(vehicle_id=vehicle_id, days=3)
    except Exception as e:
        db.session.rollback()
        logger.warning(f"unknown-stop self-heal failed: {e}")

    # v3.0.229: the same stop rules as on start-up, for the last two days.
    try:
        if result is not None:
            from services.trips_service import consolidate_stops
            consolidate_stops(vehicle_id=vehicle_id, days=2)
    except Exception as e:
        db.session.rollback()
        logger.warning(f"stop consolidation failed: {e}")

    # v3.0.18: auto-detect a charge the user forgot to log. When charging
    # just ended (is_charging 1→0) and SoC rose by the threshold over the
    # session, create a needs_review Charge from the is_charging window.
    try:
        if (result is not None and result is new_sync
                and _prev_is_charging and not result.is_charging
                and not _records_own_charges(vehicle_id)):
            _detect_auto_charge(result)
    except Exception as e:
        logger.warning(f"Auto-charge detection failed: {e}")

    # v3.0.47: SoC-rise fallback. Brands whose cached polling rarely
    # coincides with the actual charge window (Skoda/VAG via MySkoda —
    # cars only push state to the cloud on key events, not continuously)
    # miss the is_charging=True transition entirely, so the detector
    # above never fires. Infer the charge from a SoC jump between two
    # consecutive parked syncs (odometer unchanged) instead.
    try:
        if (result is not None and result is new_sync
                and not _records_own_charges(vehicle_id)):
            _detect_auto_charge_from_soc_rise(result)
    except Exception as e:
        logger.warning(f"SoC-rise auto-charge detection failed: {e}")

    # v3.0.231: open auto charges of the last two days follow their stop —
    # a stop that gets its place (or a name) later passes it on.
    try:
        if result is not None and result is new_sync:
            heal_auto_charges(vehicle_id=vehicle_id, days=2)
    except Exception as e:
        db.session.rollback()
        logger.warning(f"auto-charge healing failed: {e}")

    # v3.0.297: a queued charge notice goes out once the charge is over —
    # on every poll, also an unchanged one (that is what shows it is over).
    if result is not None:
        _release_charge_notices(vehicle_id, result, now=_poll_time)

    # Plan S5: every sync is a beat of the fuel price run (throttled inside).
    try:
        from services.fuel_price import backfill as _fpb
        _fpb.on_vehicle_sync()
    except Exception as e:
        logger.debug(f"fuel price kick on sync failed: {e}")

    return result


def heal_auto_charges(vehicle_id=None, days=30):
    """Type, place, operator and price of open auto charges, re-derived
    with the rules of services/charge_kind.py. Never a confirmed charge."""
    from services.charge_kind import heal_auto_charges as _heal
    return _heal(vehicle_id=vehicle_id, days=days,
                 battery_kwh_fn=lambda v: _get_battery_kwh(vehicle_id=v),
                 efficiency_fn=lambda v: _get_charge_efficiency(vehicle_id=v),
                 records_own_charges_fn=_records_own_charges)


# Minimum SoC gain over a charging session before we auto-create a
# charge. Below this it's almost always the car recalibrating its SoC
# estimate while parked (which never sets is_charging anyway, so this is
# a belt-and-braces second guard).
_AUTO_CHARGE_MIN_SOC_GAIN = 3
# A single physical charge often reports several is_charging 1→0 blips
# (the cloud briefly says "not charging" mid-session), each firing the
# detector with a fresh, non-overlapping SoC slice. We fold a new slice
# into a recent un-reviewed auto charge when its SoC range touches the
# existing one (within this %) AND it resumes within the time window —
# i.e. the same session continuing, not a different forgotten charge.
_AUTO_CHARGE_SOC_MERGE_GAP = 5        # %
_AUTO_CHARGE_MERGE_WINDOW_MIN = 90    # minutes

# Hard cap on a single Charge's kwh_loaded: battery_kwh × this. Covers a
# full 0→100 % charge plus worst-case AC losses (efficiency 0.80 → 1.25)
# with a small margin for meter variance. Anything above is a typo
# (e.g. 333 kWh on a 64 kWh car) and gets rejected on save.
_CHARGE_KWH_HARD_CAP_MULTIPLIER = 1.3


def _push_charge_notice(c, how):
    """Tell the owner a charge was filed, if they asked to be told.

    🔴 Only AUTOMATIC charges get a push. A charge the user just typed
    into the form needs no notification about itself — they were there.

    Never raises: this runs inside the sync path, and a dead push server
    must not cost a charge record.
    """
    try:
        from services import notify_service
        teile = []
        if c.soc_from is not None and c.soc_to is not None:
            teile.append(f"{c.soc_from}\u2009\u2192\u2009{c.soc_to}\u202f%")
        if c.kwh_loaded:
            teile.append(f"{c.kwh_loaded:.1f}\u202fkWh")
        if c.location_name:
            teile.append(str(c.location_name))
        notify_service.notify(
            'charge',
            " \u00b7 ".join(teile) or f"id={c.id}",
            title=f"EV: {how}",
        )
    except Exception as e:
        logger.debug(f"charge notice not sent: {e}")


def _queue_charge_notice(c):
    """v3.0.297: an auto charge gets ONE push, when it is over — not at its
    first step (services/charge_notice.py). Never raises."""
    try:
        from services import charge_notice as _cn
        _cn.queue(c)
    except Exception as e:      # noqa: BLE001
        logger.debug(f"charge notice not queued: {e}")


def _release_charge_notices(vehicle_id, latest, now=None):
    """Send the queued charge notices of a car whose charge is over."""
    try:
        from services import charge_notice as _cn
        return _cn.release(vehicle_id, latest,
                           push=lambda c: _push_charge_notice(c, 'charge detected'),
                           now=now)
    except Exception as e:      # noqa: BLE001
        logger.debug(f"charge notices not released: {e}")
        return 0


def _wallbox_warten(c):
    """v3.0.245: mark a fresh auto charge as waiting for its wallbox reading.

    Never raises — a broken link must not cost the charge record."""
    try:
        from services import shelly_link as _wl
        return _wl.als_wartend_markieren(c)
    except Exception as e:      # noqa: BLE001
        logger.debug(f"wallbox wait not set: {e}")
        return False


def _wallbox_wecken():
    try:
        from services import shelly_link as _wl
        _wl.wecken()
    except Exception as e:      # noqa: BLE001
        logger.debug(f"wallbox link not woken: {e}")


def _records_own_charges(vehicle_id):
    """True when this car's data source files finished charges itself.

    Leapmotor Mate (v3.0.195) measures each charge from the car's own
    signals and hands over the finished session; the sync files it with a
    marker. Guessing the same charge again from two snapshots could only
    add a duplicate, so the snapshot detectors stand aside for such a car.
    Decided per vehicle from its connector class, never by brand name."""
    if vehicle_id is None:
        return False
    try:
        from models.database import Vehicle
        from services.vehicle.registry import _DESCRIBED
        v = db.session.get(Vehicle, vehicle_id)
        cls = _DESCRIBED.get((getattr(v, 'api_brand', '') or '').strip().lower())
        return bool(getattr(cls, 'records_own_charges', False))
    except Exception:
        return False


def _detect_auto_charge(end_sync):
    """Reconstruct a charge from the just-closed is_charging window and
    insert it flagged needs_review, unless the user already logged one
    that overlaps. Called only on a charge-end (1→0) transition."""
    vid = end_sync.vehicle_id
    # Walk back over the contiguous is_charging=1 run that just ended to
    # find where charging began (and the SoC just before it started).
    q = VehicleSync.query
    if vid is not None:
        q = q.filter(VehicleSync.vehicle_id == vid)
    recent = (q.filter(VehicleSync.timestamp <= end_sync.timestamp)
              .order_by(VehicleSync.timestamp.desc())
              .limit(200).all())
    # recent[0] == end_sync (is_charging False). Skip it, then collect the
    # leading block of is_charging=True rows.
    charging_rows = []
    pre_charge_row = None
    for r in recent[1:]:
        if r.is_charging:
            charging_rows.append(r)
        else:
            pre_charge_row = r  # first non-charging row before the run
            break
    if not charging_rows:
        return
    start_row = charging_rows[-1]   # first sync of the charging run
    # SoC at charge start: prefer the pre-charge row (true starting SoC
    # before the car started drawing), else the first charging sample.
    # v3.0.68: guard against BlueLink/UVO echoing a stale cached SoC on
    # the pre-charge row. Observed on a reference install 2026-07-29: SoC held
    # 97 % for 15 h after a drive to 37 %, then the force-refresh landed
    # simultaneously with is_charging=True (SoC=37, odo jumped +236 km
    # in the same tick). The pre-charge row carried the stale 97 %,
    # producing 87 - 97 = -10 → sub-threshold silent drop of the whole
    # 32 kWh charge. Analogous to v3.0.32 (stale echo on END sync).
    # If pre_charge_row SoC is HIGHER than the first is_charging=True
    # sample, treat it as a stale echo and use the first-charging sample
    # instead (within ~1 % of the true start).
    _pre_soc = (pre_charge_row.soc_percent if pre_charge_row
                and pre_charge_row.soc_percent is not None
                else None)
    _start_soc = start_row.soc_percent
    if (_pre_soc is not None and _start_soc is not None
            and _pre_soc > _start_soc):
        logger.info(
            f"Auto-charge: pre-charge SoC {_pre_soc}% > first-charging "
            f"SoC {_start_soc}% — treating pre-charge row as stale "
            f"cached echo, using {_start_soc}% as start"
        )
        soc_from = _start_soc
    else:
        soc_from = _pre_soc if _pre_soc is not None else _start_soc
    # v3.0.32: guard against the BlueLink/UVO cloud occasionally echoing
    # the charge-START SoC on the very first is_charging=0 response. Real
    # report from 2026-05-30: a 50→82 % home charge produced
    # end_sync.soc=50 instead of 82, the next stable sync arrived 8 min
    # later with soc=82 but no longer carried a 1→0 transition, so the
    # detector silently missed the whole charge. Floor soc_to at the
    # highest SoC seen during the charging run so an echo can't sink it
    # below the value the car already physically reached.
    charge_top_soc = max((r.soc_percent for r in charging_rows
                          if r.soc_percent is not None),
                         default=None)
    soc_to = end_sync.soc_percent
    if charge_top_soc is not None and (soc_to is None or charge_top_soc > soc_to):
        soc_to = charge_top_soc
    if soc_from is None or soc_to is None:
        logger.info(
            f"Auto-charge skipped: SoC bounds missing "
            f"(from={soc_from}, to={soc_to}, end_sync={end_sync.timestamp})"
        )
        return
    # v3.0.135: the pre-charge row is the last sync BEFORE the charging
    # run — and the car may well have DRIVEN in between, which makes
    # its SoC the value before the drive, not before the charge. Real
    # case, 2026-09-28: parked at 92 % at 15:02, drove 23 km
    # home, charged 6.9 kWh at the wallbox, next sync 94 %. Gain 2 %,
    # under the 3 % threshold, whole charge dropped — while the meter
    # had it to the watt-hour. Subtracting the drive is not a new idea
    # here: the SoC-rise fallback has done exactly this since v3.0.47
    # with the same constant. Only the primary detector, which OWNS the
    # window whenever an is_charging row exists, never learnt it — so
    # for a car that drives home and then tops up, nobody was left.
    # Guarded to the pre-charge row: when the stale-echo rule above
    # already fell back to the first charging sample, that sample is
    # from during the charge and no drive can lie in front of it.
    if (pre_charge_row is not None and _pre_soc is not None
            and soc_from == _pre_soc
            and pre_charge_row.odometer_km is not None
            and start_row.odometer_km is not None):
        _km_before = start_row.odometer_km - pre_charge_row.odometer_km
        _bk_pre = _get_battery_kwh(vehicle_id=vid)
        if _km_before > 0 and _bk_pre > 0:
            _drive_pct = (_km_before * _AUTO_CHARGE_SOCRISE_KWH_PER_100KM
                          / 100.0 / _bk_pre * 100.0)
            _corrected = max(0, int(round(soc_from - _drive_pct)))
            if _corrected < soc_from:
                logger.info(
                    f"Auto-charge: {_km_before} km driven between the "
                    f"pre-charge sync and the charging run — start SoC "
                    f"{soc_from}% -> {_corrected}%"
                )
                soc_from = _corrected
    if (soc_to - soc_from) < _AUTO_CHARGE_MIN_SOC_GAIN:
        logger.info(
            f"Auto-charge skipped: SoC gain {soc_to - soc_from}% below "
            f"threshold {_AUTO_CHARGE_MIN_SOC_GAIN}% "
            f"(from={soc_from}, to={soc_to}, end_sync={end_sync.timestamp})"
        )
        return

    start_ts = start_row.timestamp
    charge_date = start_ts.date()

    bk = _get_battery_kwh(vehicle_id=vid)
    eff = _get_charge_efficiency(vehicle_id=vid)

    # v3.0.231: AC or DC from the power the charge needed (services/
    # charge_kind.py) — the reported power (or voltage × current) where the
    # source gives it, else ΔSoC × capacity over the charging window.
    from services import charge_kind as _ck
    powers = [p for p in (_ck.reported_kw(r) for r in charging_rows) if p is not None]
    max_kw = max(powers) if powers else None
    _t0 = (pre_charge_row.timestamp if (pre_charge_row is not None
                                        and soc_from == _pre_soc)
           else start_ts)
    _minutes = (end_sync.timestamp - _t0).total_seconds() / 60.0
    # v3.0.297: the stop the car stood at when it was first seen charging.
    # (No peak step here: the run is the charge itself, and a cloud that
    # caches its SoC — Kia/Hyundai — can jump between two charging polls.)
    _stop = _ck.charging_stop(vid, start_ts, end_sync.timestamp, during=start_ts)
    _cls = _ck.classify(soc_from, soc_to, bk, _minutes, reported_max_kw=max_kw,
                        place_label=_stop.label if _stop else None,
                        ac_place=_ck.known_ac_place(_stop),
                        samples=len(charging_rows) + 1,
                        ac_limit=_ck.ac_limit_kw(vid), bracketed=False,
                        dc_place=_ck.known_dc_place(_stop))
    charge_type = _cls['type']

    # Reconcile with existing same-day charges. A single physical charge
    # can fire this detector several times (is_charging blips), each with a
    # different, non-overlapping SoC slice — so plain overlap-dedup would
    # create one row per blip (the v3.0.18 triple-event bug). Instead:
    #   • overlap with a reviewed/manual charge → bail, the user owns it
    #   • SoC-contiguous + time-close to an un-reviewed auto charge
    #     → extend that one row rather than adding another
    existing = Charge.query.filter(
        Charge.vehicle_id == vid,
        Charge.date == charge_date,
    ).all()
    # A row from the car maker's own charging log (Renault/Dacia) already
    # stands for this charge, or it is another charge: either way its
    # reported kWh are never merged with, or recomputed from, a guess.
    from services import renault_charge_import as _rci
    _not_yet = (min(pre_charge_row.seen_until, start_ts)
                if pre_charge_row is not None else start_ts)
    if _rci.covered(vid, _not_yet, end_sync.timestamp, soc_from, soc_to, {charge_date}):
        return
    existing = [c for c in existing if not _rci.is_renault_charge(c)]
    # Collect every un-reviewed auto charge that touches this session
    # (the buggy v3.0.47 SoC-rise detector could leave several shards
    # behind from one physical charge). Keep the oldest as the merge
    # anchor and delete the rest so the session ends up as ONE row.
    merge_target = None
    absorb_others = []
    for c in existing:
        if c.soc_from is None or c.soc_to is None:
            # Same-day charge without SoC bounds — be conservative, skip.
            return
        overlaps = not (c.soc_to <= soc_from or c.soc_from >= soc_to)
        if not c.needs_review:
            # Reviewed/manually-logged charge wins — never touch it.
            if overlaps:
                return
            continue
        # Un-reviewed auto charge: same session resuming?
        soc_touch = (soc_from <= c.soc_to + _AUTO_CHARGE_SOC_MERGE_GAP and
                     soc_to >= c.soc_from - _AUTO_CHARGE_SOC_MERGE_GAP)
        gap_min = (abs((start_ts - c.created_at).total_seconds()) / 60.0
                   if c.created_at else 1e9)
        if soc_touch and gap_min <= _AUTO_CHARGE_MERGE_WINDOW_MIN:
            if merge_target is None or (c.id is not None and c.id < merge_target.id):
                if merge_target is not None:
                    absorb_others.append(merge_target)
                merge_target = c
            else:
                absorb_others.append(c)

    # v3.0.231: place, operator and price from the stop the charge happened
    # at — never from a frozen coordinate or the stop before.
    place = _ck.charge_place(vid, start_ts, end_sync.timestamp, charge_type,
                             fallback_sync=start_row, during=start_ts)

    # v3.0.64: live CO2 for the actual charging window. Time-weighted
    # average across [start_ts, end_sync.timestamp] from ENTSO-E. We
    # NO LONGER fall back to a previous charge's value — that produced
    # the 441 g/kWh ghost we kept seeing whenever ENTSO-E hadn't
    # published the current hour yet. Leaving NULL is honest: the
    # backfill thread retries later and fills the real number in.
    api_key = AppConfig.get('entsoe_api_key', Config.ENTSOE_API_KEY)
    co2 = None
    if api_key:
        try:
            from services.entsoe_service import get_co2_intensity_window
            co2 = get_co2_intensity_window(
                api_key, start_ts, end_sync.timestamp,
            )
        except Exception as e:
            logger.warning(f"ENTSO-E window query failed: {_entsoe_scrub(e)}")

    def _gross_for(span_from, span_to, ctype):
        n = (span_to - span_from) / 100.0 * bk
        return round(n, 2) if ctype == 'DC' else round(n / eff, 2)

    if merge_target is not None:
        # Extend the session to the union of all overlapping windows
        # (target + absorbed shards) and recompute everything from the
        # full span. Reset loss_kwh so calculate_fields re-derives it
        # from the measured efficiency rather than freezing a stale
        # per-fragment value (the cause of the bogus 6 % loss).
        new_from = min(merge_target.soc_from, soc_from)
        new_to = max(merge_target.soc_to, soc_to)
        for _shard in absorb_others:
            new_from = min(new_from, _shard.soc_from)
            new_to = max(new_to, _shard.soc_to)
            db.session.delete(_shard)
        if absorb_others:
            logger.info(
                f"Auto-charge absorbed {len(absorb_others)} shard(s) "
                f"into id={merge_target.id} (ids: {[s.id for s in absorb_others]})"
            )
        merge_kind = 'DC' if (charge_type == 'DC'
                              or merge_target.charge_type == 'DC') else 'AC'
        merge_target.soc_from = new_from
        merge_target.soc_to = new_to
        merge_target.odometer = end_sync.odometer_km
        merge_target.created_at = end_sync.timestamp   # advance merge anchor
        # v3.0.64: extend the CO2 window with the merge — the absorbing
        # shard may have ended hours later, so re-query ENTSO-E over the
        # widened start..end window for a true time-weighted average.
        merge_target.charge_end_hour = end_sync.timestamp.hour
        merge_target.charge_end_min = end_sync.timestamp.minute
        if co2 is not None:
            merge_target.co2_g_per_kwh = co2
            merge_target.co2_estimated = False
        _mstart = _ck.charge_window(merge_target)[0] or start_ts
        _mplace = _ck.charge_place(vid, min(_mstart, start_ts), end_sync.timestamp,
                                   merge_kind, fallback_sync=start_row,
                                   exclude_id=merge_target.id, during=start_ts)
        _ck.apply(merge_target, kind=merge_kind, place=_mplace,
                  reasons=_cls['reasons'], battery_kwh=bk, efficiency=eff)
        db.session.commit()
        logger.info(
            f"Auto-charge merged into id={merge_target.id}: now "
            f"{new_from}->{new_to}% {merge_target.kwh_loaded}kWh (needs_review)"
        )
        return

    gross = _gross_for(soc_from, soc_to, charge_type)
    c = Charge(
        vehicle_id=vid, date=charge_date, charge_hour=start_ts.hour,
        charge_start_min=start_ts.minute,
        charge_end_hour=end_sync.timestamp.hour,
        charge_end_min=end_sync.timestamp.minute,
        charge_type=charge_type, soc_from=soc_from, soc_to=soc_to,
        kwh_loaded=gross,
        odometer=end_sync.odometer_km,
        co2_g_per_kwh=co2, needs_review=True, created_at=end_sync.timestamp,
        notes=_ck.NO_SESSION_NOTE,
    )
    _ck.apply(c, kind=charge_type, place=place, reasons=_cls['reasons'],
              battery_kwh=bk, efficiency=eff)
    # v3.0.245: a home charge of a car bound to the wallbox waits for the
    # meter instead of asking to be checked; the link is woken right away.
    _wartet = _wallbox_warten(c)
    db.session.add(c)
    db.session.commit()
    logger.info(
        f"Auto-detected charge id={c.id}: {charge_type} {soc_from}->{soc_to}% "
        f"{c.kwh_loaded}kWh, place {'known' if place['lat'] is not None else 'unknown'} "
        f"({'waiting for the wallbox' if _wartet else 'needs_review'})"
    )
    if _wartet:
        _wallbox_wecken()
    else:
        _queue_charge_notice(c)


# Higher than _AUTO_CHARGE_MIN_SOC_GAIN because the SoC-rise path has no
# is_charging signal to corroborate — only a SoC delta + parked invariant.
# Set high enough to ignore BMS recalibration noise (typically ±2-3 % on a
# parked car) but low enough to catch every meaningful home top-up.
_AUTO_CHARGE_SOCRISE_MIN_GAIN = 8     # %
# Beyond this gap two syncs can't be assumed to bracket "one" charge —
# the BMS may have recalibrated multiple times or the user could've
# driven and parked and charged at a different location.
_AUTO_CHARGE_SOCRISE_MAX_GAP_HOURS = 36
# v3.0.231: a car that did not move between the two readings (same
# odometer) cannot have charged anywhere but where it stands, and a BMS
# does not add energy to a parked pack. So at an unchanged odometer a much
# smaller rise is a charge: 3 % and at least 1 kWh (whichever is more for
# the car), and the readings may lie up to a week apart. The rise of
# 09.12.2026 (53 → 67 % on a 27.5 kWh car, odometer unchanged) was lost
# only because the reading before it was 43.5 h old — every hourly poll in
# between had answered "unchanged" and written no row.
_AUTO_CHARGE_SOCRISE_PARKED_MIN_GAIN = 3       # %
_AUTO_CHARGE_SOCRISE_PARKED_MIN_KWH = 1.0      # kWh into the pack
_AUTO_CHARGE_SOCRISE_PARKED_MAX_GAP_HOURS = 7 * 24
# A charge row holds one date and two clock times, so a charge spans less
# than a day. A wider bracket is cut to its last 23 h (the charge ended
# before the poll that saw the top SoC) and says so.
_AUTO_CHARGE_SOCRISE_MAX_WINDOW_HOURS = 23
# A bracket longer than this does not tell when the charge happened.
_AUTO_CHARGE_SOCRISE_WINDOW_NOTE_MIN = 60
# Driving consumption estimate (kWh/100 km) used to subtract drive
# losses from the apparent SoC delta when ``odo`` increased between the
# two samples. Fits the average for Kia Niro EV / Skoda Enyaq within
# ±2 % — the detector is conservative anyway and only fires once the
# inferred net charge clears the gain threshold above.
_AUTO_CHARGE_SOCRISE_KWH_PER_100KM = 18.0


def _socrise_min_gain(parked, battery_kwh):
    """The smallest SoC rise (in %) the SoC-jump detector calls a charge."""
    if not parked:
        return _AUTO_CHARGE_SOCRISE_MIN_GAIN
    pct = _AUTO_CHARGE_SOCRISE_PARKED_MIN_GAIN
    if battery_kwh and battery_kwh > 0:
        pct = max(pct, _AUTO_CHARGE_SOCRISE_PARKED_MIN_KWH / battery_kwh * 100.0)
    return pct


def _detect_auto_charge_from_soc_rise(end_sync, heal=False):
    """Fallback detector for brands whose cached polling rarely catches
    an ``is_charging=True`` frame (Skoda/VAG via MySkoda, Renault — the cloud
    only pushes state on key events, not continuously). Infers a missed
    charge from a SoC rise between *parked* samples.

    Two structural guarantees that have to hold or this thing runs amok:

    1. ``prev`` is the SoC **valley** that started this rise — not just
       the immediately preceding sync. Otherwise every 10 % step in a
       continuous charge session produces its own Charge row (the
       v3.0.47 → v3.0.49 bug: 11→100 % becomes one big charge AND
       seven 10 % shards because each candidate's ``soc_from`` ==
       previous candidate's ``soc_to`` slips past the overlap check).

    2. Skipped entirely when ``end_sync`` or the immediately previous
       sync show ``is_charging``. The primary ``_detect_auto_charge``
       handler owns those windows; running both detectors on the same
       session produces duplicate rows that the merge logic can't fully
       reconcile.

    On overlap with an un-reviewed auto charge: **extend** the existing
    row to the union of both SoC windows rather than creating a new
    one. On overlap with a reviewed/manual charge: bail (the user owns
    that slot).

    v3.0.231:

    * A row's state is known until its last confirming poll
      (``seen_until``), not only at the moment it was written — an unchanged
      poll writes no row. The look-back and the gap rule use that, and the
      charge window starts at the last poll that still showed the low SoC.
    * At an unchanged odometer 3 % / 1 kWh is a charge (see the constants),
      unless the SoC only came back to where it was before a dip.
    * A wallbox reading of a linked box inside the window gives the window
      its real start and end.
    * ``heal=True`` (the look-back over stored rows): never extends or
      rewrites an existing charge — anything already filed near the window
      wins, and the pass only adds what is missing.
    """
    if end_sync.is_charging:
        return None
    if end_sync.soc_percent is None or end_sync.odometer_km is None:
        return None

    vid = end_sync.vehicle_id
    q = VehicleSync.query
    if vid is not None:
        q = q.filter(VehicleSync.vehicle_id == vid)
    from datetime import timedelta as _td
    horizon = end_sync.timestamp - _td(hours=_AUTO_CHARGE_SOCRISE_MAX_GAP_HOURS)
    far = end_sync.timestamp - _td(hours=_AUTO_CHARGE_SOCRISE_PARKED_MAX_GAP_HOURS)
    recent = (q.filter(VehicleSync.timestamp <= end_sync.timestamp)
              .filter(VehicleSync.timestamp >= far)
              .order_by(VehicleSync.timestamp.desc(), VehicleSync.id.desc()).all())
    if len(recent) < 2 or recent[0].id != end_sync.id:
        return None
    if recent[1].is_charging:
        return None  # 1→0 transition — primary detector owns this

    # Walk back to the SoC valley where this rise began. The valley is
    # the most recent sync where SoC reached its running minimum going
    # backwards; we stop at the first sync whose SoC is *higher* than
    # that minimum (that's the previous session's peak, beyond the
    # valley we want).
    #
    # v3.0.69: if any is_charging=True row lies between end_sync and the
    # valley candidate, the primary _detect_auto_charge already owns (or
    # attempted) this session — running the SoC-rise fallback over it
    # would either produce a duplicate Charge OR mutate the primary
    # detector's un-reviewed Charge via the merge path. Real report on
    # a reference install, 2026-07-30 06:00: the overnight wake-up sync arrived
    # with the same SoC as the previous day's charge-end, SoC-rise
    # walked back through the whole is_charging=True run to the valley
    # at the actual charge-start, matched yesterday's needs_review
    # Charge on SoC-range overlap, and rewrote charge_end_hour 14→6
    # + created_at to this morning — displaying the charge as
    # "10:00-06:00" (20 h ghost). Bail on any charging row seen in
    # the traversal.
    valley = end_sync
    min_soc = end_sync.soc_percent
    beyond = None          # the row that ended the walk (previous peak)
    for s in recent[1:]:
        # v3.0.231: the far rows (beyond 36 h) are only usable while the
        # car demonstrably stood: same odometer as the reading that ends
        # the rise.
        if s.seen_until < horizon and s.odometer_km != end_sync.odometer_km:
            break
        # v3.0.135: the charging guard below belongs to the stretch this
        # walk-back actually crosses. A row whose SoC is ABOVE the running
        # minimum is the *previous* session's peak: it ends the walk-back
        # and is no part of the rise being measured, so asking whether it
        # was charging is asking about a different charge. Testing it
        # first cost one installation two charges on 2026-09-28/29 — its
        # cloud kept reporting is_charging for eight hours after a charge
        # had ended, and that stale row sat one step beyond the valley of
        # the NEXT day's rise. The detector bailed before it ever got to
        # compute 12 % against its 8 % threshold. The comment above has
        # always said "between end_sync and the valley candidate"; the
        # code stopped one row short of meaning it.
        if s.soc_percent is not None and s.soc_percent > min_soc:
            beyond = s
            break
        if s.is_charging:
            return None
        if s.soc_percent is None:
            continue
        min_soc = s.soc_percent
        valley = s
    if valley.id == end_sync.id:
        return None  # nothing below us in the window — no rise to attribute

    # v3.0.231: the charge ended at the FIRST poll that reached the top SoC
    # (the rows between valley and end_sync never go down, see the walk
    # above). Later polls at the same SoC are the car standing — or driving
    # home: 09.12.2026 a fast charge ended at 15:44, the car drove 2 km
    # home, and every poll there moved the end on (16:26) and subtracted
    # the drive home from the START SoC (36 → 35 %).
    peak = end_sync
    for s in reversed(recent[1:]):
        if s.timestamp < valley.timestamp:
            continue
        if s.soc_percent is not None and s.soc_percent >= end_sync.soc_percent:
            peak = s
            break
    samples = sum(1 for s in recent
                  if valley.timestamp <= s.timestamp <= peak.timestamp
                  and s.soc_percent is not None)

    # Odometer on the valley is optional: Skoda often reports odo only
    # sporadically. Missing odo → zero drive consumption (conservative).
    _peak_odo = peak.odometer_km if peak.odometer_km is not None else end_sync.odometer_km
    if valley.odometer_km is not None:
        if end_sync.odometer_km - valley.odometer_km < 0:
            return None  # corrupt odo (cluster swap etc.)
        odo_delta = max(_peak_odo - valley.odometer_km, 0)
    else:
        odo_delta = 0
    parked = (valley.odometer_km is not None and _peak_odo is not None
              and _peak_odo == valley.odometer_km)
    bk = _get_battery_kwh(vehicle_id=vid)
    drive_consumed_pct = (
        odo_delta * _AUTO_CHARGE_SOCRISE_KWH_PER_100KM / 100.0 / bk * 100.0
    ) if bk > 0 else 0.0
    soc_delta = end_sync.soc_percent - valley.soc_percent
    inferred_charge_pct = soc_delta + drive_consumed_pct
    if inferred_charge_pct < _socrise_min_gain(parked, bk):
        return None
    # The bracket runs from the last poll that still showed the low SoC to
    # the first poll that showed the high one.
    t0 = valley.seen_until
    t1 = peak.timestamp
    gap_hours = (t1 - t0).total_seconds() / 3600
    max_gap = (_AUTO_CHARGE_SOCRISE_PARKED_MAX_GAP_HOURS if parked
               else _AUTO_CHARGE_SOCRISE_MAX_GAP_HOURS)
    if gap_hours > max_gap:
        return None
    # v3.0.231: a small rise that only brings the SoC back to where it stood
    # before a dip, without the car moving, is the BMS re-estimating — not a
    # charge. (A real charge after such a dip still passes: it ends higher.)
    if (inferred_charge_pct < _AUTO_CHARGE_SOCRISE_MIN_GAIN and beyond is not None
            and beyond.odometer_km is not None
            and beyond.odometer_km == valley.odometer_km
            and beyond.soc_percent is not None
            and beyond.soc_percent >= end_sync.soc_percent):
        return None

    # The car's own capture time of the top SoC ends the window earlier than
    # the poll, when it is believable (after the low reading, not after the
    # poll).
    _cap = getattr(peak, 'captured_at', None)
    if isinstance(_cap, datetime) and t0 < _cap < t1:
        t1 = _cap
    from services import charge_kind as _ck
    # v3.0.297: the polls of the rise (valley .. top), the moment the car
    # demonstrably charged, and the stop it stood at then. A top SoC that only
    # showed up after the car had left (two hours without a poll, then one at
    # home, 23.12.2026) ends the charge at the departure from the charger —
    # the car does not charge while it drives.
    _rise_rows = [s for s in recent if valley.timestamp <= s.timestamp <= peak.timestamp]
    _during = _ck.rise_moment(_rise_rows)
    _peak_kw = _ck.peak_power_kw(_rise_rows, bk)
    _rise_stop = (_ck.charging_stop(vid, t0, t1, during=_during)
                  if _during is not None else None)
    if (_rise_stop is not None and valley.odometer_km is not None
            and _peak_odo is not None and _peak_odo != valley.odometer_km):
        t1 = _ck.end_at_departure(_rise_stop, t1, _rise_rows)
    extra_reasons = ['soc_jump']
    metered = None
    try:
        from services.shelly_link import messung_im_fenster
        metered = messung_im_fenster(vid, t0, t1)
    except Exception as e:
        logger.debug(f"wallbox lookup for the SoC jump failed: {e}")
    if metered is not None:
        t0 = datetime.fromtimestamp(int(metered.start_ts))
        t1 = datetime.fromtimestamp(int(metered.end_ts))
    else:
        if (t1 - t0) > _td(hours=_AUTO_CHARGE_SOCRISE_MAX_WINDOW_HOURS):
            t0 = t1 - _td(hours=_AUTO_CHARGE_SOCRISE_MAX_WINDOW_HOURS)
        if (t1 - t0) > _td(minutes=_AUTO_CHARGE_SOCRISE_WINDOW_NOTE_MIN):
            extra_reasons.append('time_window')
    if t1 <= t0:
        t1 = t0 + _td(minutes=1)

    soc_from = max(0, int(round(valley.soc_percent - drive_consumed_pct)))
    soc_to = end_sync.soc_percent
    if soc_to <= soc_from:
        return None
    # Anchor the date on the start of the window (the "before charge" side).
    charge_date = t0.date()

    _days = {valley.timestamp.date(), end_sync.timestamp.date(),
             t0.date(), t1.date()}
    existing = Charge.query.filter(
        Charge.vehicle_id == vid,
        Charge.date.in_(_days),
    ).all()
    # The car maker's own charging log wins here too (Renault/Dacia).
    from services import renault_charge_import as _rci
    if _rci.covered(vid, t0, t1, soc_from, soc_to, _days):
        return None
    existing = [c for c in existing if not _rci.is_renault_charge(c)]
    merge_target = None
    for c in existing:
        if heal:
            # The look-back only fills gaps. Anything filed near this window
            # — by a person, a meter or a detector — stands as it is.
            cs, ce = _ck.charge_window(c)
            if c.soc_from is None or c.soc_to is None:
                return None
            if not (c.soc_to <= soc_from or c.soc_from >= soc_to):
                return None
            if cs is not None and ce is not None and cs <= t1 and ce >= t0:
                return None
            continue
        if c.soc_from is None or c.soc_to is None:
            return None  # opaque same-day charge — leave alone
        overlaps = not (c.soc_to <= soc_from or c.soc_from >= soc_to)
        if not c.needs_review:
            if overlaps:
                return None  # reviewed/manual charge wins
            continue
        if overlaps:
            merge_target = c
            break

    eff = _get_charge_efficiency(vehicle_id=vid)

    # v3.0.64: live CO2 over the actual SoC-rise window. No stale fallback —
    # leave NULL if ENTSO-E hasn't published yet; the backfill thread picks
    # it up later.
    def _co2_for(a, b):
        api_key = AppConfig.get('entsoe_api_key', Config.ENTSOE_API_KEY)
        if not api_key:
            return None
        try:
            from services.entsoe_service import get_co2_intensity_window
            return get_co2_intensity_window(api_key, a, b)
        except Exception as e:
            logger.warning(f"ENTSO-E window query failed: {_entsoe_scrub(e)}")
            return None

    if merge_target is not None:
        new_from = min(merge_target.soc_from, soc_from)
        new_to = max(merge_target.soc_to, soc_to)
        t_start, t_end_old = _ck.charge_window(merge_target)
        t_start = min(t_start, t0) if t_start else t0
        # v3.0.231: nothing new (the car just stands at the top SoC) → no
        # rewrite, no log line per poll.
        if (new_from == merge_target.soc_from and new_to == merge_target.soc_to
                and merge_target.review_reason
                and t_end_old is not None
                and abs((t_end_old - t1).total_seconds()) < 60):
            return None
        minutes = (t1 - t_start).total_seconds() / 60.0
        _in = [s for s in recent if t_start <= s.timestamp <= t1]
        _m_during = _ck.rise_moment(_in) or _during
        stop = _ck.charging_stop(vid, t_start, t1, during=_m_during)
        cls = _ck.classify(new_from, new_to, bk, minutes,
                           place_label=stop.label if stop else None,
                           ac_place=_ck.known_ac_place(stop),
                           samples=samples, ac_limit=_ck.ac_limit_kw(vid),
                           max_gap_min=_ck.max_gap_minutes(_in),
                           peak_kw=_ck.peak_power_kw(_in, bk),
                           dc_place=_ck.known_dc_place(stop))
        kind = 'DC' if merge_target.charge_type == 'DC' else cls['type']
        place = _ck.charge_place(vid, t_start, t1, kind,
                                 fallback_sync=peak, exclude_id=merge_target.id,
                                 during=_m_during)
        # v3.0.297: the grid intensity is a network call — fetch it while the
        # session is clean. Asked after the row below was changed, the next
        # query flushed it, the call hung (no timeout) and held the database's
        # write lock: two hours without a single stored poll (23.12.2026).
        co2 = _co2_for(t_start, t1)
        merge_target.soc_from = new_from
        merge_target.soc_to = new_to
        merge_target.odometer = _peak_odo
        merge_target.created_at = end_sync.timestamp
        merge_target.charge_end_hour = t1.hour  # v3.0.64
        merge_target.charge_end_min = t1.minute
        if co2 is not None:
            merge_target.co2_g_per_kwh = co2
            merge_target.co2_estimated = False
        # v3.0.113 rule kept: DC bypasses the on-board charger, gross == net.
        _ck.apply(merge_target, kind=kind, place=place, reasons=cls['reasons'],
                  battery_kwh=bk, efficiency=eff)
        db.session.commit()
        logger.info(
            f"Auto-detected charge (SoC-rise) merged into id={merge_target.id}: "
            f"now {merge_target.charge_type} {new_from}->{new_to}% "
            f"{merge_target.kwh_loaded}kWh (avg {cls['avg_kw']} kW)"
        )
        return merge_target

    minutes = (t1 - t0).total_seconds() / 60.0
    stop = _ck.charging_stop(vid, t0, t1, during=_during)
    _in = [s for s in recent if t0 <= s.timestamp <= t1]
    cls = _ck.classify(soc_from, soc_to, bk, minutes,
                       place_label=stop.label if stop else None,
                       ac_place=_ck.known_ac_place(stop),
                       samples=samples, ac_limit=_ck.ac_limit_kw(vid),
                       bracketed=metered is None,
                       max_gap_min=(_ck.max_gap_minutes(_in) if metered is None
                                    else minutes),
                       peak_kw=_peak_kw if metered is None else None,
                       dc_place=_ck.known_dc_place(stop))
    charge_type = cls['type']
    place = _ck.charge_place(vid, t0, t1, charge_type, fallback_sync=peak,
                             during=_during)

    c = Charge(
        vehicle_id=vid, date=charge_date, charge_hour=t0.hour,
        charge_start_min=t0.minute,
        charge_end_hour=t1.hour,
        charge_end_min=t1.minute,
        charge_type=charge_type, soc_from=soc_from, soc_to=soc_to,
        odometer=_peak_odo,
        co2_g_per_kwh=_co2_for(t0, t1),
        needs_review=True, created_at=end_sync.timestamp,
        notes=_ck.SOC_RISE_NOTE,
    )
    _ck.apply(c, kind=charge_type, place=place,
              reasons=list(cls['reasons']) + extra_reasons,
              battery_kwh=bk, efficiency=eff)
    _wartet = (not heal) and _wallbox_warten(c)
    db.session.add(c)
    db.session.commit()
    logger.info(
        f"Auto-detected charge (SoC-rise) id={c.id}: {charge_type} "
        f"{soc_from}->{soc_to}% {c.kwh_loaded}kWh (avg {cls['avg_kw']} kW, "
        f"place {'known' if place['lat'] is not None else 'unknown'}, "
        f"gap={gap_hours:.1f}h{', parked' if parked else ''}"
        f"{', wallbox window' if metered is not None else ''}"
        f"{', look-back' if heal else ''}, "
        f"{'waiting for the wallbox' if _wartet else 'needs_review'})"
    )
    if _wartet:
        _wallbox_wecken()
    elif not heal:
        _queue_charge_notice(c)
    return c


def heal_missed_charges(vehicle_id=None, days=30, now=None):
    """Look back over the stored readings for charges nobody filed.

    v3.0.231. Runs the SoC-jump detector over every reading of the last
    ``days`` days that ends a rise (the next reading is not higher, or the
    car moved, or it is the last one) — in heal mode, so it only ADDS what is
    missing: a charge anything else already covers (typed in, corrected,
    measured, detected) is never touched. A car whose source files its own
    charges is left alone. Returns a tally.
    """
    from datetime import timedelta as _td
    from models.database import Vehicle
    now = now or datetime.now()
    since = now - _td(days=days)
    out = {'checked': 0, 'created': 0, 'cars': 0}
    vq = Vehicle.query.filter(Vehicle.api_brand.isnot(None))
    if vehicle_id is not None:
        vq = vq.filter(Vehicle.id == vehicle_id)
    for v in vq.all():
        if _records_own_charges(v.id):
            continue
        rows = (VehicleSync.query
                .filter(VehicleSync.vehicle_id == v.id,
                        VehicleSync.timestamp >= since,
                        VehicleSync.timestamp <= now)
                .order_by(VehicleSync.timestamp.asc(), VehicleSync.id.asc()).all())
        if len(rows) < 2:
            continue
        out['cars'] += 1
        for i, r in enumerate(rows):
            if r.soc_percent is None or r.is_charging:
                continue
            nxt = rows[i + 1] if i + 1 < len(rows) else None
            if (nxt is not None and nxt.soc_percent is not None
                    and nxt.soc_percent > r.soc_percent
                    and nxt.odometer_km == r.odometer_km):
                continue        # still rising: the top comes later
            out['checked'] += 1
            try:
                c = _detect_auto_charge_from_soc_rise(r, heal=True)
            except Exception as e:
                db.session.rollback()
                logger.warning(f"missed-charge look-back failed at sync {r.id}: {e}")
                continue
            if c is not None:
                out['created'] += 1
    return out


def register_routes(app):

    # ── FIRST-RUN SETUP WIZARD (VM deployments) ───────────────
    # When ev-provision finishes on a fresh VM it drops /srv/ev-data/.setup_pending.
    # The hook below redirects non-setup requests to the /setup wizard until
    # the end user has changed the temporary LUKS passphrase — so they never
    # have to SSH in and run cryptsetup manually.
    _SETUP_ALLOWED_PREFIXES = ('/setup', '/api/setup/', '/static/', '/api/health',
                               '/manifest.webmanifest', '/sw.js', '/favicon.ico')

    @app.before_request
    def _kept_results_begin():
        from services import kept
        kept.begin()

    @app.before_request
    def _setup_guard():
        from services.setup_service import is_setup_pending
        if not is_setup_pending():
            return None
        path = request.path or '/'
        if any(path.startswith(p) for p in _SETUP_ALLOWED_PREFIXES):
            return None
        # Browser navigation → redirect to wizard. Non-GET (API calls etc)
        # get a clean 503 JSON so they can handle it programmatically.
        if request.method == 'GET':
            return redirect(url_for('setup_wizard'))
        return jsonify({'error': 'setup_pending', 'redirect': '/setup'}), 503

    @app.route('/setup', methods=['GET'])
    def setup_wizard():
        from services.setup_service import (
            is_setup_pending, get_luks_device, load_state, luks_in_use,
        )
        if not is_setup_pending():
            return redirect(url_for('dashboard'))
        # LUKS is optional now — only encrypted installs get the passphrase
        # step. Plain installs jump straight to the web-login step.
        has_luks = luks_in_use()
        return render_template(
            'setup.html',
            luks_in_use=has_luks,
            luks_device=(get_luks_device() or '(unknown)') if has_luks else '',
            setup_state=load_state(),
            app_version=Config.APP_VERSION,
        )

    @app.route('/api/setup/change_luks', methods=['POST'])
    def api_setup_change_luks():
        from services.setup_service import (
            is_setup_pending, change_luks_passphrase, mark_step_done,
        )
        if not is_setup_pending():
            return jsonify({'error': 'setup_not_pending'}), 400

        data = request.get_json(silent=True) or {}
        old_pass = (data.get('old_passphrase') or '').strip()
        new_pass = (data.get('new_passphrase') or '').strip()
        new_pass_confirm = (data.get('new_passphrase_confirm') or '').strip()

        if new_pass != new_pass_confirm:
            return jsonify({'error': t('err.passphrase_mismatch')}), 400

        ok, msg = change_luks_passphrase(old_pass, new_pass)
        if not ok:
            return jsonify({'error': msg}), 400

        mark_step_done('luks_done')
        return jsonify({'ok': True, 'message': msg})

    @app.route('/api/setup/create_web_login', methods=['POST'])
    def api_setup_create_web_login():
        """Wizard step 2: create the web-UI login and enable the auth guard.

        Replaces the pre-v2.14 step that shelled out to `chpasswd` to change
        the `ev-tracker` Unix password. That was the wrong shape of secret —
        end users never SSH into the VM anyway, and changing the Unix
        password locked the admin out of maintenance access. The web login
        is the credential the end user actually needs, and it lives in the
        app's own DB (hashed via Werkzeug).
        """
        from services.setup_service import (
            is_setup_pending, mark_step_done, load_state, complete_setup,
        )
        from services.auth_service import set_credentials, login_user
        if not is_setup_pending():
            return jsonify({'error': 'setup_not_pending'}), 400

        data = request.get_json(silent=True) or {}
        username = (data.get('username') or '').strip()
        password = data.get('password') or ''
        confirm = data.get('password_confirm') or ''

        if not username:
            return jsonify({'error': t('err.username_empty')}), 400
        if password != confirm:
            return jsonify({'error': t('err.new_password_mismatch')}), 400

        try:
            set_credentials(username, password)
        except ValueError as e:
            return jsonify({'error': str(e)}), 400

        # Log the user in immediately so they don't land on the login page
        # right after finishing setup.
        login_user(username)

        mark_step_done('weblogin_done')

        # v2.29: a 3rd "Fahrzeuge anlegen" step now follows so the
        # user populates the fleet before the wizard exits. The
        # marker / state file is cleared by api_setup_save_vehicles
        # when the third step finishes; here we just return a hint
        # so the frontend advances to the next step instead of
        # navigating to /.
        return jsonify({'ok': True, 'message': t('msg.web_login_created'), 'next_step': 'vehicles'})

    @app.route('/api/setup/save_vehicles', methods=['POST'])
    def api_setup_save_vehicles():
        """Wizard step 3: register at least one vehicle.

        Body: JSON {"vehicles": [{name, brand, model, battery_kwh,
        max_ac_kw}, ...]}. Each entry must carry a non-empty name; the
        rest is optional and can be filled in later via Settings →
        Fahrzeuge. Empty payload is rejected so the wizard cannot be
        skipped.
        """
        from services.setup_service import (
            is_setup_pending, mark_step_done, load_state, complete_setup,
            luks_in_use,
        )
        from models.database import Vehicle
        if not is_setup_pending():
            return jsonify({'error': 'setup_not_pending'}), 400

        data = request.get_json(silent=True) or {}
        rows = data.get('vehicles') or []
        cleaned = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = (row.get('name') or '').strip()[:64]
            if not name:
                continue
            cleaned.append({
                'name': name,
                'brand': (row.get('brand') or '').strip()[:32] or None,
                'model': (row.get('model') or '').strip()[:64] or None,
                'battery_kwh': _float(row.get('battery_kwh')),
                'max_ac_kw': _float(row.get('max_ac_kw')),
            })
        if not cleaned:
            return jsonify({'error': t('err.setup_no_vehicle')}), 400

        # Wipe the placeholder Vehicle#1 if it's still the migration
        # default and has no data attached — fresh install path. Keeps
        # the user-entered list as the only fleet members.
        from models.database import (
            Charge as _Charge, VehicleSync as _VehicleSync,
            ParkingEvent as _ParkingEvent, VehicleTrip as _VehicleTrip,
            MaintenanceEntry as _MaintenanceEntry,
        )
        placeholder = (Vehicle.query
                       .order_by(Vehicle.id.asc()).first())
        if placeholder is not None and not placeholder.battery_kwh and not placeholder.api_brand:
            in_use = (
                _Charge.query.filter_by(vehicle_id=placeholder.id).count()
                + _VehicleSync.query.filter_by(vehicle_id=placeholder.id).count()
                + _ParkingEvent.query.filter_by(vehicle_id=placeholder.id).count()
                + _VehicleTrip.query.filter_by(vehicle_id=placeholder.id).count()
                + _MaintenanceEntry.query.filter_by(vehicle_id=placeholder.id).count()
            )
            if in_use == 0:
                db.session.delete(placeholder)
                db.session.commit()

        for cv in cleaned:
            v = Vehicle(name=cv['name'], brand=cv['brand'], model=cv['model'],
                        battery_kwh=cv['battery_kwh'], max_ac_kw=cv['max_ac_kw'],
                        is_archived=False, auto_sync=True, color='#0d6efd')
            db.session.add(v)
        db.session.commit()
        # Mirror the FIRST vehicle's basics onto the legacy AppConfig
        # keys so the sync_service + stats helpers (which haven't been
        # vehicle-aware'd yet) see the right defaults out of the gate.
        first = (Vehicle.query.filter_by(is_archived=False)
                 .order_by(Vehicle.id.asc()).first())
        if first is not None:
            if first.battery_kwh:
                AppConfig.set('battery_kwh', str(first.battery_kwh))
            if first.max_ac_kw:
                AppConfig.set('max_ac_kw', str(first.max_ac_kw))
            if first.name:
                AppConfig.set('car_model', first.name)

        mark_step_done('vehicles_done')
        # All required steps done → exit the wizard. The LUKS step only
        # exists on encrypted installs; on plain installs it is implicitly
        # satisfied, so we don't gate completion on luks_done there.
        state = load_state()
        luks_ok = state.get('luks_done') or not luks_in_use()
        if (luks_ok and state.get('weblogin_done')
                and state.get('vehicles_done')):
            complete_setup()
        return jsonify({'ok': True, 'count': len(cleaned), 'redirect': '/'})

    @app.route('/api/health', methods=['GET'])
    def api_health():
        # Reads the database for real (``select 1`` alone never touches the
        # file): a pool that lost its files is healed and asked once more,
        # and only then does the answer turn 503 — which is what turns the
        # container health check ``unhealthy``. The counters are the record
        # of earlier heals; there is no push message.
        from services import db_guard as _db_guard
        ok, kind = _db_guard.probe(db)
        st = _db_guard.stats()
        body = {'ok': ok, 'version': Config.APP_VERSION,
                'db': 'ok' if ok else kind,
                'db_heals': st['heals'], 'db_io_errors': st['io_errors']}
        return jsonify(body), (200 if ok else 503)

    @app.route('/api/readonly/vehicle', methods=['GET'])
    def api_readonly_vehicle():
        """v3.0.176: read-only vehicle status behind its own bearer token.

        Exempt from the web login (exact path only) because it checks its
        own token — see services/readonly_api.py. No token configured →
        404, the endpoint does not exist. Wrong or missing token → 401.
        Too many failures in a minute → 429 for everyone until it cools
        down. Nothing here writes to the database.
        """
        from services import readonly_api as ro
        expected = ro.stored_hash()
        if not expected:
            return jsonify({'error': 'not_found'}), 404
        wait = ro.brake_retry_after()
        if wait:
            resp = jsonify({'error': 'too_many_attempts'})
            resp.status_code = 429
            resp.headers['Retry-After'] = str(wait)
            return resp
        presented = ro.bearer_from_header(request.headers.get('Authorization'))
        if not ro.token_matches(presented, expected):
            ro.note_failure()
            resp = jsonify({'error': 'unauthorized'})
            resp.status_code = 401
            resp.headers['WWW-Authenticate'] = 'Bearer'
            return resp
        resp = jsonify(ro.build_payload(Config.APP_VERSION))
        resp.headers['Cache-Control'] = 'no-store'
        return resp

    @app.route('/api/sync/health', methods=['GET'])
    def api_sync_health():
        """Watchdog snapshot for the dashboard badge.

        Status calculation:
          green  — bg-loop ticked recently, no recent timeout
          yellow — bg-loop overdue (active window) or a recent timeout
          red    — last force_refresh hung past the 120 s threshold and
                   no successful tick since
        """
        from services.vehicle.sync_service import (
            get_bg_loop_health, is_12v_low, _latest_12v_percent,
            LOW_12V_THRESHOLD_PERCENT,
        )
        from datetime import datetime as _dt, timedelta as _td

        bg = get_bg_loop_health()
        # 12 V lockout signal for the active vehicle.
        _picker_h = _active_vehicle_id()
        _vid_h = _picker_h if isinstance(_picker_h, int) else None
        if _vid_h is None:
            from models.database import Vehicle as _Vh
            _vh = (_Vh.query.filter_by(is_archived=False)
                   .order_by(_Vh.id.asc()).first())
            _vid_h = _vh.id if _vh else None
        # v3.0.280: an archived car has no live state to warn about — its
        # last GPS fix is old by definition and its 12 V reading is history.
        _arch_h = _archive_info_cached(_vid_h) if _vid_h else None
        battery_12v = _latest_12v_percent(_vid_h) if (_vid_h and not _arch_h) else None
        low_12v_lockout = bool(_vid_h and not _arch_h and is_12v_low(_vid_h))
        # Neuester GPS-Fix: nimmt die juengste Sync-Zeile MIT Koordinaten.
        # Bewusst nicht der AppConfig-Anker allein — der wird nur bei einem
        # erfolgreichen Force-Refresh gesetzt und fehlt genau dann, wenn die
        # Frage interessant wird.
        fresh_gps_age_hours = None
        try:
            from models.database import VehicleSync as _VSg
            _q = _VSg.query.filter(_VSg.location_lat.isnot(None))
            if _arch_h:
                raise LookupError('archived')
            if _vid_h:
                _q = _q.filter(_VSg.vehicle_id == _vid_h)
            _g = _q.order_by(_VSg.timestamp.desc()).first()
            if _g is not None and _g.timestamp is not None:
                fresh_gps_age_hours = round(
                    (_dt.now() - _g.timestamp).total_seconds() / 3600.0, 1)
        except Exception:
            fresh_gps_age_hours = None
        try:
            from services.vehicle.connector_hyundai_kia import get_force_refresh_health
            fr = get_force_refresh_health()
        except Exception:
            fr = {'last_attempt_at': None, 'last_outcome': None,
                  'last_outcome_at': None, 'last_error': None,
                  'timeout_count_24h': 0, 'timeout_threshold_sec': 120}

        now = _dt.now()
        status = 'green'
        reason = ''
        last_tick = bg.get('last_tick_at')
        # Bg-loop tick freshness check — smart window samples every 10
        # min by default; we allow 30 min of grace before yellow.
        if last_tick is None:
            status = 'yellow'
            reason = 'bg_loop_not_yet_ticked'
        else:
            age_min = (now - last_tick).total_seconds() / 60
            if age_min > 60:
                status = 'red'
                reason = f'bg_loop_silent_for_{int(age_min)}min'
            elif age_min > 30:
                status = 'yellow'
                reason = f'bg_loop_overdue_{int(age_min)}min'

        # Recent timeout escalates the badge (overrides green).
        if fr.get('last_outcome') == 'timeout' and fr.get('last_outcome_at'):
            to_age = (now - fr['last_outcome_at']).total_seconds() / 60
            if to_age < 30 and status == 'green':
                status = 'yellow'
                reason = f'force_refresh_timed_out_{int(to_age)}min_ago'

        # 12 V lockout escalates to yellow (and overrides green) so the
        # user sees the dashboard chip change colour without having to
        # open the trips page.
        if low_12v_lockout and status == 'green':
            status = 'yellow'
            reason = f'low_12v_lockout_{battery_12v}pct'

        if _arch_h:
            status, reason = 'archived', 'vehicle_archived'
        return jsonify({
            'status': status,
            'reason': reason,
            'archived': _arch_h,
            'bg_loop': {
                'running': bg.get('running'),
                'last_tick_at': last_tick.isoformat() if last_tick else None,
                'last_outcome': bg.get('last_outcome'),
                'age_minutes': (
                    int((now - last_tick).total_seconds() / 60)
                    if last_tick else None
                ),
            },
            'force_refresh': {
                'last_attempt_at': (
                    fr['last_attempt_at'].isoformat()
                    if fr.get('last_attempt_at') else None
                ),
                'last_outcome': fr.get('last_outcome'),
                'last_outcome_at': (
                    fr['last_outcome_at'].isoformat()
                    if fr.get('last_outcome_at') else None
                ),
                'last_error': fr.get('last_error'),
                'timeout_count_24h': fr.get('timeout_count_24h', 0),
                'timeout_threshold_sec': fr.get('timeout_threshold_sec', 120),
            },
            'battery_12v': battery_12v,
            'low_12v_lockout': low_12v_lockout,
            'low_12v_threshold': LOW_12V_THRESHOLD_PERCENT,
            # v3.0.144: Alter des neuesten GPS-Fixes in Stunden. Die Sperre
            # selbst ist nur ein Augenblickswert — ihre FOLGE (Position und
            # Fahrtenbuch wachsen nicht weiter) ueberlebt sie. Ohne diese Zahl
            # sieht der Benutzer nach dem Ende der Sperre einen leeren
            # Hinweisbereich und alte Daten, ohne Zusammenhang.
            'fresh_gps_age_hours': fresh_gps_age_hours,
            # Sign-in state per car, for an outside watcher. No error
            # detail and no credentials — only the machine-readable state.
            'vehicles': _login_health_vehicles(),
        })

    def _login_health_vehicles():
        try:
            from models.database import Vehicle as _Vl
            from services.vehicle import login_state as _ls
            from services.vehicle import pleos_key as _pk
            from services.vehicle.catalog import credentials_present as _cp
            out = []
            for _v in (_Vl.query.filter_by(is_archived=False)
                       .order_by(_Vl.id.asc()).all()):
                if not (_v.api_brand and _cp(_v.api_brand, _v.api_username,
                                             _v.api_password, _v.api_vin)):
                    continue
                rec = _ls.read(_v.id) or {}
                login = {k: rec.get(k) for k in
                         ('state', 'kind', 'since', 'last_ok_at',
                          'paused_until', 'attempts')}
                # Pleos: when the key runs out, and how sure that date is.
                # Computed now (days_left moves daily); null when unknown.
                login['key_expires'] = _pk.expiry(_v) if _pk.is_pleos(_v.api_brand) else None
                out.append({
                    'id': _v.id,
                    'name': _v.name,
                    'api_brand': _v.api_brand,
                    'login': login,
                })
            return out
        except Exception as e:
            logger.debug(f"sync health: login states unavailable: {e}")
            return []

    # ── LUKS auto-unlock (v3.0.3) ─────────────────────────────
    # Lets the user opt out of typing the LUKS passphrase on every
    # reboot. A small root-owned wrapper (/usr/local/bin/ev-luks-
    # autounlock) verifies the passphrase against the LUKS volume and
    # stores it at /etc/ev-tracker/luks-keyfile (mode 0400, root-only)
    # so ev-unlock-web can use it on the next boot. The trade-off is
    # explicit in the UI: anyone with disk access can read the
    # passphrase, so this is for trusted-network deployments only.

    def _luks_autounlock_call(action, passphrase=None):
        import subprocess as _sp
        cmd = ['sudo', '-n', '/usr/local/bin/ev-luks-autounlock', action]
        try:
            r = _sp.run(
                cmd,
                input=(passphrase.encode('utf-8') if passphrase else None),
                capture_output=True,
                timeout=20,
            )
        except FileNotFoundError:
            return False, 'helper_missing', ''
        except Exception as e:
            return False, str(e), ''
        out = (r.stdout or b'').decode(errors='replace').strip()
        err = (r.stderr or b'').decode(errors='replace').strip()
        return r.returncode == 0, err, out

    @app.route('/api/luks/auto-unlock/status', methods=['GET'])
    def api_luks_autounlock_status():
        ok, _err, out = _luks_autounlock_call('status')
        if not ok:
            return jsonify({'available': False, 'enabled': False})
        return jsonify({'available': True, 'enabled': out == 'enabled'})

    @app.route('/api/luks/auto-unlock/enable', methods=['POST'])
    def api_luks_autounlock_enable():
        data = request.get_json(silent=True) or {}
        passphrase = (data.get('passphrase') or '').strip()
        if not passphrase:
            return jsonify({'ok': False, 'error': t('err.passphrase_empty')}), 400
        ok, err, _out = _luks_autounlock_call('enable', passphrase=passphrase)
        if not ok:
            low = (err or '').lower()
            if 'rejected' in low or 'no key' in low:
                msg = t('err.current_password_wrong')
            elif 'helper_missing' in low:
                msg = t('err.luks_helper_missing')
            else:
                msg = err or 'unknown'
            return jsonify({'ok': False, 'error': msg}), 400
        return jsonify({'ok': True})

    @app.route('/api/luks/auto-unlock/disable', methods=['POST'])
    def api_luks_autounlock_disable():
        ok, err, _out = _luks_autounlock_call('disable')
        if not ok:
            return jsonify({'ok': False, 'error': err or 'unknown'}), 400
        return jsonify({'ok': True})

    @app.route('/api/luks/change-passphrase', methods=['POST'])
    def api_luks_change_passphrase():
        """Change the LUKS passphrase on the running data volume.

        If auto-unlock was enabled, the stored keyfile gets refreshed
        with the new passphrase after a successful change — otherwise
        the next reboot would fail to auto-unlock with the stale key.
        """
        from services.setup_service import change_luks_passphrase
        data = request.get_json(silent=True) or {}
        old_pass = (data.get('old_passphrase') or '').strip()
        new_pass = (data.get('new_passphrase') or '').strip()
        new_pass_confirm = (data.get('new_passphrase_confirm') or '').strip()
        if not old_pass or not new_pass:
            return jsonify({'ok': False, 'error': t('err.passphrase_empty')}), 400
        if new_pass != new_pass_confirm:
            return jsonify({'ok': False, 'error': t('err.passphrase_mismatch')}), 400
        if len(new_pass) < 6:
            return jsonify({'ok': False, 'error': t('err.passphrase_too_short')}), 400
        ok, msg = change_luks_passphrase(old_pass, new_pass)
        if not ok:
            return jsonify({'ok': False, 'error': msg}), 400
        # If auto-unlock was on, refresh the stored keyfile with the new
        # passphrase. Failure here is loud (would otherwise leave the
        # stored key stale → next boot can't auto-unlock).
        au_ok, _err, au_out = _luks_autounlock_call('status')
        if au_ok and au_out == 'enabled':
            re_ok, re_err, _ = _luks_autounlock_call('enable', passphrase=new_pass)
            if not re_ok:
                return jsonify({
                    'ok': True,
                    'warning': t('flash.luks_changed_autounlock_stale', error=re_err),
                })
        return jsonify({'ok': True, 'message': t('flash.luks_changed')})

    # ── AUTH GUARD (optional web-UI login) ────────────────────
    # Opt-in password gate in front of the app. Owner enables it in
    # Settings → Zugangsschutz; credentials live in AppConfig (hashed).
    _AUTH_ALLOWED_PREFIXES = ('/login', '/logout', '/static/', '/api/health',
                              '/setup', '/api/setup/')
    # v3.0.176: paths that check their OWN credential and therefore skip the
    # web login. Compared for equality, never as a prefix — a prefix entry
    # would also open every future route that happens to start the same way.
    # The install files are fetched by the browser without the
    # session cookie (manifest) or before a page exists (service worker), so
    # they stay open; they hold no data, only the app name, colours and icons.
    _AUTH_ALLOWED_EXACT = frozenset({'/api/readonly/vehicle',
                                     '/api/energy-days/import',
                                     '/api/import/charging-invoice',
                                     '/manifest.webmanifest',
                                     '/sw.js',
                                     '/favicon.ico'})

    @app.before_request
    def _auth_guard():
        from services.auth_service import is_auth_enabled, is_logged_in
        if not is_auth_enabled():
            return None
        if is_logged_in():
            return None
        path = request.path or '/'
        if path in _AUTH_ALLOWED_EXACT:
            return None
        if any(path.startswith(p) for p in _AUTH_ALLOWED_PREFIXES):
            return None
        if request.method == 'GET':
            return redirect(url_for('login_page', next=path))
        return jsonify({'error': 'auth_required'}), 401

    @app.route('/login', methods=['GET', 'POST'])
    def login_page():
        from services.auth_service import (
            is_auth_enabled, verify_credentials, login_user, safe_next,
            login_retry_after, note_login_failure, clear_login_failures,
        )
        if not is_auth_enabled():
            return redirect(url_for('dashboard'))

        error = None
        status, headers = 200, {}
        next_url = safe_next(request.form.get('next') or request.args.get('next'))
        if request.method == 'POST':
            username = (request.form.get('username') or '').strip()
            password = request.form.get('password') or ''
            wait = login_retry_after(request.remote_addr)
            if wait:
                # Not even looked at, so guessing learns nothing meanwhile.
                error = t('login.too_many', seconds=wait)
                status, headers = 429, {'Retry-After': str(wait)}
            elif verify_credentials(username, password):
                clear_login_failures(request.remote_addr)
                login_user(username)
                return redirect(next_url)
            else:
                note_login_failure(request.remote_addr)
                error = t('login.error')
        return render_template(
            'login.html',
            error=error,
            next_url=next_url,
        ), status, headers

    # ── INSTALLABLE APP (PWA) ─────────────────────────────────
    # Manifest + service worker so the tracker can sit on the home
    # screen like an app (Android: install prompt, iPhone: add to home
    # screen). The worker only has a fetch handler that goes to the network;
    # nothing is cached, live data never comes from a cache.
    @app.route('/manifest.webmanifest')
    def web_app_manifest():
        icons = '/static/icons/'
        data = {
            'name': 'EV Charge Tracker',
            'short_name': 'EV Tracker',
            'id': '/',
            'start_url': '/',
            'scope': '/',
            'display': 'standalone',
            'orientation': 'any',
            'background_color': '#132a43',
            'theme_color': '#1B3A5C',
            'icons': [
                {'src': icons + 'icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
                {'src': icons + 'icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
                {'src': icons + 'icon-maskable-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
            ],
        }
        resp = make_response(json.dumps(data))
        resp.headers['Content-Type'] = 'application/manifest+json'
        resp.headers['Cache-Control'] = 'no-cache'
        return resp

    @app.route('/sw.js')
    def web_app_service_worker():
        body = (
            "// EV Tracker service worker: makes the app installable, caches nothing.\n"
            "self.addEventListener('install', function () { self.skipWaiting(); });\n"
            "self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });\n"
            "// Not calling respondWith() leaves every request to the browser: always live.\n"
            "self.addEventListener('fetch', function () {});\n"
        )
        resp = make_response(body)
        resp.headers['Content-Type'] = 'application/javascript; charset=utf-8'
        resp.headers['Cache-Control'] = 'no-cache'
        resp.headers['Service-Worker-Allowed'] = '/'
        return resp

    @app.route('/favicon.ico')
    def web_app_favicon():
        return send_from_directory(os.path.join(app.static_folder, 'icons'),
                                   'favicon.ico', max_age=86400)

    # ── MAP TILE PROXY ────────────────────────────────────────
    # The maps ask this route instead of the OpenStreetMap tile servers:
    # the browser sends no referer to a foreign host (Referrer-Policy:
    # same-origin), and the tile servers block such requests. The server
    # fetches with an identifying User-Agent and keeps a disk cache.
    # Behind the web login like every page; z/x/y are validated integers
    # inside the tile grid and the upstream host is fixed.
    @app.route('/tiles/<int:z>/<int:x>/<int:y>.png')
    def map_tile(z, x, y):
        from services import tile_proxy
        if not tile_proxy.valid_tile(z, x, y):
            return ('', 404)
        data, source = tile_proxy.get_tile(
            os.path.join(DATA_DIR, 'tile_cache'), z, x, y,
            Config.APP_VERSION)
        resp = make_response(data)
        resp.headers['Content-Type'] = 'image/png'
        if source == 'placeholder':
            # Do not let the browser keep the stand-in for long.
            resp.headers['Cache-Control'] = 'private, max-age=30'
        else:
            resp.headers['Cache-Control'] = 'private, max-age=86400'
        resp.headers['X-Tile-Source'] = source
        return resp

    @app.route('/logout', methods=['GET', 'POST'])
    def logout_page():
        from services.auth_service import logout_user
        if request.method != 'POST':        # an old bookmark signs nobody out
            return redirect(url_for('dashboard'))
        logout_user()
        return redirect(url_for('login_page'))

    # ── AUTH ADMIN API (called from Settings page) ────────────
    @app.route('/api/auth/enable', methods=['POST'])
    def api_auth_enable():
        from services.auth_service import set_credentials, login_user
        data = request.get_json(silent=True) or request.form
        username = (data.get('username') or '').strip()
        password = data.get('password') or ''
        confirm = data.get('password_confirm') or ''
        if password != confirm:
            return jsonify({'error': t('err.password_mismatch')}), 400
        try:
            set_credentials(username, password)
        except ValueError as e:
            return jsonify({'error': str(e)}), 400
        # Log the owner in immediately so they don't lock themselves out.
        login_user(username)
        return jsonify({'ok': True, 'message': t('msg.auth_enabled')})

    @app.route('/api/auth/disable', methods=['POST'])
    def api_auth_disable():
        from services.auth_service import is_logged_in, disable_auth
        # Only an authenticated session may disable auth — this prevents a
        # drive-by POST on an exposed instance from turning the gate off.
        if not is_logged_in():
            return jsonify({'error': t('err.not_logged_in')}), 401
        disable_auth()
        return jsonify({'ok': True, 'message': t('msg.auth_disabled')})

    @app.route('/api/auth/change_password', methods=['POST'])
    def api_auth_change_password():
        from services.auth_service import (
            is_logged_in, verify_credentials, get_username, set_credentials,
        )
        if not is_logged_in():
            return jsonify({'error': t('err.not_logged_in')}), 401
        data = request.get_json(silent=True) or request.form
        current = data.get('current_password') or ''
        new_pw = data.get('new_password') or ''
        confirm = data.get('new_password_confirm') or ''
        if new_pw != confirm:
            return jsonify({'error': t('err.new_password_mismatch')}), 400
        username = get_username()
        if not verify_credentials(username, current):
            return jsonify({'error': t('err.current_password_wrong')}), 400
        try:
            set_credentials(username, new_pw)
        except ValueError as e:
            return jsonify({'error': str(e)}), 400
        return jsonify({'ok': True, 'message': t('msg.password_changed')})

    # ── BACKUP & RESTORE (DB export / import) ────────────────
    def _checkpoint_wal() -> None:
        """Fold the -wal sidecar back into the main DB file.

        v3.0.111: since the database runs in WAL mode, the newest
        commits sit in ``ev_tracker.db-wal`` until a checkpoint. Any code
        path that copies or ships the bare ``.db`` file must checkpoint
        first or it hands out a stale snapshot. Best-effort: a failure
        here must never break the surrounding operation.
        """
        from sqlalchemy import text as _text
        try:
            db.session.execute(_text('PRAGMA wal_checkpoint(TRUNCATE)'))
            db.session.commit()
        except Exception as _e:
            logger.warning(f'WAL checkpoint failed (continuing): {_e}')

    def _drop_wal_sidecars(db_path) -> None:
        """Remove ``-wal`` / ``-shm`` next to a DB file that was just
        replaced or deleted. They belong to the old database and are
        meaningless — at best ignored, at worst confusing — beside a new
        one."""
        for suffix in ('-wal', '-shm'):
            sidecar = Path(str(db_path) + suffix)
            try:
                if sidecar.exists():
                    sidecar.unlink()
            except Exception as _e:
                logger.warning(f'Could not remove {sidecar.name}: {_e}')

    # Exports and imports the SQLite DB at data/ev_tracker.db. Contains
    # everything: charges, syncs, settings, auth credentials, THG quotas,
    # maintenance entries, cached data — the full app state in one file.
    # Importing REPLACES the current DB and restarts the service so the
    # SQLAlchemy engine picks up the new file cleanly.
    @app.route('/api/backup/export', methods=['GET'])
    def api_backup_export():
        from datetime import datetime as _dt
        db_path = Path(DATA_DIR) / 'ev_tracker.db'
        if not db_path.is_file():
            return jsonify({'error': t('err.db_file_not_found')}), 404
        # A consistent snapshot through SQLite's backup API (it includes
        # what still sits in the WAL), sent from a temporary file. Sending
        # the live file itself would open and close it in this process,
        # which drops the process's SQLite locks — see services/db_guard.py.
        import glob as _glob
        import tempfile as _tempfile
        import time as _time
        from services.db_guard import copy_live_db
        # Snapshots an earlier export could not delete (Windows) go first.
        for _old in _glob.glob(os.path.join(_tempfile.gettempdir(),
                                            'ev-tracker-export-*.db')):
            try:
                if _time.time() - os.path.getmtime(_old) > 3600:
                    os.unlink(_old)
            except OSError:
                pass
        fd, snap = _tempfile.mkstemp(prefix='ev-tracker-export-', suffix='.db')
        os.close(fd)
        try:
            copy_live_db(db_path, snap)
            fh = open(snap, 'rb')
        except Exception as e:
            try:
                os.unlink(snap)
            except OSError:
                pass
            logger.error(f'DB export: snapshot failed: {e}')
            return jsonify({'error': t('err.db_export_failed')}), 500
        try:
            # POSIX: the open handle keeps the data until it is sent, the
            # name is gone at once. Windows refuses; the next export sweeps.
            os.unlink(snap)
        except OSError:
            pass
        ts = _dt.now().strftime('%Y%m%d-%H%M%S')
        return send_file(
            fh,
            mimetype='application/x-sqlite3',
            as_attachment=True,
            download_name=f'ev-tracker-backup-{ts}.db',
        )

    @app.route('/api/backup/import', methods=['POST'])
    def api_backup_import():
        """Replace data/ev_tracker.db with an uploaded backup.

        Validates the upload as a real SQLite DB with the tables the app
        expects before touching anything live. On success, schedules a
        systemd-driven restart so SQLAlchemy picks up the new file from
        scratch — simpler than trying to dispose the engine at runtime.
        """
        import sqlite3 as _sqlite3
        import tempfile as _tempfile
        from datetime import datetime as _dt

        up = request.files.get('backup')
        if not up or not up.filename:
            return jsonify({'error': t('err.no_file_uploaded')}), 400

        tmp = _tempfile.NamedTemporaryFile(
            prefix='ev-tracker-import-', suffix='.db', delete=False
        )
        try:
            up.save(tmp.name)
            tmp.close()

            # Validate: must be a SQLite DB with our core tables.
            try:
                conn = _sqlite3.connect(tmp.name)
                cur = conn.cursor()
                cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
                tables = {row[0] for row in cur.fetchall()}
                conn.close()
            except _sqlite3.DatabaseError:
                os.unlink(tmp.name)
                return jsonify({
                    'error': t('err.not_valid_sqlite')
                }), 400

            required = {'charges', 'app_config', 'vehicle_syncs'}
            missing = required - tables
            if missing:
                os.unlink(tmp.name)
                return jsonify({
                    'error': (
                        'Datenbank-Struktur passt nicht zu ev-charge-tracker. '
                        f'Fehlende Tabellen: {", ".join(sorted(missing))}'
                    )
                }), 400

            # Safety backup of the current DB before overwriting, so a bad
            # import can be manually reverted from the file system.
            db_path = Path(DATA_DIR) / 'ev_tracker.db'
            backup_dir = Path(DATA_DIR) / 'backups'
            backup_dir.mkdir(parents=True, exist_ok=True)
            if db_path.is_file():
                # v3.0.111: under WAL the newest commits live in the -wal
                # sidecar, so fold them into the main file first — else the
                # safety copy silently loses whatever was written since the
                # last checkpoint.
                # Through SQLite's backup API, never a file copy of the live
                # database (see services/db_guard.py): consistent with the
                # WAL and leaves this process's locks alone.
                from services.db_guard import copy_live_db
                backup_name = f'ev_tracker-pre-import-{_dt.now().strftime("%Y%m%d-%H%M%S")}.db'
                copy_live_db(db_path, backup_dir / backup_name)

            # Close any open DB handles from SQLAlchemy before replacing
            # the file — on POSIX an open fd keeps the old inode alive so
            # the running process would still read from the old DB.
            try:
                db.session.close()
                db.engine.dispose()
            except Exception:
                pass

            shutil.copy2(tmp.name, db_path)
            os.unlink(tmp.name)
            # v3.0.111: the uploaded file replaces the inode, so any -wal
            # / -shm left over from the old database now describes a
            # database that no longer exists. Drop them.
            _drop_wal_sidecars(db_path)

            # Restart a few hundred ms into the future so the HTTP
            # response has time to flush. This used to call systemd
            # directly and swallow the failure, which meant a container
            # install answered "App startet neu …" and then kept serving
            # the OLD database handles.
            from services.restart_service import schedule_restart
            schedule_restart(0.5, reason='backup import')

            return jsonify({
                'ok': True,
                'message': 'Backup erfolgreich importiert. App startet neu …',
            })
        except Exception as e:
            logger.error(f"Backup import failed: {e}")
            try:
                if Path(tmp.name).exists():
                    os.unlink(tmp.name)
            except Exception:
                pass
            return jsonify({'error': t('err.import_failed', error=_fe.describe(e, context='import'))}), 500

    # ── Notify settings (ntfy and Telegram) ──────────────────────
    # Config lives in a file rather than the database because this
    # started as the LUKS-unlock alert, which has to be readable before
    # the database is. See services/notify_service.py.
    @app.route('/api/settings/notify', methods=['GET', 'POST'])
    def api_settings_notify():
        from services import notify_service
        if request.method == 'GET':
            cfg = notify_service.load()
            # 🔴 The bot token never leaves the server. Anyone who can
            # open the settings page could otherwise read it out of the
            # response and post as that bot. The page only needs to know
            # whether one is stored.
            cfg.pop('telegram_token', None)
            cfg['telegram_token_set'] = bool(notify_service.load().get('telegram_token'))
            return jsonify({'ok': True, **cfg})
        data = request.get_json(silent=True) or {}
        fields = {
            'enabled': data.get('enabled', False),
            'topic': data.get('topic', ''),
            'server': data.get('server', ''),
            'telegram_enabled': data.get('telegram_enabled', False),
            'telegram_chat_id': data.get('telegram_chat_id', ''),
        }
        # An empty token field means "keep what is stored" — the page
        # cannot show the token, so it cannot send it back either.
        if (data.get('telegram_token') or '').strip():
            fields['telegram_token'] = data['telegram_token']
        if isinstance(data.get('events'), dict):
            fields['events'] = data['events']
        try:
            path = notify_service.save(**fields)
            return jsonify({'ok': True, 'path': str(path)})
        except Exception as e:
            logger.error(f"Notify save failed: {e}")
            return jsonify({'error': _fe.describe(e, context='generic', log=False)}), 500

    # ── System updates (unattended-upgrades security only) ─────
    @app.route('/api/system/updates/status', methods=['GET'])
    def api_system_updates_status():
        from services import system_update_service
        try:
            return jsonify({'ok': True, **system_update_service.get_status()})
        except Exception as e:
            logger.error(f"System update status failed: {e}")
            return jsonify({'error': _fe.describe(e, context='generic', log=False)}), 500

    @app.route('/api/system/updates/apply', methods=['POST'])
    def api_system_updates_apply():
        from services import system_update_service
        if not system_update_service.unattended_upgrades_available():
            return jsonify({'error': t('err.unattended_missing')}), 400
        started = system_update_service.start_apply()
        if not started:
            return jsonify({'error': t('err.update_job_running')}), 409
        return jsonify({'ok': True, 'message': t('msg.security_updates_started')})

    @app.route('/api/system/reboot', methods=['POST'])
    def api_system_reboot():
        from services import system_update_service
        ok, msg = system_update_service.schedule_reboot(delay_seconds=5)
        if not ok:
            return jsonify({'error': msg}), 500
        return jsonify({'ok': True, 'message': msg})

    @app.route('/api/settings/notify/test', methods=['POST'])
    def api_settings_notify_test():
        """Send one test message through the channel the user is editing.

        🔑 It tests the values currently in the form, not the stored
        ones — otherwise "Test" would pass on yesterday's settings and
        the user would save a broken token believing it works. The one
        exception is the Telegram token: the page never receives it, so
        an empty field falls back to what is stored.
        """
        from services import notify_service
        data = request.get_json(silent=True) or {}
        channel = (data.get('channel') or 'ntfy').strip()
        message = t('msg.notify_test_body')
        title = 'EV Charge Tracker'

        if channel == 'telegram':
            token = (data.get('telegram_token') or '').strip()
            if not token:
                token = notify_service.load().get('telegram_token', '')
            chat_id = (data.get('telegram_chat_id') or '').strip()
            if not token:
                return jsonify({'error': t('err.telegram_token_missing')}), 400
            if not chat_id:
                return jsonify({'error': t('err.telegram_chat_missing')}), 400
            ok, info = notify_service.send_telegram(token, chat_id, message, title)
        else:
            topic = (data.get('topic') or '').strip()
            server = (data.get('server') or '').strip() or 'https://ntfy.sh'
            if not topic:
                return jsonify({'error': t('err.topic_missing')}), 400
            ok, info = notify_service.send(topic, server, message, title)

        if ok:
            return jsonify({'ok': True})
        return jsonify({'error': info}), 502

    @app.template_filter('badge_text')
    def badge_text(color):
        """White text on `color` where that is readable (WCAG AA), else black."""
        h = (color or '#0d6efd').lstrip('#')
        try:
            if len(h) == 3:
                h = ''.join(c * 2 for c in h)
            rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        except (ValueError, IndexError):
            return '#fff'
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
        # White wherever it passes AA (4.5, rounded): black on a mid blue
        # passes the formula and is still the harder one to read.
        return '#fff' if round(1.05 / (lum + 0.05), 1) >= 4.5 else '#000'

    # v3.0.231: why an auto charge wants checking, in the active language.
    from services.charge_kind import review_texts as _review_texts
    app.jinja_env.globals['charge_review_texts'] = _review_texts
    # v3.0.245: a home charge whose wallbox reading is on its way.
    from services.charge_kind import waits_for_wallbox as _waits_wb
    app.jinja_env.globals['charge_waits_for_wallbox'] = _waits_wb
    # Charging-station data: the sources in use, for their licence notices
    # (Settings, and the "Places & operators" view).
    from services.station_data import attribution as _station_sources
    app.jinja_env.globals['station_sources'] = _station_sources
    from services.i18n import format_date as _format_date
    app.jinja_env.globals['day'] = _format_date      # a date in the page language
    from services.i18n import format_weekday
    from services.geocode_service import place_parts
    app.jinja_env.globals.update(weekday=format_weekday, place_parts=place_parts)
    app.jinja_env.globals['tariff_choices'] = _tariff_choices

    @app.context_processor
    def inject_globals():
        # v2.29 fleet picker — drives the navbar dropdown so the user
        # can flip between vehicles or the "Alle Flotten-Daten" view
        # from any page without leaving it.
        from models.database import Vehicle
        all_vehicles = Vehicle.query.order_by(
            Vehicle.is_archived.asc(), Vehicle.id.asc()
        ).all()
        active_vid = _active_vehicle_id()  # 'all' | int | None
        active_vehicle = None
        if isinstance(active_vid, int):
            active_vehicle = db.session.get(Vehicle, active_vid)

        # THG reminder: Jan 1 – Mar 31, scoped per-vehicle in v3.0. In
        # fleet view we warn if ANY non-archived vehicle is missing a
        # quota for the previous year; in single-vehicle view we only
        # check the picked vehicle. Reminder fires once and the alert
        # links to /settings#sec-thg where the user must pick the
        # correct vehicle anyway, so we don't carry a vehicle name in
        # the banner — keeps the message short.
        # An answer ("applied for, amount follows" or closed) is kept per
        # vehicle and year, see services/thg_reminder.py.
        today = date.today()
        _thg_vids = _thg_reminder.vehicles_in_view(active_vid, all_vehicles)
        return {
            'app_version': Config.APP_VERSION,
            'car_model': (
                active_vehicle.name if active_vehicle and active_vehicle.name
                else AppConfig.get('car_model', Config.CAR_MODEL)
            ),
            'current_year': today.year,
            'thg_reminder_year': _thg_reminder.year_to_ask(_thg_vids, today),
            'fleet_vehicles': all_vehicles,
            'active_vehicle_filter': active_vid,  # 'all' or int or None
            'active_vehicle': active_vehicle,
            # v3.0.280: one answer for every page — the picked car is
            # archived (no live data, no warnings, "last data from …").
            'active_archive': _archive_info_cached(active_vid),
            'has_energy_days': _has_energy_days(),
            'discounts_exist': _discounts_exist(),
            'can_sign_out': _can_sign_out(),
        }

    def _can_sign_out():
        from services.auth_service import is_auth_enabled, is_logged_in
        return is_auth_enabled() and is_logged_in()

    # ── v2.29 Fleet CRUD ──────────────────────────────────────
    @app.route('/vehicles/save', methods=['POST'])
    def vehicles_save():
        """Create or update a Vehicle from the Settings → Fahrzeuge form.

        Hidden ``vehicle_id`` field decides: empty → new, otherwise
        update existing. Redirects back to the Fahrzeuge section so
        the user sees the new state.
        """
        from models.database import Vehicle
        vid = _int(request.form.get('vehicle_id'))
        if vid:
            v = db.get_or_404(Vehicle, vid)
        else:
            # the first real car takes the place of the empty one every
            # installation starts with, else the dashboard keeps showing that
            from services.start_guide import adopt_placeholder
            v = adopt_placeholder() or Vehicle()
        # What the sign-in pause (login_state) depends on: new credentials
        # deserve an immediate attempt.
        _creds_before = (v.api_username, v.api_password, v.api_brand)
        v.name = (request.form.get('name', '') or '').strip()[:64]
        _ajax = request.form.get('ajax') == '1'
        if not v.name:
            if _ajax:
                return jsonify({'ok': False, 'error': t('flash.vehicle_name_required')}), 400
            flash(t('flash.vehicle_name_required'), 'danger')
            return redirect('/settings#sec-fleet')
        # The car wizard only sends a make when it knows one (from the spec
        # table); a form without the box must not wipe the stored make.
        if 'brand' in request.form:
            v.brand = (request.form.get('brand', '') or '').strip()[:32] or None
        v.model = (request.form.get('model', '') or '').strip() or None
        v.color = (request.form.get('color', '') or '').strip() or None
        v.battery_kwh = _float(request.form.get('battery_kwh'))
        v.battery_kwh_gross = _float(request.form.get('battery_kwh_gross'))
        # Only read when the form carried the fields — a form that does not
        # show them must not wipe them.
        if 'battery_chemistry' in request.form:
            from services.battery_analysis import CHEMISTRIES
            chem = (request.form.get('battery_chemistry', '') or '').strip().lower()
            v.battery_chemistry = chem if chem in CHEMISTRIES else None
        if 'battery_cells_series' in request.form:
            cells = _int(request.form.get('battery_cells_series'))
            v.battery_cells_series = cells if cells and 2 <= cells <= 400 else None
        v.battery_soh_baseline = _float(request.form.get('battery_soh_baseline'))
        v.battery_co2_per_kwh = _float(request.form.get('battery_co2_per_kwh'))
        v.max_ac_kw = _float(request.form.get('max_ac_kw'))
        # v3.0.155: typed per chosen unit (g/mi, kWh/mi), stored per km.
        # Only read when the form carried the box: the car wizard saves
        # through here as well, and a form without it must not wipe a
        # comparison value chosen earlier.
        if 'fossil_co2_per_km' in request.form:
            v.fossil_co2_per_km = _units.rate_input(request.form.get('fossil_co2_per_km'),
                                                    request.form.get('fossil_co2_per_km__km'), nd=0)
        # Comparison fuel car: its name (shown under the CO2 chart) and where
        # the value came from ('catalog' = picked from the suggestions or the
        # search, 'manual' = typed). Power and curb weight of the electric
        # car feed the suggestions.
        if 'fossil_ref_present' in request.form:
            _src = (request.form.get('fossil_ref_source', '') or '').strip().lower()
            _lbl = (request.form.get('fossil_ref_label', '') or '').strip()[:120]
            if v.fossil_co2_per_km and _src in ('catalog', 'auto') and _lbl:
                # 'auto' stays 'auto' while nobody touched it; a pick in the
                # form arrives as 'catalog'
                v.fossil_ref_label, v.fossil_ref_source = _lbl, _src
            elif v.fossil_co2_per_km:
                v.fossil_ref_label, v.fossil_ref_source = None, 'manual'
            else:
                v.fossil_ref_label, v.fossil_ref_source = None, None
        if 'power_kw' in request.form:
            _pk = _float(request.form.get('power_kw'))
            v.power_kw = _pk if _pk and 10 <= _pk <= 1500 else None
        if 'curb_kg' in request.form:
            _ck = _float(request.form.get('curb_kg'))
            v.curb_kg = _ck if _ck and 400 <= _ck <= 6000 else None
        v.recuperation_kwh_per_km = _units.rate_input(request.form.get('recuperation_kwh_per_km'),
                                                      request.form.get('recuperation_kwh_per_km__km'), nd=3)
        # Which wallbox at home this car charges on. Only read when the form
        # actually carried the field — the fleet form is also submitted from
        # places that do not show it, and a missing field must not unpair a car.
        if 'wallbox_present' in request.form:
            v.wallbox_link_enabled = 'wallbox_link_enabled' in request.form
            v.wallbox_device_key = (request.form.get('wallbox_device_key', '')
                                    or '').strip()[:64] or None
            v.wallbox_exclusive = 'wallbox_exclusive' in request.form
        v.api_brand = (request.form.get('api_brand', '') or '').strip().lower() or None
        # The form only sends the credential boxes the chosen brand
        # actually uses; the rest are disabled and therefore absent. A
        # field that was not sent is not the same as a field that was
        # cleared — writing None for both would wipe a stored VIN the
        # moment someone switched brands to look at another one. So a
        # missing key leaves the stored value alone.
        if 'api_username' in request.form:
            v.api_username = (request.form.get('api_username', '') or '').strip() or None
        # Password: keep existing when blank (so editing other fields
        # doesn't clear it). New entry with empty password = None.
        # Trim surrounding whitespace: an autofill/copy-paste space makes the
        # Kia/Hyundai IdP reject the login exactly like a wrong password.
        new_pw = (request.form.get('api_password', '') or '').strip()
        if new_pw:
            v.api_password = new_pw
        elif not vid and 'api_password' in request.form:
            v.api_password = None
        if 'api_pin' in request.form:
            v.api_pin = (request.form.get('api_pin', '') or '').strip() or None
        if 'api_region' in request.form:
            # NICHT in Grossbuchstaben zwingen. Dieselbe Spalte traegt je
            # nach Marke 'EU' (Kia), 'eu' (MG, das seine Gateway-Tabelle
            # klein schreibt und bei 'EU' wortlos auf Europa zurueckfaellt)
            # und 'de_DE' (Renault). Wie die Schreibweise aussieht, weiss
            # der Connector — er normalisiert sie beim Lesen.
            v.api_region = (request.form.get('api_region', '') or '').strip() or None
        if 'api_vin' in request.form:
            v.api_vin = (request.form.get('api_vin', '') or '').strip().upper() or None
        if 'api_key_valid_until' in request.form:
            from services.vehicle.pleos_key import parse_date as _pk_date
            v.api_key_valid_until = _pk_date(request.form.get('api_key_valid_until'))
        v.auto_sync = request.form.get('auto_sync') == '1'
        try:
            fr = request.form.get('first_registered_at', '').strip()
            v.first_registered_at = datetime.strptime(fr, '%Y-%m-%d').date() if fr else None
        except ValueError:
            v.first_registered_at = None
        try:
            ad = request.form.get('acquired_at', '').strip()
            v.acquired_at = datetime.strptime(ad, '%Y-%m-%d').date() if ad else None
        except ValueError:
            v.acquired_at = None
        try:
            rd = request.form.get('retired_at', '').strip()
            v.retired_at = datetime.strptime(rd, '%Y-%m-%d').date() if rd else None
        except ValueError:
            v.retired_at = None
        v.notes = (request.form.get('notes', '') or '').strip() or None
        if not vid and v.id is None:
            db.session.add(v)
        db.session.commit()
        if vid and (v.api_username, v.api_password, v.api_brand) != _creds_before:
            try:
                from services.vehicle import login_state as _ls
                _ls.lift_pause(v.id)
            except Exception as _e:
                logger.debug(f"sign-in pause not lifted after save: {_e}")
        # A vehicle with credentials saved after container start must not
        # wait for a restart: start the background sync service if it is
        # not running yet (start_sync is idempotent and thread-safe).
        if v.auto_sync and v.api_brand and v.api_username and not v.is_archived:
            try:
                from services.vehicle.sync_service import start_sync as _start_sync
                _start_sync(app)
            except Exception as _e:
                logger.warning(f"Could not start sync service after vehicle save: {_e}")
        # v2.29 legacy mirror: stats services + sync_service still read
        # AppConfig.battery_kwh / battery_soh_baseline / etc. directly.
        # Mirror the primary vehicle (lowest id, non-archived) onto
        # AppConfig so single-vehicle installs continue to render the
        # same numbers after every save. Phase 2 will refactor the
        # readers to be vehicle-aware and we can drop this mirror.
        from models.database import Vehicle as _V
        primary = (_V.query.filter_by(is_archived=False)
                   .order_by(_V.id.asc()).first()
                   or _V.query.order_by(_V.id.asc()).first())
        if primary is not None and primary.id == v.id:
            mirror_primary_vehicle_to_legacy_config(v)
        from services import ice_web as _iw_save
        _iw_save.auto_pick_all()            # comparison car of a new car
        if _ajax:
            return jsonify({'ok': True, 'vehicle_id': v.id, 'name': v.name,
                            'api_brand': v.api_brand or ''})
        flash(t('flash.vehicle_saved'), 'success')
        return redirect('/settings#sec-fleet')

    @app.route('/vehicles/<int:vid>/archive', methods=['POST'])
    def vehicles_archive(vid):
        """Toggle the ``is_archived`` flag. Archived vehicles drop out
        of the active picker but their history stays in fleet aggregates."""
        from models.database import Vehicle
        v = db.get_or_404(Vehicle, vid)
        v.is_archived = not v.is_archived
        if v.is_archived and not v.retired_at:
            v.retired_at = date.today()
        db.session.commit()
        flash(t('flash.vehicle_archived' if v.is_archived else 'flash.vehicle_restored'), 'success')
        return redirect('/settings#sec-fleet')

    @app.route('/vehicles/<int:vid>/certificate.pdf', methods=['GET'])
    def vehicles_certificate(vid):
        """Generate a self-created battery-health certificate
        for one vehicle from its own charge/sync history. Available any time
        — not just at archive/sale — so the owner can print a current SoH proof
        whenever a buyer asks."""
        from models.database import Vehicle
        v = db.get_or_404(Vehicle, vid)
        from services.battery_cert_service import generate_certificate
        from services.i18n import get_language, set_language, SUPPORTED_LANGUAGES
        # ?lang=en lets the owner pull the certificate in another language
        # (e.g. English for a foreign buyer) without changing the whole app.
        # An unknown code is ignored and the current language stays.
        _req_lang = (request.args.get('lang') or '').strip().lower()
        _prev_lang = get_language()
        _codes = {c for c, _ in SUPPORTED_LANGUAGES}
        _switch = _req_lang in _codes and _req_lang != _prev_lang
        try:
            if _switch:
                set_language(_req_lang)
            pdf_bytes = generate_certificate(vid)
        except Exception as e:
            app.logger.exception('battery certificate generation failed')
            flash(t('flash.cert_failed', name=v.name, error=_fe.describe(e, context='generic'),
                    default='Zertifikat für {name} fehlgeschlagen: {error}'), 'danger')
            return redirect('/settings#sec-fleet')
        finally:
            if _switch:
                set_language(_prev_lang)
        if not pdf_bytes:
            # A car whose BMS gives no SoH at all: say what the wallbox
            # estimate still needs, instead of sending the owner to an OBD
            # dongle that cannot read a SoH from this pack either.
            try:
                from services.battery_cert_service import compute_battery_health, estimate_none_text
                _msg = estimate_none_text(compute_battery_health(vid))
            except Exception:
                app.logger.debug('battery estimate state unreadable', exc_info=True)
                _msg = None
            if _msg:
                flash(v.name + ': ' + _msg, 'warning')
                return redirect('/settings#sec-fleet')
            flash(t('flash.cert_no_data', name=v.name,
                    default='Für {name} konnte kein Batteriezustand (SoH) ermittelt '
                            'werden: Das Fahrzeug meldet keinen SoH über die API und '
                            'die Ladehistorie reicht nicht zur Messung. Lies die '
                            'Batterie mit einem OBD-Dongle aus – dann wird das '
                            'Zertifikat erstellt.'),
                  'warning')
            return redirect('/settings#sec-fleet')
        safe_name = ''.join(ch if ch.isalnum() else '_' for ch in (v.name or 'EV'))
        _suffix = f'_{_req_lang.upper()}' if _switch else ''
        filename = f'Batteriezertifikat_{safe_name}_{date.today().strftime("%Y%m%d")}{_suffix}.pdf'
        # ?inline=1 serves the PDF for in-page preview (e.g. embedded on the
        # OBD page) instead of forcing a download; the export button omits it.
        inline = request.args.get('inline') in ('1', 'true', 'yes')
        return send_file(
            io.BytesIO(pdf_bytes),
            mimetype='application/pdf',
            as_attachment=not inline,
            download_name=filename,
        )

    @app.route('/api/vehicles/<int:vid>/battery-health', methods=['GET'])
    def api_vehicle_battery_health(vid):
        """The battery-health figures behind the certificate, as JSON.

        ``is_estimate`` and ``kind`` say whether the headline SoH is a
        measured / BMS value or the wallbox ESTIMATE; ``estimate`` carries the
        estimate with its range and basis, ``unavailable`` what the BMS of
        this car does not give and why. Unmeasured values are null, never 0."""
        from models.database import Vehicle
        db.get_or_404(Vehicle, vid)
        from services.battery_cert_service import (
            compute_battery_health, describe_unavailable, estimate_none_text)
        d = compute_battery_health(vid)
        if d is None:
            return jsonify({'ok': False, 'error': 'not found'}), 404
        est = d.get('estimate')
        return jsonify({
            'ok': True,
            'vehicle_id': vid,
            'can_certify': d['can_certify'],
            'certified_soh': d['certified_soh'],
            'certified_source': d['certified_source'],
            'is_estimate': d['is_estimate'],
            'kind': ('estimate' if d['is_estimate']
                     else ('measured' if d['certified_soh'] is not None else None)),
            'label': t('cert.est_word') if d['is_estimate'] else None,
            'grade': {'letter': d['grade']['letter'],
                      'label': t(d['grade']['label_key']),
                      'basis': 'estimate_range_low' if d['is_estimate'] else 'soh'},
            'bms_soh': d['bms']['current'],
            'obd_soh': d['obd_soh'],
            'chemistry': d['cells']['chemistry'],
            'estimate': est,
            'estimate_note': estimate_none_text(d),
            'unavailable': [dict(u, label=lbl, reason_text=why) for u, (lbl, why) in
                            zip(d.get('unavailable') or [],
                                describe_unavailable(d.get('unavailable')))],
        })

    # ── OBD / ELM327 in-browser battery read (v3.0.74) ───────────────
    @app.route('/obd')
    def obd_page():
        """Live OBD reader page. The browser talks to an ELM327 dongle over
        Web Serial / Web Bluetooth, reads the BMS cell PIDs and posts them
        back for decoding + storage. Vehicle is chosen from the fleet."""
        from models.database import Vehicle, ObdReading, AppConfig
        from services.vehicle.obd_decode import dongle_catalog
        vehicles = Vehicle.query.order_by(Vehicle.is_archived.asc(),
                                          Vehicle.id.asc()).all()
        try:
            sel = _int(request.args.get('vehicle'))
        except Exception:
            sel = None
        active = None
        if sel:
            active = db.session.get(Vehicle, sel)
        if active is None:
            # v3.0.280: the car picked in the navbar first — picking the
            # archived car and opening OBD showed the active car's readings
            # and certificate.
            _p = _active_vehicle_id()
            if isinstance(_p, int):
                active = next((v for v in vehicles if v.id == _p), None)
        if active is None:
            active = next((v for v in vehicles if not v.is_archived), None) or \
                (vehicles[0] if vehicles else None)
        last = None
        cert = None
        cert_available = False
        cert_unavailable, cert_none_text = [], None
        if active is not None:
            last = (ObdReading.query.filter_by(vehicle_id=active.id)
                    .order_by(ObdReading.timestamp.desc()).first())
            # Battery certificate preview: compute the (cheap) health metrics
            # so the OBD page can show the certificate inline once there is
            # any data to base it on, with an export-to-PDF button.
            try:
                from services.battery_cert_service import compute_battery_health
                cert = compute_battery_health(active.id)
            except Exception:
                app.logger.exception('battery health computation failed')
                cert = None
            if cert:
                # A certificate is only offered when SoH is actually
                # determinable (measured / OBD / API). No SoH → no health
                # figure → no certificate, matching generate_certificate().
                cert_available = bool(cert.get('can_certify'))
                try:
                    from services.battery_cert_service import (
                        describe_unavailable, estimate_none_text)
                    cert_unavailable = describe_unavailable(cert.get('unavailable'))
                    cert_none_text = estimate_none_text(cert)
                except Exception:
                    app.logger.debug('battery unavailable list failed', exc_info=True)
        return render_template('obd.html', vehicles=vehicles,
                               active=active,
                               last=last.to_dict() if last else None,
                               cert=cert, cert_available=cert_available,
                               cert_unavailable=cert_unavailable,
                               cert_none_text=cert_none_text,
                               dongles=dongle_catalog(),
                               preferred_dongle=AppConfig.get('obd_preferred_dongle', ''),
                               app_version=Config.APP_VERSION)

    @app.route('/api/obd/dongle', methods=['POST'])
    def api_obd_dongle():
        """Persist the user's preferred OBD adapter so it's pre-selected on
        every future visit. Body: {key: str}. An empty/unknown key clears
        the preference (falls back to the recommended default)."""
        from models.database import AppConfig
        from services.vehicle.obd_decode import get_dongle
        data = request.get_json(silent=True) or {}
        key = (data.get('key') or '').strip()
        if key and get_dongle(key) is None:
            return jsonify({'ok': False, 'error': 'unknown dongle'}), 400
        AppConfig.set('obd_preferred_dongle', key)
        return jsonify({'ok': True, 'key': key})

    @app.route('/api/obd/profile/<int:vid>')
    def api_obd_profile(vid):
        """Return the ELM327 command profile (init lines, request header,
        PID list) the browser should run for this vehicle's brand, so the
        client stays a dumb transport and all knowledge lives server-side."""
        from models.database import Vehicle
        from services.vehicle.obd_decode import (
            profile_for_brand, get_profile, PROFILES, wire_header)
        v = db.get_or_404(Vehicle, vid)
        # Explicit override via ?profile= wins; else derive from brand.
        key = request.args.get('profile') or profile_for_brand(v.brand or v.api_brand)
        prof = get_profile(key)
        if prof is None:
            key = profile_for_brand(v.brand or v.api_brand)
            prof = get_profile(key)
        # Der Zusatz („experimentell", „nur SoH", …) ist eine Aussage ueber das
        # Profil und gehoert uebersetzt — der Name selbst ist technisch und
        # bleibt in jeder Sprache gleich.
        def _note(p):
            nk = p.get('note_key')
            return t(nk) if nk else None
        return jsonify({
            'profile': key,
            'label': prof['label'],
            'note': _note(prof),
            'header': prof['header'],
            'atsh': wire_header(prof),
            'init': prof['init'],
            'pids': prof['pids'],
            'available': [{'key': k, 'label': p['label'], 'note': _note(p)}
                          for k, p in PROFILES.items()],
        })

    @app.route('/api/obd/scan', methods=['GET', 'POST'])
    def api_obd_scan():
        """ECU discovery scan. GET returns the step list the browser should
        run (protocol auto-detect + functional enumerate + candidate BMS
        probes); POST interprets the raw text it collected into a localised
        report and, where possible, recommends a decode profile. Runs when a
        normal read returned only NO DATA so the user learns which ECU (if
        any) actually answers instead of guessing profiles."""
        from services.vehicle.obd_decode import scan_plan, interpret_scan
        if request.method == 'GET':
            return jsonify(scan_plan())
        data = request.get_json(silent=True) or {}
        return jsonify(interpret_scan(data))

    @app.route('/api/vehicles/<int:vid>/obd/ingest', methods=['POST'])
    def api_obd_ingest(vid):
        """Decode raw ELM327 frames from the browser, store an ObdReading
        and return the decoded values. Body:
            {profile: str, frames: {pid: "raw text"}, odometer_km?: int,
             source?: str}
        """
        from models.database import Vehicle, ObdReading
        from services.vehicle.obd_decode import decode, profile_for_brand
        import json as _json
        v = db.get_or_404(Vehicle, vid)
        data = request.get_json(silent=True) or {}
        frames = data.get('frames') or {}
        if not isinstance(frames, dict) or not frames:
            return jsonify({'ok': False, 'error': 'no frames'}), 400
        profile = data.get('profile') or profile_for_brand(v.brand or v.api_brand)
        try:
            decoded = decode(profile, frames, _obd_context(v.id, profile))
        except Exception as e:
            app.logger.exception('OBD decode failed')
            return jsonify({'ok': False, 'error': str(e)}), 500
        if decoded.get('error'):
            return jsonify({'ok': False, 'error': decoded['error']}), 400

        reading = ObdReading(
            vehicle_id=v.id,
            source=(data.get('source') or 'elm327')[:32],
            profile=profile[:48],
            soc_bms_pct=decoded.get('soc_bms_pct'),
            soc_display_pct=decoded.get('soc_display_pct'),
            soh_pct=decoded.get('soh_pct'),
            pack_voltage_v=decoded.get('pack_voltage_v'),
            pack_current_a=decoded.get('pack_current_a'),
            aux_battery_v=decoded.get('aux_battery_v'),
            cell_count=decoded.get('cell_count'),
            cell_min_v=decoded.get('cell_min_v'),
            cell_max_v=decoded.get('cell_max_v'),
            cell_avg_v=decoded.get('cell_avg_v'),
            cell_delta_mv=decoded.get('cell_delta_mv'),
            temp_min_c=decoded.get('temp_min_c'),
            temp_max_c=decoded.get('temp_max_c'),
            temp_avg_c=decoded.get('temp_avg_c'),
            cumulative_charge_ah=decoded.get('cumulative_charge_ah'),
            cumulative_discharge_ah=decoded.get('cumulative_discharge_ah'),
            cumulative_charge_kwh=decoded.get('cumulative_charge_kwh'),
            cumulative_discharge_kwh=decoded.get('cumulative_discharge_kwh'),
            # v3.0.158: a profile that reads the odometer (XPENG 220101)
            # fills it when the form left it empty.
            odometer_km=_int(data.get('odometer_km') or decoded.get('odometer_km')),
            cell_voltages_json=(_json.dumps(decoded['cell_voltages'])
                                if decoded.get('cell_voltages') else None),
            cell_temps_json=(_json.dumps(decoded['cell_temps'])
                             if decoded.get('cell_temps') else None),
            raw_json=_json.dumps(frames)[:200000],
        )
        db.session.add(reading)
        db.session.commit()
        app.logger.info(
            f"OBD reading #{reading.id} stored for vehicle {v.id} "
            f"(SoH={reading.soh_pct}, cells={reading.cell_count}, "
            f"delta={reading.cell_delta_mv}mV)")
        result = reading.to_dict()
        result['ok'] = True
        return jsonify(result)

    @app.route('/api/vehicles/<int:vid>/obd/live', methods=['POST'])
    def api_obd_live(vid):
        """Decode raw ELM327 frames for the LIVE view WITHOUT persisting.

        Same body as /obd/ingest ({profile, frames}) and the same decoder, but
        it stores nothing and writes no log — the live dashboard polls this
        many times a second, so it must stay cheap and side-effect free. The
        one-shot read (ingest) is what actually saves a measurement + feeds the
        certificate; this endpoint only returns the decoded sensor values so
        the browser can render every gauge in real time (CarScanner-style)."""
        from models.database import Vehicle
        from services.vehicle.obd_decode import decode, profile_for_brand
        v = db.get_or_404(Vehicle, vid)
        data = request.get_json(silent=True) or {}
        frames = data.get('frames') or {}
        if not isinstance(frames, dict) or not frames:
            return jsonify({'ok': False, 'error': 'no frames'}), 400
        profile = data.get('profile') or profile_for_brand(v.brand or v.api_brand)
        try:
            decoded = decode(profile, frames, _obd_context(v.id, profile))
        except Exception as e:
            app.logger.exception('OBD live decode failed')
            return jsonify({'ok': False, 'error': str(e)}), 500
        if decoded.get('error'):
            return jsonify({'ok': False, 'error': decoded['error']}), 400
        decoded['ok'] = True
        return jsonify(decoded)

    @app.route('/vehicles/<int:vid>/test', methods=['POST'])
    def vehicles_test(vid):
        """Probe a vehicle's API credentials without persisting anything.
        Returns flash with success/error so the user can sanity-check
        their setup right from the Fahrzeuge table."""
        from models.database import Vehicle
        v = db.get_or_404(Vehicle, vid)
        _ajax = request.form.get('ajax') == '1'
        from services.vehicle.catalog import credentials_of, credentials_present
        if not credentials_present(v.api_brand, v.api_username,
                                   v.api_password, v.api_vin):
            if _ajax:
                return jsonify({'ok': False, 'error': t('flash.vehicle_test_no_creds')}), 400
            flash(t('flash.vehicle_test_no_creds'), 'warning')
            return redirect('/settings#sec-fleet')
        # A person asking always gets through: lift the sign-in pause.
        try:
            from services.vehicle import login_state as _ls
            _ls.lift_pause(v.id)
        except Exception as _e:
            logger.debug(f"sign-in pause not lifted on test: {_e}")
        try:
            from services.vehicle import get_connector
            creds = credentials_of(v)
            connector = get_connector(v.api_brand.lower(), creds)
            detail = connector.verify_credentials()
            msg = t('flash.vehicle_test_ok', name=v.name)
            # A connector may say WHAT it found (Home Assistant lists the
            # entities it picked) — shown, so a wrong guess is seen at once.
            if isinstance(detail, str) and detail:
                msg = f'{msg} {detail}'
            if _ajax:
                return jsonify({'ok': True, 'message': msg})
            flash(msg, 'success')
        except Exception as e:
            # Renault/Dacia mailed a confirmation code: not a failure, a
            # second step. Send the owner to the page that takes the code.
            if getattr(e, 'code_needed', False):
                code_url = f'/vehicles/{vid}/code'
                if _ajax:
                    return jsonify({'ok': False, 'code_needed': True, 'code_url': code_url,
                                    'error': str(e)}), 200
                flash(str(e), 'info')
                return redirect(code_url)
            if _ajax:
                return jsonify({'ok': False, 'error': t('flash.vehicle_test_failed', name=v.name, error=_fe.describe(e, name=v.name))}), 200
            flash(t('flash.vehicle_test_failed', name=v.name, error=_fe.describe(e, name=v.name)), 'danger')
        return redirect('/settings#sec-fleet')

    @app.route('/vehicles/<int:vid>/code', methods=['GET', 'POST'])
    def vehicles_code(vid):
        """Take the e-mail code Renault/Dacia sent, finish the sign-in."""
        from models.database import Vehicle
        from services.vehicle.catalog import credentials_of
        v = db.get_or_404(Vehicle, vid)
        if (v.api_brand or '').lower() not in ('renault', 'dacia'):
            return redirect('/settings#sec-fleet')
        error = None
        _ajax = request.form.get('ajax') == '1'
        if request.method == 'POST':
            code = re.sub(r'\s+', '', request.form.get('code', ''))
            if not re.fullmatch(r'[0-9A-Za-z]{4,10}', code or ''):
                error = t('renault.code_format')
            else:
                try:
                    from services.vehicle import get_connector
                    connector = get_connector(v.api_brand.lower(), credentials_of(v))
                    connector.submit_code(code)
                    connector.verify_credentials()
                    if _ajax:               # Einrichtungsassistent: Code direkt im Schritt 3
                        return jsonify({'ok': True, 'message': t('renault.code_ok', name=v.name)})
                    flash(t('renault.code_ok', name=v.name), 'success')
                    return redirect('/settings#sec-fleet')
                except Exception as e:
                    error = str(e)
            if _ajax:
                return jsonify({'ok': False, 'error': error}), 200
        return render_template('vehicle_code.html', v=v, error=error)

    # ── Škoda: official API ────────────────────────────────────────
    @app.route('/api/vehicle/<int:vid>/skoda/switch', methods=['POST'])
    def api_skoda_switch(vid):
        """Move one vehicle from the retiring Škoda access to the official API.

        The key and VIN are PROVED before anything is written: a switch
        that stores unverified credentials and only fails at the next
        background sync would take a working car offline hours later,
        with the old credentials already overwritten.

        Nothing but the credentials changes — charges, trips and history
        stay attached to the same vehicle row.
        """
        from models.database import Vehicle
        from services.vehicle.skoda_public_api import SkodaApiError, get_vehicle
        v = db.get_or_404(Vehicle, vid)
        data = request.get_json(silent=True) or request.form
        key = (data.get('api_key') or '').strip()
        vin = (data.get('vin') or v.api_vin or '').strip().upper()
        if not key or not vin:
            return jsonify({'ok': False, 'error': t('skoda.err_need_key_vin')}), 400
        try:
            probe = get_vehicle(key, vin, parts=['info'], spend_reserve=True)
        except SkodaApiError as e:
            return jsonify({'ok': False, 'kind': e.kind, 'error': str(e)}), 200
        v.api_brand = 'skoda_api'
        v.api_password = key
        v.api_vin = vin
        # The old access needed an account; the new one does not. Leaving
        # the address behind would keep a credential around that no longer
        # unlocks anything and only reads as "still configured".
        v.api_username = ''
        # The single-vehicle code paths — the dashboard's live status
        # among them — read the brand from AppConfig, not from this row.
        # Without this line the background sync used the official API
        # while the dashboard kept talking to the retiring one, and both
        # looked correct in isolation.
        mirror_primary_vehicle_to_legacy_config(v)
        db.session.commit()
        logger.info(f"Vehicle {v.id} switched to the official Skoda API")
        return jsonify({
            'ok': True,
            'name': ((probe.get('vehicle') or {}).get('name') or v.name),
            'key_expires_at': probe.get('_key_expires_at'),
        })

    # ── Kia / Hyundai / Genesis: official Pleos API ────────────────
    @app.route('/api/vehicle/<int:vid>/pleos/switch', methods=['POST'])
    def api_pleos_switch(vid):
        """Move one vehicle to the official Pleos Vehicle Data API.

        Since 14 Oct 2026 Kia/Hyundai Europe refuse the app sign-in with
        code 9035. The Client ID/Secret are PROVED against Pleos before
        anything is written, and the VIN is taken from what the key covers:
        storing an unverified key would take the car offline at the next
        background sync with the old credentials already gone.

        Only the credentials change — charges, trips and history stay on
        the same vehicle row. The previous brand and account name are kept
        in AppConfig so going back needs nothing but the password.
        """
        import json as _json
        from models.database import Vehicle
        from services.vehicle.connector_pleos import REPLACES
        from services.vehicle.pleos_api import PleosError, pick_vehicle, reset_state
        v = db.get_or_404(Vehicle, vid)
        data = request.get_json(silent=True) or request.form
        cid = (data.get('client_id') or '').strip()
        secret = (data.get('client_secret') or '').strip()
        vin = (data.get('vin') or '').strip().upper()
        old_brand = (v.api_brand or '').lower()
        new_brand = (data.get('brand') or '').strip().lower() or REPLACES.get(old_brand, '')
        if new_brand not in ('kia_pleos', 'hyundai_pleos', 'genesis_pleos'):
            return jsonify({'ok': False, 'error': t('pleos.err_brand')}), 400
        if not cid or not secret:
            return jsonify({'ok': False, 'error': t('pleos.err_need_key')}), 400
        pleos_brand = new_brand.split('_', 1)[0]
        try:
            car = pick_vehicle(pleos_brand, cid, secret, vin, fresh=True)
        except PleosError as e:
            return jsonify({'ok': False, 'kind': e.kind, 'error': str(e),
                            'vehicles': e.vehicles}), 200
        if old_brand and old_brand != new_brand and not old_brand.endswith('_pleos'):
            AppConfig.set(f'pleos_previous_{v.id}', _json.dumps({
                'brand': old_brand, 'username': v.api_username or '',
                'region': v.api_region or '', 'switched_at': datetime.now().isoformat(timespec='seconds'),
            }))
        v.api_brand = new_brand
        v.api_username = cid
        v.api_password = secret
        v.api_vin = car['vin']
        # Same reason as the Škoda switch: single-vehicle paths (the
        # dashboard's live status among them) read the brand from AppConfig.
        mirror_primary_vehicle_to_legacy_config(v)
        db.session.commit()
        AppConfig.set(f'vendor_block_at_{v.id}', '')
        # The key just got its first token: that starts the 90-day estimate
        # of its end date (read before reset_state forgets it).
        try:
            from services.vehicle import pleos_key as _pk
            _pk.note_success(v)
        except Exception as _e:
            logger.debug(f"Pleos key start not noted: {_e}")
        reset_state()
        logger.info(f"Vehicle {v.id} switched to the official Pleos API ({pleos_brand})")
        return jsonify({'ok': True,
                        'name': car.get('nickname') or car.get('sellname') or v.name})

    # NOT /remote/enable: that would sit under the same prefix as
    # /remote/<command> and the two would only be told apart by
    # Werkzeug preferring a static rule. A command called "enable" would
    # then silently become unreachable. Different path, no ambiguity.
    @app.route('/api/vehicle/<int:vid>/remote-optin', methods=['POST'])
    def api_vehicle_remote_optin(vid):
        """Turn remote control on or off for one vehicle. Opt-in, per car."""
        from models.database import Vehicle
        v = db.get_or_404(Vehicle, vid)
        data = request.get_json(silent=True) or request.form
        want = str(data.get('enabled', '')).lower() in ('1', 'true', 'yes', 'on')
        v.remote_control_enabled = want
        db.session.commit()
        logger.info(f"Vehicle {v.id}: remote control {'enabled' if want else 'disabled'}")
        return jsonify({'ok': True, 'enabled': want})

    @app.route('/api/vehicle/<int:vid>/remote')
    def api_vehicle_remote_caps(vid):
        """What this car can be told to do, and whether it may be told.

        The UI draws its buttons from this. Brands differ — the official
        Škoda API has ventilation but no lock, Kia/Hyundai the other way
        round — and hard-coding that in the template is how the brand
        list drifted from the connectors in the first place.
        """
        from models.database import Vehicle
        from services.vehicle.base import SENSITIVE_COMMANDS, remote_commands_of
        v = db.get_or_404(Vehicle, vid)
        cmds = []
        try:
            from services.vehicle import get_connector
            from services.vehicle.catalog import credentials_of, credentials_present
            if credentials_present(v.api_brand, v.api_username,
                                   v.api_password, v.api_vin):
                conn = get_connector((v.api_brand or '').lower(),
                                     credentials_of(v))
                cmds = remote_commands_of(conn)
        except Exception as e:
            logger.debug(f"remote caps for vehicle {vid}: {e}")
        return jsonify({
            'enabled': bool(v.remote_control_enabled),
            'commands': cmds,
            'sensitive': sorted(SENSITIVE_COMMANDS),
        })

    @app.route('/api/vehicle/<int:vid>/remote/<command>', methods=['POST'])
    def api_vehicle_remote_command(vid, command):
        """Send one remote command to a vehicle.

        Three gates, deliberately not one:

        1. the vehicle's own opt-in, off until somebody turns it on;
        2. an explicit ``confirm`` for commands that change the car's
           physical security — allowing remote pre-heating in winter is
           not the same decision as being one stray click from unlocking
           the car in a car park;
        3. the connector itself, which refuses a command it never
           advertised.

        A single check in the template would mean one forgotten condition
        is enough to move somebody's real car.
        """
        from models.database import Vehicle
        from services.vehicle.base import (RemoteNotSupported, SENSITIVE_COMMANDS,
                                           remote_commands_of)
        from services.vehicle.catalog import credentials_of, credentials_present
        v = db.get_or_404(Vehicle, vid)

        if not v.remote_control_enabled:
            return jsonify({'ok': False, 'kind': 'remote_disabled',
                            'error': t('remote.err_off')}), 403
        if not credentials_present(v.api_brand, v.api_username,
                                   v.api_password, v.api_vin):
            return jsonify({'ok': False, 'kind': 'no_creds',
                            'error': t('flash.vehicle_test_no_creds')}), 400

        params = dict(request.get_json(silent=True) or request.form or {})
        if command in SENSITIVE_COMMANDS and \
                str(params.get('confirm', '')).lower() not in ('1', 'true', 'yes'):
            return jsonify({'ok': False, 'kind': 'needs_confirm',
                            'error': t('remote.err_confirm')}), 400

        try:
            from services.vehicle import get_connector
            conn = get_connector((v.api_brand or '').lower(),
                                 credentials_of(v))
            if command not in remote_commands_of(conn):
                return jsonify({'ok': False, 'kind': 'unsupported',
                                'error': t('remote.err_unsupported')}), 400
            res = conn.send_remote(command, params)
        except RemoteNotSupported:
            return jsonify({'ok': False, 'kind': 'unsupported',
                            'error': t('remote.err_unsupported')}), 400
        except Exception as e:
            kind = getattr(e, 'kind', 'error')
            return jsonify({'ok': False, 'kind': kind, 'error': _fe.describe(e, name=v.name),
                            'retry_after': getattr(e, 'retry_after', None)}), 200

        logger.info(f"Vehicle {v.id} ({v.api_brand}): remote command {command} sent")
        # "sent", never "done": these APIs answer 202 / queue the request
        # and the car acts afterwards. Reporting success would be a claim
        # we cannot back until the next state read.
        return jsonify({'ok': True, 'accepted': bool(res.get('accepted')),
                        'message': t('remote.sent')})

    @app.route('/vehicles/<int:vid>/sync', methods=['POST'])
    def vehicles_sync(vid):
        """Manual one-shot sync for a single vehicle. Same path as the
        background loop's _sync_one_vehicle, just on demand."""
        from models.database import Vehicle
        v = db.get_or_404(Vehicle, vid)
        if v.is_archived:
            # v3.0.280: an archived car is never asked again
            flash(t('arch.no_fetch'), 'info')
            return redirect('/settings#sec-fleet')
        from services.vehicle.catalog import credentials_of, credentials_present
        if not credentials_present(v.api_brand, v.api_username,
                                   v.api_password, v.api_vin):
            flash(t('flash.vehicle_sync_no_creds'), 'warning')
            return redirect('/settings#sec-fleet')
        try:
            from services.vehicle.sync_service import _sync_one_vehicle
            sync = _sync_one_vehicle(app, v)
            if sync is None:
                flash(t('flash.vehicle_sync_no_data', name=v.name), 'warning')
            else:
                parts = []
                if sync.soc_percent is not None:
                    parts.append(f'SoC {sync.soc_percent}%')
                if sync.odometer_km is not None:
                    parts.append(f'{_units.dist(sync.odometer_km, 0):,} {_units.dist_label()}')
                summary = ' · '.join(parts) if parts else 'OK'
                flash(t('flash.vehicle_sync_ok', name=v.name, summary=summary), 'success')
        except Exception as e:
            flash(t('flash.vehicle_sync_failed', name=v.name, error=_fe.describe(e, name=v.name)), 'danger')
        return redirect('/settings#sec-fleet')

    @app.route('/vehicles/<int:vid>/delete', methods=['POST'])
    def vehicles_delete(vid):
        """Hard-delete a vehicle. Refused when any Charge / VehicleSync
        / ParkingEvent / VehicleTrip / MaintenanceEntry still references
        it — those rows would orphan otherwise. The user must reassign
        or delete the data first (a future "merge" tool can automate
        that, but for now we keep it strict)."""
        from models.database import (
            Vehicle, Charge, VehicleSync, ParkingEvent, VehicleTrip, MaintenanceEntry,
        )
        v = db.get_or_404(Vehicle, vid)
        in_use = (
            Charge.query.filter_by(vehicle_id=vid).count()
            + VehicleSync.query.filter_by(vehicle_id=vid).count()
            + ParkingEvent.query.filter_by(vehicle_id=vid).count()
            + VehicleTrip.query.filter_by(vehicle_id=vid).count()
            + MaintenanceEntry.query.filter_by(vehicle_id=vid).count()
        )
        if in_use > 0:
            flash(t('flash.vehicle_has_data',
                    default=f'Fahrzeug "{v.name}" hat noch {in_use} Datensätze und kann nicht gelöscht werden — erst archivieren'),
                  'danger')
            return redirect('/settings#sec-fleet')
        db.session.delete(v)
        db.session.commit()
        flash(t('flash.vehicle_deleted'), 'warning')
        return redirect('/settings#sec-fleet')

    @app.route('/api/vehicles/select', methods=['POST'])
    def api_vehicles_select():
        """Persist the user's vehicle-picker choice in the Flask session.

        Body: JSON {"vehicle_id": "all" | int}. Returns the resolved
        choice so the navbar can update without a page reload.
        """
        from flask import session
        from models.database import Vehicle
        data = request.get_json(silent=True) or {}
        raw = data.get('vehicle_id')
        if raw == 'all':
            session['vehicle_filter'] = 'all'
            return jsonify({'ok': True, 'vehicle_id': 'all'})
        try:
            vid = int(raw)
        except (TypeError, ValueError):
            return jsonify({'error': 'invalid vehicle_id'}), 400
        if db.session.get(Vehicle, vid) is None:
            return jsonify({'error': 'vehicle not found'}), 404
        session['vehicle_filter'] = vid
        return jsonify({'ok': True, 'vehicle_id': vid})

    # ── DASHBOARD ──────────────────────────────────────────────
    @app.route('/')
    def dashboard():
        # A first visit used to be sent to Settings with the car wizard on top.
        # Now the start page stands here: three steps, the car wizard is the
        # first of them (services/start_guide.py).
        from services import start_guide as _start
        from services.stats_service import (
            get_summary_stats, get_chart_data, get_ac_dc_stats,
            get_yearly_stats, get_vehicle_history,
        )
        # v2.29 fleet picker: 'all' → fleet aggregate (no filter);
        # int → that vehicle. _active_vehicle_id() returns 'all' or
        # an int; map 'all' to None for the stats API.
        _picker = _active_vehicle_id()
        vid_filter = None if _picker == 'all' else _picker
        stats = get_summary_stats(vehicle_id=vid_filter)
        chart_data = get_chart_data(vehicle_id=vid_filter)
        acdc = get_ac_dc_stats(vehicle_id=vid_filter)
        yearly = get_yearly_stats(vehicle_id=vid_filter)
        # Which car is on screen decides whether the live card appears
        # and which tiles it carries — not the legacy AppConfig mirror,
        # which only ever describes the primary vehicle.
        _dash_brand, _dash_creds, _dash_vid, _dash_v = _active_vehicle_api()
        vehicle_configured = bool(_dash_brand)
        # User's preferred default range for the vehicle-history plots
        # (0 = all). Stored in AppConfig so the choice persists across
        # sessions. Client-side AJAX can override for the current view.
        try:
            default_days = int(AppConfig.get('dash_history_days', '30') or '30')
        except (ValueError, TypeError):
            default_days = 30
        vehicle_history = get_vehicle_history(days=default_days or None, vehicle_id=vid_filter) if vehicle_configured else None
        # The map card only makes sense with GPS. Under Kia/Hyundai
        # "cached" mode the most recent sync often has no lat/lon — but
        # earlier syncs in the same window may. Pick the last row that
        # actually carries coords so the map appears for those users too.
        last_gps = None
        if vehicle_history:
            series = vehicle_history.get('series') or {}
            lats = series.get('lat') or []
            lons = series.get('lon') or []
            stamps = series.get('timestamps') or []
            last_idx = -1
            for i in range(len(lats) - 1, -1, -1):
                if lats[i] is not None and lons[i] is not None:
                    last_idx = i
                    break
            if last_idx >= 0:
                last_gps = {
                    'lat': lats[last_idx],
                    'lon': lons[last_idx],
                    # "stale" = GPS is not on the most recent sync, so
                    # the template can annotate the card with "last known"
                    'stale': last_idx < len(lats) - 1,
                    'at': stamps[last_idx] if last_idx < len(stamps) else None,
                }
                try:
                    last_gps['at_text'] = datetime.fromisoformat(
                        last_gps['at']).strftime('%d.%m.%Y %H:%M')
                except (TypeError, ValueError):
                    last_gps['at_text'] = None
        # Feature-matrix-aware tile gating: hide dashboard widgets for
        # fields the brand connector doesn't populate, instead of
        # showing a permanent "—" placeholder.
        from services.vehicle.feature_matrix import get_features
        vehicle_features = get_features(_dash_brand)
        # v3.0.220: which cards appear is decided by the car's capability
        # set (declared by its connector, proven by stored data), never by
        # the brand name — services/vehicle/capabilities.py.
        dash_ctx = _dashboard_cards(_dash_brand, _dash_vid, vid_filter,
                                    vehicle_history, last_gps)
        # Fernsteuerung aufs Dashboard — aber NUR fuer Fahrzeuge, deren
        # Besitzer sie ausdruecklich eingeschaltet hat. Ist nichts
        # eingeschaltet, erscheint hier auch nichts: das Opt-in ist die
        # Bedingung, nicht bloss eine Voreinstellung im Einstellungsmenue.
        _dash_remote = []
        try:
            from models.database import Vehicle as _DrV
            from services.vehicle import get_connector
            from services.vehicle.base import remote_commands_of
            from services.vehicle.catalog import credentials_of, credentials_present
            _rq = _DrV.query.filter_by(is_archived=False,
                                       remote_control_enabled=True)
            if isinstance(vid_filter, int):
                # one car on screen → only its own remote controls
                _rq = _rq.filter(_DrV.id == vid_filter)
            for _rv in _rq.all():
                _rb = (_rv.api_brand or '').lower()
                if not credentials_present(_rb, _rv.api_username,
                                           _rv.api_password, _rv.api_vin):
                    continue
                try:
                    _rc = remote_commands_of(
                        get_connector(_rb, credentials_of(_rv)))
                except Exception:
                    continue
                if _rc:
                    _dash_remote.append({'id': _rv.id, 'name': _rv.name,
                                         'brand': _rb, 'commands': _rc})
        except Exception as _de:
            logger.warning(f"dashboard remote scan failed ({type(_de).__name__}: {_de})")

        # v3.0.144: die Schwelle gehoert dem Server. Vorher stand die 70 in
        # der Vorlage UND fest im Uebersetzungstext — beim Senken auf 60 haette
        # die Oberflaeche eine falsche Zahl behauptet.
        from services.vehicle.sync_service import (
            LOW_12V_THRESHOLD_PERCENT as _LOW12V,
        )
        # Comparison fuel car: named under the CO2 chart, and suggested once
        # for a car that never had one picked.
        _ice_ref, _ice_hint = [], None
        try:
            from services import ice_web as _iw
            from models.database import Vehicle as _IV
            if isinstance(vid_filter, int):
                _iv = db.session.get(_IV, vid_filter)
                _ivs = [_iv] if _iv is not None else []
            else:
                _ivs = (_IV.query.filter_by(is_archived=False)
                        .order_by(_IV.id.asc()).all())
            _ice_ref = _iw.ref_lines(_ivs)
            for _iv in _ivs:
                _ice_hint = _iw.hint(_iv)
                if _ice_hint:
                    break
        except Exception as _ie:
            logger.debug(f"comparison car context failed: {_ie}")
        from services.live_state import head as _head
        return render_template('dashboard.html',
                               **_extras_context(),
                               ice_ref=_ice_ref, ice_hint=_ice_hint,
                               low_12v_threshold=_LOW12V,
                               dash_remote=_dash_remote,
                               discount_expiring=_discounts_expiring(),
                               maint_due=_maintenance_due(vid_filter),
                               stats=stats, chart_data=chart_data,
                               start=_start.page(_dash_v) if not stats and _start.fresh() else None,
                               start_rest=_start.rest() if stats else None,
                               acdc=acdc, yearly=yearly,
                               vehicle_configured=vehicle_configured,
                               vehicle_features=vehicle_features,
                               vehicle_history=vehicle_history,
                               vehicle_history_days=default_days,
                               vehicle_history_last_gps=last_gps,
                               battery_kwh=_get_battery_kwh(vid_filter if isinstance(vid_filter, int) else None),
                               month=_overview_tiles(need_charge=False) if stats else None,
                               hero=_head(_dash_vid), battery_card=_dash_vid is not None,
                               hero_name=_start.car_name(_dash_v) or AppConfig.get('car_model', '') or 'EV',
                               **dash_ctx)

    # ── EINGABE ────────────────────────────────────────────────
    @app.route('/input', methods=['GET', 'POST'])
    def input_charge():
        if request.method == 'POST':
            try:
                # Intermediate-save handshake: when a charge session is still
                # active and the user clicks Speichern, the form carries the
                # previously-saved row's id so we update in place instead of
                # inserting a new row. Prevents duplicate rows per session
                # and keeps the running timer intact after the redirect.
                existing_id = _int(request.form.get('charge_id'))
                charge = db.session.get(Charge, existing_id) if existing_id else None
                is_update = charge is not None
                # v3.0.15: server-side double-submit guard. The Stop +
                # Save buttons had no debounce, so a 3× tap (the user's
                # report) inserted 2-3 near-identical rows before the
                # redirect landed. If the form carries no charge_id but
                # an almost-identical charge was created in the last 90 s
                # (same vehicle/date/SoC window, kWh within 0.5), fold
                # this submit into that row instead of inserting again.
                if not is_update:
                    from datetime import timedelta as _tdelta
                    _vid_g = _active_vehicle_id()
                    _vid_g = _vid_g if isinstance(_vid_g, int) else None
                    try:
                        _d_g = datetime.strptime(request.form['date'], '%Y-%m-%d').date()
                        _sf_g = _int(request.form.get('soc_from'))
                        _st_g = _int(request.form.get('soc_to'))
                        _kwh_g = _float(request.form.get('kwh_loaded'))
                        _since = datetime.now() - _tdelta(seconds=90)
                        _dupe_q = Charge.query.filter(
                            Charge.date == _d_g,
                            Charge.soc_from == _sf_g,
                            Charge.soc_to == _st_g,
                            Charge.created_at >= _since,
                        )
                        if _vid_g is not None:
                            _dupe_q = _dupe_q.filter(Charge.vehicle_id == _vid_g)
                        for _cand in _dupe_q.order_by(Charge.id.desc()).all():
                            _ck = _cand.kwh_loaded
                            if (_kwh_g is None or _ck is None
                                    or abs((_ck or 0) - (_kwh_g or 0)) < 0.5):
                                charge = _cand
                                is_update = True
                                logger.info(
                                    f"Charge double-submit folded into "
                                    f"id={_cand.id} (≤90 s, same SoC window)"
                                )
                                break
                    except (ValueError, KeyError):
                        pass
                if not is_update:
                    charge = Charge()

                charge.date = datetime.strptime(request.form['date'], '%Y-%m-%d').date()
                charge.charge_hour = _int(request.form.get('charge_hour'))
                charge.charge_end_hour = _int(request.form.get('charge_end_hour'))
                from services.charge_time import apply_form as _apply_min
                _apply_min(charge, request.form)
                charge.odometer = _units.km_input(request.form.get('odometer'),
                                                  request.form.get('odometer__km'))
                charge.eur_per_kwh = _float(request.form.get('eur_per_kwh'))
                charge.kwh_loaded = _float(request.form.get('kwh_loaded'))
                charge.charge_type = request.form.get('charge_type', 'AC').upper()
                charge.soc_from = _int(request.form.get('soc_from'))
                charge.soc_to = _int(request.form.get('soc_to'))
                charge.loss_kwh = _float(request.form.get('loss_kwh'))
                charge.co2_g_per_kwh = _int(request.form.get('co2_g_per_kwh'))
                charge.co2_estimated = False    # typed in by hand
                charge.notes = request.form.get('notes', '').strip() or None
                charge.location_lat = _float(request.form.get('location_lat'))
                charge.location_lon = _float(request.form.get('location_lon'))
                charge.location_name = request.form.get('location_name', '').strip() or None
                charge.operator = request.form.get('operator', '').strip() or None
                charge.start_fee_eur = _float(request.form.get('start_fee_eur'))
                charge.blocking_fee_eur = _float(request.form.get('blocking_fee_eur'))
                _apply_price_choice(charge, request.form)
                # v2.29 multi-vehicle: stamp the active vehicle on every
                # NEW charge. Updates keep whatever vehicle_id was
                # already set so a stale picker doesn't accidentally
                # re-attribute an old row to a different car.
                if not is_update:
                    _picker = _active_vehicle_id()
                    if isinstance(_picker, int):
                        charge.vehicle_id = _picker
                    else:
                        from models.database import Vehicle
                        _v = (Vehicle.query.filter_by(is_archived=False)
                              .order_by(Vehicle.id.asc()).first()
                              or Vehicle.query.order_by(Vehicle.id.asc()).first())
                        if _v is not None:
                            charge.vehicle_id = _v.id
                _bk = _get_battery_kwh(vehicle_id=charge.vehicle_id)
                _eff = _get_charge_efficiency(vehicle_id=charge.vehicle_id)
                # Hard cap: a single charge can't exceed battery_kwh × the
                # multiplier (= capacity + worst-case AC losses + margin).
                # Catches obvious typos that would otherwise wreck stats
                # and the efficiency baseline.
                if charge.kwh_loaded is not None and _bk:
                    _cap = round(_bk * _CHARGE_KWH_HARD_CAP_MULTIPLIER, 1)
                    if charge.kwh_loaded > _cap:
                        flash(t('flash.kwh_exceeds_cap',
                                kwh=charge.kwh_loaded, cap=_cap), 'danger')
                        return redirect(url_for('input_charge'))
                charge.calculate_fields(_bk, _eff)
                if not is_update:
                    db.session.add(charge)
                _discount_from_form(charge, request.form, _bk, _eff)

                # v3.0.112: persist the charge NOW, before the ENTSO-E CO2
                # lookup below does its multi-second network round-trip.
                # Doing that lookup with a dirty charge row still in the
                # session would autoflush the pending INSERT/UPDATE (the
                # api_key SELECT triggers it) and hold that write
                # transaction open across the network call — the exact
                # "database is locked" pattern removed from geocode in
                # v3.0.111. Commit the row first, then enrich it with CO2
                # on a clean session (each branch commits its own update).
                if not is_update:
                    db.session.add(charge)
                db.session.commit()

                # v3.0.64: CO2 lookup. PV uses the lifecycle estimate.
                # AC/DC: when end-hour is set we average across the full
                # charging window (more accurate over multi-hour charges
                # where grid mix shifts during the day); otherwise fall
                # back to the single-hour query. NO MORE stale "previous
                # charge's CO2" fallback — that ghosted the 441 g/kWh
                # value forward into every new auto-detected charge.
                # Backfill thread retries later if ENTSO-E is silent now.
                if charge.co2_g_per_kwh is None:
                    if charge.charge_type == 'PV':
                        charge.co2_g_per_kwh = _get_pv_co2()
                        charge.co2_estimated = False
                        charge.calculate_fields(_bk, _eff)
                        db.session.commit()
                        flash(t('flash.pv_co2_set', value=charge.co2_g_per_kwh), 'info')
                    else:
                        # Read the API key BEFORE mutating charge so nothing
                        # is dirty in the session while we call ENTSO-E.
                        api_key = AppConfig.get('entsoe_api_key', Config.ENTSOE_API_KEY)
                        co2 = None
                        if api_key:
                            from services.entsoe_service import (
                                get_co2_intensity, get_co2_intensity_window,
                            )
                            base_dt = datetime.combine(charge.date, datetime.min.time())
                            if (charge.charge_hour is not None
                                    and charge.charge_end_hour is not None
                                    and charge.charge_end_hour != charge.charge_hour):
                                start = base_dt.replace(hour=charge.charge_hour)
                                end_hour = charge.charge_end_hour
                                # End-hour < start-hour means the charge
                                # ran past midnight — push end onto the
                                # next day so the window stays forward.
                                end_offset = 1 if end_hour < charge.charge_hour else 0
                                end = base_dt.replace(hour=end_hour) + timedelta(days=end_offset)
                                # +1 h so the end-hour bucket is included
                                # in the average (charge that ends at 18
                                # spans the [18:00, 19:00) bucket).
                                co2 = get_co2_intensity_window(api_key, start, end + timedelta(hours=1))
                            else:
                                co2 = get_co2_intensity(api_key, base_dt, hour=charge.charge_hour)
                        if co2:
                            # Mutation happens only AFTER the network call
                            # returns, so no write lock spans the I/O.
                            charge.co2_g_per_kwh = co2
                            charge.co2_estimated = False
                            charge.calculate_fields(_bk, _eff)
                            db.session.commit()
                            hour_label = f" ({charge.charge_hour}:00)" if charge.charge_hour is not None else ""
                            flash(t('flash.co2_fetched', value=co2, hour=hour_label), 'info')
                from services import price_estimate as _pest_i
                _pest_i.refresh(_get_battery_kwh, _get_charge_efficiency, ids=[charge.id])
                cost_str = (f'{"≈ " if charge.cost_estimated else ""}{_units.cur_pre()}{charge.total_cost:.2f}'
                            if charge.total_cost is not None
                            else f'{_units.cur_pre()}—')
                flash(t('flash.charge_saved', date=charge.date.strftime("%d.%m.%Y"), kwh=charge.kwh_loaded or 0, cost=cost_str), 'success')
                return redirect(url_for('input_charge'))

            except Exception as e:
                logger.error(f"Error saving charge: {e}")
                flash(t('flash.save_error', error=_fe.describe(e, context='generic')), 'danger')

        # Pre-fill date with today
        # v3.0.280: the picked car's last charge (the odometer hint came
        # from whichever car charged last)
        _lc_p = _active_vehicle_id()
        _lc_q = Charge.query
        if isinstance(_lc_p, int):
            _lc_q = _lc_q.filter(Charge.vehicle_id == _lc_p)
        last_charge = _lc_q.order_by(Charge.date.desc()).first()
        # Manual retroactive entry only — no more saved_id / active_session
        # / Start-Stop intermediate-save round-trip. Auto-detection now owns
        # the live path; this form is purely for "Ladung nachtragen".
        pre_charge = None

        # Prefill location/operator from the latest sync GPS so a charge
        # at home/work/a favorite arrives with the right operator,
        # location name, and configured price already filled in.
        auto_loc = None
        if pre_charge is None:
            try:
                _vid_pf = _active_vehicle_id()
                _vid_pf = _vid_pf if isinstance(_vid_pf, int) else None
                _q_pf = VehicleSync.query.order_by(VehicleSync.timestamp.desc())
                if _vid_pf is not None:
                    _q_pf = _q_pf.filter(VehicleSync.vehicle_id == _vid_pf)
                _last_sync = _q_pf.first()
                if (_last_sync is not None
                        and _last_sync.location_lat is not None
                        and _last_sync.location_lon is not None):
                    from services.trips_service import _classify_location
                    from services.i18n import t as _ti
                    _lbl, _fav = _classify_location(
                        _last_sync.location_lat, _last_sync.location_lon)
                    _op_name = None
                    _loc_name = None
                    if _lbl == 'home':
                        _op_name = _ti('set.op_home_private')
                        _loc_name = (AppConfig.get('home_label', 'Home')
                                     or 'Home')
                    elif _lbl == 'work':
                        _op_name = _ti('set.op_work')
                        _loc_name = (AppConfig.get('work_label', 'Work')
                                     or 'Work')
                    elif _lbl == 'favorite' and _fav:
                        _loc_name = _fav
                    _prices_pf = _get_operator_prices()
                    _eur = (_prices_pf.get(_op_name)
                            if _op_name and _op_name in _prices_pf else None)
                    auto_loc = {
                        'lat': _last_sync.location_lat,
                        'lon': _last_sync.location_lon,
                        'location_name': _loc_name or '',
                        # Only fill operator when it maps to a configured
                        # price — otherwise the dropdown filter would hide
                        # it (operators without a price are non-selectable
                        # since v3.0.14).
                        'operator': _op_name if _eur is not None else '',
                        'eur_per_kwh': _eur,
                    }
            except Exception as _e:
                logger.debug(f"auto-loc prefill failed: {_e}")

        # Embedded history table — same filter / pagination semantics as
        # /history. The partial template is included after the input form
        # so the user lands on /input and sees recent charges in one view
        # (Fahrtenbuch-style: edit + new entry on the same page).
        charges, charge_type, year_filter, years, per_page_eff = \
            _build_charges_query(request.args)
        return render_template('input.html',
                               overview=_overview_tiles(),
                               today=date.today().isoformat(),
                               charge_efficiency=_get_charge_efficiency(
                                   _active_vehicle_id() if isinstance(_active_vehicle_id(), int) else None),
                               last_charge=last_charge,
                               pre_charge=pre_charge,
                               auto_loc=auto_loc,
                               pv_co2=_get_pv_co2(),
                               pv_price=AppConfig.get('pv_price_eur_per_kwh', '0.00'),
                               max_ac_kw=_vehicle_attr(_picked_int(), 'max_ac_kw',
                                                       AppConfig.get('max_ac_kw', '11')),
                               battery_kwh=_get_battery_kwh(_picked_int()),
                               home_lat=AppConfig.get('home_lat', ''),
                               home_lon=AppConfig.get('home_lon', ''),
                               home_label=AppConfig.get('home_label', ''),
                               work_lat=AppConfig.get('work_lat', ''),
                               work_lon=AppConfig.get('work_lon', ''),
                               work_label=AppConfig.get('work_label', ''),
                               operators=_form_operators(
                                   selected=((pre_charge.operator if pre_charge else None)
                                             or (auto_loc.get('operator') if auto_loc else None))),
                               operator_prices=_get_operator_prices(),
                               charges=charges,
                               charge_type=charge_type,
                               year=year_filter,
                               years=years,
                               wallbox_readings=_wallbox_readings_for(charges),
                               per_page=per_page_eff)

    def _release_charge_links(charge):
        """Everything that points at a charge that is going away: the meter's
        reading and the discount it redeemed (given back to its account)."""
        _release_wallbox_reading(charge)
        try:
            from services import discounts as _disc
            _disc.on_charge_deleted(charge)
        except Exception:
            logger.warning('could not release the discount of a charge',
                           exc_info=True)
        try:
            from services import invoice_import as _inv
            _inv.on_charge_deleted(charge)
        except Exception:
            logger.warning('could not release the invoice line of a charge',
                           exc_info=True)

    def _release_wallbox_reading(charge):
        """Detach the meter's reading from a charge that is going away.

        The reading itself is kept — it is a measurement and still true. It
        simply goes back to being unmatched, so the next pass can offer it to
        whatever entry replaces this one.
        """
        try:
            if not getattr(charge, 'wallbox_charge_id', None):
                return
            from models.database import WallboxCharge
            wc = db.session.get(WallboxCharge, charge.wallbox_charge_id)
            if wc is None:
                return
            wc.charge_id = None
            wc.vehicle_id = None
            wc.match_state = 'unmatched'
            wc.match_note = 'the charge it belonged to was deleted'
            # The adoption is void with the entry gone; keeping the old values
            # around would let a later "undo" write them onto a stranger.
            wc.applied_at = None
            wc.prev_kwh_loaded = wc.prev_total_cost = wc.prev_eur_per_kwh = None
            charge.wallbox_charge_id = None
        except Exception:
            logger.warning('could not release the wallbox reading of charge %s',
                           getattr(charge, 'id', '?'), exc_info=True)

    def _wallbox_readings_for(page):
        """{charge_id: reading} for the rows on screen. One query, never N.

        The history table renders up to a few hundred rows; asking per row
        would turn one page into one query per charge. Returns an empty map on
        any failure — the wallbox badge is an addition to the table, never a
        reason for it not to render.
        """
        try:
            ids = [c.wallbox_charge_id for c in (getattr(page, 'items', None) or [])
                   if getattr(c, 'wallbox_charge_id', None)]
            if not ids:
                return {}
            from models.database import WallboxCharge
            rows = WallboxCharge.query.filter(WallboxCharge.id.in_(ids)).all()
            by_id = {r.id: r for r in rows}
            return {c.id: by_id[c.wallbox_charge_id].to_dict()
                    for c in page.items
                    if getattr(c, 'wallbox_charge_id', None) in by_id}
        except Exception:
            logger.debug('wallbox readings for history unavailable', exc_info=True)
            return {}

    def _build_charges_query(args):
        """Shared query/pagination builder for /history and /input.

        Returns (charges, charge_type, year, years, per_page_raw). Both
        endpoints render the same `_history_section.html` partial so they
        consume identical filter/pagination data.
        """
        page = args.get('page', 1, type=int)
        per_page_raw = (args.get('per_page', '50') or '50').strip().lower()
        charge_type = args.get('type', '')
        year = args.get('year', '', type=str)

        query = Charge.query
        # v2.29 fleet picker — restrict to active vehicle unless the
        # user picked "Alle" in the navbar dropdown.
        _picker = _active_vehicle_id()
        if isinstance(_picker, int):
            query = query.filter_by(vehicle_id=_picker)
        if charge_type in ('AC', 'DC', 'PV'):
            query = query.filter_by(charge_type=charge_type)
        if year and year.isdigit():
            from sqlalchemy import extract
            query = query.filter(extract('year', Charge.date) == int(year))

        # "all" → single page containing every match; a sentinel size of
        # max(total, 1) keeps the Pagination object's math (has_prev/next,
        # iter_pages) consistent with the rest of the page.
        if per_page_raw == 'all':
            total = query.count()
            effective_per_page = max(total, 1)
        else:
            try:
                effective_per_page = int(per_page_raw)
            except ValueError:
                effective_per_page = 50
            if effective_per_page not in (50, 100, 200):
                effective_per_page = 50

        charges = query.order_by(Charge.date.desc()).paginate(
            page=page, per_page=effective_per_page, error_out=False)

        years = db.session.query(
            db.func.distinct(db.func.strftime('%Y', Charge.date))
        ).order_by(db.func.strftime('%Y', Charge.date).desc()).all()
        years = [y[0] for y in years if y[0]]

        return charges, charge_type, year, years, per_page_raw

    # ── HISTORY ────────────────────────────────────────────────
    @app.route('/history')
    def history():
        charges, charge_type, year, years, per_page_raw = \
            _build_charges_query(request.args)
        # v3.0.24: the embedded edit-modal in _history_section.html needs
        # the operator dropdown + price map + battery capacity (for the
        # kWh hard cap). /input already passes these; mirror them here so
        # the partial works in both contexts.
        return render_template('history.html', charges=charges,
                               overview=_overview_tiles(),
                               charge_type=charge_type, year=year, years=years,
                               per_page=per_page_raw,
                               operators=_form_operators(),
                               operator_prices=_get_operator_prices(),
                               wallbox_readings=_wallbox_readings_for(charges),
                               battery_kwh=_get_battery_kwh(_picked_int()))

    # ── EDIT / DELETE ──────────────────────────────────────────
    @app.route('/edit/<int:charge_id>', methods=['GET', 'POST'])
    def edit_charge(charge_id):
        charge = db.get_or_404(Charge, charge_id)

        if request.method == 'POST':
            try:
                # v3.0.113: remember the row's state before the form is
                # applied, so a charge-type switch can invalidate a loss
                # that was derived for the old type (see below).
                _prev_type = charge.charge_type
                _prev_loss = charge.loss_kwh
                _prev_price = charge.eur_per_kwh
                _before = charge.loss_basis()
                charge.date = datetime.strptime(request.form['date'], '%Y-%m-%d').date()
                charge.charge_hour = _int(request.form.get('charge_hour'))
                charge.charge_end_hour = _int(request.form.get('charge_end_hour'))
                from services.charge_time import apply_form as _apply_min
                _apply_min(charge, request.form)
                charge.odometer = _units.km_input(request.form.get('odometer'),
                                                  request.form.get('odometer__km'))
                charge.eur_per_kwh = _float(request.form.get('eur_per_kwh'))
                if (charge.cost_estimated and request.form.get('price_manual') != '1'
                        and charge.eur_per_kwh in (None, _prev_price)):
                    # nobody typed a price: the estimate is made again below
                    from services import price_estimate as _pest_e
                    charge.eur_per_kwh = _prev_price
                    _pest_e.clear(charge)
                elif charge.eur_per_kwh != _prev_price or request.form.get('price_manual') == '1':
                    charge.price_source = 'manual'   # a person set this price
                    from services import tariff_store as _tariff_store
                    _tariff_store.stamp_charge(charge, None, None)
                _apply_tariff_choice(charge, request.form)
                charge.kwh_loaded = _float(request.form.get('kwh_loaded'))
                charge.charge_type = request.form.get('charge_type', 'AC').upper()
                charge.soc_from = _int(request.form.get('soc_from'))
                charge.soc_to = _int(request.form.get('soc_to'))
                charge.loss_kwh = _float(request.form.get('loss_kwh'))
                charge.co2_g_per_kwh = _int(request.form.get('co2_g_per_kwh'))
                charge.co2_estimated = False    # typed in by hand
                charge.notes = request.form.get('notes', '').strip() or None
                # Location + operator — previously missing from the edit
                # route, so users couldn't correct a Ladeort typo after
                # the fact. Same nullability semantics as /input.
                charge.location_name = request.form.get('location_name', '').strip() or None
                charge.location_lat = _float(request.form.get('location_lat'))
                charge.location_lon = _float(request.form.get('location_lon'))
                charge.operator = request.form.get('operator', '').strip() or None
                charge.start_fee_eur = _float(request.form.get('start_fee_eur'))
                charge.blocking_fee_eur = _float(request.form.get('blocking_fee_eur'))
                # v3.0.113: switching AC/PV <-> DC invalidates a loss that
                # was derived for the old type. Only re-derive when the user
                # did NOT edit the loss field themselves — a hand-entered
                # meter reading always wins.
                if (_prev_type != charge.charge_type
                        and charge.loss_kwh == _prev_loss):
                    charge.loss_kwh = None
                    charge.loss_pct = None
                # v3.0.223: the same for every other input of the loss —
                # a measured kWh figure or a corrected SoC must not leave the
                # loss of the old figures standing.
                charge.drop_stale_loss(_before)
                # v3.0.18: editing+saving an auto-detected charge confirms
                # it — clear the red needs_review flag, the app's own note
                # and the wallbox reasons; the operator is certain then.
                from services.charge_kind import confirm_entry as _confirm_entry
                _confirm_entry(charge)
                charge.needs_review = False
                _bk_e = _get_battery_kwh(vehicle_id=charge.vehicle_id)
                _eff_e = _get_charge_efficiency(vehicle_id=charge.vehicle_id)
                charge.calculate_fields(_bk_e, _eff_e)
                _discount_from_form(charge, request.form, _bk_e, _eff_e)
                db.session.commit()
                flash(t('flash.entry_updated'), 'success')
                # v3.0.24: when the edit was submitted from the in-page
                # modal (on /input or /history), bounce back to where the
                # user was instead of always landing on /history.
                _ref = request.referrer or ''
                if _ref and request.host in _ref:
                    return redirect(_ref)
                return redirect(url_for('history'))
            except Exception as e:
                flash(t('flash.error', error=_fe.describe(e, context='generic')), 'danger')

        return render_template('edit.html', charge=charge,
                               operators=_form_operators(
                                   selected=charge.operator),
                               operator_prices=_get_operator_prices(),
                               home_lat=AppConfig.get('home_lat', ''),
                               home_lon=AppConfig.get('home_lon', ''),
                               home_label=AppConfig.get('home_label', ''),
                               work_lat=AppConfig.get('work_lat', ''),
                               work_lon=AppConfig.get('work_lon', ''),
                               work_label=AppConfig.get('work_label', ''))

    @app.route('/thg/reminder', methods=['POST'])
    def thg_reminder_answer():
        """The answer to the GHG quota reminder: applied for (amount follows), closed, or taken back."""
        from models.database import Vehicle
        try:
            year = int(request.form.get('year', ''))
        except ValueError:
            year = 0
        if 2020 <= year <= date.today().year:
            what = request.form.get('answer', '')
            vids = _thg_reminder.vehicles_in_view(_active_vehicle_id(), Vehicle.query.all())
            one = request.form.get('vehicle_id', '')
            if one.isdigit():
                vids = [int(one)] if db.session.get(Vehicle, int(one)) else []
            elif what in (_thg_reminder.APPLIED, _thg_reminder.HIDDEN):
                vids = _thg_reminder.missing(vids, year)
            _thg_reminder.answer(vids, year, what)
            if what == _thg_reminder.APPLIED:
                flash(t('flash.thg_applied', year=year), 'success')
        # back to the page one came from, only ever a path of this app
        from urllib.parse import urlsplit
        ref = urlsplit(request.referrer or '')
        path = ref.path if ref.netloc == request.host and ref.path.startswith('/') and not ref.path.startswith('//') else '/'
        return redirect(path + ('?' + ref.query if ref.query and path != '/' else '') + ('#sec-thg' if path.startswith('/settings') else ''))

    @app.route('/api/charges/dismiss_session', methods=['POST'])
    def api_dismiss_charge_session():
        """v3.0.40: server-side persistent dismissal of an active charge
        session. The /input route checks this list before rendering
        ``active_session=True``, so once the user has clicked Verwerfen
        the banner stays suppressed regardless of what URL params their
        browser keeps reloading."""
        data = request.get_json(silent=True) or {}
        sid = data.get('saved_id')
        if sid is None or str(sid) == '':
            return jsonify({'error': 'missing_saved_id'}), 400
        try:
            current = json.loads(
                AppConfig.get('dismissed_charge_session_ids', '[]') or '[]')
            if not isinstance(current, list):
                current = []
        except (ValueError, TypeError):
            current = []
        sid_s = str(sid)
        if sid_s not in [str(x) for x in current]:
            current.append(sid_s)
            # Cap at 200 ids so the list can't grow unbounded.
            if len(current) > 200:
                current = current[-200:]
            AppConfig.set('dismissed_charge_session_ids', json.dumps(current))
        return jsonify({'ok': True, 'dismissed_count': len(current)})

    @app.route('/delete/<int:charge_id>', methods=['POST'])
    def delete_charge(charge_id):
        charge = db.get_or_404(Charge, charge_id)
        # A wallbox reading attached to this entry must be released, not left
        # pointing at a row that no longer exists: it would stay "matched"
        # forever, never be offered to the charge the user logs instead, and
        # render as a link to nothing in Settings.
        _release_charge_links(charge)
        db.session.delete(charge)
        db.session.commit()
        flash(t('flash.entry_deleted'), 'warning')
        _ref = request.referrer or ''
        if _ref and request.host in _ref:
            return redirect(_ref)
        return redirect(url_for('history'))

    # ── SETTINGS ───────────────────────────────────────────────
    @app.route('/settings', methods=['GET', 'POST'])
    def settings():
        # Preserve the section the user was in when they hit "save" — the
        # hidden `return_section` field is injected by settings.html JS.
        # Only whitelisted `sec-*` ids make it into the redirect to keep
        # response-splitting/open-redirect attacks off the table.
        def _settings_url_with_section():
            # Sections that moved to "Charging & prices" send you back there.
            _moved = {'pricing_tariffs': 'tariffs', 'pricing_places': 'places'}
            _tab = _moved.get((request.form.get('return_to') or '').strip())
            if _tab:
                return url_for('pricing_page', tab=_tab)
            sec = (request.form.get('return_section') or '').strip()
            base = url_for('settings')
            if sec.startswith('sec-') and all(c.isalnum() or c in '-_' for c in sec):
                return f'{base}#{sec}'
            return base

        if request.method == 'POST':
            action = request.form.get('action')

            if action == 'save_entsoe':
                key = request.form.get('entsoe_key', '').strip()
                AppConfig.set('entsoe_api_key', key)
                flash(t('flash.entsoe_saved'), 'success')

            elif action == 'test_entsoe':
                key = AppConfig.get('entsoe_api_key', '')
                if key:
                    from services.entsoe_service import test_api_key
                    if test_api_key(key):
                        flash(t('flash.entsoe_valid'), 'success')
                    else:
                        flash(t('flash.entsoe_invalid'), 'danger')
                else:
                    flash(t('flash.entsoe_missing_key'), 'warning')

            elif action == 'save_ocm':
                key = request.form.get('ocm_key', '').strip()
                AppConfig.set('ocm_api_key', key)
                flash(t('flash.ocm_saved'), 'success')

            elif action == 'save_fuel':
                from services.fuel_price import ui as _fpui
                try:
                    _fpui.save_settings(request.form)
                    flash(t('flash.fuel_saved'), 'success')
                except _fpui.Invalid as _fe:
                    flash(t('flash.fuel_invalid', field=t('fuelset.field_%s' % _fe)), 'warning')
                return redirect(_settings_url_with_section())

            elif action == 'save_station_data':
                on = '1' in request.form.getlist('station_data')
                AppConfig.set('station_data_enabled', 'true' if on else 'false')
                flash(t('flash.station_data_saved'), 'success')

            elif action == 'save_units':
                # v3.0.155: what the pages show — never what is stored
                unit = request.form.get('distance_unit', 'auto')
                if unit in _units.UNITS or unit == 'auto':
                    AppConfig.set('distance_unit', unit)
                    if unit != 'auto':
                        _units.set_unit(unit)
                code = request.form.get('currency')
                if code in _units.CURRENCIES:
                    AppConfig.set('currency', code)
                    _units.set_currency(code)
                return redirect(_settings_url_with_section())

            elif action == 'save_home_region':
                # Home country/region: used for charges without a coordinate
                # (services/geo_region.py). Codes only; nothing is guessed.
                from services import geo_region as _gr
                try:
                    _gr.set_home(request.form.get('home_country', ''),
                                 request.form.get('home_region', ''))
                    flash(t('flash.home_region_saved'), 'success')
                except ValueError:
                    flash(t('flash.home_region_invalid'), 'warning')
                return redirect(_settings_url_with_section())

            elif action in ('units_convert', 'units_undo'):
                # v3.0.155: a car's history recorded in miles → km (or back)
                from models.database import Vehicle as _UVeh
                from services import unit_history as _uh
                _veh = db.session.get(_UVeh, _int(request.form.get('vehicle_id')) or 0)
                if _veh is not None:
                    _dir = 'mi_to_km' if action == 'units_convert' else 'km_to_mi'
                    try:
                        res = _uh.convert(db, _veh, _dir, reason='settings')
                    except Exception as _ce:
                        flash(t('flash.units_failed', error=_ce), 'danger')
                    else:
                        n = sum((res.get('counts') or {}).values())
                        if res.get('ok'):
                            flash(t('flash.units_converted' if _dir == 'mi_to_km' else 'flash.units_undone',
                                    n=n, name=_veh.name), 'success')
                        else:
                            flash(t('flash.units_already' if res.get('reason') == 'already'
                                    else 'flash.units_not_converted', name=_veh.name), 'warning')
                return redirect(_settings_url_with_section())

            elif action == 'save_language':
                lang = request.form.get('app_language', 'de')
                AppConfig.set('app_language', lang)
                from services.i18n import set_language, detect_language
                set_language(detect_language() or 'de' if lang == 'auto' else lang)
                return redirect(_settings_url_with_section())

            elif action == 'save_car':
                # v2.29: legacy single-vehicle form is gone (replaced by
                # the per-vehicle Fahrzeuge section). Stub kept so any
                # cached client retry doesn't 404 — silently no-ops and
                # nudges the user to the new section.
                flash(t('flash.vehicle_legacy_save_redirect'), 'info')
                return redirect('/settings#sec-fleet')

            elif action == 'save_operators':
                import json as _json
                # The settings form submits parallel arrays: one row per
                # operator, each with a name (may be blank for empty row),
                # a price (may be blank), and an is_builtin flag so we
                # know not to re-add built-ins to the custom list.
                names      = request.form.getlist('op_name')
                prices     = request.form.getlist('op_price')
                # v3.0.234: the monthly base fee has its own section with
                # periods (services/operator_fees.py), not a column here.
                builtins   = request.form.getlist('op_builtin')  # '1'/'0' per row
                # Pad the builtin flag in case the form was tampered with —
                # safer than crashing on IndexError.
                while len(builtins) < len(names):
                    builtins.append('0')

                custom_list = []
                price_map = {}
                for i, raw_name in enumerate(names):
                    name = (raw_name or '').strip()
                    if not name:
                        continue
                    if builtins[i] != '1' and name not in custom_list:
                        # Skip names that collide with built-ins to avoid
                        # duplicate dropdown entries. Compare against the
                        # language-agnostic brand list AND the currently
                        # localised generic labels so switching languages
                        # later doesn't resurrect an already-hidden entry.
                        if name not in _DEFAULT_OPERATOR_BRANDS and name not in get_default_operators():
                            custom_list.append(name)
                    raw_price = (prices[i] if i < len(prices) else '') or ''
                    raw_price = raw_price.replace(',', '.').strip()
                    if raw_price:
                        try:
                            p = float(raw_price)
                            if p > 0:
                                price_map[name] = round(p, 4)
                        except ValueError:
                            pass

                AppConfig.set('custom_operators', _json.dumps(custom_list))
                AppConfig.set('operator_prices', _json.dumps(price_map))
                # Tariff tables: the flat list is mirrored into the undated
                # prices so the tables stay complete (services/tariff_store.py).
                try:
                    from services import tariff_store as _tariff_store
                    _tariff_store.sync_flat_prices(price_map)
                except Exception as _sync_exc:
                    db.session.rollback()
                    logger.warning('flat prices not mirrored into the tariffs: %s', _sync_exc)
                flash(t('flash.operators_saved'), 'success')

            elif action in ('tar_add', 'tar_edit', 'tar_end', 'tar_delete',
                            'tar_switch'):
                # v3.0.245: price per kWh of a provider, with periods.
                from services import operator_tariffs as _tar
                f = request.form
                if f.get('do') == 'delete':
                    action = 'tar_delete'
                op = (f.get('operator') or '').strip()
                pid = (f.get('period_id') or '').strip()
                err = None
                if action == 'tar_add':
                    _, err = _tar.add(op, f.get('ab'), f.get('eur_kwh'),
                                      bis=f.get('bis'), note=f.get('note', ''))
                elif action == 'tar_edit':
                    _, err = _tar.edit(op, pid, f.get('ab'), f.get('eur_kwh'),
                                       bis=f.get('bis'), note=f.get('note', ''))
                elif action == 'tar_end':
                    _, err = _tar.end(op, pid, f.get('first_free_day'))
                elif action == 'tar_delete':
                    if not _tar.delete(op, pid):
                        err = ('tar.err_missing', {})
                elif action == 'tar_switch':
                    _tar.set_enabled('1' in f.getlist('tariff_auto'))
                if err:
                    key, params = err
                    params = {k: (_fee_date_text(v) if v else '…') for k, v in params.items()}
                    flash(t(key, **params), 'danger')
                else:
                    n = 0
                    if action in ('tar_add', 'tar_edit', 'tar_switch'):
                        n = _tar.fill_open_charges(
                            lambda vid: _get_battery_kwh(vehicle_id=vid),
                            lambda vid: _get_charge_efficiency(vehicle_id=vid))
                    flash(t('tar.saved') + (' ' + t('tar.filled', n=n) if n else ''),
                          'success')

            elif action in ('fee_add', 'fee_edit', 'fee_end', 'fee_resume',
                            'fee_delete', 'fee_confirm'):
                # v3.0.234: base fee periods of a provider.
                from services import operator_fees as _fees
                f = request.form
                if f.get('do') == 'delete':
                    action = 'fee_delete'
                op = (f.get('operator') or '').strip()
                pid = (f.get('period_id') or '').strip()
                err = None
                if action == 'fee_add':
                    _, err = _fees.add(op, f.get('ab'), f.get('eur'),
                                       bis=f.get('bis'), note=f.get('note', ''))
                elif action == 'fee_edit':
                    _, err = _fees.edit(op, pid, f.get('ab'), f.get('eur'),
                                        bis=f.get('bis'), note=f.get('note', ''))
                elif action == 'fee_end':
                    _, err = _fees.end(op, pid, f.get('first_free_day'))
                elif action == 'fee_resume':
                    _, err = _fees.resume(op, f.get('ab'), eur=f.get('eur'))
                elif action == 'fee_confirm':
                    _, err = _fees.confirm(op, pid, ab=f.get('ab'))
                elif action == 'fee_delete':
                    if not _fees.delete(op, pid):
                        err = ('fee.err_missing', {})
                if err:
                    key, params = err
                    params = {k: (_fee_date_text(v) if v else '…') for k, v in params.items()}
                    flash(t(key, **params), 'danger')
                else:
                    flash(t('fee.saved'), 'success')

            elif action == 'save_pv':
                # v3.0.66: the user-facing input is now kWp + actual
                # annual yield in kWh (no per-kWp arithmetic). The
                # legacy ``pv_yield_per_kwp`` key is cleared on save so
                # ``_get_pv_co2`` always lands on Path A going forward.
                AppConfig.set('pv_kwp', request.form.get('pv_kwp', ''))
                AppConfig.set('pv_annual_yield_kwh',
                              request.form.get('pv_annual_yield_kwh', ''))
                AppConfig.set('pv_yield_per_kwp', '')
                AppConfig.set('pv_lifetime', request.form.get('pv_lifetime', ''))
                AppConfig.set('pv_production_co2', request.form.get('pv_production_co2', ''))
                AppConfig.set('pv_price_eur_per_kwh', request.form.get('pv_price_eur_per_kwh', ''))
                # v2.28.64: cascade the new PV-Strompreis + PV-CO2 onto
                # every existing PV charge so the report's avg-€/kWh and
                # cost charts reflect the current setting. Without this,
                # changing the price from 0.30 to 0 leaves old PV rows
                # at their saved-time price and the report keeps showing
                # the stale value.
                try:
                    raw_price = (request.form.get('pv_price_eur_per_kwh', '') or '0').replace(',', '.')
                    new_price = float(raw_price) if raw_price.strip() else 0.0
                except ValueError:
                    new_price = 0.0
                new_co2 = _get_pv_co2()
                pv_charges = Charge.query.filter_by(charge_type='PV').all()
                for c in pv_charges:
                    c.eur_per_kwh = new_price
                    c.co2_g_per_kwh = new_co2
                    c.co2_estimated = False
                    c.calculate_fields(_get_battery_kwh(vehicle_id=c.vehicle_id))
                if pv_charges:
                    db.session.commit()
                flash(t('flash.pv_saved'), 'success')

            elif action == 'add_thg':
                try:
                    # v3.0: bind the quota to a specific vehicle. The
                    # form submits ``thg_vehicle_id`` either from the
                    # explicit dropdown (fleet view) or a hidden input
                    # carrying the picker-active vehicle.
                    raw_vid = request.form.get('thg_vehicle_id', '').strip()
                    veh_id = None
                    if raw_vid:
                        try:
                            veh_id = int(raw_vid)
                        except ValueError:
                            veh_id = None
                    if veh_id is None:
                        from models.database import Vehicle as _V
                        _fallback = (_V.query.filter_by(is_archived=False)
                                     .order_by(_V.id.asc()).first())
                        veh_id = _fallback.id if _fallback else None
                    thg = ThgQuota(
                        vehicle_id=veh_id,
                        year_from=int(request.form['thg_year_from']),
                        year_to=int(request.form['thg_year_to']),
                        amount_eur=float(request.form['thg_amount'].replace(',', '.')),
                    )
                    db.session.add(thg)
                    db.session.commit()
                    flash(t('flash.thg_added', period=f'{thg.year_from}/{thg.year_to}'), 'success')
                except Exception as e:
                    flash(t('flash.error', error=_fe.describe(e, context='generic')), 'danger')

            elif action == 'delete_thg':
                try:
                    _thg_id = int(request.form.get('thg_id'))
                except (TypeError, ValueError):
                    _thg_id = None
                thg = db.session.get(ThgQuota, _thg_id) if _thg_id is not None else None
                if thg:
                    db.session.delete(thg)
                    db.session.commit()
                    flash(t('flash.thg_deleted'), 'warning')

            elif action == 'import_csv':
                file = request.files.get('csv_file')
                if file and file.filename:
                    try:
                        import io, json as _json
                        from import_gsheet import import_csv_data, VALID_MODES, ALL_LOGICAL_FIELDS
                        mode = request.form.get('import_mode', 'skip')
                        if mode not in VALID_MODES:
                            mode = 'skip'
                        # Optional column_override from the preview UI: a
                        # JSON object {logical_field: col_index|null} that
                        # patches the auto-detected mapping. None/empty
                        # unmaps. Silently ignored if malformed.
                        override_raw = request.form.get('column_override', '').strip()
                        column_override = None
                        if override_raw:
                            try:
                                parsed = _json.loads(override_raw)
                                if isinstance(parsed, dict):
                                    column_override = {
                                        k: (None if v in (None, '', 'null') else int(v))
                                        for k, v in parsed.items()
                                        if k in ALL_LOGICAL_FIELDS
                                    }
                            except (ValueError, TypeError):
                                column_override = None
                        # Replace mode requires an explicit confirmation
                        # checkbox in addition to the mode select, to
                        # prevent accidental data loss on production DBs.
                        if mode == 'replace' and 'replace_confirm' not in request.form:
                            flash(t('flash.import_replace_needs_confirm'), 'warning')
                        else:
                            stream = io.StringIO(file.stream.read().decode('utf-8'))
                            _av = _active_vehicle_id()
                            result = import_csv_data(
                                stream, mode=mode, column_override=column_override,
                                vehicle_id=_av if isinstance(_av, int) else None)
                            parts = [t('flash.import_success', count=result['imported'])]
                            if result.get('updated'):
                                parts.append(t('flash.import_updated', count=result['updated']))
                            if result.get('skipped_dup'):
                                parts.append(t('flash.import_skipped_dup', count=result['skipped_dup']))
                            if result['errors']:
                                parts.append(t('flash.import_errors', count=len(result['errors'])))
                            if result.get('backup'):
                                parts.append(t('flash.import_backup_made'))
                            flash(' '.join(parts), 'success')
                            # Auto-start CO2 backfill
                            from services.co2_backfill import start_backfill
                            if start_backfill(app, force=True):
                                flash(t('flash.co2_backfill_started'), 'info')
                    except Exception as e:
                        flash(t('flash.import_error', error=_fe.describe(e, context='import')), 'danger')
                else:
                    flash(t('flash.no_file'), 'warning')

            elif action == 'backfill_co2':
                from services.co2_backfill import start_backfill
                if start_backfill(app, force=True):
                    flash(t('flash.co2_loading'), 'info')
                else:
                    flash(t('flash.backfill_running'), 'warning')

            elif action == 'save_sync_settings':
                # v2.29: per-vehicle credentials moved to /vehicles/save —
                # this section is now ONLY the global sync schedule
                # (interval / mode / smart-window). Picks up the new
                # values by stopping + restarting the sync thread.
                enabled = 'true' if 'vehicle_sync_enabled' in request.form else 'false'
                AppConfig.set('vehicle_sync_enabled', enabled)
                AppConfig.set('vehicle_sync_interval_hours', request.form.get('vehicle_sync_interval', '4'))
                AppConfig.set('vehicle_sync_mode', request.form.get('vehicle_sync_mode', 'cached'))
                AppConfig.set('smart_active_start_hour', request.form.get('smart_active_start_hour', '6'))
                AppConfig.set('smart_active_end_hour', request.form.get('smart_active_end_hour', '22'))
                AppConfig.set('smart_active_interval_min', request.form.get('smart_active_interval_min', '10'))
                from services.vehicle.sync_service import stop_sync, start_sync
                stop_sync()
                import time as _time
                _time.sleep(0.5)
                if enabled == 'true':
                    start_sync(app)
                flash(t('flash.sync_settings_saved'), 'success')

            elif action == 'save_vehicle_sync':
                enabled = 'true' if 'vehicle_sync_enabled' in request.form else 'false'
                AppConfig.set('vehicle_sync_enabled', enabled)
                AppConfig.set('vehicle_sync_interval_hours', request.form.get('vehicle_sync_interval', '4'))
                AppConfig.set('vehicle_sync_mode', request.form.get('vehicle_sync_mode', 'cached'))
                AppConfig.set('smart_active_start_hour', request.form.get('smart_active_start_hour', '6'))
                AppConfig.set('smart_active_end_hour', request.form.get('smart_active_end_hour', '22'))
                AppConfig.set('smart_active_interval_min', request.form.get('smart_active_interval_min', '10'))
                from services.vehicle.sync_service import stop_sync, start_sync
                stop_sync()  # Always stop first to pick up new settings
                import time as _time
                _time.sleep(0.5)  # Wait for thread to finish
                if enabled == 'true':
                    if start_sync(app):
                        flash(t('flash.sync_started'), 'success')
                    else:
                        flash(t('flash.sync_failed'), 'warning')
                else:
                    flash(t('flash.sync_disabled'), 'warning')

            elif action == 'save_wallbox':
                from services import shelly_link as _wl
                _url = (request.form.get('wallbox_url') or '').strip().rstrip('/')
                _tok = (request.form.get('wallbox_token') or '').strip()
                AppConfig.set(_wl.K_ENABLED,
                              '1' if 'wallbox_enabled' in request.form else '0')
                AppConfig.set(_wl.K_URL, _url)
                # An empty token field does NOT wipe a stored one: the page
                # renders it masked, and a save of the surrounding settings
                # would otherwise silently unpair the link.
                if _tok and set(_tok) != {'\u2022'}:
                    AppConfig.set(_wl.K_TOKEN, _tok)
                AppConfig.set(_wl.K_VERIFY,
                              '1' if 'wallbox_verify_ssl' in request.form else '0')
                AppConfig.set(_wl.K_TOL, request.form.get(
                    'wallbox_tolerance', _wl.DEFAULT_TOLERANCE_MIN))
                AppConfig.set(_wl.K_APPLY, request.form.get('wallbox_apply', 'auto'))
                AppConfig.set(_wl.K_BACKFILL, request.form.get(
                    'wallbox_backfill_days', _wl.DEFAULT_BACKFILL_DAYS))
                flash(t('flash.wallbox_saved'), 'success')
                if _wl.configured():
                    _wl.start_sync(app, specs=_wallbox_specs,
                                   pv_co2=_get_pv_co2)

            # v2.29: legacy actions save_vehicle_api / test_vehicle_api /
            # delete_vehicle_api / sync_vehicle_now / sync_vehicle_force
            # are gone — credentials live in /vehicles/save, test+sync
            # are per-vehicle in the Fahrzeuge table. Stale form
            # submissions just no-op-redirect to the new section.
            return redirect(_settings_url_with_section())

        # Vehicle API brands (only those with installed dependencies)
        try:
            from services.vehicle import get_available_brands
            vehicle_brands = get_available_brands()
        except Exception:
            vehicle_brands = []
        installed_brand_keys = [b['key'] for b in vehicle_brands]

        # Everything the UI may offer, whether or not its package is here
        # yet: a brand the user cannot see is a brand they cannot install.
        try:
            from services.vehicle.catalog import brands_for_ui
            _vehicle_catalog = brands_for_ui()
            _credential_fields = _credential_fields_for_ui()
        except Exception:
            logger.warning('Brand catalog unavailable — the vehicle form '
                           'will fall back to showing every credential box',
                           exc_info=True)
            _vehicle_catalog = []
            _credential_fields = {}

        # Remote control + the Škoda changeover, both computed here rather
        # than probed per vehicle from the browser: asking the connector
        # what it supports costs no network call, and one round trip per
        # car would make the page slower for a list that never changes
        # between reloads.
        _remote_vehicles = []
        _skoda_legacy = []
        _skoda_keys = []
        _pleos_switch = []
        _pleos_key_hints = {}
        try:
            # app.py does NOT import Vehicle at module level — every route
            # pulls it in locally. Relying on a bare `Vehicle` here raised
            # NameError, and the broad `except` below swallowed it: the
            # page rendered fine and simply showed neither the changeover
            # notice nor the remote-control section. Hence the import, and
            # hence the warning instead of a debug line further down.
            from models.database import Vehicle as _RcVehicle
            from services.vehicle import get_connector
            from services.vehicle.base import remote_commands_of
            from services.vehicle.catalog import by_key, credentials_of, credentials_present
            for _v in (_RcVehicle.query.filter_by(is_archived=False)
                       .order_by(_RcVehicle.id).all()):
                _brand = (_v.api_brand or '').lower()
                _cat = by_key(_brand)
                # Pleos key end date: quiet from 14 days, clear from 3 days
                # and after the end (services/vehicle/pleos_key.py).
                if _brand.endswith('_pleos'):
                    from services.vehicle.pleos_key import hint as _pk_hint
                    _h = _pk_hint(_v)
                    if _h:
                        _pleos_key_hints[_v.id] = _h
                # v3.0.157: the manufacturer refused this car's sign-in
                # (9035) — offer the official Pleos API right here.
                if _brand in ('kia', 'hyundai'):
                    _blocked = AppConfig.get(f'vendor_block_at_{_v.id}', '')
                    if _blocked:
                        _pleos_switch.append({
                            'id': _v.id, 'name': _v.name, 'brand': _brand,
                            'since': _blocked[:16].replace('T', ' '),
                        })
                if _cat and _cat.legacy:
                    _skoda_legacy.append({
                        'id': _v.id, 'name': _v.name,
                        'vin': _v.api_vin or '',
                        'sunset': _cat.sunset, 'replaced_by': _cat.replaced_by,
                    })
                if not credentials_present(_brand, _v.api_username,
                                           _v.api_password, _v.api_vin):
                    continue
                try:
                    _conn = get_connector(_brand, credentials_of(_v))
                except Exception:
                    continue
                _cmds = remote_commands_of(_conn)
                if _cmds:
                    _remote_vehicles.append({
                        'id': _v.id, 'name': _v.name,
                        'brand': _brand,
                        'enabled': bool(_v.remote_control_enabled),
                        'commands': _cmds,
                    })
                # An API key that expires is only useful if somebody is
                # told before it does. The expiry and the remaining
                # hourly quota are recorded with every sync; read the
                # latest one back so the page can warn in time instead
                # of the tracker going dark on a 401 one morning.
                if _brand == 'skoda_api':
                    try:
                        import json as _j
                        from datetime import datetime as _dt
                        from models.database import VehicleSync as _VS
                        _last = (_VS.query.filter_by(vehicle_id=_v.id)
                                 .order_by(_VS.timestamp.desc()).first())
                        _raw = _j.loads(_last.raw_json) if (_last and _last.raw_json) else {}
                        _exp = _raw.get('key_expires_at')
                        _days = None
                        if _exp:
                            _d = _dt.fromisoformat(str(_exp).replace('Z', '+00:00'))
                            _days = (_d.date() - _dt.now(_d.tzinfo).date()).days
                        _skoda_keys.append({
                            'id': _v.id, 'name': _v.name,
                            'vin': _v.api_vin or '',
                            'expires_at': (str(_exp)[:10] if _exp else ''),
                            'days_left': _days,
                            'quota': (_raw.get('rate_limit') or {}),
                        })
                    except Exception as _ke:
                        logger.debug(f"skoda key status for {_v.id}: {_ke}")

        except Exception as _e:
            # WARNING, not debug: if this breaks, two whole UI sections
            # disappear without a trace and the page still looks correct.
            logger.warning(
                f"remote/legacy scan failed ({type(_e).__name__}: {_e}) — "
                f"the remote-control section and the Škoda changeover "
                f"notice will be missing from Settings")

        # Kia/Hyundai: the connector may be installed but too old for the
        # headless CCI password sign-in (needs hyundai-kia-connect-api
        # >=4.26.3, upstream #1273). In that case 'kia' IS in
        # installed_brand_keys, so the "missing packages" install buttons
        # never appear — yet the sync fails and the error tells the user to
        # update the package under Fahrzeug-API. Surface an explicit
        # update-required flag so the settings page can offer the button.
        hyundai_kia_sdk_outdated = False
        hyundai_kia_sdk_version = ''
        # On Python <3.12 the connector can never be upgraded to the CCI-capable
        # SDK (>=4.23.1 all require 3.12), so the "update" button is a dead end —
        # the template must offer the manual token flow instead of a doomed pip run.
        hyundai_kia_python_too_old = False
        if 'kia' in installed_brand_keys or 'hyundai' in installed_brand_keys:
            try:
                from services.vehicle.connector_hyundai_kia import (
                    _installed_sdk_version, _version_tuple, _MIN_CCI_VERSION,
                    _python_supports_cci,
                )
                hyundai_kia_sdk_version = _installed_sdk_version()
                if (hyundai_kia_sdk_version
                        and _version_tuple(hyundai_kia_sdk_version) < _MIN_CCI_VERSION):
                    hyundai_kia_sdk_outdated = True
                    hyundai_kia_python_too_old = not _python_supports_cci()
            except Exception:
                pass

        # Last vehicle sync
        # v3.0.280: the picked car's (was: whichever car synced last)
        _ls_q = VehicleSync.query
        if _picked_int() is not None:
            _ls_q = _ls_q.filter(VehicleSync.vehicle_id == _picked_int())
        last_sync = _ls_q.order_by(VehicleSync.timestamp.desc()).first()

        # Measured recup rate (from last 90 days of vehicle syncs)
        from services.stats_service import get_recup_rate_kwh_per_km
        measured_recup, measured_recup_source = get_recup_rate_kwh_per_km()

        # What can this installation actually do? The cards below are
        # shown by capability, not by guesswork about the kind of host —
        # the same way the LUKS cards have been gated since v3.0.94.
        #
        # 🔴 The HTTPS card used to be hidden when the CLIENT's address
        # was in the Tailscale range (100.64.0.0/10). That asked the
        # wrong side: the same install showed the card to a LAN browser
        # and hid it from a tailnet one, and in a container — where
        # `tailscale serve` terminates TLS and the app never does — the
        # request arrives from a Docker address, so the card came back
        # for everyone. Now it is shown only where the app serves its
        # own certificate, which is the thing the card manages.
        from services import platform_service
        caps = platform_service.capabilities(request.headers)

        # LUKS is optional now — only surface the LUKS "change passphrase"
        # and "auto-unlock" cards (and their nav entries) when the data
        # volume actually sits on an encrypted mapping.
        def _luks_in_use_safe():
            try:
                from services.setup_service import luks_in_use
                return luks_in_use()
            except Exception:
                return False

        # v2.29: pre-fill the legacy "API" section from the picker-active
        # Vehicle row so the form is always editing THAT car's creds.
        # Falls back to AppConfig for backward-compat with single-car
        # installs that haven't fully transitioned yet.
        from models.database import Vehicle as _SetV
        _picker_v = None
        _api_active_vid = _active_vehicle_id()
        if isinstance(_api_active_vid, int):
            _picker_v = db.session.get(_SetV, _api_active_vid)
        if _picker_v is None:
            _picker_v = (_SetV.query.filter_by(is_archived=False)
                         .order_by(_SetV.id.asc()).first())

        def _api_field(attr, key, default=''):
            if _picker_v is not None and getattr(_picker_v, attr):
                return getattr(_picker_v, attr)
            return AppConfig.get(key, default) or default

        from models.database import Vehicle as _NoCarV
        # "Configured" now means actually CONNECTED (brand + stored
        # token/password), not merely added. A car that exists but was never
        # signed in still counts as "no car configured", so the wizard opens
        # to finish it. When exactly such a Kia/Hyundai car is waiting, hand
        # the wizard its id/brand so it can jump straight to the sign-in step.
        _branded_active = (_NoCarV.query.filter_by(is_archived=False)
                           .filter(_NoCarV.api_brand.isnot(None)).all())
        # A stored token/password, or everything the brand itself needs: the
        # XPENG live access and a Leapmotor Mate without password have none.
        from services.start_guide import connected as _v_connected
        _no_car_configured = not any(_v_connected(v) for v in _branded_active)
        _wiz_connect = None
        if _no_car_configured:
            _unconn_kh = [v for v in _branded_active
                          if not _v_connected(v)
                          and (v.api_brand or '').lower() in ('kia', 'hyundai')]
            if _unconn_kh:
                _wv = _unconn_kh[0]
                _wiz_connect = {'id': _wv.id, 'brand': (_wv.api_brand or '').lower(),
                                'name': _wv.name, 'username': _wv.api_username or ''}
        from services.battery_analysis import CHEMISTRIES as _CHEM
        return render_template('settings.html',
                               battery_chemistries=[(k, v[0]) for k, v in _CHEM.items()],
                               unit_vehicles=_unit_vehicles(),
                               sheet_xlsx=_sheet_xlsx_available(),
                               sheet_last_import=_sheet_last_import(),
                               region_cfg=_region_cfg(),
                               fuel_cfg=_fuel_settings_cfg(),
                               entsoe_key=AppConfig.get('entsoe_api_key', ''),
                               ocm_key=AppConfig.get('ocm_api_key', ''),
                               station_data_on=AppConfig.get('station_data_enabled', 'true') != 'false',
                               novnc_url=os.environ.get('NOVNC_URL', ''),
                               no_car_configured=_no_car_configured,
                               wiz_connect=_wiz_connect,
                               car_model_val=AppConfig.get('car_model', Config.CAR_MODEL),
                               vehicle_brands=vehicle_brands,
                               installed_brand_keys=installed_brand_keys,
                               # The one brand catalog — the wizard tiles and
                               # the fleet <select> both render from this, so
                               # neither can name a brand the registry does
                               # not know (see services/vehicle/catalog.py).
                               vehicle_catalog=_vehicle_catalog,
                               credential_fields=_credential_fields,
                               remote_vehicles=_remote_vehicles,
                               skoda_legacy_vehicles=_skoda_legacy,
                               pleos_switch_vehicles=_pleos_switch,
                               pleos_key_hints=_pleos_key_hints,
                               skoda_key_status=_skoda_keys,
                               hyundai_kia_sdk_outdated=hyundai_kia_sdk_outdated,
                               hyundai_kia_sdk_version=hyundai_kia_sdk_version,
                               hyundai_kia_python_too_old=hyundai_kia_python_too_old,
                               api_target_vehicle=_picker_v,
                               vehicle_api_brand=_api_field('api_brand', 'vehicle_api_brand'),
                               vehicle_api_username=_api_field('api_username', 'vehicle_api_username'),
                               vehicle_api_password=_api_field('api_password', 'vehicle_api_password'),
                               vehicle_api_pin=_api_field('api_pin', 'vehicle_api_pin'),
                               vehicle_api_region=_api_field('api_region', 'vehicle_api_region', 'EU'),
                               vehicle_api_vin=_api_field('api_vin', 'vehicle_api_vin'),
                               vehicle_sync_enabled=AppConfig.get('vehicle_sync_enabled', 'false'),
                               vehicle_sync_interval=AppConfig.get('vehicle_sync_interval_hours', '4'),
                               vehicle_sync_mode=AppConfig.get('vehicle_sync_mode', 'cached'),
                               smart_active_start_hour=AppConfig.get('smart_active_start_hour', '6'),
                               smart_active_end_hour=AppConfig.get('smart_active_end_hour', '22'),
                               smart_active_interval_min=AppConfig.get('smart_active_interval_min', '10'),
                               last_vehicle_sync=last_sync,
                               battery_kwh=AppConfig.get('battery_kwh', str(Config.BATTERY_CAPACITY_KWH)),
                               battery_soh_baseline=AppConfig.get('battery_soh_baseline', '100'),
                               max_ac_kw=AppConfig.get('max_ac_kw', ''),
                               battery_co2_per_kwh=AppConfig.get('battery_co2_per_kwh', '100'),
                               fossil_co2_per_km=AppConfig.get('fossil_co2_per_km', '164'),
                               recuperation_kwh_per_km=AppConfig.get('recuperation_kwh_per_km', '0.086'),
                               measured_recup_rate=measured_recup,
                               measured_recup_source=measured_recup_source,
                               pv_kwp=AppConfig.get('pv_kwp', ''),
                               # v3.0.66: pre-fill the new "actual annual yield"
                               # field from whichever value the install has on
                               # hand — preferring the new key, falling back to
                               # ``per_kwp × kwp`` for installs that filled in
                               # both legacy fields, and finally treating the
                               # bare legacy ``per_kwp`` value as the annual
                               # total for installs that wrote
                               # their full annual into it.
                               pv_annual_yield_kwh=_pv_annual_yield_for_form(),
                               pv_lifetime=AppConfig.get('pv_lifetime', '30'),
                               pv_production_co2=AppConfig.get('pv_production_co2', '700'),
                               pv_price_eur_per_kwh=AppConfig.get('pv_price_eur_per_kwh', '0.00'),
                               home_lat=AppConfig.get('home_lat', ''),
                               home_lon=AppConfig.get('home_lon', ''),
                               home_label=AppConfig.get('home_label') or t('input.location_home'),
                               work_lat=AppConfig.get('work_lat', ''),
                               work_lon=AppConfig.get('work_lon', ''),
                               work_label=AppConfig.get('work_label') or t('input.location_work'),
                               thg_quotas=_thg_quotas_for_picker(),
                               thg_open=_thg_open_for_picker(),
                               total_charges=Charge.query.count(),
                               co2_missing=Charge.query.filter(_missing_co2_filter(Charge)).count(),
                               auth_enabled=(AppConfig.get('auth_enabled', 'false') == 'true'),
                               auth_username=AppConfig.get('auth_username', ''),
                               caps=caps,
                               luks_in_use=_luks_in_use_safe(),
                               custom_operators_text=_get_custom_operators_text(),
                               operators_builtin=get_default_operators(),
                               operators_custom=_get_custom_operators(),
                               operator_prices=_get_operator_prices(),
                               fee_today=date.today().isoformat(),
                               _json_logical_field_labels=_json_logical_field_labels_for_ui(),
                               last_rollback=_get_last_rollback(),
                               wallbox=_wallbox_settings_ctx(),
                               app_version=Config.APP_VERSION)

    # ══ WALLBOX LINK ═══════════════════════════════════════════
    # The house meter measures the wallbox; we know which car was on it. These
    # routes are the seam. Everything reaching the analyzer goes through the
    # server — the browser never sees the link token, so the settings page can
    # be open on a screen without handing the key to whoever walks past.

    @app.route('/api/wallbox/test', methods=['POST'])
    def api_wallbox_test():
        """Who is at the other end? Answers with the wallboxes it knows."""
        from services import shelly_link as wl
        data = request.get_json(silent=True) or {}
        cfg = wl.settings()
        # Test what is on screen, not only what is saved — otherwise the first
        # thing a user can do is save a wrong address and then test it.
        if (data.get('url') or '').strip():
            cfg = dict(cfg, url=str(data['url']).strip().rstrip('/'))
        tok = str(data.get('token') or '').strip()
        if tok and set(tok) != {'\u2022'}:
            cfg = dict(cfg, token=tok)
        try:
            info = wl.probe(cfg)
        except wl.LinkError as e:
            return jsonify({'ok': False, 'error': str(e)}), 200
        except Exception as e:      # noqa: BLE001
            return jsonify({'ok': False, 'error': '%s: %s' % (type(e).__name__, e)}), 200
        return jsonify({'ok': True, 'info': info})

    @app.route('/api/wallbox/sync', methods=['POST'])
    def api_wallbox_sync():
        from services import shelly_link as wl
        data = request.get_json(silent=True) or {}
        if not wl.configured():
            return jsonify({'ok': False, 'error': 'not configured'}), 200
        # `days` used to be accepted by the caller and then silently dropped
        # here, so a request for a week got whatever the incremental path
        # decided. A parameter that is read but ignored is worse than one that
        # does not exist: the caller believes it asked for something.
        tage = data.get('days')
        try:
            tage = max(1, min(wl.MAX_DAYS, int(tage))) if tage is not None else None
        except (TypeError, ValueError):
            return jsonify({'ok': False, 'error': 'days must be a number'}), 400
        started = wl.start_sync(app, days=tage, full=bool(data.get('full')),
                                specs=_wallbox_specs, pv_co2=_get_pv_co2)
        return jsonify({'ok': True, 'started': started, 'running': wl.is_running()})

    @app.route('/api/wallbox/status')
    def api_wallbox_status():
        from services import shelly_link as wl
        return jsonify({'ok': True, 'running': wl.is_running(),
                        'configured': wl.configured(),
                        'last': wl.last_result(),
                        'state': _wallbox_settings_ctx()})

    @app.route('/api/operator-price')
    def api_operator_price():
        """Price per kWh of an operator on a day for the charge forms: the
        tariff valid that day, else the flat price from the settings."""
        from services import operator_tariffs as _tar
        op = (request.args.get('operator') or '').strip()
        day = _tar.parse_date(request.args.get('date')) or date.today()
        if not op:
            return jsonify({'ok': True, 'eur_kwh': None, 'source': None, 'ab': ''})

        def _tid_of(name):
            from services import tariff_store as _ts2
            for _tf in _ts2.Tariff.query.filter_by(archived=False).order_by(_ts2.Tariff.id.asc()).all():
                from services import tariff_pricing as _tp2
                if _tp2.is_own_network(_tf, name):
                    return _tf.id
            return None
        price = _tar.price_for(op, day)
        if price is not None:
            ab = ''
            for name, rows in _tar.load().items():
                if _tar._same(name, op):
                    for r in rows:
                        r_to = date.fromisoformat(r['bis']) if r['bis'] else date.max
                        if date.fromisoformat(r['ab']) <= day <= r_to:
                            ab = r['ab']
            from services import tariff_store as _ts
            _tn = ''
            for _tf in _ts.Tariff.query.order_by(_ts.Tariff.id.asc()).all():
                if _ts.same(_ts.provider_of(_tf), op):
                    _tn = _tf.name or ''
                    break
            return jsonify({'ok': True, 'eur_kwh': price, 'source': 'tariff', 'ab': ab,
                            'tariff': _tn, 'tariff_id': _tid_of(op)})
        flat = _get_operator_prices()
        val = flat.get(op)
        if val is None:
            low = op.lower()
            val = next((v for k, v in flat.items() if k.lower() == low), None)
        return jsonify({'ok': True, 'eur_kwh': val,
                        'source': 'flat' if val is not None else None, 'ab': '',
                        'tariff_id': _tid_of(op)})

    @app.route('/api/wallbox/charge/<int:charge_id>')
    def api_wallbox_charge(charge_id):
        """The meter's reading for one of our charges, if there is one."""
        from models.database import Charge, WallboxCharge
        c = db.get_or_404(Charge, charge_id)
        # A more complete reading of the same charge, waiting for a decision.
        fuller = (WallboxCharge.query.filter_by(charge_id=c.id,
                                                match_state='fuller').first())
        if not c.wallbox_charge_id:
            return jsonify({'ok': True, 'reading': None,
                            'fuller': fuller.to_dict() if fuller else None})
        wc = db.session.get(WallboxCharge, c.wallbox_charge_id)
        return jsonify({'ok': True, 'reading': wc.to_dict() if wc else None,
                        'fuller': fuller.to_dict() if fuller else None})

    @app.route('/api/wallbox/fuller/<int:reading_id>/accept', methods=['POST'])
    def api_wallbox_fuller_accept(reading_id):
        """Take a fuller reading over into the reading its charge is built on.

        Only ever on a person's word: the older reading may be the one that
        was confirmed by hand, and the fuller one may be the odd one out.
        """
        from models.database import db, WallboxCharge
        from services import shelly_link as wl
        wc = db.get_or_404(WallboxCharge, reading_id)
        alt, grund = wl.vollere_uebernehmen(wc, _wallbox_specs, _get_pv_co2)
        if alt is None:
            return jsonify({'ok': False, 'error': grund}), 200
        db.session.commit()
        return jsonify({'ok': True, 'reading': alt.to_dict()})

    @app.route('/api/wallbox/charge/<int:charge_id>/curve')
    def api_wallbox_curve(charge_id):
        """The charge curve, fetched through the server and passed on as-is.

        Unreshaped on purpose: the picture here is meant to be the same picture
        the analyzer draws, and every transformation on the way would be a
        chance for the two to tell different stories.
        """
        from models.database import Charge, WallboxCharge
        from services import shelly_link as wl
        c = db.get_or_404(Charge, charge_id)
        if not c.wallbox_charge_id:
            return jsonify({'ok': False, 'error': 'no wallbox reading'}), 200
        wc = db.session.get(WallboxCharge, c.wallbox_charge_id)
        if wc is None:
            return jsonify({'ok': False, 'error': 'no wallbox reading'}), 200
        try:
            curve = wl.fetch_curve(wl.settings(), wc.start_ts, wc.end_ts)
        except wl.LinkError as e:
            return jsonify({'ok': False, 'error': str(e)}), 200
        except Exception as e:      # noqa: BLE001
            return jsonify({'ok': False, 'error': '%s: %s' % (type(e).__name__, e)}), 200
        return jsonify({'ok': True, 'curve': curve, 'reading': wc.to_dict()})

    @app.route('/api/wallbox/charge/<int:charge_id>/apply', methods=['POST'])
    def api_wallbox_apply(charge_id):
        """Take the meter's kWh and cost over — or put back what was there."""
        from models.database import db, Charge, WallboxCharge
        from services import shelly_link as wl
        undo = bool((request.get_json(silent=True) or {}).get('undo'))
        c = db.get_or_404(Charge, charge_id)
        wc = db.session.get(WallboxCharge, c.wallbox_charge_id) if c.wallbox_charge_id else None
        if wc is None:
            return jsonify({'ok': False, 'error': 'no wallbox reading'}), 200
        bk, eff = _wallbox_specs(c.vehicle_id)
        if undo:
            done = wl.unapply_measurement(wc, c, bk, eff)
        else:
            wl.apply_measurement(wc, c, bk, eff, _get_pv_co2)
            done = True
        db.session.commit()
        return jsonify({'ok': True, 'applied': wc.applied_at is not None,
                        'changed': done, 'charge': c.to_dict()})

    @app.route('/api/wallbox/assign', methods=['POST'])
    def api_wallbox_assign():
        """Settle an ambiguous reading by hand.

        The one case the matcher refuses on purpose: two cars, one wallbox, two
        charges in the same window. Only a person knows which car was plugged
        in, so the decision is theirs and is recorded as such.
        """
        from models.database import db, Charge, Vehicle, WallboxCharge
        from services import shelly_link as wl
        data = request.get_json(silent=True) or {}
        wc = db.get_or_404(WallboxCharge, int(data.get('reading_id') or 0))
        raw = data.get('charge_id')
        if raw in (None, '', 0, '0'):
            # Detaching: the reading goes back to being unmatched and the
            # charge keeps whatever it said before the adoption.
            if wc.charge_id:
                old = db.session.get(Charge, wc.charge_id)
                if old is not None:
                    bk, eff = _wallbox_specs(old.vehicle_id)
                    wl.unapply_measurement(wc, old, bk, eff)
                    old.wallbox_charge_id = None
            wc.charge_id = wc.vehicle_id = None
            wc.match_state = 'unmatched'
            wc.match_note = 'detached by hand'
            db.session.commit()
            return jsonify({'ok': True, 'state': wc.match_state})
        # 🔑 v3.0.150: the owner may name a CAR instead of an entry. With two
        # electric cars on one box and a cloud polled every few hours, a real
        # charge can end up with no entry to point at — and attaching a
        # reading to an entry that does not exist is no help. The link then
        # files the entry for the car they named, and records that this is
        # what happened.
        if str(raw) == 'new':
            vid = int(data.get('vehicle_id') or 0)
            v = db.session.get(Vehicle, vid) if vid else None
            if v is None:
                return jsonify({'ok': False, 'error': 'unknown car'}), 200
            c, grund = wl.auf_wunsch_anlegen(wc, v, wl.settings())
            if c is None:
                return jsonify({'ok': False, 'error': grund}), 200
            wc.charge_id, wc.vehicle_id = c.id, c.vehicle_id
            wc.match_state = 'matched'
            wc.match_note = ('filed as a new charge by hand: %s' % grund)[:200]
            wc.matched_at = datetime.now()
            c.wallbox_charge_id = wc.id
            if wl.settings()['apply_mode'] != 'never':
                bk, eff = _wallbox_specs(c.vehicle_id)
                wl.apply_measurement(wc, c, bk, eff, _get_pv_co2)
            db.session.commit()
            return jsonify({'ok': True, 'state': wc.match_state,
                            'charge': c.to_dict()})
        c = db.get_or_404(Charge, int(raw))
        if c.wallbox_charge_id and c.wallbox_charge_id != wc.id:
            return jsonify({'ok': False,
                            'error': 'that charge already has a wallbox reading'}), 200
        wc.charge_id, wc.vehicle_id = c.id, c.vehicle_id
        wc.match_state = 'matched'
        wc.match_note = 'assigned by hand'
        wc.matched_at = datetime.now()
        c.wallbox_charge_id = wc.id
        if wl.settings()['apply_mode'] != 'never':
            bk, eff = _wallbox_specs(c.vehicle_id)
            wl.apply_measurement(wc, c, bk, eff, _get_pv_co2)
        db.session.commit()
        return jsonify({'ok': True, 'state': wc.match_state, 'charge': c.to_dict()})

    @app.route('/api/wallbox/discard', methods=['POST'])
    def api_wallbox_discard():
        """Throw away a reading nobody can use.

        🔴 Only one that no charge entry is built on. A matched reading is that
        entry's evidence — its kWh, its cost, its curve and the values needed to
        undo the adoption all live here. Deleting it would leave an entry
        claiming to be measured with nothing behind it, so this refuses and says
        so; detaching first (assign with no charge) is the way.

        What this is for: the ghosts a still-settling analyzer produces — the
        same charge offered again with a later start, which store_charges now
        folds away, but which older installations already have on file.
        """
        from models.database import db, WallboxCharge
        data = request.get_json(silent=True) or {}
        wc = db.get_or_404(WallboxCharge, int(data.get('reading_id') or 0))
        if wc.match_state == 'matched':
            return jsonify({
                'ok': False,
                'error': 'that reading is what a charge entry is measured on — '
                         'detach it first'}), 200
        beschreibung = {'id': wc.id, 'start_ts': wc.start_ts,
                        'end_ts': wc.end_ts, 'energy_kwh': wc.energy_kwh,
                        'state': wc.match_state}
        # 🔴 Remember it BEFORE deleting. store_charges finds a reading by
        # (device_key, source_id) — with the row gone, the next fetch that
        # covers this window files it again as new, and the clean-up quietly
        # undoes itself the first time somebody runs a full sync.
        from services.shelly_link import merke_verworfen
        merke_verworfen(wc)
        db.session.delete(wc)
        db.session.commit()
        logger.info('Wallbox link: reading %s discarded (%s, %s kWh)',
                    beschreibung['id'], beschreibung['state'],
                    beschreibung['energy_kwh'])
        return jsonify({'ok': True, 'discarded': beschreibung})

    @app.route('/api/wallbox/candidates/<int:reading_id>')
    def api_wallbox_candidates(reading_id):
        """Charges that could be this reading — what the picker offers."""
        from models.database import Vehicle, WallboxCharge
        from services import shelly_link as wl
        wc = db.get_or_404(WallboxCharge, reading_id)
        cfg = wl.settings()
        cands = wl._candidates(wc, wl.linked_vehicles(wc.device_key),
                               cfg['tolerance_min'])
        namen = {v.id: v.name for v in Vehicle.query.all()}
        # The cars the reading could be filed FOR, as opposed to the entries it
        # could be attached to. Only offered where no entry of that car already
        # covers the window — otherwise the picker would hold out a button
        # whose only possible answer is "already filed".
        autos = [{'vehicle_id': v.id, 'vehicle': v.name}
                 for v in wl.linked_vehicles(wc.device_key)
                 if wl._schon_gebucht(wc, v, cfg['tolerance_min']) is None]
        return jsonify({'ok': True, 'reading': wc.to_dict(), 'vehicles': autos,
                        'candidates': [
            {'charge_id': c.id, 'vehicle_id': c.vehicle_id,
             'vehicle': namen.get(c.vehicle_id, ''),
             'date': c.date.isoformat() if c.date else None,
             'hour': c.charge_hour, 'end_hour': c.charge_end_hour,
             'start_clock': c.to_dict()['start_clock'],
             'end_clock': c.to_dict()['end_clock'],
             'kwh_loaded': c.kwh_loaded, 'delta_s': int(delta)}
            for delta, _de, c in cands]})

    # ── SYNC AUDIT ─────────────────────────────────────────────
    @app.route('/api/sync/audit')
    def api_sync_audit():
        """Rows whose odometer says they cannot belong to this vehicle.

        Exists because of the picker bug fixed in v3.0.125: one car's
        readings were filed under another car, and stopping that could
        not remove what had already been written.
        """
        from services.sync_audit import audit
        return jsonify(audit())

    @app.route('/api/sync/audit/delete', methods=['POST'])
    def api_sync_audit_delete():
        """Delete named rows of ONE vehicle, re-checking each one first.

        Nothing is removed without the user naming it: the listing shows
        every value first, because a hand-corrected odometer looks the
        same as a foreign reading and only a person can tell them apart.
        """
        from services.sync_audit import delete_rows
        data = request.get_json(silent=True) or {}
        try:
            vid = int(data.get('vehicle_id'))
        except (TypeError, ValueError):
            return jsonify({'error': 'vehicle_id required'}), 400
        ids = data.get('row_ids') or []
        if not isinstance(ids, list):
            return jsonify({'error': 'row_ids must be a list'}), 400
        try:
            ids = [int(i) for i in ids]
        except (TypeError, ValueError):
            return jsonify({'error': 'row_ids must be integers'}), 400
        ergebnis = delete_rows(vid, ids)
        return jsonify({'ok': True, **ergebnis})

    # ── VEHICLE RAW-DATA VIEWER ────────────────────────────────
    @app.route('/vehicle/raw')
    def vehicle_raw_list():
        """List the most recent vehicle syncs. Each row links to the
        detail view where the full raw API dump is pretty-printed."""
        limit = request.args.get('limit', 50, type=int)
        limit = max(1, min(limit, 500))
        # The list used to show every vehicle's rows mixed together with
        # nothing saying which car each came from — on the one page where
        # you would go to check exactly that. It follows the picker now,
        # and each row carries its vehicle.
        _brand, _creds, _vid_raw, _v_raw = _active_vehicle_api()
        q = VehicleSync.query
        if _vid_raw is not None:
            q = q.filter(VehicleSync.vehicle_id == _vid_raw)
        syncs = q.order_by(VehicleSync.timestamp.desc()).limit(limit).all()
        namen = {}
        try:
            from models.database import Vehicle as _Vr
            namen = {v.id: v.name for v in _Vr.query.all()}
        except Exception:
            logger.warning('raw viewer: could not read vehicle names',
                           exc_info=True)
        auffaellig = set()
        try:
            from services.sync_audit import implausible_rows
            if _vid_raw is not None:
                auffaellig = {r['id'] for r in implausible_rows(_vid_raw)}
        except Exception:
            logger.warning('raw viewer: sync audit failed', exc_info=True)
        return render_template('vehicle_raw.html',
                               syncs=syncs,
                               brand_key=_brand,
                               vehicle_names=namen,
                               flagged_ids=auffaellig,
                               active_vehicle_name=(_v_raw.name if _v_raw else ''),
                               limit=limit,
                               detail=None)

    @app.route('/vehicle/raw/<int:sync_id>')
    def vehicle_raw_detail(sync_id):
        """Show the full raw API payload and normalized fields for one
        VehicleSync row. Kia/Hyundai SoH >100% is annotated with a short
        explanation of the manufacturer's reserve-capacity quirk."""
        import json as _json
        from services.stats_service import scale_soh, get_soh_baseline
        sync = db.get_or_404(VehicleSync, sync_id)
        raw_parsed = None
        raw_error = None
        if sync.raw_json:
            try:
                raw_parsed = _json.loads(sync.raw_json)
            except (ValueError, TypeError) as e:
                raw_error = str(e)
        pretty = _json.dumps(raw_parsed, indent=2, ensure_ascii=False, default=str) \
            if raw_parsed is not None else (sync.raw_json or '')
        # The brand of the vehicle THIS row belongs to — the legacy key
        # describes the first vehicle and would mislabel every other
        # car's payload.
        brand_key = ''
        try:
            from models.database import Vehicle as _Vd2
            _vd2 = db.session.get(_Vd2, sync.vehicle_id) if sync.vehicle_id else None
            brand_key = (_vd2.api_brand or '') if _vd2 is not None else ''
        except Exception:
            logger.warning('raw detail: could not resolve the vehicle',
                           exc_info=True)
        # Normalized fields we already store in VehicleSync (for the
        # info box above the JSON dump). battery_soh_percent is the
        # scaled (user-facing) value; the raw BMS reading is kept in
        # battery_soh_raw for reference.
        normalized = {
            'timestamp': sync.timestamp.isoformat(),
            'soc_percent': sync.soc_percent,
            'odometer_km': sync.odometer_km,
            'is_charging': sync.is_charging,
            'charge_power_kw': sync.charge_power_kw,
            'estimated_range_km': sync.estimated_range_km,
            'battery_12v_percent': sync.battery_12v_percent,
            'battery_soh_percent': scale_soh(sync.battery_soh_percent, sync.vehicle_id),
            'battery_soh_raw': sync.battery_soh_percent,
            'battery_soh_baseline': get_soh_baseline(sync.vehicle_id),
            'total_regenerated_kwh': sync.total_regenerated_kwh,
            'regen_cumulative_kwh': sync.regen_cumulative_kwh,
            'consumption_30d_kwh_per_100km': sync.consumption_30d_kwh_per_100km,
            'location_lat': sync.location_lat,
            'location_lon': sync.location_lon,
        }
        soh_note = None
        if (sync.battery_soh_percent is not None and sync.battery_soh_percent > 100
                and get_soh_baseline() == 100.0
                and brand_key in ('kia', 'hyundai')):
            soh_note = 'kia_soh_over_100'
        return render_template('vehicle_raw.html',
                               syncs=None,
                               brand_key=brand_key,
                               detail={
                                   'sync': sync,
                                   'normalized': normalized,
                                   'raw_pretty': pretty,
                                   'raw_error': raw_error,
                                   'soh_note': soh_note,
                               })

    # ── REPORT ─────────────────────────────────────────────────
    @app.route('/report')
    def report():
        """Interactive report page. The old /report always generated a
        PDF directly; that flow now lives at /report/export.pdf so the
        user can pick a range in the UI first."""
        has_any_data = bool(Charge.query.first())
        if not has_any_data:
            # No charges yet — the page is still useful if GPS trips exist.
            # Guard the raw-table probe: table may be missing on a fresh DB.
            try:
                has_any_data = bool(db.session.execute(
                    db.text('SELECT COUNT(*) FROM vehicle_trips')).scalar())
            except Exception:
                has_any_data = False
        if not has_any_data:
            # Nor trips: kilometres and a state of charge from the car are enough.
            from services.drive_cost import first_day
            has_any_data = first_day() is not None
        from services.start_guide import connected as _car_connected
        return render_template('report.html',
                               car_connected=has_any_data or _car_connected(_active_vehicle_api()[3]),
                               has_any_data=has_any_data,
                               car_model=AppConfig.get('car_model', Config.CAR_MODEL))

    @app.route('/api/report')
    def api_report():
        """Range-bounded JSON feed for the /report page's Chart.js plots."""
        from services.report_range import resolve_range, build_report
        preset = request.args.get('preset', 'month')
        start = request.args.get('start')
        end = request.args.get('end')
        from services.i18n import get_language as _gl
        lang = _gl()   # v3.0.155: may be "auto" in the config — the resolved one
        # v2.29 fleet picker
        _picker = _active_vehicle_id()
        _vid = _picker if isinstance(_picker, int) else None
        s, e, label = resolve_range(preset, start, end, lang=lang, vehicle_id=_vid)
        data = build_report(s, e, lang=lang, vehicle_id=_vid, with_fuel_section=True)
        data['label'] = label
        data['preset'] = preset
        return jsonify(data)

    @app.route('/report/year')
    def report_year():
        """Year in review: the figures of one calendar year (services/year_review.py)."""
        return render_template('year_review.html')

    @app.route('/api/report/year')
    def api_report_year():
        from services.year_review import build
        _picker = _active_vehicle_id()
        return jsonify(build(request.args.get('year', type=int),
                             vehicle_id=_picker if isinstance(_picker, int) else None))

    @app.route('/report/export.pdf')
    def report_export_pdf():
        """Legacy PDF export, kept for users who want a printable copy.
        Respects the current preset via query params."""
        from services.report_service import generate_report
        from flask import send_file
        from models.database import Vehicle
        import re as _re
        # v3.0.224: the PDF follows the vehicle picker like the report page
        _p = _active_vehicle_id()
        _vid = _p if isinstance(_p, int) else None
        _vrow = db.session.get(Vehicle, _vid) if _vid is not None else None
        car = ((_vrow.name if _vrow is not None else '') or AppConfig.get('car_model', '') or 'EV')
        pdf_bytes = generate_report(vehicle_id=_vid, car_name=car)
        if not pdf_bytes:
            flash(t('flash.no_report_data'), 'warning')
            return redirect(url_for('report'))
        _safe_car = _re.sub(r'[^A-Za-z0-9._-]+', '_', car).strip('_') or 'EV'
        filename = f'EV_Report_{_safe_car}_{date.today().strftime("%Y%m%d")}.pdf'
        return send_file(
            io.BytesIO(pdf_bytes),
            mimetype='application/pdf',
            as_attachment=True,
            download_name=filename,
        )

    # ── API ENDPOINTS ──────────────────────────────────────────
    @app.route('/api/co2/<date_str>', methods=['POST'])
    def api_get_co2(date_str):
        """Fetch CO2 intensity for a date (and optional hour) via ENTSO-E.
        POST: it asks a service with the owner's key."""
        # Parsed outside the try: a malformed date is the CALLER's mistake,
        # and answering it with 500 plus the raw strptime text ("time data
        # '1' does not match format '%Y-%m-%d'") reports our own server as
        # broken for a bad link or a stale bookmark.
        try:
            target = datetime.strptime(date_str, '%Y-%m-%d')
        except ValueError:
            return jsonify({'error': t('err.bad_date', value=date_str)}), 400
        try:
            hour = request.args.get('hour', type=int)
            api_key = AppConfig.get('entsoe_api_key', Config.ENTSOE_API_KEY)
            if not api_key:
                return jsonify({'error': 'No ENTSO-E API key configured'}), 400

            from services.entsoe_service import get_co2_intensity
            co2 = get_co2_intensity(api_key, target, hour=hour)
            if co2:
                result = {'co2_g_per_kwh': co2, 'date': date_str}
                if hour is not None:
                    result['hour'] = hour
                return jsonify(result)
            return jsonify({'error': 'No data available'}), 404
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/co2/range', methods=['POST'])
    def api_get_co2_range():
        """Fetch average CO2 intensity for a time range (start_hour to end_hour on a date)."""
        try:
            date_str = request.args.get('date')
            start_hour = request.args.get('start_hour', type=int)
            end_hour = request.args.get('end_hour', type=int)
            if not date_str or start_hour is None or end_hour is None:
                return jsonify({'error': 'date, start_hour, end_hour required'}), 400

            api_key = AppConfig.get('entsoe_api_key', Config.ENTSOE_API_KEY)
            if not api_key:
                return jsonify({'error': 'No ENTSO-E API key configured'}), 400

            from services.entsoe_service import get_co2_intensity
            target = datetime.strptime(date_str, '%Y-%m-%d')

            # Collect hourly CO2 values for the range
            values = []
            for h in range(start_hour, min(end_hour + 1, 24)):
                co2 = get_co2_intensity(api_key, target, hour=h)
                if co2:
                    values.append(co2)

            if values:
                avg = round(sum(values) / len(values))
                return jsonify({
                    'co2_g_per_kwh': avg,
                    'hours_covered': len(values),
                    'hours_total': end_hour - start_hour + 1,
                })
            return jsonify({'error': 'No data available'}), 404
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/charge/<int:charge_id>/odometer', methods=['POST'])
    def api_update_odometer(charge_id):
        charge = db.get_or_404(Charge, charge_id)
        data = request.get_json()
        charge.odometer = int(data['odometer']) if data.get('odometer') else None
        db.session.commit()
        return jsonify({'ok': True, 'odometer': charge.odometer})

    @app.route('/api/charges/<int:charge_id>', methods=['GET'])
    def api_get_charge(charge_id):
        """Return a single Charge's fields as JSON for the in-place edit
        modal in the history list (v3.0.24). Mirrors Charge.to_dict() and
        adds the needs_review flag the modal uses to mark the form."""
        charge = db.get_or_404(Charge, charge_id)
        d = charge.to_dict()
        d['needs_review'] = bool(charge.needs_review)
        from services.charge_kind import waits_for_wallbox
        d['wallbox_pending'] = waits_for_wallbox(charge)
        d['vehicle_id'] = charge.vehicle_id
        from services.charge_kind import review_texts
        d['review_texts'] = review_texts(charge.review_reason, charge.cost_estimated) if charge.needs_review else []
        return jsonify(d)

    @app.route('/api/charges/bulk_type', methods=['POST'])
    def api_charges_bulk_type():
        """Change charge_type on multiple rows in one request. CO2 is
        adjusted when crossing the PV boundary: switching to PV overwrites
        ``co2_g_per_kwh`` with the configured PV intensity; switching from
        PV to AC/DC clears it so the ENTSO-E backfill loop refills it with
        the correct grid value. AC↔DC transitions keep the existing CO2
        (both use the grid, so the value is unchanged)."""
        data = request.get_json(silent=True) or {}
        ids = data.get('ids') or []
        new_type = (data.get('charge_type') or '').upper()
        if new_type not in ('AC', 'DC', 'PV'):
            return jsonify({'error': 'invalid charge_type'}), 400
        if not isinstance(ids, list) or not ids:
            return jsonify({'error': 'no ids provided'}), 400
        try:
            ids = [int(i) for i in ids]
        except (TypeError, ValueError):
            return jsonify({'error': 'ids must be integers'}), 400

        rows = Charge.query.filter(Charge.id.in_(ids)).all()
        pv_co2 = _get_pv_co2()
        updated = 0
        for c in rows:
            old = c.charge_type
            if old == new_type:
                continue
            c.charge_type = new_type
            # v3.0.113: the stored loss was derived for the OLD type —
            # AC/PV carry the onboard-charger loss, DC does not. Clear it
            # so calculate_fields() re-derives it for the new type. The
            # user's metered kwh_loaded is deliberately left untouched.
            c.loss_kwh = None
            c.loss_pct = None
            if new_type == 'PV':
                c.co2_g_per_kwh = pv_co2
                c.co2_estimated = False
            elif old == 'PV':
                # Leaving PV → clear CO2 so the ENTSO-E backfill re-populates
                # with the proper grid intensity for the charge's date/hour.
                c.co2_g_per_kwh = None
                c.co2_kg = None
                c.co2_attempts = 0  # give the fresh lookup full retries
                c.co2_estimated = False
            c.calculate_fields(_get_battery_kwh(vehicle_id=c.vehicle_id))
            updated += 1
        db.session.commit()

        # Kick off CO2 backfill for any rows whose CO2 was just cleared.
        if updated:
            try:
                from services.co2_backfill import start_backfill
                start_backfill(app, force=True)
            except Exception:
                pass

        return jsonify({'ok': True, 'updated': updated})

    @app.route('/api/co2/backfill/status')
    def api_backfill_status():
        from services.co2_backfill import (is_running, get_missing_count,
                                              get_pending_count)
        return jsonify({
            'running': is_running(),
            'missing': get_missing_count(app),     # no number at all
            'pending': get_pending_count(app),     # incl. rows on an estimate
        })

    @app.route('/api/vehicle/token/start', methods=['POST'])
    def api_vehicle_token_start():
        """Start browser-based token fetch with mobile user-agent."""
        data = request.get_json() or {}
        brand = data.get('brand') or AppConfig.get('vehicle_api_brand', '')
        if brand not in ('kia', 'hyundai'):
            return jsonify({'error': t('err.kia_hyundai_only')}), 400
        AppConfig.set('vehicle_api_brand', brand)
        from services.vehicle.token_fetch import start_fetch
        if start_fetch(brand):
            return jsonify({'success': True})
        return jsonify({'error': 'Läuft bereits'}), 409

    @app.route('/api/vehicle/token/status', methods=['GET', 'POST'])
    def api_vehicle_token_status():
        """Poll token fetch status. POST also stores a captured refresh
        token: on the vehicle ``vehicle_id`` names (v2.29), else under the
        legacy AppConfig key. GET only tells the status."""
        from services.vehicle.token_fetch import get_state
        from models.database import Vehicle
        state = get_state()
        if state.get('token') and request.method == 'POST':
            vid_arg = request.args.get('vehicle_id')
            if vid_arg:
                try:
                    v = db.session.get(Vehicle, int(vid_arg))
                    if v is not None:
                        v.api_password = state['token']
                        db.session.commit()
                except (ValueError, TypeError):
                    pass
            else:
                AppConfig.set('vehicle_api_password', state['token'])
        return jsonify(state)

    @app.route('/api/vehicle/token/cancel', methods=['POST'])
    def api_vehicle_token_cancel():
        from services.vehicle.token_fetch import cancel_fetch
        cancel_fetch()
        return jsonify({'success': True})

    @app.route('/api/vehicle/token/manual', methods=['POST'])
    def api_vehicle_token_manual():
        """Manual fallback: user pastes the URL with ?code=... from their own
        browser, we extract the code and exchange for a refresh_token.

        v2.29: optional ``vehicle_id`` writes the resulting token onto
        that Vehicle row's api_password (and updates api_brand). When
        omitted, falls back to the legacy AppConfig keys.
        """
        from models.database import Vehicle
        data = request.get_json() or {}
        brand = data.get('brand') or AppConfig.get('vehicle_api_brand', '')
        url = data.get('url') or ''
        vid = data.get('vehicle_id')
        if brand not in ('kia', 'hyundai'):
            return jsonify({'error': t('err.kia_hyundai_only')}), 400
        from services.vehicle.token_fetch import exchange_manual_url
        ok, msg, token = exchange_manual_url(brand, url)
        if ok and token:
            if vid:
                try:
                    v = db.session.get(Vehicle, int(vid))
                    if v is not None:
                        v.api_brand = brand
                        v.api_password = token
                        db.session.commit()
                        return jsonify({'success': True, 'message': msg, 'vehicle_id': v.id})
                except (ValueError, TypeError):
                    pass
            AppConfig.set('vehicle_api_brand', brand)
            AppConfig.set('vehicle_api_password', token)
            return jsonify({'success': True, 'message': msg})
        return jsonify({'error': msg}), 400

    @app.route('/api/vehicle/token/manual/step_urls')
    def api_vehicle_token_manual_step_urls():
        """Returns the two URLs the user needs to complete the manual flow
        (step 1 = login URL, step 2 = CCSP authorize that produces the final
        ?code=... URL). Frontend uses these as clickable links."""
        brand = request.args.get('brand', '')
        if brand not in ('kia', 'hyundai'):
            return jsonify({'error': t('err.kia_hyundai_only')}), 400
        from services.vehicle.token_fetch import (
            BRAND_CONFIG, _build_login_url, get_manual_step2_url,
        )
        cfg = BRAND_CONFIG.get(brand)
        if not cfg:
            return jsonify({'error': t('err.brand_not_found')}), 404
        return jsonify({
            'step1_login_url': _build_login_url(cfg),
            'step2_ccsp_url': get_manual_step2_url(brand),
            'expected_prefix': cfg['redirect_final'].split('?')[0],
        })

    @app.route('/api/vehicle/install', methods=['POST'])
    def api_vehicle_install():
        """Install vehicle API packages via pip."""
        import subprocess
        import sys

        # One map, in services/vehicle/catalog.py, shared with both
        # templates and the native installer. It used to live here as a
        # second copy of the wizard's JavaScript list, and the two drifted.
        from services.vehicle.catalog import PACKAGES

        data = request.get_json() or {}
        pkg_key = data.get('package', '')
        upgrade = bool(data.get('upgrade'))
        packages = PACKAGES.get(pkg_key)
        if not packages:
            return jsonify({'success': False, 'error': t('err.unknown_package', pkg=pkg_key)}), 400

        # Python <3.12 can never install an SDK with the CCI password login
        # (every release >=4.23.1 requires Python >=3.12). Refuse the doomed
        # upgrade up front with an actionable message instead of letting pip
        # fail with a wall of "Ignored the following versions..." / "No matching
        # distribution found" (seen in the field).
        if pkg_key == 'hyundai-kia' and upgrade:
            try:
                from services.vehicle.connector_hyundai_kia import _python_supports_cci
                if not _python_supports_cci():
                    return jsonify({'success': False, 'error': (
                        f"Diese Box läuft auf Python {sys.version_info.major}."
                        f"{sys.version_info.minor}. Die direkte Passwort-Anmeldung "
                        f"braucht hyundai-kia-connect-api ≥4.26.3, aber alle neueren "
                        f"Versionen verlangen Python ≥3.12 — ein Update ist hier "
                        f"technisch nicht möglich. Bitte den manuellen Browser-"
                        f"Token-Login nutzen (Token statt Passwort speichern)."
                    )}), 400
            except ImportError:
                pass

        pip_args = ['install']
        if upgrade and pkg_key == 'hyundai-kia':
            # Upgrade path for an already-installed-but-too-old connector
            # (4.23.0, seen in the field). Bump ONLY the SDK itself: dragging
            # selenium + webdriver-manager back through the resolver is the
            # likeliest reason the plain install failed on a Pi (a big,
            # conflict-prone dep tree + a slow 4G download that blows the
            # timeout) — and the browser fallback those two power is dead
            # anyway (WAF-blocked). --upgrade + --upgrade-strategy
            # only-if-needed keeps unrelated pinned deps in place so the
            # resolver stays narrow.
            # The spec comes from the catalog, so the floor (5.2.1) and the
            # cap (<6) are the same here as in the image.
            from services.vehicle.catalog import PACKAGES as _PK
            _sdk = next(p for p in _PK['hyundai-kia']
                        if p.startswith('hyundai-kia-connect-api'))
            pip_args += ['--upgrade', '--upgrade-strategy', 'only-if-needed',
                         _sdk]
        else:
            pip_args += packages

        # A pip run that has to build/download a fresh dep tree on a Pi over
        # a phone tether needs far more than 120 s; 4 min is a safer ceiling.
        try:
            result = subprocess.run(
                [sys.executable, '-m', 'pip'] + pip_args,
                capture_output=True, text=True, timeout=240,
            )
            if result.returncode != 0:
                error = _pip_error_summary(result)
                return jsonify({'success': False, 'error': error}), 500

            # v3.0: schedule a clean systemd restart instead of reloading
            # modules in-place. The previous approach called
            # ``importlib.reload(services.vehicle.registry)`` which wiped
            # the brand registry to an empty dict and then could NOT
            # repopulate it (the connector modules were already imported
            # so their module-level ``register(...)`` calls didn't fire
            # again). Result: every subsequent vehicle sync raised
            # "Unknown vehicle brand: kia" until the service was
            # restarted out-of-band. A clean restart picks up the newly
            # pip-installed connector via fresh imports — reliable.
            from services.restart_service import schedule_restart
            schedule_restart(1.0, reason=f'installed {pkg_key}')
            return jsonify({
                'success': True,
                'installed': packages,
                'restarting': True,
            })
        except subprocess.TimeoutExpired:
            return jsonify({'success': False, 'error': 'Timeout — Installation dauert zu lange'}), 500
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500

    @app.route('/api/vehicle/history', methods=['GET', 'POST'])
    def api_vehicle_history():
        """Time-series history of tracked vehicle metrics, filtered to
        the last ``days`` days. ``days=0`` returns the full history.

        Used by the dashboard when the user switches the range dropdown —
        the initial page load is rendered server-side with the stored
        default so the charts draw on first paint. POST keeps ``days`` as
        that default, GET only reads.
        """
        try:
            days = int(request.args.get('days', '30') or '0')
        except (ValueError, TypeError):
            days = 30
        days = max(0, min(days, 3650))  # sanity clamp: 0..10 years

        # Persist the user's choice for the next page load
        if request.method == 'POST':
            AppConfig.set('dash_history_days', str(days))

        from services.stats_service import get_vehicle_history
        # v3.0.224: the car on screen, like the server-rendered first paint
        _p = _active_vehicle_id()
        data = get_vehicle_history(days=days or None,
                                   vehicle_id=_p if isinstance(_p, int) else None)
        if data is None:
            return jsonify({'series': None, 'summary': {'count': 0}, 'days': days})
        data['days'] = days
        return jsonify(data)

    @app.route('/api/vehicle/last_gps')
    def api_vehicle_last_gps():
        """Most recent VehicleSync row that carries coords.

        Used by the charge-input form's "Mein Standort" button so the user
        can fill the location fields with the car's last known position
        instead of the browser's GPS (which requires HTTPS and isn't useful
        for charge sessions that happened before opening the phone).
        """
        # v3.0.224: the position of the car on screen, not of whichever
        # car synced last
        _p = _active_vehicle_id()
        _vid = _p if isinstance(_p, int) else None
        base = VehicleSync.query
        if _vid is not None:
            base = base.filter(VehicleSync.vehicle_id == _vid)
        row = (base
               .filter(VehicleSync.location_lat.isnot(None),
                       VehicleSync.location_lon.isnot(None))
               .order_by(VehicleSync.timestamp.desc())
               .first())
        if not row:
            return jsonify({'error': 'no_gps'}), 404
        latest = base.order_by(VehicleSync.timestamp.desc()).first()
        return jsonify({
            'lat': row.location_lat,
            'lon': row.location_lon,
            'at': row.timestamp.strftime('%d.%m.%Y %H:%M'),
            'stale': latest is not None and latest.id != row.id,
        })

    @app.route('/api/vehicle/sync/status')
    def api_vehicle_sync_status():
        """Return vehicle sync service status."""
        from services.vehicle.sync_service import is_running
        _p = _active_vehicle_id()
        _q = VehicleSync.query
        if isinstance(_p, int):
            _q = _q.filter(VehicleSync.vehicle_id == _p)
        last_sync = _q.order_by(VehicleSync.timestamp.desc()).first()
        return jsonify({
            'running': is_running(),
            'last_sync': last_sync.timestamp.strftime('%d.%m.%Y %H:%M') if last_sync else None,
            'last_soc': last_sync.soc_percent if last_sync else None,
            'last_odometer': last_sync.odometer_km if last_sync else None,
            'is_charging': last_sync.is_charging if last_sync else None,
        })

    @app.route('/api/vehicle/last_sync')
    def api_vehicle_last_sync():
        """Lightweight DB-only read of the latest VehicleSync for the
        active vehicle. Used by the charge form's auto-stop poll so it
        can poll on a short interval (~60 s) without burning API quota
        on cached cloud calls — the bg sync loop already updates the DB
        every 10 min on a quota-friendly cached read, so a frontend that
        reads the DB sees the same is_charging flip within the same
        window, just for free."""
        _picker = _active_vehicle_id()
        _vid = _picker if isinstance(_picker, int) else None
        q = VehicleSync.query.order_by(VehicleSync.timestamp.desc())
        if _vid is not None:
            q = q.filter(VehicleSync.vehicle_id == _vid)
        s = q.first()
        if s is None:
            return jsonify({'soc': None, 'is_charging': None})
        age = (datetime.now() - s.timestamp).total_seconds()
        return jsonify({
            'soc': s.soc_percent,
            'is_charging': bool(s.is_charging) if s.is_charging is not None else None,
            'charge_power_kw': s.charge_power_kw,
            'odometer': s.odometer_km,
            'timestamp': s.timestamp.isoformat(),
            'age_seconds': age,
        })

    def _position_age_for(sync):
        try:
            from services.trips_service import position_age_minutes
            return position_age_minutes(sync)
        except Exception:
            return None

    @app.route('/api/vehicle/status', methods=['GET'])
    def api_vehicle_status_stored():
        """The last stored readings of the picked car. Asks nobody, writes
        nothing and does not count towards the daily limit; the live
        question is the POST below."""
        brand, _creds, vid, v = _active_vehicle_api()
        if v is not None and v.is_archived:
            return jsonify(_archived_status_payload(v))
        if not brand:
            return jsonify({'error': 'not_configured'}), 400
        return jsonify(_stored_status_payload(vid, v))

    @app.route('/api/vehicle/status', methods=['POST'])
    def api_vehicle_status():
        """Fetch current vehicle status with full details. ``?force=1``
        wakes the car.

        Brand, credentials and the id the row is stamped with all come
        from one resolution (``_active_vehicle_api``) so the car that is
        asked and the car that is credited are the same one.
        """
        brand, _creds, _picked_vid, _picked_v = _active_vehicle_api()
        # v3.0.280: an archived car is never asked again — not even on a
        # dashboard load. It answers with its last stored readings and says
        # so; before, the Kia retired in favour of a new car was looked up
        # in the vendor account on every visit ("no vehicle in the account")
        # and a successful answer would have been written into its history.
        if _picked_v is not None and _picked_v.is_archived:
            return jsonify(_archived_status_payload(_picked_v))
        if not brand:
            return jsonify({'error': 'not_configured'}), 400

        force = request.args.get('force', '0') == '1'
        confirm_low_12v = request.args.get('confirm_low_12v', '0') == '1'

        # v3.0.110: Kia/Hyundai no longer uses ONLY the 48-char refresh token.
        # Since the headless CCI password sign-in (SDK >=4.26.3, Python >=3.12,
        # shipped in the v3.0.108 container) the stored credential is normally a
        # plain account password — which never matches the old ^[A-Z0-9]{48}$
        # token shape. The former format guard therefore rejected a perfectly
        # working password login with "Ungültiger Token", even while the
        # background sync (which goes straight through the connector) reported
        # "Sync OK" — the exact contradiction seen on a user's dashboard. We drop
        # the format guessing entirely: only require *some* credential and let
        # the connector auto-detect password-vs-token and raise real, actionable
        # errors (see connector_hyundai_kia._check_sdk_supports_credential).
        if brand in ('kia', 'hyundai'):
            if not (_creds.get('password') or '').strip():
                return jsonify({'error': t('err.kia_hyundai_no_credential')}), 400

        # v3.0.12: 12 V lockout — block manual force-refresh when the
        # last reading is below threshold, unless the caller has
        # acknowledged the warning (confirm_low_12v=1). The frontend
        # surfaces a modal that supplies the flag on user confirm.
        if force and not confirm_low_12v:
            from services.vehicle.sync_service import (
                is_12v_low, _latest_12v_percent, LOW_12V_THRESHOLD_PERCENT
            )
            _vid_low = _picked_vid
            if _vid_low and is_12v_low(_vid_low):
                return jsonify({
                    'error': 'low_12v',
                    'battery_12v': _latest_12v_percent(_vid_low),
                    'threshold': LOW_12V_THRESHOLD_PERCENT,
                    'message': 'low_12v_confirmation_required',
                }), 423

        # Rate limiter: max 200 calls/day (Kia EU), track usage.
        # Per vehicle — the background sync has counted that way since
        # v2.29, and counting manual refreshes globally meant one car's
        # dashboard could exhaust the other car's budget.
        from services.vehicle.sync_service import counter_keys
        _cnt_date_key, _cnt_key = counter_keys(_picked_vid)
        today_str = date.today().isoformat()
        counter_date = AppConfig.get(_cnt_date_key, '')
        if counter_date != today_str:
            AppConfig.set(_cnt_date_key, today_str)
            AppConfig.set(_cnt_key, '0')
        api_count = int(AppConfig.get(_cnt_key, '0'))
        if api_count >= 190:  # leave 10 buffer for other apps
            return jsonify({'error': f'Tageslimit erreicht ({api_count}/200). Reset um Mitternacht.'}), 429
        AppConfig.set(_cnt_key, str(api_count + 1))

        try:
            from services.vehicle import get_connector
            from services.vehicle.sync_service import log_sync_result
            from services.stats_service import scale_soh
            import json as _json
            connector = get_connector(brand, _creds)
            s = connector.get_status(force=force)
            _stamp_vid_d = _picked_vid
            sync = _save_vehicle_sync(s, _get_battery_kwh(vehicle_id=_stamp_vid_d),
                                      raw_json=_json.dumps(s.raw_data, default=str),
                                      vehicle_id=_stamp_vid_d)
            log_sync_result(s,
                            mode_label='force' if force else 'cached',
                            source='dashboard')
            # Hyundai/Kia only include battery_soh in force-refresh responses,
            # not in cached ones. Fall back to the most recent DB row that
            # has a non-null SoH so the dashboard never has to display "—"
            # just because the current sync didn't happen to include it.
            soh_raw = s.battery_soh_percent
            if soh_raw is None:
                from models.database import VehicleSync as _VS
                _q_prev = _VS.query.filter(_VS.battery_soh_percent.isnot(None))
                if _stamp_vid_d is not None:
                    # this car's last SoH — not whichever car synced last
                    _q_prev = _q_prev.filter(_VS.vehicle_id == _stamp_vid_d)
                _prev = _q_prev.order_by(_VS.timestamp.desc()).first()
                if _prev is not None:
                    soh_raw = _prev.battery_soh_percent

            return jsonify({
                'soc': s.soc_percent,
                'odometer': s.odometer_km,
                'is_charging': s.is_charging,
                'state': _live_state(_stamp_vid_d),
                'is_plugged_in': s.is_plugged_in,
                'is_locked': s.is_locked,
                'range_km': s.estimated_range_km,
                'battery_12v': s.battery_12v_percent,
                'battery_soh': scale_soh(soh_raw, _stamp_vid_d),
                'charge_limit_ac': s.charge_limit_ac,
                'charge_limit_dc': s.charge_limit_dc,
                'est_charge_min': s.est_charge_duration_min,
                'est_fast_charge_min': s.est_fast_charge_duration_min,
                'climate_temp': s.climate_temp,
                'climate_on': s.climate_on,
                'total_consumed_kwh': s.total_power_consumed_kwh,
                # Scaled kWh for the rolling 3-month window (raw / 100)
                'total_regenerated_kwh': sync.total_regenerated_kwh,
                'regen_cumulative_kwh': sync.regen_cumulative_kwh,
                'location_lat': s.location_lat,
                'location_lon': s.location_lon,
                'last_updated': s.last_updated,
                'position_age_min': _position_age_for(sync),
                'vehicle_name': s.vehicle_name,
                'vehicle_model': s.vehicle_model,
                'doors': {
                    'fl': s.front_left_door_open, 'fr': s.front_right_door_open,
                    'bl': s.back_left_door_open, 'br': s.back_right_door_open,
                    'trunk': s.trunk_open, 'hood': s.hood_open,
                },
                'tires': {
                    'warn': s.tire_warn_all,
                    'fl': s.tire_warn_fl, 'fr': s.tire_warn_fr,
                    'rl': s.tire_warn_rl, 'rr': s.tire_warn_rr,
                },
                'steering_heater': s.steering_wheel_heater,
                'rear_window_heater': s.rear_window_heater,
                'defrost': s.defrost,
                'consumption_30d': s.consumption_30d_wh_per_km,
                'est_portable_charge_min': s.est_portable_charge_min,
                'registration_date': s.registration_date,
                'timestamp': sync.timestamp.strftime('%H:%M'),
                'api_calls_today': api_count + 1,
            })
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/vehicle/extras')
    def api_vehicle_extras():
        """The extra readings of one car (next service, tyres, charge, software).
        ``?vehicle_id=`` or the picked car; 404-free: an empty object when the
        source delivers none."""
        from services.vehicle import extras as _vx
        raw = request.args.get('vehicle_id')
        try:
            vid = int(raw) if raw else _active_vehicle_id()
        except (TypeError, ValueError):
            return jsonify({'error': 'invalid vehicle_id'}), 400
        if not isinstance(vid, int):
            return jsonify({'extras': None})
        return jsonify({'vehicle_id': vid, 'extras': _vx.view(vid)})

    @app.route('/api/stats')
    def api_stats():
        """The dashboard's summary figures, in km (never in the display unit).

        v3.0.229: follows the vehicle picker like the dashboard, the report
        and the PDF — before, it always answered for the whole fleet while the
        page showed one car. ``?vehicle_id=<id>|all`` asks for a car or the
        fleet explicitly. ``energy_report`` carries the headline figures of a
        car with a vendor energy report (the ones the dashboard tiles and the
        PDF print), or null."""
        from services.stats_service import get_summary_stats
        from services import energy_days as _ed
        raw = request.args.get('vehicle_id')
        if raw is None:
            picked = _active_vehicle_id()
        elif raw == 'all':
            picked = 'all'
        else:
            try:
                picked = int(raw)
            except (TypeError, ValueError):
                return jsonify({'error': 'invalid vehicle_id'}), 400
        vid = picked if isinstance(picked, int) else None
        stats = get_summary_stats(vehicle_id=vid)
        if stats:
            hl = _ed.headline_for(vid) if vid is not None else None
            stats = dict(stats)
            stats['energy_report'] = ({k: (v.isoformat() if hasattr(v, 'isoformat') else v)
                                       for k, v in hl.items()} if hl else None)
        return jsonify(stats)

    # ── BRAND FEATURE MATRIX ──────────────────────────────────
    @app.route('/api/vehicle/features/<brand>')
    def api_vehicle_features(brand):
        from services.vehicle.feature_matrix import get_features, FEATURE_KEYS
        return jsonify({'brand': brand, 'keys': FEATURE_KEYS, 'features': get_features(brand)})

    # ── HTTPS / SSL ────────────────────────────────────────────
    @app.route('/api/ssl/info')
    def api_ssl_info():
        from services.ssl_service import get_cert_info, _local_ip_guess
        from pathlib import Path
        cert_dir = Path(Config.SQLALCHEMY_DATABASE_URI.replace('sqlite:///', '')).parent / 'ssl'
        info = get_cert_info(cert_dir / 'server.crt')
        return jsonify({
            'mode': AppConfig.get('ssl_mode', 'off'),
            'custom_cert': AppConfig.get('ssl_custom_cert', ''),
            'custom_key': AppConfig.get('ssl_custom_key', ''),
            'cert_info': info,
            'cert_path': str(cert_dir / 'server.crt'),
            'lan_ip': _local_ip_guess(),
            'request_scheme': request.scheme,
        })

    @app.route('/api/ssl/save', methods=['POST'])
    def api_ssl_save():
        data = request.get_json() or {}
        mode = data.get('mode', 'off')
        if mode not in ('off', 'auto', 'custom'):
            return jsonify({'error': 'invalid_mode'}), 400
        AppConfig.set('ssl_mode', mode)
        if mode == 'custom':
            AppConfig.set('ssl_custom_cert', data.get('cert', ''))
            AppConfig.set('ssl_custom_key', data.get('key', ''))
        return jsonify({'ok': True, 'restart_required': True})

    @app.route('/api/ssl/generate', methods=['POST'])
    def api_ssl_generate():
        """Force-generate a new self-signed cert (deletes existing one)."""
        from services.ssl_service import _ensure_self_signed_cert, get_cert_info
        from pathlib import Path
        cert_dir = Path(Config.SQLALCHEMY_DATABASE_URI.replace('sqlite:///', '')).parent / 'ssl'
        # Delete existing files so the function regenerates
        for name in ('server.crt', 'server.key'):
            p = cert_dir / name
            if p.exists():
                p.unlink()
        try:
            cert_path, _ = _ensure_self_signed_cert(cert_dir)
            return jsonify({'ok': True, 'cert_info': get_cert_info(cert_path), 'restart_required': True})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/ssl/download/cert')
    def api_ssl_download_cert():
        """Serve the public cert so the user can install it on their phone."""
        from pathlib import Path
        cert_dir = Path(Config.SQLALCHEMY_DATABASE_URI.replace('sqlite:///', '')).parent / 'ssl'
        cert = cert_dir / 'server.crt'
        if not cert.exists():
            return jsonify({'error': 'no_cert'}), 404
        return send_file(str(cert), as_attachment=True,
                         download_name='ev-charge-tracker.crt',
                         mimetype='application/x-x509-ca-cert')

    # ── UPDATE ENDPOINTS ───────────────────────────────────────
    @app.route('/api/update/last-rollback', methods=['GET', 'DELETE'])
    def api_update_last_rollback():
        """GET: return the most recent auto-rollback record (or {}).
        DELETE: acknowledge the rollback — clears LAST_ROLLBACK.json so
        the dashboard stops showing the banner on the next page load."""
        from services.update_service import read_last_rollback, clear_last_rollback
        if request.method == 'DELETE':
            clear_last_rollback()
            return jsonify({'ok': True})
        data = read_last_rollback() or {}
        return jsonify(data)

    _update_seen = {'found': (None, None), 'at': None}

    @app.route('/api/update/check', methods=['GET', 'POST'])
    def api_update_check():
        """Check GitHub for a strictly newer release (POST). GET repeats what
        the last check found since the start of the app, ``checked_at`` null
        when there was none yet."""
        from updater import check_for_update, updates_by_image, last_check_error
        if request.method == 'POST':
            _update_seen['found'] = check_for_update()
            _update_seen['at'] = datetime.now().isoformat(timespec='seconds')
        new_version, zip_url = _update_seen['found']
        pruef_fehler = last_check_error()
        # Where updates install themselves there is nothing to act on, so
        # the push stays silent — see services/update_mode. It changes
        # what is SAID; the charging guard and the hold are untouched.
        from services import update_mode
        automatisch = update_mode.is_automatic()
        if new_version and not automatisch:
            # Keyed on the version, so a new release speaks up once and
            # then stays quiet — and a week later reminds you at most
            # once more. This endpoint is polled by the dashboard, so
            # without the key it would notify on every page load.
            try:
                from services import notify_service
                # Only a check that was asked for speaks up, reading does not.
                if request.method == 'POST':
                    notify_service.notify_once(
                        'update', f'available:{new_version}',
                        f"Version {new_version} is available (this install runs {Config.APP_VERSION}).",
                        title='EV: update available',
                        repeat_after_s=7 * 24 * 3600)
            except Exception:
                logger.debug('update notice not sent', exc_info=True)
        # A container install still learns that a new version exists and
        # still gets the release notes — it just cannot install it by
        # swapping files, so the page must offer the right next step
        # instead of a button that quietly undoes itself.
        by_image = updates_by_image()
        # A container CAN be updated from the app after all — not by
        # swapping its own files, but by asking a sibling container to
        # pull the new image and recreate it. Where that sibling is
        # installed the button comes back; where it is not, the manual
        # command stays.
        helfer = False
        if by_image:
            try:
                from services import container_update
                helfer = container_update.available()
            except Exception:
                logger.warning('could not check for the updater sibling',
                               exc_info=True)
        # An installation whose updates are held still learns that a new
        # version exists and still gets the release notes — the same
        # answer a container gets. What changes is the next step the
        # page offers: the reason, instead of a button that is refused.
        from services import update_hold
        sperre = update_hold.status()
        return jsonify({
            'current': Config.APP_VERSION,
            'latest': new_version,
            'update_available': bool(new_version),
            'automatic': automatisch,
            'zip_url': zip_url,
            'by_image': by_image,
            'helper_available': helfer,
            'hold': sperre,
            # None when the question was actually asked. Anything else
            # means the page must not claim this install is current.
            'check_error': pruef_fehler,
            'checked_at': _update_seen['at'],
            'image_ref': Config.CONTAINER_IMAGE if by_image else None,
            'release_url': f"https://github.com/{Config.GITHUB_REPO}/releases/tag/v{new_version}" if new_version else None,
        })

    @app.route('/api/update/helper')
    def api_update_helper():
        """What the updater sibling is doing right now.

        The page polls this while an update runs. Once the sibling
        recreates the app the request stops being answered at all — that
        silence, followed by a health check reporting the new version,
        IS the success signal. So this never has to report "done"
        reliably, and does not pretend to.
        """
        from services import container_update
        return jsonify({
            'available': container_update.available(),
            'pending': container_update.pending(),
            'status': container_update.status(),
            'log': container_update.log_tail(),
        })

    @app.route('/api/restart', methods=['POST'])
    def api_restart():
        """Spawn updater_helper in restart-only mode and exit gracefully.

        Used to apply settings that require a fresh process — most importantly
        switching the HTTPS mode after generating a new certificate.
        """
        try:
            from pathlib import Path
            import subprocess as _sp
            app_dir = Path(__file__).resolve().parent
            helper = [
                sys.executable, str(app_dir / 'updater_helper.py'),
                '--app-dir', str(app_dir),
                '--wait-pid', str(os.getpid()),
                '--update-deps', '0',
                '--restart', '1',
            ]
            log_path = app_dir / 'updates' / 'restart.log'
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_fh = open(log_path, 'a', buffering=1)
            log_fh.write(f"\n[restart-button] launching helper at {datetime.now()}\n")

            if os.name == 'nt':
                creationflags = (
                    getattr(_sp, 'DETACHED_PROCESS', 0)
                    | getattr(_sp, 'CREATE_NEW_PROCESS_GROUP', 0)
                )
                _sp.Popen(helper, cwd=str(app_dir),
                          stdin=_sp.DEVNULL, stdout=log_fh, stderr=log_fh,
                          creationflags=creationflags, close_fds=False)
            else:
                _sp.Popen(helper, cwd=str(app_dir),
                          stdin=_sp.DEVNULL, stdout=log_fh, stderr=log_fh,
                          start_new_session=True, close_fds=True)
        except Exception as e:
            return jsonify({'error': str(e)}), 500

        # Schedule a delayed graceful shutdown so the JSON response can flush
        import threading
        def _shutdown():
            import time as _t
            _t.sleep(1.5)
            os._exit(0)
        threading.Thread(target=_shutdown, daemon=True).start()
        return jsonify({'ok': True})

    @app.route('/api/factory-reset', methods=['POST'])
    def api_factory_reset():
        """Wipe all app data and restart so the next boot looks like a
        fresh install (no password, no DB, no settings, no credentials).

        Requires the current password — even when auth is disabled, we
        demand a type-to-confirm string so a single accidental POST can
        never nuke the DB. Keeps the Settings-page entry harmless.
        """
        from services.auth_service import (
            is_auth_enabled, is_logged_in, verify_credentials, get_username,
        )

        # Gate 1: must be logged in if auth is on. (The auth guard
        # already enforces this before we reach here, but being
        # explicit protects against future refactors.)
        if is_auth_enabled() and not is_logged_in():
            return jsonify({'error': 'auth_required'}), 401

        data = request.get_json(silent=True) or {}
        confirmation = (data.get('confirmation') or '').strip()
        password = data.get('password') or ''

        # Gate 2: literal typed confirmation — prevents CSRF-style one-click
        # damage and aligns with the UI's "type RESET to confirm" field.
        if confirmation != 'RESET':
            return jsonify({'error': 'confirmation_mismatch'}), 400

        # Gate 3: if auth is configured, verify the password again. If
        # auth is not configured we still accept the request — an install
        # with no password has already opted out of that protection layer.
        if is_auth_enabled():
            if not verify_credentials(get_username(), password):
                return jsonify({'error': 'wrong_password'}), 401

        db_path = Path(DATA_DIR) / 'ev_tracker.db'
        notify_path = Path(DATA_DIR) / 'notify.json'
        safety_backup = None
        try:
            # v3.0.111: fold the WAL in before disposing, so the safety
            # backup below is a complete database. Closing the last
            # connection normally checkpoints on its own, but the
            # background sync threads may still hold one — don't rely on
            # it for the one copy the user might need.
            _checkpoint_wal()

            # Dispose SQLAlchemy before touching the file — open fds keep
            # the old inode alive on POSIX, so the restarted process
            # would come up on the stale DB without this.
            try:
                db.session.close()
                db.engine.dispose()
            except Exception:
                pass

            # Last-resort safety backup so a panicked user can restore
            # manually from the filesystem. Not surfaced in the UI — this
            # really is supposed to be a wipe.
            if db_path.is_file():
                backup_dir = Path(DATA_DIR) / 'backups'
                backup_dir.mkdir(parents=True, exist_ok=True)
                ts = datetime.now().strftime('%Y%m%d-%H%M%S')
                safety_backup = backup_dir / f'ev_tracker-pre-factory-reset-{ts}.db'
                from services.db_guard import copy_live_db
                copy_live_db(db_path, safety_backup)
                db_path.unlink()
                _drop_wal_sidecars(db_path)
            if notify_path.is_file():
                notify_path.unlink()
        except Exception as e:
            logger.error(f"Factory reset: file wipe failed: {e}")
            return jsonify({'error': f'wipe_failed: {e}'}), 500

        logger.warning(
            f"FACTORY RESET triggered — DB wiped, safety backup at {safety_backup}. "
            "Restarting service."
        )

        # Restart via systemd in a short-delayed background thread so
        # this response flushes to the browser first. Same pattern as
        # /api/backup/import.
        # The belt-and-suspenders os._exit(0) that used to live here is
        # now a re-exec inside schedule_restart(): exiting only helps
        # where something outside restarts us, and left a plain
        # `docker run` user with a stopped container.
        from services.restart_service import schedule_restart
        schedule_restart(0.7, reason='factory reset')

        return jsonify({
            'ok': True,
            'safety_backup': str(safety_backup) if safety_backup else None,
        })

    @app.route('/api/update/install', methods=['POST'])
    def api_update_install():
        """Stage an update and trigger a graceful shutdown so the helper
        can swap files and restart the app.

        Safety gate: refuses while the vehicle is actively charging
        (latest VehicleSync.is_charging=True) unless the caller passes
        ``?force=1``. Restarting mid-charge interrupts the background
        sync loop for a few seconds and can miss the charge-end
        transition the app otherwise logs automatically.
        """
        from updater import check_for_update, apply_update, updates_by_image
        from models.database import VehicleSync

        # ── An update hold outranks everything below ────────────────
        # The two gates after this one can be waited out or forced: a
        # car stops charging, and someone in the container's shell may
        # spend their own writable layer. A hold is a standing decision
        # by whoever runs the machine, so there is no point telling the
        # user about a charging car first — the answer would not change.
        #
        # 🔑 It is refused HERE and not merely hidden in the page. The
        # container gate below carries the same note for the same
        # reason: a button missing from the UI is not a safety property,
        # and this gate exists precisely because somebody might press
        # the button.
        from services import update_hold
        sperre = update_hold.status()
        if sperre is not None:
            logger.info('update refused: %s', update_hold.describe())
            return jsonify({
                'error': 'update_held',
                'message': t('upd.hold_refused'),
                'hold': sperre,
            }), 409

        # ── Charging gate FIRST, for every kind of installation ──
        # This gate exists because an update interrupts the sync loop and
        # can miss the charge-end transition. Recreating a container does
        # that just as much as swapping files does, so the container path
        # must not skip it — putting the container branch above this line
        # quietly took the gate away from container users, which is
        # exactly the kind of regression a new feature is good at hiding.
        #
        # The query is deliberately NOT scoped to the picked vehicle: a
        # restart stops the sync loop for the whole fleet, so any car
        # currently charging is a reason to wait.
        #
        # One definition, asked from here and from the Watchtower
        # pre-update hook: services/charge_gate. It also bounds how old a
        # charging row may be — a charge END writes no row (is_charging is
        # not a tracked field), so the newest row can keep saying
        # "charging" long after the cable came out. That is an annoyance
        # next to a button with a force option, and a silent permanent
        # block in front of an automatic updater.
        force = request.args.get('force') in ('1', 'true', 'yes')
        if not force:
            from services.charge_gate import charge_state, record
            lade = charge_state()
            record(lade, 'update-endpoint')
            if lade['charging']:
                return jsonify({
                    'error': 'vehicle_charging',
                    'message': (
                        'Das Fahrzeug lädt gerade — Update abgebrochen. '
                        'Nach Ende des Ladevorgangs erneut versuchen '
                        'oder mit „Trotzdem installieren" erzwingen.'
                    ),
                    'reason': lade['reason'],
                    'last_sync_at': (lade['row_at'].isoformat()
                                     if lade['row_at'] is not None else None),
                }), 409

        # ── A container updates by image ─────────────────────────────
        # Swapping files here would appear to work and be silently
        # discarded the next time the container is recreated — see
        # updater.updates_by_image for the measurement. Where a sibling
        # container is installed it can do the real thing: pull the new
        # image and recreate us. Where it is not, this is refused in the
        # route and not merely hidden in the page — a button that is only
        # missing from the UI is not a safety property.
        if updates_by_image():
            from services import container_update
            neue_version, _zip = check_for_update()
            if container_update.available():
                # Hand it to the sibling. We do NOT exit here: the
                # sibling recreates this container, and going away by
                # ourselves first would leave the user staring at a dead
                # port while the pull is still running.
                if container_update.request(neue_version or ''):
                    return jsonify({
                        'staged': True,
                        'by_helper': True,
                        'version': neue_version,
                        'message': t('upd.helper_started'),
                    })
                return jsonify({'error': 'helper_request_failed',
                                'message': t('upd.helper_failed_request')}), 500
            return jsonify({
                'error': 'updates_by_image',
                'image': Config.CONTAINER_IMAGE,
                'message': t('upd.container_refused'),
            }), 409

        new_version, zip_url = check_for_update()
        if not new_version or not zip_url:
            return jsonify({'error': 'no_update_available'}), 400

        # Pass force through so apply_update's own charging gate doesn't
        # second-guess the endpoint. The endpoint already decided it's
        # okay to proceed (either vehicle not charging, or user clicked
        # "Trotzdem installieren").
        ok = apply_update(zip_url, new_version, force=True)
        if not ok:
            return jsonify({'error': 'update_failed', 'version': new_version}), 500

        # How we go away depends on which path apply_update took, and the
        # two are NOT interchangeable.
        #
        # Inline swap (systemd, or a container): the files are already
        # replaced and nothing outside is waiting for us, so we restart
        # ourselves. schedule_restart re-executes the process when there
        # is no systemd, which is what makes this work in a container
        # with no restart policy at all — plain os._exit(0) there would
        # stop the container and leave the user with no app.
        #
        # Detached helper (a native install without systemd): the helper
        # is waiting on OUR PID before it swaps anything. It has to see
        # us die, so here exiting IS the mechanism, and re-executing
        # would leave the helper waiting for a process that never ends.
        from updater import swaps_inline
        if swaps_inline():
            from services.restart_service import schedule_restart
            schedule_restart(1.5, reason=f'update to {new_version}')
        else:
            import threading
            def _shutdown():
                import time as _t
                _t.sleep(1.5)
                os._exit(0)
            threading.Thread(target=_shutdown, daemon=True).start()

        return jsonify({
            'staged': True,
            'version': new_version,
            'message': 'Update wird installiert. Die App startet in wenigen Sekunden neu.',
        })

    def _trip_rows_with_gaps(trips, vehicle_id):
        """The driving log rows, newest first: every trip plus a quiet grey line for each
        stretch in which the source could not be read (``services.poll_gaps``).
        A gap older than the oldest trip on the page is left out. Never raises."""
        rows = [{'gap': None, 'trip': tr} for tr in trips]
        try:
            from services import poll_gaps
            from models.database import Vehicle as _V
            key = lambda t: t['from'].get('departed_at') or t['to'].get('arrived_at') or ''
            if not trips:
                return rows
            oldest = min(key(t) for t in trips)
            ha_ids = [v.id for v in _V.query.filter_by(is_archived=False, api_brand='homeassistant')]
            shown = None if vehicle_id is None else {vehicle_id}
            parts = []
            for g in poll_gaps.gaps(shown, ha_ids):
                d = poll_gaps.describe(g)
                if d['sort'] >= oldest:
                    parts.append({'gap': d, 'trip': None})
            if parts:
                rows = rows + parts
                rows.sort(key=lambda r: r['gap']['sort'] if r['gap'] else key(r['trip']),
                          reverse=True)
        except Exception as e:                      # a hint must never break the page
            logger.warning(f"trips_page: gap lines skipped: {e}")
        return rows

    # ── TRIPS / FAHRTENBUCH ────────────────────────────────────
    @app.route('/trips')
    def trips_page():
        from services.trips_service import (
            get_trips, get_parking_events, get_trip_summary, _load_locations,
            is_brand_supports_location,
        )

        # v2.28.31: the /trips page used to kick off a background
        # ``get_status(force=True)`` when the last GPS sync was > 2 h
        # old. That worked out to 5+ car-wakeup events per day on
        # one reference install alone (user opens Fahrtenbuch repeatedly from the
        # phone, each visit >2 h after the previous GPS fix in the
        # morning), draining the 12 V aux battery for no real benefit
        # — Fahrtenbuch is a history view, not a live view. Removed:
        # fresh data arrives naturally through the background sync
        # loop (smart mode wakes the car at most once per
        # ``smart_force_max_hours`` window), and the "Jetzt
        # synchronisieren" button remains for on-demand pulls.

        # v2.29 fleet picker
        _picker = _active_vehicle_id()
        _vid = _picker if isinstance(_picker, int) else None
        # v3.0.300: the list renders in steps (a phone page of 200 trips was
        # 13 000 px tall); "show more" asks for the next step (?n=).
        trips_all = get_trips(limit=200, vehicle_id=_vid)
        _step = 40
        try:
            _n = int(request.args.get('n', _step))
        except (TypeError, ValueError):
            _n = _step
        _n = max(_step, min(_n, 200))
        trips = trips_all[:_n]
        events = get_parking_events(limit=200, vehicle_id=_vid)
        summary = get_trip_summary(vehicle_id=_vid)
        locations = _load_locations()
        trip_rows = _trip_rows_with_gaps(trips, _vid)
        # What every trip used and cost, and the day they add up to.
        _days, _in, _on = {}, {}, {}
        try:
            from services import trip_cost
            _days = trip_cost.for_trips(trips_all, _vid)
            trip_rows = trip_cost.rows_by_day(trip_rows, _days)
            for _t in trips_all:
                _text = trip_cost.text_of(_t)
                _in[_t['to'].get('id')] = _on[_t['from'].get('id')] = _text
        except Exception as e:                      # the log itself comes first
            logger.warning(f"trips_page: cost of the trips skipped: {e}")

        # Freshness info for the UI
        # Both of these describe ONE car. Unfiltered, the trips page
        # showed the first vehicle's brand buttons and the first
        # vehicle's GPS freshness while the picker said something else.
        _brand_tp, _c_tp, _vid_tp, _v_tp = _active_vehicle_api()
        _gps_q = VehicleSync.query.filter(VehicleSync.location_lat.isnot(None))
        if _vid_tp is not None:
            _gps_q = _gps_q.filter(VehicleSync.vehicle_id == _vid_tp)
        last_with_gps = _gps_q.order_by(VehicleSync.timestamp.desc()).first()
        gps_freshness = None
        if last_with_gps:
            gps_freshness = {
                'timestamp': last_with_gps.timestamp.isoformat(),
                'minutes_ago': max(0, int((datetime.now() - last_with_gps.timestamp).total_seconds() / 60)),
            }

        _pos_age = None
        try:
            from services.trips_service import position_age_minutes
            _last_any = VehicleSync.query
            if _vid_tp is not None:
                _last_any = _last_any.filter(VehicleSync.vehicle_id == _vid_tp)
            _pos_age = position_age_minutes(
                _last_any.order_by(VehicleSync.timestamp.desc()).first())
        except Exception as e:
            logger.warning(f"trips_page position age failed: {e}")

        from services.start_guide import connected as _car_connected
        return render_template('trips.html',
                               gps_freshness=gps_freshness,
                               position_age_min=_pos_age,
                               vehicle_brand=_brand_tp,
                               car_connected=_car_connected(_v_tp),
                               trips=trips, trip_rows=trip_rows,
                               trip_use_at=next((d['at'] for d in _days.values()), None),
                               trips_total=len(trips_all), trips_shown=len(trips),
                               trips_next=min(len(trips) + _step, 200), events=[
                                   {'id': e.id, 'arrived_at': e.arrived_at.isoformat(),
                                    'departed_at': e.departed_at.isoformat() if e.departed_at else None,
                                    'lat': e.lat, 'lon': e.lon, 'label': e.label,
                                    'name': e.favorite_name, 'address': e.address,
                                    'odo_in': e.odometer_arrived, 'odo_out': e.odometer_departed,
                                    'soc_in': e.soc_arrived, 'soc_out': e.soc_departed,
                                    'trip_in': _in.get(e.id), 'trip_out': _on.get(e.id)}
                                   for e in events
                                   if e.label != 'unknown'
                               ], summary=summary, locations=locations)

    @app.route('/api/trips/export.csv')
    def trips_export_csv():
        from services.trips_service import get_trips
        import csv, io as _io
        trips = get_trips(vehicle_id=_picked_int())   # v3.0.280: picked car
        out = _io.StringIO()
        writer = csv.writer(out, delimiter=';')
        # v3.0.155: column names in the page's language, distance in the
        # chosen unit (the charges CSV below stays km — it is the lossless
        # backup/import format)
        # 🔴 not t(): the loop below names its trips ``t``, which makes ``t``
        # local to this whole function
        from services.i18n import t as _tr
        from services.charge_sheet import mask_formula as _mask_formula
        writer.writerow([_tr('trips.col_when'), _tr('trips.col_from'), _tr('trips.col_to'),
                         _units.dist_label(), 'SoC %',
                         _tr('trips.col_duration_min'), _tr('trips.col_seen_between'),
                         'kWh', f"{_tr('trips.col_cost')} ({_units.cur_code()})"])
        try:
            from services import trip_cost
            trip_cost.for_trips(trips, _picked_int())
        except Exception as e:
            logger.warning(f"trips csv: cost of the trips skipped: {e}")
        for t in trips:
            _use = t.get('use') or {}
            from_label = (t['from'].get('address')
                          or t['from'].get('name')
                          or t['from'].get('label') or '')
            to_label = (t['to'].get('address')
                        or t['to'].get('name')
                        or t['to'].get('label') or '')
            # v3.0.238: a place estimated from the route says so.
            if t['from'].get('estimated') and from_label:
                from_label = '≈ ' + from_label
            if t['to'].get('estimated') and to_label:
                to_label = '≈ ' + to_label
            # Place names can come from outside (a geocoder, Leapmotor
            # Mate's export): a cell a spreadsheet would run as a formula
            # gets the usual apostrophe.
            writer.writerow([
                (t['from']['departed_at'] or '')[:10],
                _mask_formula(from_label), _mask_formula(to_label),
                _units.dist(t['km'], mi_nd=1) or '', t['soc_used'] or '',
                t.get('drive_min') or '',
                (' – '.join(x[:16].replace('T', ' ') for x in t['seen_between'])
                 if t.get('duration_unknown') else ''),
                _use.get('kwh', ''), _use.get('eur', '') if _use.get('money') else '',
            ])
        from flask import Response
        return Response(out.getvalue(), mimetype='text/csv',
                        headers={'Content-Disposition': 'attachment;filename=fahrtenbuch.csv'})

    @app.route('/api/trips/export.gpx')
    def trips_export_gpx():
        from services.trips_service import get_parking_events
        events = [e for e in reversed(get_parking_events(vehicle_id=_picked_int()))
                  if e.label != 'unknown']  # chronological, drop sentinel 0,0
        from flask import Response
        from xml.sax.saxutils import escape
        out = ['<?xml version="1.0" encoding="UTF-8"?>']
        out.append('<gpx version="1.1" creator="EV Charge Tracker" xmlns="http://www.topografix.com/GPX/1/1">')
        for e in events:
            name = escape(e.favorite_name or e.label or 'Park')
            time = e.arrived_at.strftime('%Y-%m-%dT%H:%M:%SZ')
            out.append(f'  <wpt lat="{e.lat:.6f}" lon="{e.lon:.6f}">')
            out.append(f'    <name>{name}</name>')
            out.append(f'    <time>{time}</time>')
            out.append('  </wpt>')
        # Track connecting consecutive events
        out.append('  <trk><name>Fahrtenbuch</name><trkseg>')
        for e in events:
            time = e.arrived_at.strftime('%Y-%m-%dT%H:%M:%SZ')
            out.append(f'    <trkpt lat="{e.lat:.6f}" lon="{e.lon:.6f}"><time>{time}</time></trkpt>')
        out.append('  </trkseg></trk>')
        out.append('</gpx>')
        return Response('\n'.join(out), mimetype='application/gpx+xml',
                        headers={'Content-Disposition': 'attachment;filename=fahrtenbuch.gpx'})

    @app.route('/api/parking_event/<int:event_id>', methods=['GET', 'POST'])
    def api_parking_event(event_id):
        """Read or update a parking event.

        Every column that represents user-facing trip data is editable:
        label, favorite_name, address, coordinates, arrival/departure
        timestamps, odometer and SoC at arrival/departure. Trip km, SoC
        delta and regen-kWh are re-derived from these on the next page
        render — no stored override.

        Old entries (>7 days) require an explicit ``confirm_old`` flag
        in the POST body so a casual click can't silently rewrite a
        week's worth of history.
        """
        from models.database import ParkingEvent
        evt = db.get_or_404(ParkingEvent, event_id)

        def _iso(dt):
            return dt.isoformat() if dt else None

        if request.method == 'GET':
            return jsonify({
                'id': evt.id,
                'label': evt.label,
                'favorite_name': evt.favorite_name,
                'address': evt.address,
                'lat': evt.lat, 'lon': evt.lon,
                'arrived_at': _iso(evt.arrived_at),
                'departed_at': _iso(evt.departed_at),
                'odometer_arrived': evt.odometer_arrived,
                'odometer_departed': evt.odometer_departed,
                'soc_arrived': evt.soc_arrived,
                'soc_departed': evt.soc_departed,
                'age_days': (datetime.now() - evt.arrived_at).days if evt.arrived_at else None,
            })

        data = request.get_json() or {}
        age_days = (datetime.now() - evt.arrived_at).days if evt.arrived_at else 0
        if age_days > 7 and not data.get('confirm_old'):
            return jsonify({'error': 'old_entry_requires_confirm', 'age_days': age_days}), 409

        def _parse_dt(s):
            """Accept ``YYYY-MM-DDTHH:MM`` and full ISO with seconds."""
            if s is None:
                return None
            if s == '':
                return False  # sentinel for "clear"
            try:
                return datetime.fromisoformat(s.replace('Z', '+00:00').split('+')[0])
            except ValueError:
                return 'INVALID'

        def _parse_num(raw, kind='float'):
            if raw is None or raw == '':
                return None if raw == '' else '_skip_'
            try:
                return float(raw) if kind == 'float' else int(raw)
            except (TypeError, ValueError):
                return 'INVALID'

        new_label = data.get('label')
        if new_label is not None:
            if new_label in ('home', 'work', 'favorite', 'other', ''):
                evt.label = new_label or 'other'
            else:
                return jsonify({'error': 'invalid_label'}), 400
        if 'favorite_name' in data:
            name = (data.get('favorite_name') or '').strip()
            evt.favorite_name = name[:120] if name else None
        if 'address' in data:
            addr = (data.get('address') or '').strip()
            evt.address = addr if addr else None
        if 'lat' in data and data['lat'] not in (None, ''):
            try:
                evt.lat = float(data['lat'])
            except (TypeError, ValueError):
                return jsonify({'error': 'invalid_lat'}), 400
        if 'lon' in data and data['lon'] not in (None, ''):
            try:
                evt.lon = float(data['lon'])
            except (TypeError, ValueError):
                return jsonify({'error': 'invalid_lon'}), 400

        # Times — HTML datetime-local sends "YYYY-MM-DDTHH:MM". Empty
        # string clears the column (only meaningful for departed_at).
        for col in ('arrived_at', 'departed_at'):
            if col in data:
                parsed = _parse_dt(data[col])
                if parsed == 'INVALID':
                    return jsonify({'error': f'invalid_{col}'}), 400
                if parsed is False:
                    # clear only allowed for departed_at
                    if col == 'arrived_at':
                        return jsonify({'error': 'arrived_at_required'}), 400
                    setattr(evt, col, None)
                elif parsed is not None:
                    setattr(evt, col, parsed)

        for col, kind in (('odometer_arrived', 'int'), ('odometer_departed', 'int'),
                          ('soc_arrived', 'int'), ('soc_departed', 'int')):
            if col in data:
                parsed = _parse_num(data[col], kind=kind)
                if parsed == 'INVALID':
                    return jsonify({'error': f'invalid_{col}'}), 400
                if parsed == '_skip_':
                    # key sent but missing — leave alone
                    continue
                setattr(evt, col, parsed)  # None clears, number sets

        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            return jsonify({'error': str(e)}), 500
        return jsonify({
            'ok': True,
            'id': evt.id,
            'label': evt.label,
            'favorite_name': evt.favorite_name,
            'address': evt.address,
            'lat': evt.lat, 'lon': evt.lon,
            'arrived_at': _iso(evt.arrived_at),
            'departed_at': _iso(evt.departed_at),
        })

    @app.route('/api/trips/sdk_create_pes', methods=['POST'])
    def api_trip_sdk_create_pes():
        """Materialise ParkingEvents for an SDK-only fallback trip so the
        user can edit it via the standard ParkingEvent editor.

        Required body fields::

            sdk_trip_id : int   — VehicleTrip row id
            from_id     : int|null
            to_id       : int|null

        For each side that is null on the request, a single-instant PE is
        created whose ``arrived_at``/``departed_at`` anchor on the SDK
        trip's start/end timestamps. The trip then has real PE backing
        and ``trips_service.get_trips`` picks it up as a polled-pair
        trip on the next render. Sides whose id is already populated are
        returned verbatim — caller is expected to also POST the actual
        label/address/coordinates to the standard PE endpoint after this.
        """
        from models.database import ParkingEvent, VehicleTrip
        data = request.get_json() or {}
        sdk_trip_id = data.get('sdk_trip_id')
        if not sdk_trip_id:
            return jsonify({'error': 'sdk_trip_id_required'}), 400
        row = db.session.get(VehicleTrip, sdk_trip_id)
        if row is None:
            return jsonify({'error': 'sdk_trip_not_found'}), 404
        if not row.start_time:
            return jsonify({'error': 'sdk_trip_missing_start_time'}), 400

        total_min = (row.drive_minutes or 0) + (row.idle_minutes or 0)
        end_time = (row.start_time + timedelta(minutes=total_min)
                    if total_min > 0 else row.start_time)

        out_from_id = data.get('from_id')
        out_to_id = data.get('to_id')

        if out_from_id in (None, '', 'None'):
            from_pe = ParkingEvent(
                vehicle_id=row.vehicle_id,
                arrived_at=row.start_time,
                departed_at=row.start_time,
                label='other',
            )
            db.session.add(from_pe)
            db.session.flush()
            out_from_id = from_pe.id

        if out_to_id in (None, '', 'None'):
            to_pe = ParkingEvent(
                vehicle_id=row.vehicle_id,
                arrived_at=end_time,
                departed_at=None,
                label='other',
            )
            db.session.add(to_pe)
            db.session.flush()
            out_to_id = to_pe.id

        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            return jsonify({'error': str(e)}), 500
        return jsonify({'ok': True, 'from_id': out_from_id, 'to_id': out_to_id})

    @app.route('/api/trips/<int:from_id>/<int:to_id>/split_data', methods=['GET'])
    def api_trip_split_data(from_id, to_id):
        """Return everything the trip-split modal needs.

        Validates that ``from_id`` and ``to_id`` are real ParkingEvents
        belonging to the same vehicle with a valid trip window
        (``from.departed_at < to.arrived_at``), then returns the syncs
        inside that window plus a list of detected stationary
        "candidate stops" (the same heuristic the user-facing UX is
        about to ask them to pick from)."""
        from models.database import ParkingEvent, VehicleSync
        from services.trips_service import (
            _classify_location, _haversine_m, _load_locations,
        )

        ev_from = db.get_or_404(ParkingEvent, from_id)
        ev_to = db.get_or_404(ParkingEvent, to_id)
        if ev_from.vehicle_id != ev_to.vehicle_id:
            return jsonify({'error': 'vehicle_mismatch'}), 400
        if not ev_from.departed_at or not ev_to.arrived_at:
            return jsonify({'error': 'incomplete_trip'}), 400
        if ev_from.departed_at > ev_to.arrived_at:
            return jsonify({'error': 'invalid_trip_window'}), 400
        # v3.0.40: a non-trivially-splittable trip needs at least ~5 s
        # of window so the inserted stop has somewhere strictly inside
        # both endpoints to live. Zero-duration legacy trips (departed
        # and arrived on the exact same sync) get a clean 422 with the
        # actual endpoint timestamps so the UI can explain what's
        # wrong instead of dropping the user into a broken modal.
        trip_seconds = (ev_to.arrived_at - ev_from.departed_at).total_seconds()
        if trip_seconds < 5:
            return jsonify({
                'error': 'trip_too_short',
                'trip_seconds': trip_seconds,
                'from_departed_at': ev_from.departed_at.isoformat(),
                'to_arrived_at': ev_to.arrived_at.isoformat(),
                'from_lat': ev_from.lat,
                'from_lon': ev_from.lon,
                'to_lat': ev_to.lat,
                'to_lon': ev_to.lon,
            }), 422

        syncs_q = (VehicleSync.query
                   .filter(VehicleSync.vehicle_id == ev_from.vehicle_id)
                   .filter(VehicleSync.timestamp > ev_from.departed_at)
                   .filter(VehicleSync.timestamp < ev_to.arrived_at)
                   .filter(VehicleSync.location_lat.isnot(None))
                   .filter(VehicleSync.location_lon.isnot(None))
                   .order_by(VehicleSync.timestamp.asc()))
        syncs = syncs_q.all()

        # Stationary candidate detection: walk the syncs, group runs of
        # consecutive rows whose location stays within ~150 m of the
        # cluster's anchor. Any cluster spanning ≥ 5 min becomes a
        # candidate stop. 150 m is generous on purpose — GPS drift on
        # parked Korean cars is wider than the 100 m used elsewhere in
        # the codebase, and a stop is only interesting if it's already
        # the user's intent (intentional 5 min+ wait, not a red light).
        STATIONARY_RADIUS_M = 150.0
        STATIONARY_MIN_MIN = 5
        candidates = []
        cluster = []  # list of (idx, sync)
        for i, s in enumerate(syncs):
            if not cluster:
                cluster.append((i, s))
                continue
            anchor = cluster[0][1]
            if _haversine_m(anchor.location_lat, anchor.location_lon,
                            s.location_lat, s.location_lon) <= STATIONARY_RADIUS_M:
                cluster.append((i, s))
            else:
                if len(cluster) >= 2:
                    dur = (cluster[-1][1].timestamp
                           - cluster[0][1].timestamp).total_seconds() / 60
                    if dur >= STATIONARY_MIN_MIN:
                        candidates.append(cluster)
                cluster = [(i, s)]
        if len(cluster) >= 2:
            dur = (cluster[-1][1].timestamp
                   - cluster[0][1].timestamp).total_seconds() / 60
            if dur >= STATIONARY_MIN_MIN:
                candidates.append(cluster)

        cand_out = []
        locs = _load_locations()
        for grp in candidates:
            first = grp[0][1]
            last = grp[-1][1]
            # Cluster centroid (mean lat/lon) for a stable label point.
            mean_lat = sum(s.location_lat for _, s in grp) / len(grp)
            mean_lon = sum(s.location_lon for _, s in grp) / len(grp)
            lbl, fav = _classify_location(mean_lat, mean_lon, locs)
            cand_out.append({
                'arrived_at': first.timestamp.isoformat(),
                'departed_at': last.timestamp.isoformat(),
                'lat': round(mean_lat, 6),
                'lon': round(mean_lon, 6),
                'duration_min': int((last.timestamp - first.timestamp).total_seconds() / 60),
                'label_hint': lbl,
                'favorite_name': fav,
                'odometer_arrived': first.odometer_km,
                'odometer_departed': last.odometer_km,
                'soc_arrived': first.soc_percent,
                'soc_departed': last.soc_percent,
            })

        return jsonify({
            'from': {
                'id': ev_from.id, 'lat': ev_from.lat, 'lon': ev_from.lon,
                'departed_at': ev_from.departed_at.isoformat(),
                'label': ev_from.label, 'name': ev_from.favorite_name,
            },
            'to': {
                'id': ev_to.id, 'lat': ev_to.lat, 'lon': ev_to.lon,
                'arrived_at': ev_to.arrived_at.isoformat(),
                'label': ev_to.label, 'name': ev_to.favorite_name,
            },
            'syncs': [{
                'timestamp': s.timestamp.isoformat(),
                'lat': s.location_lat, 'lon': s.location_lon,
                'odometer': s.odometer_km, 'soc': s.soc_percent,
            } for s in syncs],
            'candidates': cand_out,
        })

    @app.route('/api/trips/<int:from_id>/<int:to_id>/split', methods=['POST'])
    def api_trip_split(from_id, to_id):
        """Insert one or more new ParkingEvents between two PEs,
        splitting the trip into N+1 segments.

        Body accepts EITHER the legacy single form
        ``{at_arrived, at_departed?, lat, lon}`` OR the multi form
        ``{stops: [{at_arrived, at_departed?, lat, lon}, …]}`` — the UI
        sends ``stops`` so the user can drop several pins in one go.

        v3.0.44: ``{force: true}`` (in either form) skips the strict
        trip-window check and auto-extends the parent PEs' timestamps
        backward / forward as needed to accommodate stops the user
        explicitly placed outside the current window. This is how
        zero-duration legacy trips get manually reconstructed."""
        from models.database import ParkingEvent, VehicleSync
        from services.trips_service import _classify_location

        ev_from = db.get_or_404(ParkingEvent, from_id)
        ev_to = db.get_or_404(ParkingEvent, to_id)
        if ev_from.vehicle_id != ev_to.vehicle_id:
            return jsonify({'error': 'vehicle_mismatch'}), 400
        if not ev_from.departed_at or not ev_to.arrived_at:
            return jsonify({'error': 'incomplete_trip'}), 400

        data = request.get_json() or {}
        force = bool(data.get('force'))
        raw_stops = data.get('stops')
        if not isinstance(raw_stops, list):
            raw_stops = [data]  # legacy single-stop form

        def _opt_num(raw, key, kind=int):
            v = raw.get(key)
            if v is None or v == '':
                return None
            try:
                return kind(v)
            except (TypeError, ValueError):
                return None

        parsed = []
        for raw in raw_stops:
            try:
                at_arr = datetime.fromisoformat(
                    raw['at_arrived'].replace('Z', '+00:00').split('+')[0])
                at_dep_raw = raw.get('at_departed') or raw['at_arrived']
                at_dep = datetime.fromisoformat(
                    at_dep_raw.replace('Z', '+00:00').split('+')[0])
                lat = float(raw['lat'])
                lon = float(raw['lon'])
            except (KeyError, ValueError, TypeError, AttributeError):
                return jsonify({'error': 'invalid_payload'}), 400
            if not force:
                if not (ev_from.departed_at < at_arr <= at_dep < ev_to.arrived_at):
                    return jsonify({'error': 'split_outside_window',
                                    'at_arrived': at_arr.isoformat()}), 400
            else:
                # Force-mode still requires arr<=dep on each stop — that's
                # a hard invariant. Window extension is handled below.
                if at_arr > at_dep:
                    return jsonify({'error': 'invalid_payload',
                                    'detail': 'at_arrived > at_departed'}), 400
            parsed.append({
                'at_arrived': at_arr, 'at_departed': at_dep,
                'lat': lat, 'lon': lon,
                # v3.0.45: optional user-provided overrides — when
                # given, they take precedence over sync-derived or
                # interpolated values. Lets the user enter the actual
                # km / SoC that the car had at the manually-placed
                # stop instead of trusting a heuristic.
                'odometer_arrived':   _opt_num(raw, 'odometer_arrived', int),
                'odometer_departed':  _opt_num(raw, 'odometer_departed', int),
                'soc_arrived':        _opt_num(raw, 'soc_arrived', int),
                'soc_departed':       _opt_num(raw, 'soc_departed', int),
            })

        parsed.sort(key=lambda s: s['at_arrived'])
        # Reject overlapping stops — keeps the trip-rendering invariant
        # (each PE pair must be chronologically clean).
        for a, b in zip(parsed, parsed[1:]):
            if a['at_departed'] >= b['at_arrived']:
                return jsonify({'error': 'stops_overlap'}), 400

        # Force-mode: auto-extend the parent PEs' timestamps so the
        # new stops have somewhere to live. Each side extends only as
        # far as needed plus a 60-second cushion so the strict
        # `<`/`>` ordering still holds for trip-rendering. Adjacent
        # trips are unaffected — we only touch the FROM PE's
        # ``departed_at`` and the TO PE's ``arrived_at``.
        if force and parsed:
            from datetime import timedelta as _td
            first_arr = parsed[0]['at_arrived']
            last_dep = parsed[-1]['at_departed']
            if first_arr <= ev_from.departed_at:
                ev_from.departed_at = first_arr - _td(seconds=60)
            if last_dep >= ev_to.arrived_at:
                ev_to.arrived_at = last_dep + _td(seconds=60)

        # Pull syncs from the (now possibly extended) window.
        in_range_syncs = (VehicleSync.query
                          .filter(VehicleSync.vehicle_id == ev_from.vehicle_id)
                          .filter(VehicleSync.timestamp >= ev_from.departed_at)
                          .filter(VehicleSync.timestamp <= ev_to.arrived_at)
                          .all())

        # 10 min: anything further out, the sync's km / SoC reading no
        # longer represents the wall-clock time the user picked — fall
        # back to time-fraction interpolation between the two parent
        # PEs instead. Without this, manual-mode splits ended up with
        # NULL odometer (no nearby sync) so the trips rendered with
        # blank km.
        _NEAREST_SYNC_MAX_SEC = 10 * 60

        def _nearest_sync(ts):
            if not in_range_syncs:
                return None
            best = min(in_range_syncs,
                       key=lambda r: abs((r.timestamp - ts).total_seconds()))
            if abs((best.timestamp - ts).total_seconds()) > _NEAREST_SYNC_MAX_SEC:
                return None
            return best

        # v3.0.45: time-fraction fallback. Linearly interpolates a
        # value between the two parent PEs based on where ``ts`` falls
        # in the trip window. Returns None if either endpoint value
        # is itself None or the window has no duration.
        _win_start = ev_from.departed_at
        _win_end = ev_to.arrived_at
        _win_sec = max(1.0, (_win_end - _win_start).total_seconds())

        def _interp(ts, from_val, to_val):
            if from_val is None or to_val is None:
                return None
            frac = (ts - _win_start).total_seconds() / _win_sec
            frac = max(0.0, min(1.0, frac))
            v = from_val + (to_val - from_val) * frac
            return round(v) if isinstance(from_val, int) and isinstance(to_val, int) else round(v, 2)

        new_ids = []
        try:
            for stop in parsed:
                s_arr = _nearest_sync(stop['at_arrived'])
                s_dep = (_nearest_sync(stop['at_departed'])
                         if stop['at_departed'] != stop['at_arrived']
                         else s_arr)
                lbl, fav = _classify_location(stop['lat'], stop['lon'])

                # Priority for each numeric field:
                #   1. explicit user-provided value
                #   2. sync row within 10 min of the chosen timestamp
                #   3. linear time-interpolation between the two
                #      parent PEs (preserves the total trip km even
                #      when polling was sparse around the picked time)
                def _resolve(user_val, sync, sync_attr, from_val, to_val, ts):
                    if user_val is not None:
                        return user_val
                    if sync is not None and getattr(sync, sync_attr) is not None:
                        return getattr(sync, sync_attr)
                    return _interp(ts, from_val, to_val)

                odo_arr = _resolve(stop['odometer_arrived'], s_arr, 'odometer_km',
                                   ev_from.odometer_departed, ev_to.odometer_arrived,
                                   stop['at_arrived'])
                odo_dep = _resolve(stop['odometer_departed'], s_dep, 'odometer_km',
                                   ev_from.odometer_departed, ev_to.odometer_arrived,
                                   stop['at_departed'])
                soc_arr = _resolve(stop['soc_arrived'], s_arr, 'soc_percent',
                                   ev_from.soc_departed, ev_to.soc_arrived,
                                   stop['at_arrived'])
                soc_dep = _resolve(stop['soc_departed'], s_dep, 'soc_percent',
                                   ev_from.soc_departed, ev_to.soc_arrived,
                                   stop['at_departed'])

                new_evt = ParkingEvent(
                    vehicle_id=ev_from.vehicle_id,
                    arrived_at=stop['at_arrived'],
                    departed_at=stop['at_departed'],
                    last_seen_at=s_dep.timestamp if s_dep else stop['at_departed'],
                    lat=stop['lat'], lon=stop['lon'],
                    label=lbl or 'other',
                    favorite_name=fav,
                    odometer_arrived=odo_arr,
                    odometer_departed=odo_dep,
                    soc_arrived=soc_arr,
                    soc_departed=soc_dep,
                )
                db.session.add(new_evt)
                db.session.flush()
                new_ids.append(new_evt.id)
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            return jsonify({'error': str(e)}), 500
        return jsonify({'ok': True, 'new_event_ids': new_ids})

    import threading as _thr_geo
    _geocoding = _thr_geo.Lock()

    @app.route('/api/trips/geocode_missing', methods=['POST'])
    def api_trips_geocode_missing():
        """Resolve addresses for parking events without one. With
        ``{"background": true}`` (the trips page) it answers at once and one
        worker at a time does the asking."""
        from services.trips_service import geocode_missing_events
        if (request.get_json(silent=True) or {}).get('background'):
            import threading as _thg

            def _work():
                try:
                    with app.app_context():
                        logger.info(f"trips: geocoded {geocode_missing_events(limit=200)} events")
                except Exception as e:
                    logger.warning(f"trips geocode failed: {e}")
                finally:
                    _geocoding.release()
            started = _geocoding.acquire(blocking=False)
            if started:
                _thg.Thread(target=_work, daemon=True, name='trip-addresses').start()
            return jsonify({'ok': True, 'started': started})
        try:
            n = geocode_missing_events(limit=100)
            return jsonify({'ok': True, 'filled': n})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/trips/parking_addresses', methods=['POST'])
    def api_trips_parking_addresses():
        """Cheap read for the trips page polling loop.

        Body: ``{ids: [int, ...]}``. Returns ``{addresses: {id: addr}}``
        with only the events that already have a non-null address.
        Does NOT trigger any geocoding work — the page asks for that
        once with /api/trips/geocode_missing. Caller polls every couple of seconds to patch
        "Resolving…" cells into actual addresses without a reload.
        """
        from models.database import ParkingEvent
        data = request.get_json(silent=True) or {}
        try:
            ids = [int(x) for x in (data.get('ids') or [])][:400]
        except (TypeError, ValueError):
            return jsonify({'error': 'invalid_ids'}), 400
        if not ids:
            return jsonify({'addresses': {}})
        rows = (db.session.query(ParkingEvent.id, ParkingEvent.address)
                .filter(ParkingEvent.id.in_(ids))
                .filter(ParkingEvent.address.isnot(None))
                .all())
        from services.geocode_service import place_parts
        return jsonify({'addresses': {r[0]: r[1] for r in rows},
                        'parts': {r[0]: place_parts(r[1]) for r in rows}})

    @app.route('/api/trips/backfill', methods=['POST'])
    def api_trips_backfill():
        """Replay all vehicle syncs through the parking-event hook.

        Body: {wipe: bool} — if true, deletes existing events first.
        """
        from services.trips_service import backfill_parking_events
        data = request.get_json(silent=True) or {}
        wipe = bool(data.get('wipe', False))
        try:
            summary = backfill_parking_events(wipe_existing=wipe)
            return jsonify({'ok': True, **summary})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/trips/repair_soc', methods=['POST'])
    def api_trips_repair_soc():
        """Realign every PE's ``soc_arrived`` / ``soc_departed`` with the
        VehicleSync-derived values the trip row already displays.

        Fixes the Kia/Hyundai "first post-drive sync carries pre-drive
        SoC" echo that leaves PE fields out of sync with the Fahrtenbuch
        delta. Safe to run multiple times; only writes when a stored
        value differs from the recomputed one."""
        from services.trips_service import repair_all_pe_soc
        try:
            return jsonify({'ok': True, **repair_all_pe_soc()})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/charges/skoda_backfill', methods=['POST'])
    def api_charges_skoda_backfill():
        """Pull charging-session history from MySkoda v3 and insert any
        sessions we don't already have as Charge rows with
        ``needs_review=True``. Dedup window: ±2 h on charge_hour for the
        same vehicle on the same date. No price info comes from MySkoda
        — the user fills it in afterwards."""
        data = request.get_json(silent=True) or {}
        try:
            days = int(data.get('days', 180))
        except (TypeError, ValueError):
            days = 180
        days = max(1, min(days, 365))

        from models.database import Vehicle
        from services.vehicle.skoda_charging_fetch import fetch_skoda_charging
        try:
            vid_override = data.get('vehicle_id')
            target_vid = int(vid_override) if vid_override is not None else None
        except (TypeError, ValueError):
            target_vid = None
        if target_vid is None:
            picker = _active_vehicle_id()
            if isinstance(picker, int):
                v = db.session.get(Vehicle, picker)
                if v is not None and (v.api_brand or '').lower() == 'skoda':
                    target_vid = picker
        if target_vid is None:
            v = (Vehicle.query
                 .filter(Vehicle.api_brand == 'skoda',
                         Vehicle.is_archived.is_(False))
                 .order_by(Vehicle.id.asc())
                 .first())
            if v is not None:
                target_vid = v.id
        if target_vid is None:
            return jsonify({'error': 'no_skoda_vehicle_configured'}), 400
        try:
            summary = fetch_skoda_charging(days=days, vehicle_id=target_vid)
            if summary.get('error'):
                return jsonify({'ok': False, **summary}), 502
            return jsonify({'ok': True, **summary})
        except Exception as e:
            logger.exception("skoda_charging_backfill failed")
            return jsonify({'error': str(e)}), 500

    @app.route('/api/trips/skoda_backfill', methods=['POST'])
    def api_trips_skoda_backfill():
        """Pull trip statistics from the MySkoda v3 API for the last N
        days and upsert them into VehicleTrip rows (source='myskoda').
        Server-side call only — no car wake-up."""
        data = request.get_json(silent=True) or {}
        try:
            days = int(data.get('days', 90))
        except (TypeError, ValueError):
            days = 90
        days = max(1, min(days, 365))

        # Pick a Skoda vehicle: the active picker takes precedence, then
        # the first non-archived Skoda in the fleet. Manual ?vehicle_id=
        # in the POST body wins above everything.
        from models.database import Vehicle
        from services.vehicle.skoda_trip_fetch import fetch_skoda_trips
        try:
            vid_override = data.get('vehicle_id')
            target_vid = int(vid_override) if vid_override is not None else None
        except (TypeError, ValueError):
            target_vid = None
        if target_vid is None:
            picker = _active_vehicle_id()
            if isinstance(picker, int):
                v = db.session.get(Vehicle, picker)
                if v is not None and (v.api_brand or '').lower() == 'skoda':
                    target_vid = picker
        if target_vid is None:
            v = (Vehicle.query
                 .filter(Vehicle.api_brand == 'skoda',
                         Vehicle.is_archived.is_(False))
                 .order_by(Vehicle.id.asc())
                 .first())
            if v is not None:
                target_vid = v.id
        if target_vid is None:
            return jsonify({'error': 'no_skoda_vehicle_configured'}), 400
        try:
            summary = fetch_skoda_trips(days=days, vehicle_id=target_vid)
            if summary.get('error'):
                return jsonify({'ok': False, **summary}), 502
            return jsonify({'ok': True, **summary})
        except Exception as e:
            logger.exception("skoda_backfill failed")
            return jsonify({'error': str(e)}), 500

    @app.route('/api/trips/sdk_backfill', methods=['POST'])
    def api_trips_sdk_backfill():
        """Pull per-trip data from the Kia/Hyundai server for the last N
        days and store them as VehicleTrip rows. Server-side call only
        (no car wake-up, no 12V drain); counts one per day against the
        200/vehicle daily API budget."""
        # The route read the legacy brand and then called backfill()
        # WITHOUT a vehicle id, so on a two-car fleet it walked the first
        # car's trips no matter which one was on screen. backfill() has
        # taken a vehicle_id since multi-vehicle support landed; nobody
        # passed it.
        brand, _c_bf, _vid_bf, _v_bf = _active_vehicle_api()
        if _v_bf is not None and _v_bf.is_archived:
            return jsonify({'error': 'archived', 'message': t('arch.no_fetch')}), 409
        if brand not in ('kia', 'hyundai'):
            return jsonify({'error': 'brand_not_supported',
                            'hint': 'SDK trip log only for Kia/Hyundai'}), 400

        data = request.get_json(silent=True) or {}
        try:
            days = int(data.get('days', 30))
        except (TypeError, ValueError):
            days = 30
        days = max(1, min(days, 90))  # cap at 90 days to avoid burning the quota

        from services.vehicle.trip_log_fetch import backfill
        try:
            summary = backfill(days=days, vehicle_id=_vid_bf)
            return jsonify({'ok': True, **summary})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/trips/sync_now', methods=['POST'])
    def api_trips_sync_now():
        """Trigger a force vehicle sync from the trips page.

        Same resolution as the dashboard: the picked car is the one that
        gets asked, and the one the row is stamped with.
        """
        brand, _creds_t, _vid_t, _v_t = _active_vehicle_api()
        if _v_t is not None and _v_t.is_archived:
            # v3.0.280: no vendor call for an archived car
            return jsonify({'error': 'archived', 'message': t('arch.no_fetch')}), 409
        if not brand:
            return jsonify({'error': 'no_brand'}), 400

        confirm_low_12v_t = (
            request.args.get('confirm_low_12v', '0') == '1'
            or request.form.get('confirm_low_12v', '0') == '1'
        )
        if not confirm_low_12v_t:
            from services.vehicle.sync_service import (
                is_12v_low, _latest_12v_percent, LOW_12V_THRESHOLD_PERCENT
            )
            if _vid_t and is_12v_low(_vid_t):
                return jsonify({
                    'error': 'low_12v',
                    'battery_12v': _latest_12v_percent(_vid_t),
                    'threshold': LOW_12V_THRESHOLD_PERCENT,
                    'message': 'low_12v_confirmation_required',
                }), 423

        # Rate limiter check (Kia EU 200/day), per vehicle.
        from services.vehicle.sync_service import counter_keys
        _cnt_date_key, _cnt_key = counter_keys(_vid_t)
        today_str = date.today().isoformat()
        counter_date = AppConfig.get(_cnt_date_key, '')
        if counter_date != today_str:
            AppConfig.set(_cnt_date_key, today_str)
            AppConfig.set(_cnt_key, '0')
        api_count = int(AppConfig.get(_cnt_key, '0'))
        if api_count >= 190:
            return jsonify({'error': f'rate_limit ({api_count}/200)'}), 429
        AppConfig.set(_cnt_key, str(api_count + 1))

        try:
            from services.vehicle import get_connector
            from services.vehicle.sync_service import log_sync_result
            import json as _json
            connector = get_connector(brand, _creds_t)
            from services import renault_charge_import as _rci
            _rci.prepare(connector, _vid_t, force=True)
            status = connector.get_status(force=True)
            _stamp_vid = _vid_t
            sync = _save_vehicle_sync(status, _get_battery_kwh(vehicle_id=_stamp_vid),
                                      raw_json=_json.dumps(status.raw_data, default=str),
                                      vehicle_id=_stamp_vid)
            log_sync_result(status, mode_label='force', source='manual')
            mate = None
            if getattr(connector, 'records_own_charges', False):
                # Leapmotor Mate: file its charges and trips now, and say
                # what was read (the trip log has no GPS for this brand).
                from services.leapmotor_mate_import import import_all
                mate = import_all(_stamp_vid, connector,
                                  _get_battery_kwh(vehicle_id=_stamp_vid),
                                  _get_charge_efficiency(vehicle_id=_stamp_vid))
            _rci.collect(connector, _stamp_vid, _get_battery_kwh(vehicle_id=_stamp_vid),
                         lambda: _get_charge_efficiency(vehicle_id=_stamp_vid))
            return jsonify({
                'ok': True,
                'brand': brand,
                'mate': mate,
                'has_location': sync.location_lat is not None,
                'lat': sync.location_lat,
                'lon': sync.location_lon,
                'soc': sync.soc_percent,
                'odometer': sync.odometer_km,
                'timestamp': sync.timestamp.isoformat() if sync.timestamp else None,
            })
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/locations/save', methods=['POST'])
    def api_locations_save():
        """Save home or work location from JSON {kind, lat, lon, label}."""
        data = request.get_json() or {}
        kind = data.get('kind')
        if kind not in ('home', 'work'):
            return jsonify({'error': 'invalid_kind'}), 400
        try:
            lat = float(data.get('lat'))
            lon = float(data.get('lon'))
        except (TypeError, ValueError):
            return jsonify({'error': 'invalid_coords'}), 400
        AppConfig.set(f'{kind}_lat', lat)
        AppConfig.set(f'{kind}_lon', lon)
        if data.get('label'):
            AppConfig.set(f'{kind}_label', data['label'])

        # Reclassify all events with the new locations
        from services.trips_service import reclassify_all_events
        n = reclassify_all_events()
        return jsonify({'ok': True, 'reclassified': n})

    @app.route('/api/locations/favorites', methods=['GET', 'POST', 'PUT', 'DELETE'])
    def api_locations_favorites():
        import json as _json
        favs_raw = AppConfig.get('favorite_locations', '[]')
        try:
            favs = _json.loads(favs_raw)
            if not isinstance(favs, list):
                favs = []
        except _json.JSONDecodeError:
            favs = []

        if request.method == 'GET':
            return jsonify({'favorites': favs})

        if request.method == 'POST':
            data = request.get_json() or {}
            try:
                fav = {'name': str(data.get('name', 'Favorit'))[:60],
                       'lat': float(data['lat']), 'lon': float(data['lon'])}
            except (TypeError, ValueError, KeyError):
                return jsonify({'error': 'invalid'}), 400
            favs.append(fav)
            AppConfig.set('favorite_locations', _json.dumps(favs))
            from services.trips_service import reclassify_all_events
            reclassify_all_events()
            return jsonify({'ok': True, 'favorites': favs})

        if request.method == 'PUT':
            # Update an existing favorite by index. Any of name/lat/lon
            # can be changed; missing keys keep the current value so the
            # UI can do name-only or coord-only patches.
            data = request.get_json() or {}
            try:
                idx = int(data.get('index'))
                fav = favs[idx]
            except (TypeError, ValueError, IndexError, KeyError):
                return jsonify({'error': 'invalid_index'}), 400
            if 'name' in data:
                fav['name'] = str(data['name'])[:60].strip() or fav.get('name', 'Favorit')
            if 'lat' in data:
                try:
                    fav['lat'] = float(data['lat'])
                except (TypeError, ValueError):
                    return jsonify({'error': 'invalid_lat'}), 400
            if 'lon' in data:
                try:
                    fav['lon'] = float(data['lon'])
                except (TypeError, ValueError):
                    return jsonify({'error': 'invalid_lon'}), 400
            favs[idx] = fav
            AppConfig.set('favorite_locations', _json.dumps(favs))
            from services.trips_service import reclassify_all_events
            reclassify_all_events()
            return jsonify({'ok': True, 'favorites': favs})

        if request.method == 'DELETE':
            data = request.get_json() or {}
            idx = data.get('index')
            try:
                favs.pop(int(idx))
            except (TypeError, ValueError, IndexError):
                return jsonify({'error': 'invalid_index'}), 400
            AppConfig.set('favorite_locations', _json.dumps(favs))
            from services.trips_service import reclassify_all_events
            reclassify_all_events()
            return jsonify({'ok': True, 'favorites': favs})

    @app.route('/api/locations/reverse', methods=['POST'])
    def api_locations_reverse():
        try:
            lat = float(request.args.get('lat'))
            lon = float(request.args.get('lon'))
        except (TypeError, ValueError):
            return jsonify({'error': 'invalid_coords'}), 400
        from services.geocode_service import reverse
        from services.i18n import get_language as _gl
        addr = reverse(lat, lon, language=_gl())
        return jsonify({'address': addr})

    @app.route('/api/locations/operator', methods=['POST'])
    def api_locations_operator():
        """Suggest the charging operator (CPO) at a coordinate for the charge
        form: own earlier charges first, then open charging-station data
        (registers, OpenStreetMap, Open Charge Map with a key) — asked per
        coarse 0.25° tile, never for this position. POST because of that
        question and the station data it keeps; the charge is not touched;
        returns ``{operator: null}`` when nothing is close enough, so the form
        can call it unconditionally and degrade silently."""
        try:
            lat = float(request.args.get('lat'))
            lon = float(request.args.get('lon'))
        except (TypeError, ValueError):
            return jsonify({'error': 'invalid_coords'}), 400
        kind = request.args.get('kind') if request.args.get('kind') in ('AC', 'DC') else None
        from services import operator_detect
        try:
            hit = operator_detect.detect(lat, lon, None, kind, fetch='sync')
        except Exception as e:
            logger.warning(f"operator lookup failed: {type(e).__name__}")
            hit = None
        if not hit or not hit.get('operator'):
            return jsonify({'operator': None})
        return jsonify({'operator': hit['operator'], 'title': hit.get('station_name'),
                        'distance_m': hit.get('distance_m'), 'power_kw': hit.get('power_kw'),
                        'source': hit.get('source'), 'confidence': hit.get('confidence'),
                        'station_kind': hit.get('station_kind')})

    @app.route('/api/vehicles/spec_search')
    def api_vehicles_spec_search():
        """Suggest battery kWh + AC/DC charge power for the vehicle form from
        the bundled open-ev-data spec table. Offline, read-only; an empty
        ``q`` or missing bundle yields ``{results: []}`` so the form can call
        it freely and just skip the datalist when nothing matches."""
        q = request.args.get('q', '')
        from services.vehicle.ev_specs_service import search, dataset_meta
        try:
            results = search(q)
        except Exception as e:
            logger.warning(f"EV spec search failed: {e}")
            results = []
        return jsonify({'results': results, 'source': dataset_meta()})

    # ── LOG VIEWER ─────────────────────────────────────────────
    @app.route('/logs')
    def logs_page():
        req_log_enabled = AppConfig.get('log_show_requests', 'false') == 'true'
        # v3.0.280: the log follows the picked car. An archived car has no
        # live log — the page says so and lists its last stored readings
        # instead of streaming the active car's lines under its name.
        scope_all = request.args.get('scope') == 'all'
        _p = _active_vehicle_id()
        log_archive = None if scope_all else _archive_info_cached(_p)
        last_syncs = []
        if log_archive:
            from models.database import VehicleSync as _VSl
            from services.vehicle.base import plausible_percent as _pp
            for r in (_VSl.query.filter(_VSl.vehicle_id == _p)
                      .order_by(_VSl.timestamp.desc()).limit(10).all()):
                last_syncs.append({
                    'day': r.timestamp.strftime('%d.%m.%Y'),
                    'time': r.timestamp.strftime('%H:%M'),
                    'soc': r.soc_percent,
                    'range_km': r.estimated_range_km,
                    'odometer_km': r.odometer_km,
                    'v12': _pp(r.battery_12v_percent),
                    'charging': bool(r.is_charging),
                })
        return render_template('logs.html', req_log_enabled=req_log_enabled,
                               log_archive=log_archive, last_syncs=last_syncs,
                               log_scope_all=scope_all)

    @app.route('/api/logs')
    def api_logs():
        from services.log_service import get_entries
        try:
            after = int(request.args.get('after', '0'))
        except (TypeError, ValueError):
            after = 0
        level = request.args.get('level') or None
        include_req = request.args.get('include_requests', '1') != '0'
        try:
            limit = int(request.args.get('limit', '500'))
        except (TypeError, ValueError):
            limit = 500
        # v3.0.280: one car picked → lines about another car are left out;
        # an archived car → only its own lines (it has no live ones).
        _vid_l, _only = None, False
        archived = None
        if request.args.get('scope') != 'all':
            _p = _active_vehicle_id()
            if isinstance(_p, int):
                _vid_l = _p
                archived = _archive_info_cached(_p)
                _only = archived is not None
        entries = get_entries(after_id=after, level=level,
                              include_requests=include_req, limit=limit,
                              vehicle_id=_vid_l, only_vehicle=_only)
        return jsonify({'entries': entries, 'archived': archived})

    @app.route('/api/logs/clear', methods=['POST'])
    def api_logs_clear():
        from services.log_service import clear
        clear()
        return jsonify({'ok': True})

    @app.route('/api/logs/requests', methods=['POST'])
    def api_logs_requests():
        """Toggle werkzeug HTTP access logging on/off."""
        from services.log_service import set_request_logging
        data = request.get_json(silent=True) or {}
        enabled = bool(data.get('enabled', False))
        set_request_logging(enabled)
        AppConfig.set('log_show_requests', 'true' if enabled else 'false')
        return jsonify({'ok': True, 'enabled': enabled})

    # ── MAINTENANCE / WARTUNG ──────────────────────────────────
    @app.route('/maintenance', methods=['GET', 'POST'])
    def maintenance_page():
        from services.maintenance_service import (
            list_entries, get_due_items, get_summary, add_entry, DEFAULT_INTERVALS,
        )

        # v2.29 picker: filter list/summary/due by active vehicle.
        _picker = _active_vehicle_id()
        _vid = _picker if isinstance(_picker, int) else None

        if request.method == 'POST':
            try:
                date_str = request.form.get('date')
                # Stamp the new entry with the picker's vehicle (or
                # the form-submitted one if "Alle" was active and
                # the user explicitly chose a target vehicle there).
                form_vid = _int(request.form.get('vehicle_id'))
                stamp_vid = form_vid if form_vid else _vid
                if stamp_vid is None:
                    from models.database import Vehicle
                    _v = (Vehicle.query.filter_by(is_archived=False)
                          .order_by(Vehicle.id.asc()).first()
                          or Vehicle.query.order_by(Vehicle.id.asc()).first())
                    stamp_vid = _v.id if _v else None
                add_entry(
                    date_=datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else date.today(),
                    item_type=request.form.get('item_type', 'other'),
                    title=request.form.get('title', '').strip() or None,
                    odometer_km=_units.km_input(request.form.get('odometer_km'), request.form.get('odometer_km__km')),
                    cost_eur=_float(request.form.get('cost_eur')),
                    notes=request.form.get('notes', '').strip() or None,
                    next_due_km=_units.km_input(request.form.get('next_due_km'), request.form.get('next_due_km__km')),
                    next_due_date=(datetime.strptime(request.form.get('next_due_date'), '%Y-%m-%d').date()
                                    if request.form.get('next_due_date') else None),
                    vehicle_id=stamp_vid,
                )
                flash(t('flash.maintenance_saved'), 'success')
            except Exception as e:
                flash(t('flash.error', error=_fe.describe(e, context='generic')), 'danger')
            return redirect(url_for('maintenance_page'))

        # Determine current odometer (latest charge or vehicle sync) —
        # scoped to the picker so a multi-car install shows the right
        # mileage per vehicle.
        cq = Charge.query.filter(Charge.odometer.isnot(None))
        if _vid is not None:
            cq = cq.filter_by(vehicle_id=_vid)
        last_charge = cq.order_by(Charge.date.desc()).first()
        current_odo = last_charge.odometer if last_charge else None
        sq = VehicleSync.query.filter(VehicleSync.odometer_km.isnot(None))
        if _vid is not None:
            sq = sq.filter_by(vehicle_id=_vid)
        last_sync = sq.order_by(VehicleSync.timestamp.desc()).first()
        if last_sync and (current_odo is None or (last_sync.odometer_km or 0) > current_odo):
            current_odo = last_sync.odometer_km

        return render_template('maintenance.html',
                               **_extras_context(only_service=True),
                               entries=list_entries(vehicle_id=_vid),
                               due_items=get_due_items(vehicle_id=_vid),
                               summary=get_summary(vehicle_id=_vid),
                               current_odo=current_odo,
                               today=date.today().isoformat(),
                               default_intervals=DEFAULT_INTERVALS)

    @app.route('/maintenance/edit/<int:entry_id>', methods=['POST'])
    def maintenance_edit(entry_id):
        """v3.0.26: in-place edit endpoint for the maintenance modal.
        Same field shape as the /maintenance create POST; only updates
        the targeted entry instead of inserting a new one."""
        from services.maintenance_service import update_entry
        try:
            date_str = request.form.get('date')
            next_date_str = request.form.get('next_due_date')
            updated = update_entry(
                entry_id,
                date=datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else None,
                item_type=request.form.get('item_type', 'other'),
                title=request.form.get('title', '').strip() or None,
                odometer_km=_units.km_input(request.form.get('odometer_km'), request.form.get('odometer_km__km')),
                cost_eur=_float(request.form.get('cost_eur')),
                notes=request.form.get('notes', '').strip() or None,
                next_due_km=_units.km_input(request.form.get('next_due_km'), request.form.get('next_due_km__km')),
                next_due_date=(datetime.strptime(next_date_str, '%Y-%m-%d').date()
                               if next_date_str else None),
            )
            if updated is not None:
                flash(t('flash.entry_updated'), 'success')
        except Exception as e:
            flash(t('flash.error', error=_fe.describe(e, context='generic')), 'danger')
        return redirect(url_for('maintenance_page'))

    @app.route('/api/maintenance/<int:entry_id>', methods=['GET'])
    def api_get_maintenance(entry_id):
        """Return a single MaintenanceEntry as JSON for the edit modal
        to populate from. The MaintenanceEntry model has no to_dict()
        helper, so the field shape is built here once."""
        from models.database import MaintenanceEntry
        e = db.get_or_404(MaintenanceEntry, entry_id)
        return jsonify({
            'id': e.id,
            'date': e.date.isoformat() if e.date else None,
            'item_type': e.item_type,
            'title': e.title,
            'odometer_km': e.odometer_km,
            'cost_eur': e.cost_eur,
            'notes': e.notes,
            'next_due_km': e.next_due_km,
            'next_due_date': e.next_due_date.isoformat() if e.next_due_date else None,
            'vehicle_id': e.vehicle_id,
        })

    @app.route('/maintenance/delete/<int:entry_id>', methods=['POST'])
    def maintenance_delete(entry_id):
        from services.maintenance_service import delete_entry
        if delete_entry(entry_id):
            flash(t('flash.maintenance_deleted'), 'warning')
        return redirect(url_for('maintenance_page'))

    # ── HIGHLIGHTS / RANGE / WEATHER ───────────────────────────
    @app.route('/api/highlights')
    def api_highlights():
        from services.highlights_service import get_highlights, get_charging_stations
        # v3.0.224: the car on screen only — an archived car's longest trip
        # or cheapest charge is not this car's highlight.
        _p = _active_vehicle_id()
        _vid = None if _p == 'all' else _p
        return jsonify({
            'highlights': get_highlights(vehicle_id=_vid),
            'stations': get_charging_stations(limit=10, vehicle_id=_vid),
        })

    @app.route('/api/range')
    def api_range():
        """Realistic range estimate based on SoC + recent consumption + temp."""
        from services.highlights_service import calculate_range
        from services.weather_service import _get_home_coords, fetch_temp_for_date
        try:
            soc = float(request.args.get('soc')) if request.args.get('soc') else None
        except (TypeError, ValueError):
            soc = None
        # v3.0.224: SoC, battery and consumption all of the car on screen —
        # before, each came from whichever car synced last.
        _p = _active_vehicle_id()
        _vid = _p if isinstance(_p, int) else None
        if soc is None:
            last = VehicleSync.query
            if _vid is not None:
                last = last.filter(VehicleSync.vehicle_id == _vid)
            last = last.order_by(VehicleSync.timestamp.desc()).first()
            if last and last.soc_percent:
                soc = last.soc_percent
        if soc is None:
            return jsonify({'error': 'no_soc'}), 400

        battery = _get_battery_kwh(_vid)
        # What the car used lately, from the same books as the dashboard and
        # the report; a car without them: the maker's 30-day value, then the
        # tracked average.
        from services.highlights_service import range_consumption
        cons = base_temp = None
        _rc = range_consumption(_vid)
        if _rc:
            cons, base_temp = _rc['per100'], _rc['temp_c']
        if not cons:
            last = VehicleSync.query.filter(VehicleSync.consumption_30d_kwh_per_100km.isnot(None),
                                            VehicleSync.timestamp >= datetime.now() - timedelta(days=45))
            if _vid is not None:
                last = last.filter(VehicleSync.vehicle_id == _vid)
            last = last.order_by(VehicleSync.timestamp.desc()).first()
            if last and last.consumption_30d_kwh_per_100km:
                cons = float(last.consumption_30d_kwh_per_100km)
        if not cons:
            from services.stats_service import get_summary_stats
            stats = get_summary_stats(vehicle_id=_vid) or {}
            cons = stats.get('consumption_with_recup') or None
        if not cons:
            return jsonify({'error': 'no_consumption'}), 400

        # Current temp from Open-Meteo at home coords
        temp_c = None
        home = _get_home_coords()
        if home:
            try:
                temp_c = fetch_temp_for_date(date.today(), home[0], home[1])
            except Exception:
                pass

        result = calculate_range(soc, battery, cons, temp_c=temp_c, base_temp_c=base_temp)
        if not result:
            return jsonify({'error': 'calc_failed'}), 400
        result['soc'] = soc
        result['battery_kwh'] = battery
        result['consumption'] = round(cons, 1)
        result['temp_c'] = round(temp_c, 1) if temp_c is not None else None
        return jsonify(result)

    @app.route('/api/battery-over-time')
    def api_battery_over_time():
        """Range of a full battery by week and what standing takes, for the car
        the dashboard is about."""
        from services import full_range, kept, standing
        _b, _c, vid, car = _active_vehicle_api()
        out = {'range': None, 'standing': None, 'car': None}
        if vid is None:
            return jsonify(out)
        def _clock():
            _now = datetime.now()
            return _now.date(), _now.hour
        for name, work in (('range', full_range.card), ('standing', standing.card)):
            try:
                out[name] = kept.get('over_time_' + name, vid, lambda: work(vid), _clock)
            except Exception as e:                  # one card must not take the other along
                logger.warning(f"battery over time: {name} skipped: {e}")
        if _picked_int() is None and Vehicle.query.filter_by(is_archived=False).count() > 1:
            out['car'] = car.name if car is not None else None
        return jsonify(out)

    @app.route('/api/weather/correlation')
    def api_weather_correlation():
        from services.weather_service import get_consumption_temperature_correlation
        # v3.0.280: the picked car's charges only (was every car's)
        _p = _active_vehicle_id()
        data = get_consumption_temperature_correlation(
            months=12, vehicle_id=_p if isinstance(_p, int) else None)
        if not data or len(data) < 2:       # one month compares with nothing
            return jsonify({'months': []})
        return jsonify({'months': data})

    @app.route('/api/import/preview', methods=['POST'])
    def api_import_preview():
        """Dry-run an import and return what would happen. The CSV is
        parsed, columns mapped, each row classified (insert/skip-dup/
        update/skip-empty/error) — all without touching the DB.
        The UI calls this before the user confirms the actual import."""
        import io, json as _json
        from import_gsheet import preview_csv_data, VALID_MODES, ALL_LOGICAL_FIELDS
        file = request.files.get('csv_file')
        if not file or not file.filename:
            return jsonify({'error': 'no_file'}), 400

        mode = request.form.get('import_mode', 'skip')
        if mode not in VALID_MODES:
            mode = 'skip'

        override_raw = request.form.get('column_override', '').strip()
        column_override = None
        if override_raw:
            try:
                parsed = _json.loads(override_raw)
                if isinstance(parsed, dict):
                    column_override = {
                        k: (None if v in (None, '', 'null') else int(v))
                        for k, v in parsed.items()
                        if k in ALL_LOGICAL_FIELDS
                    }
            except (ValueError, TypeError):
                return jsonify({'error': 'invalid_column_override'}), 400

        try:
            stream = io.StringIO(file.stream.read().decode('utf-8', errors='replace'))
            _av = _active_vehicle_id()
            preview = preview_csv_data(stream, mode=mode,
                                       column_override=column_override,
                                       max_rows=20,
                                       vehicle_id=_av if isinstance(_av, int) else None)
        except Exception as e:
            logger.exception('Import preview failed')
            return jsonify({'error': f'{type(e).__name__}: {e}'}), 500

        # Translate the class labels into visible, i18n-friendly labels
        action_labels = {
            'insert':      t('set.import_action_insert'),
            'update':      t('set.import_action_update'),
            'skip_dup':    t('set.import_action_skip_dup'),
            'skip_dup_in_file': t('set.import_action_skip_dup_in_file'),
            'skip_empty':  t('set.import_action_skip_empty'),
            'error':       t('set.import_action_error'),
        }
        preview['action_labels'] = action_labels
        preview['logical_field_labels'] = {
            f: t(f'set.field_{f}') for f in ALL_LOGICAL_FIELDS
        }
        return jsonify(preview)

    # ── CHARGES ↔ SPREADSHEET (export, edit elsewhere, import back) ──
    # services/charge_sheet.py holds the logic; these routes only add the
    # request handling. The legacy /api/export/csv now hands out the same
    # file: it carries the stable ID, and the old header-matching import
    # still reads it (its aliases cover every column name).
    def _sheet_filters(args):
        """vehicle=<id>|all, from=/to=YYYY-MM-DD — anything unreadable is
        simply no filter."""
        vid = None
        raw = (args.get('vehicle') or '').strip()
        if raw.isdigit():
            vid = int(raw)
        def _d(key):
            try:
                return date.fromisoformat((args.get(key) or '').strip())
            except ValueError:
                return None
        return vid, _d('from'), _d('to')

    def _sheet_download(kind):
        from services import charge_sheet as _cs
        from services.i18n import get_language
        from flask import Response
        vid, d_from, d_to = _sheet_filters(request.args)
        charges = _cs.query_charges(vid, d_from, d_to)
        stamp = datetime.now().strftime('%Y%m%d')
        if kind == 'xlsx':
            if not _cs.xlsx_available():
                return jsonify({'error': t('sheet.err_file_xlsx_unsupported')}), 501
            body = _cs.export_xlsx(charges)
            mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        else:
            body = _cs.export_csv(charges, _cs.decimal_comma_for(get_language()))
            mime = 'text/csv; charset=utf-8'
        return Response(body, mimetype=mime, headers={
            'Content-Disposition': f'attachment; filename=ev-charges-{stamp}.{kind}',
            'Cache-Control': 'no-store',
        })

    @app.route('/api/export/csv')
    def export_csv():
        """Export all charges as CSV (kept for old links and bookmarks)."""
        return _sheet_download('csv')

    @app.route('/api/charges/export.csv')
    def charges_export_csv():
        return _sheet_download('csv')

    @app.route('/api/charges/export.xlsx')
    def charges_export_xlsx():
        return _sheet_download('xlsx')

    def _sheet_write_guard():
        """Writes from this feature come from the settings page's own
        script. A custom header cannot be sent cross-site without a CORS
        preflight this app never answers, so a forged form post from
        another page is refused before anything is read. (Who may write
        at all is decided by the login guard, as for every other route.)"""
        if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
            return jsonify({'error': t('sheet.err_file_forbidden')}), 403
        return None

    class _UploadRefused(Exception):
        def __init__(self, response):
            super().__init__('upload refused')
            self.response = response

    def _sheet_upload() -> tuple:
        """(bytes, filename) of the uploaded file; raises _UploadRefused
        with the error response when there is none or it is too large."""
        from services import charge_sheet as _cs
        limit = _cs.MAX_UPLOAD_BYTES
        too_large = (jsonify({'error': t('sheet.err_file_too_large',
                                         mb=limit // (1024 * 1024))}), 413)
        if request.content_length and request.content_length > limit + 64 * 1024:
            raise _UploadRefused(too_large)
        up = request.files.get('sheet_file')
        if not up or not up.filename:
            raise _UploadRefused((jsonify({'error': t('sheet.err_file_empty')}), 400))
        raw = up.stream.read(limit + 1)
        if len(raw) > limit:
            raise _UploadRefused(too_large)
        return raw, up.filename

    def _sheet_plan(raw):
        from services import charge_sheet as _cs
        picker = _active_vehicle_id()
        return _cs.build_plan(
            raw,
            default_vehicle_id=picker if isinstance(picker, int) else None,
            battery_kwh_fn=lambda vid: _get_battery_kwh(vehicle_id=vid),
            efficiency_fn=lambda vid: _get_charge_efficiency(vehicle_id=vid),
        )

    def _sheet_field_label(col):
        key = {'odometer_km': 'set.field_odometer'}.get(col)
        if key:
            return t(key)
        if col in ('vehicle_id', 'charge_end_hour', 'start_fee_eur',
                   'blocking_fee_eur', 'delete', 'id'):
            return t('sheet.field_' + col)
        return t('set.field_' + col)

    def _sheet_plan_for_ui(plan, limit=500):
        """The plan as JSON for the preview: translated reasons and labels,
        unchanged rows only counted, at most ``limit`` rows listed."""
        from services import charge_sheet as _cs
        from services.i18n import get_language
        comma = _cs.decimal_comma_for(get_language())

        def _show(col, v):
            return _cs.display_value(col, v, comma)
        rows = []
        for r in plan['rows']:
            if r['status'] == 'unchanged':
                continue
            if len(rows) >= limit:
                break
            item = {'line': r['line'], 'status': r['status'], 'id': r.get('id'),
                    'date': r.get('date') or ''}
            if r['status'] == 'invalid':
                item['errors'] = [
                    {'field': col, 'label': _sheet_field_label(col),
                     'text': t('sheet.err_' + code,
                               id=r.get('duplicate_of', ''),
                               line=r.get('duplicate_of_line', ''))}
                    for col, code in r['errors']]
            else:
                item['changes'] = [
                    {'field': ch['field'], 'label': _sheet_field_label(ch['field']),
                     'old': _show(ch['field'], ch['old']),
                     'new': _show(ch['field'], ch['new']),
                     'derived': ch['field'] in _cs.DERIVED_COLUMNS
                                and ch['field'] != 'total_cost'}
                    for ch in r.get('changes', [])]
            rows.append(item)
        listed = sum(1 for r in plan['rows'] if r['status'] != 'unchanged')
        return {
            'ok': True,
            'format': plan['format'],
            'delimiter': plan['delimiter'],
            'has_id_column': plan['has_id_column'],
            'columns_ignored': plan['columns_ignored'][:30],
            'summary': plan['summary'],
            'rows': rows,
            'more': max(0, listed - len(rows)),
            'fingerprint': plan['fingerprint'],
        }

    def _sheet_error(e):
        return jsonify({'error': t('sheet.err_file_' + e.code, **e.params)}), 400

    @app.route('/api/charges/import/preview', methods=['POST'])
    def charges_import_preview():
        from services import charge_sheet as _cs
        bad = _sheet_write_guard()
        if bad:
            return bad
        try:
            raw, _name = _sheet_upload()
        except _UploadRefused as refused:
            return refused.response
        try:
            plan = _sheet_plan(raw)
        except _cs.SheetError as e:
            return _sheet_error(e)
        except Exception:
            logger.exception('charge sheet preview failed')
            return jsonify({'error': t('sheet.err_file_unreadable')}), 400
        return jsonify(_sheet_plan_for_ui(plan))

    @app.route('/api/charges/import/apply', methods=['POST'])
    def charges_import_apply():
        from services import charge_sheet as _cs
        bad = _sheet_write_guard()
        if bad:
            return bad
        try:
            raw, filename = _sheet_upload()
        except _UploadRefused as refused:
            return refused.response
        try:
            plan = _sheet_plan(raw)
        except _cs.SheetError as e:
            return _sheet_error(e)
        # Rebuilt against the database as it is now; if that is not what
        # the user looked at, they have to look again.
        if plan['fingerprint'] != (request.form.get('fingerprint') or ''):
            return jsonify({'error': t('sheet.err_file_outdated')}), 409
        s = plan['summary']
        if not (s['new'] or s['changed'] or s['delete']):
            return jsonify({'error': t('sheet.nothing_to_do')}), 400
        backup_dir = os.path.join(DATA_DIR, 'backups')
        try:
            from import_gsheet import _backup_db_before_replace
            _backup_db_before_replace()
        except Exception:
            logger.warning('pre-import database copy failed', exc_info=True)
        try:
            result = _cs.apply_plan(plan, backup_dir, filename=filename,
                                    release_fn=_release_charge_links)
        except Exception:
            logger.exception('charge sheet import failed')
            return jsonify({'error': t('sheet.err_file_apply_failed')}), 500
        logger.info('charge sheet import: %d new, %d changed, %d deleted',
                    result['inserted'], result['updated'], result['deleted'])
        if result['refetch_co2']:
            try:
                from services.co2_backfill import start_backfill
                start_backfill(app, force=True)
            except Exception:
                logger.warning('CO2 backfill after import not started', exc_info=True)
        msg = t('sheet.applied', new=result['inserted'],
                changed=result['updated'], deleted=result['deleted'])
        flash(msg, 'success')
        return jsonify({'ok': True, 'message': msg, 'inserted': result['inserted'],
                        'updated': result['updated'], 'deleted': result['deleted']})

    @app.route('/api/charges/import/undo', methods=['POST'])
    def charges_import_undo():
        from services import charge_sheet as _cs
        bad = _sheet_write_guard()
        if bad:
            return bad
        backup_dir = os.path.join(DATA_DIR, 'backups')
        try:
            result = _cs.undo_last(backup_dir, release_fn=_release_charge_links)
        except Exception:
            logger.exception('undo of charge sheet import failed')
            return jsonify({'error': t('sheet.err_file_apply_failed')}), 500
        if result is None:
            return jsonify({'error': t('sheet.undo_none')}), 404
        msg = t('sheet.undone', removed=result['removed'],
                restored=result['restored'] + result['recreated'])
        logger.info('charge sheet import undone: %s', result)
        flash(msg, 'success')
        return jsonify({'ok': True, 'message': msg, **result})

    # XPENG Data Act export: upload, preview, apply, undo (v3.0.193)
    def _data_act_backup():
        from import_gsheet import _backup_db_before_replace
        _backup_db_before_replace()

    def _data_act_co2():
        from services.co2_backfill import start_backfill
        start_backfill(app, force=True)

    # Daily energy report of the vendor (XPENG web report), v3.0.218
    from services import energy_days_web as _energy_days_web
    _energy_days_web.register(app, active_vehicle_id=_active_vehicle_id, t=t)
    # "Add XPENG": sign-in assistant + optional sign-in helper, v3.0.221
    from services import xpeng_connect_web as _xpeng_connect_web
    _xpeng_connect_web.register(app, active_vehicle_id=_active_vehicle_id)

    # Discounts (vouchers, credit, free kWh, points), v3.0.232
    from services import discounts_web as _discounts_web
    _discounts_ctx = _discounts_web.register(app, active_vehicle_id=_active_vehicle_id, t=t)

    # Charging & prices: tariffs, month, places, discounts, invoices (one page)
    from services import pricing_web as _pricing_web

    def _fill_open_charges():
        from services import operator_tariffs as _tar_fill
        return _tar_fill.fill_open_charges(
            lambda vid: _get_battery_kwh(vehicle_id=vid),
            lambda vid: _get_charge_efficiency(vehicle_id=vid))

    def _pricing_operators_ctx():
        return dict(operators_builtin=get_default_operators(),
                    operators_custom=_get_custom_operators(),
                    operator_prices=_get_operator_prices())

    _pricing_web.register(
        app, active_vehicle_id=_active_vehicle_id, t=t,
        invoice_ctx=_invoice_import_ctx, discounts_ctx=_discounts_ctx,
        operators_ctx=_pricing_operators_ctx, fill_fn=_fill_open_charges,
        battery_kwh_fn=_get_battery_kwh, efficiency_fn=_get_charge_efficiency)

    # Start page of an installation without data (three steps)
    from services import start_guide as _start_guide
    _start_guide.register(app, t)

    # Comparison fuel car: suggestions, catalogue search and status
    from services import ice_web as _ice_web
    _ice_web.register(app)

    # Fuel price per charge: background run (progress, start, stop) and the
    # live figure of a running charge
    from services.fuel_price import web as _fuel_web
    _fuel_web.register(app, active_vehicle_id=_active_vehicle_id,
                       battery_kwh_fn=lambda vid: _get_battery_kwh(vehicle_id=vid),
                       efficiency_fn=lambda vid: _get_charge_efficiency(vehicle_id=vid))

    from services import data_act_web as _data_act_web
    _data_act_web.register(
        app, data_dir=DATA_DIR, write_guard=_sheet_write_guard,
        active_vehicle_id=_active_vehicle_id,
        battery_kwh_fn=lambda vid: _get_battery_kwh(vehicle_id=vid),
        efficiency_fn=lambda vid: _get_charge_efficiency(vehicle_id=vid),
        release_fn=_release_charge_links, t=t,
        backup_fn=_data_act_backup, co2_fn=_data_act_co2)

    # Charging invoices in (from a mail assistant or any script)
    from services import invoice_import_web as _invoice_import_web
    _invoice_import_web.register(
        app, write_guard=_sheet_write_guard,
        battery_kwh_fn=lambda vid: _get_battery_kwh(vehicle_id=vid),
        efficiency_fn=lambda vid: _get_charge_efficiency(vehicle_id=vid),
        co2_fn=_data_act_co2, backup_fn=_data_act_backup)

def _float(val):
    if val is None or val == '':
        return None
    try:
        return float(str(val).replace(',', '.'))
    except (ValueError, TypeError):
        return None


def _invoice_import_ctx():
    """What the settings card "Charging invoices" shows."""
    try:
        from services import invoice_import as II
        try:
            page = int(request.args.get('inv_page', 1))
        except (TypeError, ValueError):
            page = 1
        return {'token': II.token_state(), 'last': II.last_import(),
                'open': II.open_items(page=page), 'auto': II.auto_items(),
                'url': request.host_url.rstrip('/') + '/api/import/charging-invoice'}
    except Exception:
        logger.warning('invoice import card unavailable', exc_info=True)
        return {'token': {'on': False, 'created_at': ''}, 'last': None,
                'open': {'items': [], 'total': 0, 'page': 1, 'pages': 1},
                'auto': {'items': [], 'total': 0},
                'url': '/api/import/charging-invoice'}


def _maintenance_due(vehicle_id):
    """What of the maintenance log is due soon, for a line on the dashboard."""
    try:
        from services.maintenance_service import dashboard_line
        return dashboard_line(vehicle_id)
    except Exception as exc:
        logger.warning(f"maintenance due line failed ({type(exc).__name__}: {exc})")
        return []


def _discounts_expiring():
    """Open discounts ending within two weeks, for a line on the dashboard."""
    try:
        from services import discounts as D
        return D.expiring()
    except Exception:
        return []


def _discounts_exist():
    """True once the install has any discount; the charge forms show the
    redeem section only then, so nobody who never uses it sees it."""
    try:
        from models.database import Discount
        return db.session.query(Discount.id).first() is not None
    except Exception:
        return False


def _discount_from_form(charge, form, battery_kwh=None, efficiency=None):
    """Book what the charge form says about discounts.

    Only when the form carries the discount section (``discount_form``): a
    form without it — an older page, an API client — leaves the charge's
    discount as it is. A blank choice gives a redemption back; a chosen one
    is booked (explicit, never automatic). A refused choice is reported and
    the charge is saved without it.
    """
    if form.get('discount_form') != '1':
        return
    from services import discounts as D
    choice = (form.get('discount_id') or '').strip()
    try:
        if choice:
            db.session.flush()
            D.redeem(charge, choice, form.get('discount_points') or None)
            flash(t('disc.flash_applied', eur='%.2f' % (charge.discount_eur or 0)),
                  'success')
        elif charge.id and (D.release(charge)):
            charge.calculate_fields(battery_kwh, efficiency)
        pts = _float(form.get('credit_points'))
        if pts and form.get('credit_discount_id'):
            db.session.flush()
            D.credit(form.get('credit_discount_id'), pts, charge.date, charge,
                     t('disc.credit_for_charge'))
    except D.DiscountError as e:
        flash(t('disc.err.' + e.code), 'warning')
    if charge.id:
        charge.calculate_fields(battery_kwh, efficiency)


def _region_cfg():
    """What the language/units card shows: the stored choices ("auto"
    when none) and what this browser told us."""
    try:
        langs = [l for l, _q in request.accept_languages]
    except Exception:
        langs = []
    from services.i18n import detect_language
    country = _units.country_of(langs)
    return {
        'language': AppConfig.get('app_language') or 'auto',
        'unit': AppConfig.get('distance_unit') or 'auto',
        'currency': AppConfig.get('currency') or _units.get_currency(),
        'currency_detected_from': AppConfig.get('currency_detected_from') or '',
        'browser': ', '.join(langs[:3]) or '—',
        'country': country or '—',
        'auto_language': detect_language() or 'de',
        'auto_unit': _units.unit_for(country) if country else 'km',
        **_home_region_cfg(langs),
    }


def _fuel_settings_cfg():
    """The section "Fuel prices" (services/fuel_price/ui.py)."""
    from services.fuel_price import ui
    return ui.settings_context()


def _home_region_cfg(langs):
    """Home country/region card: what is saved, what would be suggested,
    which codes the local border file knows, and the file's state."""
    from services import geo_region as _gr
    cc, reg = _gr.get_home()
    st = _gr.status()
    shown = cc or _gr.suggest_home(langs, AppConfig.get('currency') or _units.get_currency())
    return {
        'home_country': cc or '',
        'home_region': reg or '',
        'home_suggest': '' if cc else (shown or ''),
        'home_countries': _gr.countries(),
        'home_regions': _gr.regions_of(shown) if shown else [],
        'borders': st,
    }


def _sheet_xlsx_available():
    from services.charge_sheet import xlsx_available
    return xlsx_available()


def _sheet_last_import():
    """What the undo button needs to say about the newest import, or None."""
    try:
        from services.charge_sheet import last_import
        j = last_import(os.path.join(DATA_DIR, 'backups'))
    except Exception:
        logger.warning('could not read the last charge import', exc_info=True)
        return None
    if not j:
        return None
    when = (j.get('applied_at') or j.get('created_at') or '').replace('T', ' ')[:16]
    return {'when': when, 'new': len(j.get('inserted_ids') or []),
            'changed': len(j.get('updated_ids') or []),
            'deleted': len(j.get('deleted_ids') or [])}


def _unit_vehicles():
    """Per car for the units card: what its cloud speaks, whether its
    history was converted, and how many stored values a conversion would
    touch (shown before anybody presses)."""
    from models.database import Vehicle
    from services.unit_history import count_rows
    out = []
    try:
        for v in Vehicle.query.order_by(Vehicle.is_archived.asc(), Vehicle.id.asc()).all():
            out.append({
                'id': v.id, 'name': v.name or ('#%d' % v.id),
                'source_unit': v.distance_source_unit,
                'converted_at': v.history_unit_fixed_at,
                'values': sum(count_rows(db, v.id).values()),
            })
    except Exception as e:
        logger.warning(f"units card: {e}")
    return out


def _int(val):
    if val is None or val == '':
        return None
    try:
        return int(float(str(val).replace(',', '.')))
    except (ValueError, TypeError):
        return None


if __name__ == '__main__':
    _shutdown.watch_database()
    app = create_app()
    _shutdown.guard(app, db)

    # ── HTTPS setup ────────────────────────────────────────
    ssl_context = None
    scheme = 'http'
    with app.app_context():
        ssl_mode = AppConfig.get('ssl_mode', 'off')
        if ssl_mode != 'off':
            try:
                from services.ssl_service import build_ssl_context
                from pathlib import Path
                cert_dir = Path(Config.SQLALCHEMY_DATABASE_URI.replace('sqlite:///', '')).parent / 'ssl'
                ssl_context = build_ssl_context(
                    ssl_mode,
                    cert_dir,
                    custom_cert=AppConfig.get('ssl_custom_cert', ''),
                    custom_key=AppConfig.get('ssl_custom_key', ''),
                )
                if ssl_context is not None:
                    scheme = 'https'
            except Exception as e:
                logger.warning(f"HTTPS setup failed: {e} — falling back to HTTP")
                ssl_context = None

    print(f"\n⚡ EV Charge Tracker v{Config.APP_VERSION}")
    # 🔴 No car line here. It printed `Config.CAR_MODEL`, a constant — so
    # every install on earth announced the same car on startup, whatever
    # was actually configured. Every other place reads
    # `AppConfig.get('car_model', ...)`; this one could not, because it
    # runs before an app context exists. A wrong name is worse than none.
    print(f"🌐 {scheme}://localhost:{Config.APP_PORT}")
    print(f"📱 Vom Smartphone: {scheme}://<deine-ip>:{Config.APP_PORT}\n")
    # debug=False — the auto-reloader passes a listening socket via the
    # WERKZEUG_SERVER_FD env var, which gets propagated through the updater
    # chain and crashes the freshly-spawned Flask with EBADF on restart.
    # For a self-hosted app, debug mode is the wrong default anyway.
    app.run(host=Config.APP_HOST, port=Config.APP_PORT,
            ssl_context=ssl_context, debug=False)
