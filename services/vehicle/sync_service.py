"""Background service for periodic vehicle status sync."""
import json
import math
import logging
import threading
import time
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

_sync_thread = None
_sync_running = False
_start_lock = threading.Lock()
_nightly_thread = None
# v2.29: per-vehicle force-refresh queue. Keyed by vehicle_id (int);
# value is the reason string. ``request_force_refresh(reason, vid)``
# adds to it; the sync loop's per-vehicle iteration consumes the
# entry for the vehicle it's syncing. ``None`` key reserved for
# "any vehicle" / global triggers (e.g. a manual button).
_force_refresh_pending: dict = {}
_post_move_reconcile_pending = False  # set after a PE transition; triggers a one-shot backfill+reconcile

# Hour-of-day the nightly maintenance task fires. 03:00 local is chosen
# because (a) Hyundai has the previous day's /tripinfo fully populated
# by then, (b) the car is almost certainly parked / asleep so a passive
# SDK fetch doesn't collide with live polling, and (c) it's well before
# the smart-window start hour so the sync loop's main cadence is not
# disturbed.
NIGHTLY_HOUR = 3


def request_force_refresh(reason: str = 'manual', vehicle_id: int | None = None) -> None:
    """Queue an immediate force-refresh on the next sync-loop tick.

    Called from the parking hook when motion is detected: the sync that
    detected motion may have been cached (stale), so this asks the next
    tick to wake the car for a fresh GPS/SoC/odometer snapshot at the
    new location.

    v2.29: ``vehicle_id`` scopes the refresh — only that vehicle gets
    upgraded to force on the next tick. ``None`` triggers a refresh
    on every vehicle (used by manual buttons that don't know which
    car the user means). The sleep loop polls this dict in 10s
    increments, so the refresh happens within ~10 seconds of the
    request even if the smart-mode interval is 10 min.
    """
    global _force_refresh_pending
    _force_refresh_pending[vehicle_id] = reason
    logger.info(f"Force-refresh queued: {reason} (vehicle_id={vehicle_id})")


def request_post_move_reconcile() -> None:
    """Queue a one-shot SDK backfill + trip reconcile for today.

    Called from the parking hook after a PE transition: the car just
    arrived somewhere new and the SDK trip-info endpoint should have
    fresh data within a minute or two. Running backfill + reconcile
    immediately (instead of waiting for the 03:00 nightly task) snaps
    departed_at/arrived_at to SDK timestamps today and lets the regen
    lookup find the correct pre/post-drive values."""
    global _post_move_reconcile_pending
    _post_move_reconcile_pending = True
    logger.info("Post-move reconcile queued")

MIN_INTERVAL_HOURS = 1  # cached/force modes: 1 hour minimum
DEFAULT_INTERVAL_HOURS = 4

# v3.0.12: hard floor on the 12 V auxiliary battery. Force-refresh wakes
# the AVN over cellular and draws non-trivial current; doing that on a
# car whose 12 V is already low can flat-batter it (the EV's main pack
# only top-charges the 12 V intermittently while parked). Below this %
# the bg-loop falls back to cached-only and queued forces are dropped.
# Manual UI force-refresh still possible but requires the user to
# confirm an explicit override prompt.
# v3.0.144: 70 → 60, auf ausdrueckliche Ansage des Besitzers.
# Hintergrund, gemessen am 06.10.2026: die Obergrenze der 12-V-Messung
# seiner Kia faellt seit Mai von 93 % auf 73 %, im September lag der Wert
# bereits bei 97 von 237 Messungen unter 70 — und ab dem 04.10. kam er zwei
# Tage lang nicht mehr darueber. Bei 70 war damit JEDER automatische
# Force-Refresh gesperrt, und ohne frisches GPS fror das Fahrtenbuch an einem
# offenen Platzhalter ein.
#
# 🔴 Der Preis ist echt und bleibt beim Besitzer: tiefer heisst, dass die App
# das Auto auch bei schwaecherer 12-V-Batterie noch weckt. Der Schutz ist
# NICHT weg, er greift nur spaeter.
LOW_12V_THRESHOLD_PERCENT = 60


def _latest_12v_percent(vehicle_id: int) -> int | None:
    """Return the most recently observed 12 V battery % for a vehicle,
    or None if no sync has captured it yet."""
    from models.database import VehicleSync
    row = (VehicleSync.query
           .filter(VehicleSync.vehicle_id == vehicle_id)
           .filter(VehicleSync.battery_12v_percent.isnot(None))
           # Rows written before the plausibility gate can still carry the
           # ECU's 255 sentinel. Reading one here would answer "battery
           # fine" and unlock the very force-refresh this guard exists to
           # prevent, so the newest *usable* reading is the one that counts.
           .filter(VehicleSync.battery_12v_percent.between(0, 100))
           .order_by(VehicleSync.timestamp.desc())
           .first())
    return row.battery_12v_percent if row is not None else None


def is_12v_low(vehicle_id: int) -> bool:
    """True when the latest known 12 V reading is below the lockout
    threshold. Returns False when no reading exists yet (don't block
    the very first sync of a fresh install)."""
    pct = _latest_12v_percent(vehicle_id)
    if pct is None:
        return False
    return pct < LOW_12V_THRESHOLD_PERCENT

# Smart mode defaults: sample every 10 min between 06:00 and 22:00. Outside
# that window (v3.0.231) the base cadence below still reads the cloud.
DEFAULT_SMART_INTERVAL_MIN = 10
MIN_SMART_INTERVAL_MIN = 5
DEFAULT_SMART_START_HOUR = 6
DEFAULT_SMART_END_HOUR = 22

# v3.0.231: while a car is plugged in or charging, read it this often
# (cached only — reading the cloud never wakes the car). A charge of half an
# hour fell between two hourly polls on 09.12.2026 and nothing showed it but
# the SoC afterwards. Stops at this daily count so the brand's limit
# (200/day) keeps room for everything else.
PLUGGED_INTERVAL_MIN = 15
PLUGGED_BUDGET_MAX = 150

# Time of the last background sync tick (for the cadences that are not
# "sync on every tick": smart mode at night, the plugged-in cadence).
_last_bg_sync_at: datetime | None = None

# Bg-loop heartbeat — the dashboard health badge reads this to detect
# wedged sync threads (the v3.0.5 BlueLink hang). Updated every tick.
_last_bg_loop_tick: datetime | None = None
_last_bg_loop_outcome: str | None = None  # 'sync' | 'sleep' | 'error'

# v3.0.67 watchdog. Even with the connector-level timeouts (v3.0.67
# also wraps every BlueLink/UVO SDK call in a 60 s deadline), a rare
# hang can still happen in code paths we haven't wrapped (DB lock,
# nested lock in the parking hook, etc.). If ``_last_bg_loop_tick``
# hasn't advanced in this many minutes AND ``_sync_running`` is True,
# the watchdog respawns the sync thread. The wedged thread leaks
# (Python has no interrupt-a-thread) but the loop resumes on a fresh
# stack. The 20-min threshold covers the smart-mode 10-min interval
# plus a normal SDK call (< 60 s) plus a generous safety margin.
_WATCHDOG_STALE_MIN = 20
_WATCHDOG_CHECK_SEC = 60
_watchdog_thread = None
_watchdog_respawn_count = 0


def get_bg_loop_health() -> dict:
    return {
        'last_tick_at': _last_bg_loop_tick,
        'last_outcome': _last_bg_loop_outcome,
        'running': _sync_running,
        'watchdog_respawn_count': _watchdog_respawn_count,
    }


def log_sync_result(status, mode_label: str, source: str) -> None:
    """Unified one-line summary of a completed vehicle sync.

    mode_label: 'cached' | 'force' | 'smart->cached' | 'smart->force'
    source:     'bg-loop' | 'trips-auto' | 'manual' | 'settings'

    Reads the current daily API counter for the trailing api=N/200 suffix so
    the user can see budget consumption in the /logs feed without guessing.
    """
    try:
        from models.database import AppConfig
        counter = AppConfig.get('vehicle_api_counter', '0')
    except Exception:
        counter = '?'
    has_gps = getattr(status, 'location_lat', None) is not None
    logger.info(
        f"Vehicle sync [{mode_label}, src={source}]: "
        f"SoC={status.soc_percent}%, "
        f"odo={status.odometer_km}km, "
        f"GPS={'yes' if has_gps else 'no'}, "
        f"charging={bool(status.is_charging)}, "
        f"api={counter}/200"
    )


def _in_smart_window(hour: int, start_h: int, end_h: int) -> bool:
    """Active window check, handling the (unlikely) wrap-past-midnight case."""
    if start_h <= end_h:
        return start_h <= hour < end_h
    # e.g. 22..6 = active from 22:00 through 05:59
    return hour >= start_h or hour < end_h


def _base_interval_secs(AppConfig) -> int:
    """The configured base cadence (cached/force interval), at least 1 h."""
    try:
        hours = float(AppConfig.get('vehicle_sync_interval_hours', str(DEFAULT_INTERVAL_HOURS)))
    except (ValueError, TypeError):
        hours = DEFAULT_INTERVAL_HOURS
    return int(max(hours, MIN_INTERVAL_HOURS) * 3600)


def smart_window_open(now=None) -> bool:
    """Is smart mode's active window open right now? (Call in app context.)

    Outside it, smart mode reads the cloud only (never wakes a car)."""
    from models.database import AppConfig
    try:
        start_h = int(AppConfig.get('smart_active_start_hour', str(DEFAULT_SMART_START_HOUR)))
        end_h = int(AppConfig.get('smart_active_end_hour', str(DEFAULT_SMART_END_HOUR)))
    except (ValueError, TypeError):
        start_h, end_h = DEFAULT_SMART_START_HOUR, DEFAULT_SMART_END_HOUR
    if start_h == end_h:
        return True
    return _in_smart_window((now or datetime.now()).hour, start_h, end_h)


def plugged_cadence_secs() -> int | None:
    """``PLUGGED_INTERVAL_MIN`` in seconds when any synced car's last poll
    said it is plugged in or charging and its daily budget allows it — else
    None. (Call in app context.)"""
    from models.database import AppConfig, Vehicle
    from services.readonly_api import _load_poll
    try:
        cars = (Vehicle.query
                .filter_by(is_archived=False, auto_sync=True)
                .filter(Vehicle.api_brand.isnot(None))
                .all())
    except Exception:
        return None
    today = datetime.now().date().isoformat()
    for v in cars:
        poll = _load_poll(v.id)
        if not (poll.get('plugged_in') or poll.get('charging')):
            continue
        d_key, c_key = counter_keys(v.id)
        try:
            used = int(AppConfig.get(c_key, '0')) if AppConfig.get(d_key, '') == today else 0
        except (TypeError, ValueError):
            used = 0
        if used >= PLUGGED_BUDGET_MAX:
            continue
        return PLUGGED_INTERVAL_MIN * 60
    return None


def _due(interval_s: int, now: datetime) -> tuple[bool, int]:
    """(sync now?, seconds until the next one) for a cadence of
    ``interval_s`` measured from the last background sync."""
    if _last_bg_sync_at is None:
        return True, interval_s
    left = interval_s - int((now - _last_bg_sync_at).total_seconds())
    if left <= 0:
        return True, interval_s
    return False, left


def _compute_sleep_secs(app) -> tuple[int, bool]:
    """Return (sleep_seconds, should_sync_now).

    Smart mode: the fine-grained interval inside the active window; outside
    it (v3.0.231) the base cadence (the cached interval, at least 1 h) reads
    the cloud instead of sleeping the whole night — a car that stands still
    still needs to be looked at. Cached/force: the configured interval.

    On top of every mode: while a car is plugged in or charging, the
    ``PLUGGED_INTERVAL_MIN`` cadence (within the daily budget).
    """
    with app.app_context():
        from models.database import AppConfig
        now = datetime.now()
        mode = AppConfig.get('vehicle_sync_mode', 'cached')
        base = _base_interval_secs(AppConfig)
        if mode == 'smart':
            try:
                start_h = int(AppConfig.get('smart_active_start_hour', str(DEFAULT_SMART_START_HOUR)))
                end_h = int(AppConfig.get('smart_active_end_hour', str(DEFAULT_SMART_END_HOUR)))
                interval_min = int(AppConfig.get('smart_active_interval_min', str(DEFAULT_SMART_INTERVAL_MIN)))
            except (ValueError, TypeError):
                start_h = DEFAULT_SMART_START_HOUR
                end_h = DEFAULT_SMART_END_HOUR
                interval_min = DEFAULT_SMART_INTERVAL_MIN
            interval_min = max(interval_min, MIN_SMART_INTERVAL_MIN)

            if start_h == end_h or _in_smart_window(now.hour, start_h, end_h):
                sleep_s, should = interval_min * 60, True
            else:
                target = now.replace(hour=start_h, minute=0, second=0, microsecond=0)
                if target <= now:
                    target += timedelta(days=1)
                to_window = max(int((target - now).total_seconds()), 60)
                should, left = _due(base, now)
                sleep_s = min(left, to_window)
        else:
            sleep_s, should = base, True

        tight = plugged_cadence_secs()
        if tight:
            if should:
                sleep_s = min(sleep_s, tight)
            else:
                t_should, t_left = _due(tight, now)
                if t_should:
                    should, sleep_s = True, min(sleep_s, tight)
                else:
                    sleep_s = min(sleep_s, t_left)
        return (max(int(sleep_s), 60), should)



def counter_keys(vehicle_id):
    """The AppConfig keys holding one vehicle's daily API budget.

    Per-vehicle keys keep two accounts' 200/day budgets independent.
    Vehicle#1 keeps the legacy key names so an in-flight counter survives
    the v2.29 upgrade.

    The dashboard's manual refresh used to count against the flat legacy
    keys for *every* car, so refreshing the second vehicle ate the
    first one's budget. Both callers now ask here.
    """
    if vehicle_id == 1 or vehicle_id is None:
        return 'vehicle_api_counter_date', 'vehicle_api_counter'
    return (f'vehicle_{vehicle_id}_api_counter_date',
            f'vehicle_{vehicle_id}_api_counter')


def _sync_one_vehicle(app, vehicle):
    """``_sync_one_vehicle_tagged`` with this car's log tag (v3.0.280)."""
    from services.log_service import vehicle_context
    with vehicle_context(getattr(vehicle, 'id', None)):
        return _sync_one_vehicle_tagged(app, vehicle)


def _sync_one_vehicle_tagged(app, vehicle):
    """Sync a single Vehicle row. Returns the persisted VehicleSync or None.

    Each vehicle carries its own credentials + API counter (legacy
    AppConfig key for Vehicle#1, ``vehicle_{id}_api_counter`` for the
    rest). Smart-mode decisions are scoped to that vehicle's own sync
    history so a Niro's GPS staleness doesn't trigger a force-refresh
    on a Skoda. ``request_force_refresh()`` still uses a global flag
    (set by the parking hook on whichever car just moved) and applies
    to every vehicle on the next tick — Phase 2.1 can scope it per
    vehicle once the parking hook reports vehicle_id.
    """
    from models.database import AppConfig, VehicleSync
    from services.vehicle import get_connector
    from datetime import date, datetime, timedelta as _td

    brand = (vehicle.api_brand or '').strip()
    if not brand:
        return None
    # NOT `if not vehicle.api_username`. That was true for every brand
    # until the official Škoda API, which authenticates with an API key
    # bound to a VIN and has no username at all — so a correctly
    # configured Škoda was skipped here, silently, and simply never
    # synced. One shared answer to "is this configured", in catalog.py.
    from .catalog import credentials_of, credentials_present
    if not credentials_present(brand, vehicle.api_username,
                               vehicle.api_password, vehicle.api_vin):
        return None  # creds incomplete; skip silently

    cnt_date_key, cnt_key = counter_keys(vehicle.id)
    today_str = date.today().isoformat()
    if AppConfig.get(cnt_date_key, '') != today_str:
        AppConfig.set(cnt_date_key, today_str)
        AppConfig.set(cnt_key, '0')
    try:
        api_count = int(AppConfig.get(cnt_key, '0'))
    except (TypeError, ValueError):
        api_count = 0
    if api_count >= 190:
        logger.warning(
            f"Vehicle sync [{vehicle.name}] skipped: daily API limit "
            f"reached ({api_count}/200)"
        )
        return None
    AppConfig.set(cnt_key, str(api_count + 1))

    creds = credentials_of(vehicle)

    # ── Determine effective force flag ──
    mode = AppConfig.get('vehicle_sync_mode', 'cached')
    force = (mode == 'force')
    mode_label = mode

    # Per-vehicle force-refresh queue. Look for an entry keyed on this
    # specific vehicle, or the wildcard None ("any vehicle"). Whichever
    # matches gets consumed.
    global _force_refresh_pending
    triggered_reason = None
    if vehicle.id in _force_refresh_pending:
        triggered_reason = _force_refresh_pending.pop(vehicle.id)
    elif None in _force_refresh_pending:
        triggered_reason = _force_refresh_pending.pop(None)
    if triggered_reason:
        force = True
        mode_label = f'triggered:{triggered_reason}'
        logger.info(
            f"Vehicle sync [{vehicle.name}]: triggered force-refresh "
            f"({triggered_reason})"
        )

    if not triggered_reason and mode == 'smart' and not smart_window_open():
        # v3.0.231: outside the active window smart mode reads the cloud
        # only — the base cadence must never wake a car at night.
        mode_label = 'smart->night-cached'
    elif not triggered_reason and mode == 'smart':
        mode_label = 'smart->cached'
        try:
            # Per-vehicle staleness: the last GPS / last sync queries
            # are scoped to this vehicle so a fleet doesn't share one
            # smart-window heuristic.
            last_with_gps = (VehicleSync.query
                             .filter(VehicleSync.vehicle_id == vehicle.id)
                             .filter(VehicleSync.location_lat.isnot(None))
                             .order_by(VehicleSync.timestamp.desc())
                             .first())
            last_sync = (VehicleSync.query
                         .filter(VehicleSync.vehicle_id == vehicle.id)
                         .order_by(VehicleSync.timestamp.desc())
                         .first())
            is_charging = bool(last_sync.is_charging) if last_sync else False
            try:
                max_hours = float(AppConfig.get('smart_force_max_hours', '6'))
            except (ValueError, TypeError):
                max_hours = 6.0
            # v3.0.11: a force_refresh that returns IDENTICAL GPS
            # (stationary car) would be deduped by ``differs_from`` —
            # no new VehicleSync row is saved, so ``last_with_gps``
            # still points to the previous row and its timestamp never
            # advances. Result: every smart-window tick (every 10 min)
            # re-decides "stale, force-refresh!" and wakes the AVN
            # again, draining the 12 V battery overnight. Witnessed:
            # 17 force_refreshes in 2h47m on a parked Niro.
            #
            # Fix: track ``last_gps_poll_ok_at_{vid}`` in AppConfig
            # whenever a force_refresh returns a valid status. Take
            # the freshness anchor as MAX(row timestamp, AppConfig).
            last_gps_anchor_ts = (
                last_with_gps.timestamp if last_with_gps else None
            )
            anchor_key = (
                'last_gps_poll_ok_at' if vehicle.id == 1
                else f'last_gps_poll_ok_at_{vehicle.id}'
            )
            anchor_raw = AppConfig.get(anchor_key, '')
            if anchor_raw:
                try:
                    anchor_dt = datetime.fromisoformat(anchor_raw)
                    if last_gps_anchor_ts is None or anchor_dt > last_gps_anchor_ts:
                        last_gps_anchor_ts = anchor_dt
                except ValueError:
                    pass
            stale = True
            if last_gps_anchor_ts:
                age_hours = (datetime.now() - last_gps_anchor_ts).total_seconds() / 3600
                stale = (age_hours >= max_hours)
            if not is_charging and stale:
                force = True
                mode_label = 'smart->force'
                logger.info(
                    f"Vehicle sync [{vehicle.name}]: smart→force "
                    f"(gps stale, max_hours={max_hours}, charging={is_charging})"
                )
        except Exception as e:
            logger.warning(
                f"Vehicle sync [{vehicle.name}]: smart decision failed, using cached: {e}"
            )
            force = False
            mode_label = 'smart->cached'

    # v3.0.12: 12 V battery lockout — never wake the AVN automatically
    # when 12 V is below the threshold. Catches both smart→force and
    # any queued triggered-force from this branch. Manual force from
    # the UI bypasses via api_vehicle_status's confirm_low_12v flow.
    if force and is_12v_low(vehicle.id):
        pct_now = _latest_12v_percent(vehicle.id)
        logger.warning(
            f"Vehicle sync [{vehicle.name}]: force-refresh suppressed — "
            f"12 V at {pct_now}% (< {LOW_12V_THRESHOLD_PERCENT}% threshold). "
            f"Falling back to cached."
        )
        force = False
        mode_label = f'{mode_label}->blocked_12v'
        AppConfig.set('last_12v_lockout_at', datetime.now().isoformat())

    connector = get_connector(brand, creds)
    from services import renault_charge_import
    renault_charge_import.prepare(connector, vehicle.id)
    status = connector.get_status(force=force)

    if force:
        AppConfig.set('last_force_refresh_at', datetime.now().isoformat())
        # v3.0.11: also bump the per-vehicle GPS-freshness anchor when
        # the force_refresh actually returned a GPS fix — independent
        # of whether ``differs_from`` will dedupe the resulting row.
        # The smart→force decision above reads this to break the
        # stationary-car force-refresh loop.
        if status is not None and getattr(status, 'location_lat', None) is not None:
            anchor_key = (
                'last_gps_poll_ok_at' if vehicle.id == 1
                else f'last_gps_poll_ok_at_{vehicle.id}'
            )
            AppConfig.set(anchor_key, datetime.now().isoformat())

    from app import _save_vehicle_sync
    # v3.0.224: the car's own capacity, never a fixed 64 kWh (the old
    # Kia's pack) and never another car's value.
    from services.vehicle_figures import own_battery_kwh
    battery_kwh = own_battery_kwh(vehicle)
    sync = _save_vehicle_sync(
        status, battery_kwh,
        raw_json=json.dumps(status.raw_data, default=str),
        vehicle_id=vehicle.id,
    )
    log_sync_result(status, mode_label=f'{vehicle.name}/{mode_label}', source='bg-loop')

    # v3.0.195: a source that measures whole charges itself (Leapmotor
    # Mate) hands them over here; they are filed once, with a marker.
    # v3.0.197: its finished trips too (the trip log has no GPS for it).
    if getattr(connector, 'records_own_charges', False):
        try:
            from app import _get_charge_efficiency
            from services.leapmotor_mate_import import import_all
            import_all(vehicle.id, connector, battery_kwh,
                       _get_charge_efficiency(vehicle_id=vehicle.id))
        except Exception as e:
            from models.database import db as _db
            _db.session.rollback()
            logger.warning(f"Vehicle sync [{vehicle.name}]: charge import failed: {e}")

    # Renault / Dacia: the car's own charging log, when it was asked for with
    # this read. After the detectors above (an open guess takes Renault's
    # figures), before the CO2 backfill below fills the new rows.
    def _efficiency():
        from app import _get_charge_efficiency
        return _get_charge_efficiency(vehicle_id=vehicle.id)
    renault_charge_import.collect(connector, vehicle.id, battery_kwh, _efficiency)

    # v3.0.114: a charge detected by the sync above usually has no CO2
    # yet — ENTSO-E publishes the current hour late, so the detector
    # honestly leaves it NULL and relies on the backfill. That backfill
    # only ever ran at boot or on a button, so a charge made after the
    # last restart kept its empty CO2 until someone restarted the app.
    # Kick it here instead: it is rate limited, a no-op when nothing is
    # missing, and terminates on its own.
    try:
        from services.co2_backfill import start_backfill
        start_backfill(app)
    except Exception as e:
        logger.warning(f"CO2 backfill kick after sync failed: {e}")

    return sync


VENDOR_BLOCK_KEY = 'vendor_block_at_{vid}'


def _note_vendor_block(vehicle_id, err):
    """Remember when the manufacturer refused this car's sign-in (9035).

    The settings page reads it to offer the switch to the official Pleos
    API at the moment it is needed, instead of to everybody. A successful
    sync clears it again.
    """
    try:
        from models.database import AppConfig
        key = VENDOR_BLOCK_KEY.format(vid=vehicle_id)
        if err is None:
            if AppConfig.get(key, ''):
                AppConfig.set(key, '')
        elif not AppConfig.get(key, ''):
            AppConfig.set(key, datetime.now().isoformat(timespec='seconds'))
    except Exception as e:                  # never let a marker break the loop
        logger.debug(f"vendor block marker: {e}")


def _do_sync(app):
    """Fetch vehicle status for every active fleet vehicle.

    v2.29: iterates ``Vehicle.query.filter_by(is_archived=False,
    auto_sync=True).filter(api_brand IS NOT NULL).all()`` and runs the
    per-vehicle sync for each. Failures on one vehicle don't stop the
    others. Returns a list of saved syncs (or partial list on errors).
    """
    with app.app_context():
        from models.database import Vehicle
        targets = (Vehicle.query
                   .filter_by(is_archived=False, auto_sync=True)
                   .filter(Vehicle.api_brand.isnot(None))
                   .filter(Vehicle.api_username.isnot(None))
                   .order_by(Vehicle.id.asc())
                   .all())
        if not targets:
            return []
        from . import login_state, pleos_key
        from services import poll_gaps
        results = []
        from services.log_service import vehicle_context
        for v in targets:
            # v3.0.280: every line of this car's sync carries its id (log page)
            with vehicle_context(v.id):
                # After a rejected credential no automatic sign-in until the
                # pause ends: no SDK call, no daily-counter tick (login_state).
                if login_state.skip_paused(v.id, v.name):
                    continue
                brand = v.api_brand        # read before a rollback expires the row
                try:
                    with login_state.background_sync():
                        r = _sync_one_vehicle(app, v)
                    if r is not None:
                        results.append(r)
                        if brand != 'homeassistant':
                            poll_gaps.note_cloud_ok(v.id)
                        _note_vendor_block(v.id, None)
                        login_state.note_ok(v.id, brand)
                    if pleos_key.is_pleos(brand):
                        # Starts the 90-day estimate on the first token this
                        # key ever got; only acts after a real token call.
                        pleos_key.note_success(v)
                        login_state.set_key_expires(v.id, pleos_key.expiry(v))
                except Exception as e:
                    logger.error(f"Vehicle sync [{v.name}] error: {e}")
                    if brand != 'homeassistant':      # Home Assistant keeps its own log
                        poll_gaps.note_cloud_failed(
                            v.id, getattr(e, 'kind', '') or type(e).__name__)
                    # v3.0.112: shared session across the fleet loop — clear any
                    # half-applied write so the next vehicle doesn't inherit a
                    # PendingRollbackError from this one's failure.
                    try:
                        from models.database import db
                        db.session.rollback()
                    except Exception:
                        pass
                    if getattr(e, 'kind', '') == 'vendor_block':
                        _note_vendor_block(v.id, e)
                    if pleos_key.is_pleos(brand):
                        # A refused Pleos key at (or past) its end date is
                        # "expired", not "wrong" — a watcher must tell them apart.
                        e = pleos_key.refine_failure(v, e)
                    login_state.note_failure(v.id, brand, e)
                    if pleos_key.is_pleos(brand):
                        login_state.set_key_expires(v.id, pleos_key.expiry(v))
                    # v3.0.176: the read-only API reports the failed attempt
                    # and keeps the last good values. Never raises.
                    from services.readonly_api import note_poll_failed
                    note_poll_failed(v.id)
        return results


def _trip_info_vehicles():
    """Return all non-archived fleet vehicles with creds whose brand
    supports a server-side trip-log backfill. Used by both the
    post-move + nightly reconcile paths.

    Supported brands:
    - kia / hyundai → ``trip_log_fetch.backfill`` via the BlueLink SDK
      (``update_day_trip_info``). Passive read, no car wake.
    - skoda → ``skoda_trip_fetch.fetch_skoda_trips`` via the MySkoda v3
      API (``get_single_trip_statistics``). Passive read, no car wake.
    """
    from models.database import Vehicle
    return (Vehicle.query
            .filter_by(is_archived=False, auto_sync=True)
            .filter(Vehicle.api_brand.in_(['kia', 'hyundai', 'skoda']))
            .filter(Vehicle.api_username.isnot(None))
            .order_by(Vehicle.id.asc())
            .all())


def _skoda_should_run_daily(vehicle_id: int) -> bool:
    """20h-cooldown gate for the Skoda daily backfill, persisted in
    AppConfig. Mirrors trip_reconcile.should_run_daily but without the
    Kia/Hyundai brand check (which is the whole point of bypassing it).
    """
    from models.database import AppConfig as _AC
    key = f'skoda_last_daily_reconcile_{vehicle_id}'
    last = _AC.get(key, '') or ''
    if not last:
        return True
    try:
        last_dt = datetime.fromisoformat(last)
    except ValueError:
        return True
    return (datetime.now() - last_dt) >= timedelta(hours=20)


def _skoda_mark_daily_run(vehicle_id: int) -> None:
    from models.database import AppConfig as _AC
    _AC.set(f'skoda_last_daily_reconcile_{vehicle_id}',
            datetime.now().isoformat(timespec='seconds'))


def _run_trip_backfill_for_vehicle(v, days: int) -> dict:
    """``_trip_backfill_dispatch`` with this car's log tag (v3.0.280)."""
    from services.log_service import vehicle_context
    with vehicle_context(v.id):
        return _trip_backfill_dispatch(v, days)


def _trip_backfill_dispatch(v, days: int) -> dict:
    """Dispatch to the correct brand-specific trip backfill. Returns a
    dict shaped like the trip_log_fetch.backfill result (with ``results``
    list of per-day summaries), so callers can read ``added`` /
    ``updated`` totals uniformly.
    """
    brand = (v.api_brand or '').lower()
    if brand in ('kia', 'hyundai'):
        from services.vehicle.trip_log_fetch import backfill
        return backfill(days=days, vehicle_id=v.id)
    if brand == 'skoda':
        from services.vehicle.skoda_trip_fetch import fetch_skoda_trips
        s = fetch_skoda_trips(days=days, vehicle_id=v.id)
        # Normalise to the trip_log_fetch shape: one synthetic per-day
        # entry collapsing the whole pull.
        return {
            'results': [{
                'added': s.get('added', 0),
                'updated': s.get('updated', 0),
                'source': 'myskoda',
            }],
            'skoda_summary': s,
        }
    return {'results': []}


def _maybe_post_move_reconcile(app) -> None:
    """If a PE transition queued a one-shot reconcile, run backfill +
    reconcile for today across every Kia/Hyundai fleet vehicle. The
    flag self-clears so multiple transitions within one sync window
    coalesce into a single reconcile call."""
    global _post_move_reconcile_pending
    if not _post_move_reconcile_pending:
        return
    _post_move_reconcile_pending = False
    try:
        with app.app_context():
            from services.vehicle.trip_log_fetch import backfill as _kia_backfill
            from services.trip_reconcile import _brand_supports_trip_info
            targets = _trip_info_vehicles()
            if not targets:
                # Fall back to the legacy single-vehicle path when no
                # Vehicle row carries supported creds — covers installs
                # that haven't been migrated to per-vehicle creds yet.
                # Skoda only ever uses the per-vehicle path (it's
                # post-v2.29), so this fallback stays Kia/Hyundai-only.
                if not _brand_supports_trip_info():
                    return
                r = _kia_backfill(days=1)
                total = sum(d.get('added', 0) + d.get('updated', 0) for d in r.get('results', []))
                logger.info(f"Post-move trip reconcile (legacy): {total} SDK trip(s) touched")
                return
            from . import login_state
            for v in targets:
                if login_state.paused_until(v.id) is not None:
                    continue          # sign-in paused after a rejected credential
                try:
                    r = _run_trip_backfill_for_vehicle(v, days=1)
                    total = sum(d.get('added', 0) + d.get('updated', 0) for d in r.get('results', []))
                    brand_tag = (v.api_brand or '').lower()
                    logger.info(
                        f"Post-move trip reconcile [{v.name}/{brand_tag}]: {total} trip(s) touched"
                    )
                except Exception as e:
                    logger.warning(f"Post-move reconcile [{v.name}] failed: {e}")
    except Exception as e:
        logger.warning(f"Post-move reconcile failed: {e}")


def _maybe_daily_trip_reconcile(app) -> None:
    """Once per calendar day per Kia/Hyundai vehicle, pull the last 3
    days of SDK trip-info and realign PE-pair ``departed_at`` against
    them. No-op on unsupported brands and on same-day re-entry.

    v2.29: iterates every fleet vehicle and tracks the once-per-day
    gate per-vehicle, so two Kias each get their own daily reconcile.
    Wrapped wide: a reconcile failure on one vehicle must never block
    the others or take the sync loop down.
    """
    try:
        with app.app_context():
            from services.trip_reconcile import (
                should_run_daily, reconcile_range, gap_days_since_last_reconcile,
            )
            from services.vehicle.trip_log_fetch import backfill as _kia_backfill
            targets = _trip_info_vehicles()
            if not targets:
                # Legacy single-vehicle Kia/Hyundai fallback
                if not should_run_daily():
                    return
                # v3.0.2: gap-aware walk. After a long LUKS-lock the
                # default 3 days isn't enough — pick up exactly the
                # number of days since last_reconcile_at, capped at
                # the SDK's ~30-day server-side retention.
                walk_days = gap_days_since_last_reconcile()
                logger.info(f"Daily trip reconcile (legacy): {walk_days}-day walk")
                _kia_backfill(days=walk_days)
                r = reconcile_range(days=walk_days)
                logger.info(
                    f"Daily trip reconcile (legacy) done: "
                    f"dep={r.get('total_applied', 0)} "
                    f"arr={r.get('total_arr_applied', 0)} "
                    f"conflicts={r.get('total_conflicts', 0)}"
                )
                return
            from . import login_state
            for v in targets:
                if login_state.paused_until(v.id) is not None:
                    continue          # sign-in paused after a rejected credential
                try:
                    brand = (v.api_brand or '').lower()
                    if brand in ('kia', 'hyundai'):
                        if not should_run_daily(vehicle_id=v.id):
                            continue
                        walk_days = gap_days_since_last_reconcile(vehicle_id=v.id)
                    elif brand == 'skoda':
                        if not _skoda_should_run_daily(v.id):
                            continue
                        # MySkoda v3 typically retains a few weeks of
                        # trip stats; 14 days covers the common "user
                        # had the host off for a week" case without
                        # being wasteful.
                        walk_days = 14
                    else:
                        continue
                    logger.info(f"Daily trip reconcile [{v.name}/{brand}]: {walk_days}-day walk")
                    _run_trip_backfill_for_vehicle(v, days=walk_days)
                    # reconcile_range only meaningfully realigns
                    # ParkingEvent departed_at when SDK timestamps are
                    # millisecond-precise (Kia/Hyundai). MySkoda's
                    # end_time is HH:MM only, so the realign step is a
                    # no-op for Skoda — skip it to avoid noise.
                    if brand in ('kia', 'hyundai'):
                        r = reconcile_range(days=walk_days, vehicle_id=v.id)
                        logger.info(
                            f"Daily trip reconcile [{v.name}/{brand}] done: "
                            f"dep={r.get('total_applied', 0)} "
                            f"arr={r.get('total_arr_applied', 0)} "
                            f"conflicts={r.get('total_conflicts', 0)}"
                        )
                    else:
                        _skoda_mark_daily_run(v.id)
                        logger.info(f"Daily trip reconcile [{v.name}/{brand}] done")
                except Exception as e:
                    logger.warning(f"Daily trip reconcile [{v.name}] failed: {e}")
                    # v3.0.112: this loop shares one app_context/session
                    # across all vehicles. If a per-vehicle failure left a
                    # half-applied write in the session, the NEXT vehicle's
                    # first query would raise PendingRollbackError and take
                    # the rest of the fleet down with it. Reset the session
                    # so each vehicle starts clean.
                    try:
                        from models.database import db
                        db.session.rollback()
                    except Exception:
                        pass
    except Exception as e:
        logger.warning(f"Daily trip reconcile failed: {e}")


#: Consecutive failed syncs before anyone is told. One failed call is
#: weather — a car asleep, a flaky mobile network, a vendor hiccup. Three
#: in a row is news. The loop runs every 10 min in the active window, so
#: this is roughly half an hour of quiet before the first message.
_TROUBLE_AFTER = 3
_fehlschlaege = 0


def _melde_stoerung(fehler):
    """Report a run of failed syncs — once, not once per tick.

    🔴 Never raises. This sits in the except branch of the loop that keeps
    the whole app fed; an error here would turn a vendor outage into a
    dead sync thread.
    """
    global _fehlschlaege
    _fehlschlaege += 1
    if _fehlschlaege != _TROUBLE_AFTER:
        return
    try:
        from services import notify_service
        notify_service.notify_once(
            'trouble', 'vehicle_sync',
            f"The vehicle API has not answered {_fehlschlaege} times in a row. "
            f"Last error: {str(fehler)[:160]}",
            title='EV: vehicle not reachable',
        )
    except Exception as e:
        logger.debug(f"trouble notice not sent: {e}")


def _melde_erholung():
    """A sync worked again — forget the outage so the next one is reported."""
    global _fehlschlaege
    if not _fehlschlaege:
        return
    war = _fehlschlaege
    _fehlschlaege = 0
    try:
        from services import notify_service
        notify_service.notify_clear('vehicle_sync')
        if war >= _TROUBLE_AFTER:
            notify_service.notify(
                'trouble', 'The vehicle API is answering again.',
                title='EV: back to normal')
    except Exception as e:
        logger.debug(f"recovery notice not sent: {e}")


def _renew_kept(app):
    """Work out the driving log and the battery's books again right after a
    sync, so the next page finds them ready."""
    try:
        with app.app_context():
            from services import kept
            kept.refresh()
    except Exception as e:
        logger.debug(f"renewing kept results failed: {e}")


def _sync_loop(app):
    """Background loop that syncs at configured interval.

    Smart mode: fine-grained cadence (every 10min by default) during the
    active window, full stop at night. Cached/force: hourly cadence.
    """
    global _sync_running
    _sync_running = True
    logger.info("Vehicle sync service started")

    while _sync_running:
        global _last_bg_loop_tick, _last_bg_loop_outcome
        _last_bg_loop_tick = datetime.now()
        sleep_secs, should_sync = _compute_sleep_secs(app)
        if should_sync:
            global _last_bg_sync_at
            _last_bg_sync_at = datetime.now()
            try:
                _do_sync(app)
                _last_bg_loop_outcome = 'sync'
                _melde_erholung()
            except Exception as e:
                logger.error(f"Vehicle sync error: {e}")
                _last_bg_loop_outcome = 'error'
                _melde_stoerung(e)
            # Daily trip reconcile no longer rides on the sync tick —
            # it has a dedicated 03:00 thread (_nightly_maintenance_loop)
            # so it fires at a predictable time instead of "whenever the
            # smart window opens".
            _maybe_post_move_reconcile(app)
            _renew_kept(app)
        else:
            _last_bg_loop_outcome = 'sleep'
            logger.info(
                f"Vehicle sync: next background read in {sleep_secs // 60} min"
            )

        # Sleep in small increments so we can stop quickly and react to
        # a queued force-refresh request within ~10 seconds. v3.0.63:
        # also refresh ``_last_bg_loop_tick`` every minute during sleep
        # so the dashboard's "bg-loop alive?" heartbeat stays green
        # through the overnight close (smart window 22→06 = 8 h of
        # continuous sleep — the dashboard previously went red after
        # 60 min even though the loop was healthy).
        slept = 0
        last_heartbeat = 0
        while slept < sleep_secs and _sync_running and not _force_refresh_pending and not _post_move_reconcile_pending:
            time.sleep(min(10, sleep_secs - slept))
            slept += 10
            if slept - last_heartbeat >= 60:
                _last_bg_loop_tick = datetime.now()
                last_heartbeat = slept

    _sync_running = False
    logger.info("Vehicle sync service stopped")


def _nightly_maintenance_loop(app):
    """Dedicated thread that fires SDK-backfill + PE-reconcile once per
    calendar day at ~03:00 local.

    Independent of the main sync loop's smart-window schedule so it
    runs regardless of when smart mode's active window starts. The
    brand gate inside :func:`_maybe_daily_trip_reconcile` ensures only
    brands with a day_trip_info endpoint (Kia + Hyundai) actually
    perform work; other brands no-op each wake-up.

    Startup catch-up: if we come up after 03:00 on a day where the
    reconcile hasn't run yet, fire once immediately instead of waiting
    until 03:00 the next morning.
    """
    global _sync_running

    # Startup catch-up
    try:
        with app.app_context():
            from services.trip_reconcile import should_run_daily
            if should_run_daily():
                logger.info("Nightly maintenance: startup catch-up")
                _maybe_daily_trip_reconcile(app)
    except Exception as e:
        logger.warning(f"Nightly maintenance startup catch-up failed: {e}")

    # The next target is always computed from just AFTER the previous one:
    # waking at 02:59:59.x used to give ``int(0.4) == 0`` seconds of sleep,
    # so the loop did not sleep and fired hundreds of times until 03:00:00.
    _earliest = None
    while _sync_running:
        now = datetime.now()
        if _earliest is not None and now < _earliest:
            now = _earliest
        target = now.replace(hour=NIGHTLY_HOUR, minute=0, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        # Round UP and sleep at least one second.
        sleep_secs = max(1, math.ceil((target - now).total_seconds()))
        slept = 0
        # Sleep in small increments so stop_sync() is responsive.
        while slept < sleep_secs and _sync_running:
            time.sleep(min(30, sleep_secs - slept))
            slept += 30
        if not _sync_running:
            break
        _fired = datetime.now()
        _earliest = target + timedelta(seconds=1)
        logger.info(f"Nightly maintenance fired at {_fired.isoformat(timespec='seconds')}")
        try:
            _maybe_daily_trip_reconcile(app)
        except Exception as e:
            logger.warning(f"Nightly maintenance error: {e}")

    logger.info("Nightly maintenance thread stopped")


def _sync_watchdog_loop(app):
    """Defense-in-depth: respawn ``_sync_thread`` if its heartbeat has
    stopped advancing.

    Fires when ``_last_bg_loop_tick`` is more than ``_WATCHDOG_STALE_MIN``
    minutes old while ``_sync_running`` is True. The connector-level
    60 s SDK-call timeouts should make this unreachable in practice,
    but we've been bitten before by hangs in code paths we didn't
    wrap. A watchdog is cheap and lets a wedged host self-heal
    without needing an SSH restart.
    """
    global _sync_thread, _last_bg_loop_tick, _watchdog_respawn_count
    while _sync_running:
        # Sleep in small increments so stop_sync() is snappy.
        slept = 0
        while slept < _WATCHDOG_CHECK_SEC and _sync_running:
            time.sleep(min(5, _WATCHDOG_CHECK_SEC - slept))
            slept += 5
        if not _sync_running:
            break
        try:
            tick = _last_bg_loop_tick
            if tick is None:
                continue  # sync loop hasn't started yet
            age_min = (datetime.now() - tick).total_seconds() / 60.0
            if age_min <= _WATCHDOG_STALE_MIN:
                continue
            logger.critical(
                f"Bg-loop heartbeat stale for {age_min:.1f} min "
                f"(> {_WATCHDOG_STALE_MIN} min threshold) — respawning "
                f"sync thread. Old thread abandoned; count now "
                f"{_watchdog_respawn_count + 1}."
            )
            _watchdog_respawn_count += 1
            # Reset the tick so we don't immediately re-fire before the
            # new thread has a chance to write its own tick.
            _last_bg_loop_tick = datetime.now()
            new_thread = threading.Thread(
                target=_sync_loop, args=(app,), daemon=True,
                name=f'sync-loop-respawn-{_watchdog_respawn_count}',
            )
            new_thread.start()
            _sync_thread = new_thread
        except Exception as e:
            logger.warning(f"Sync watchdog error: {e}")
    logger.info("Sync watchdog thread stopped")


def start_sync(app):
    """Start periodic vehicle sync in a background thread.

    Idempotent and thread-safe: the check-and-set of the running flag is
    serialised, so concurrent callers (container boot, vehicle save) can
    never spawn two sets of threads.
    """
    with _start_lock:
        return _start_sync_locked(app)


def _start_sync_locked(app):
    global _sync_thread, _nightly_thread, _watchdog_thread, _sync_running

    if _sync_running:
        logger.info("Vehicle sync already running")
        return False

    with app.app_context():
        from models.database import AppConfig, Vehicle
        # v2.29: require at least one non-archived vehicle with API
        # credentials and auto_sync set. Falls back to the legacy
        # AppConfig check so installs that haven't migrated their
        # AppConfig values onto the Vehicle row yet still start.
        ready = (Vehicle.query
                 .filter_by(is_archived=False, auto_sync=True)
                 .filter(Vehicle.api_brand.isnot(None))
                 .filter(Vehicle.api_username.isnot(None))
                 .first())
        legacy_brand = AppConfig.get('vehicle_api_brand', '')
        if ready is None and not legacy_brand:
            return False
        # Self-heal: if the install has working credentials but the
        # ``vehicle_sync_enabled`` flag was never explicitly set
        # (key absent from AppConfig — common for ev-provisioned hosts
        # where the user never visited Settings → "Auto-Sync"), opt in
        # by default. An explicit 'false' from the user still wins —
        # only the unset case is auto-flipped.
        enabled = AppConfig.get('vehicle_sync_enabled')
        if enabled is None:
            AppConfig.set('vehicle_sync_enabled', 'true')
            enabled = 'true'
            logger.info(
                "vehicle_sync_enabled was unset and credentials exist — "
                "auto-enabling background sync")
        if enabled != 'true':
            return False

    logger.info("Starting vehicle sync service")
    _sync_running = True  # set before threads start so they see True immediately
    _sync_thread = threading.Thread(target=_sync_loop, args=(app,), daemon=True,
                                    name='sync-loop')
    _sync_thread.start()
    _nightly_thread = threading.Thread(target=_nightly_maintenance_loop, args=(app,), daemon=True,
                                       name='sync-nightly')
    _nightly_thread.start()
    # v3.0.67: heartbeat watchdog. Cheap; respawns _sync_thread if the
    # heartbeat goes stale (last-resort recovery when a hang slips
    # past the connector-level SDK-call timeouts).
    _watchdog_thread = threading.Thread(target=_sync_watchdog_loop, args=(app,), daemon=True,
                                        name='sync-watchdog')
    _watchdog_thread.start()
    return True


def stop_sync():
    """Stop the sync thread."""
    global _sync_running
    _sync_running = False


def is_running():
    """Check if sync is currently running."""
    return _sync_running
