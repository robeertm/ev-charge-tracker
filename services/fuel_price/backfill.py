"""Background recalculation: every charge gets its fuel price.

One run has two phases:

  fetch    the demand is formed first, then every source is asked ONCE:
           the countries of all charges (plus the home country) go to the
           weekly country loop (``sources.runner``, due-gated, so a run
           between two weekly checks costs nothing), the days and places of
           the charges in France, Spain and Italy go to the station-history
           adapters in one call per country. A point already read stays
           remembered (``fuel_backfill.points.json`` in the data folder), so
           a source is never loaded twice for the same day and place.
  compute  ``core.resolve`` for every charge whose stored row is missing or
           no longer matches its inputs (``inputs_hash``), in small batches:
           active car first, newest charges first, archived cars last. The
           session is clean before every network step and after every batch.

The state lives in AppConfig in two keys with one writer each:

  ``fuel_backfill_state``  the run's own progress (phase, cursor = last
                           charge id worked on, done, total, updated,
                           started_at, finished_at, last_error, ...), written
                           only by the run;
  ``fuel_backfill_user``   what the user said (``stopped``, ``stopped_at``,
                           ``started_at``), written only by ``stop`` and
                           ``start``.

Both are read, changed and written under one lock, and a writer only puts
its own fields back, so a run that saves its progress can never undo a stop
the user gave a moment earlier. The run looks at the stop after every batch
(also in the database, so a stop given in another worker counts). Nothing
starts a run while the stop stands - no beat, no sync, no saved charge, no
restart of the app; only ``start`` lifts it. A stopped or interrupted run
goes on after the cursor and then wraps round to the start, so nothing is
skipped.

The run is kicked by a recurring event (lesson "background work needs a
beat"): every vehicle sync, every saved charge (form, sync, import, wallbox
- one SQLAlchemy hook on ``Charge``), a change of the comparison car, plus a
slow loop of its own for installs without a connected car.

Consent: after the update the run waits for the confirmation in the dialog
(``give_consent``, the dialog of plan entry S7 or ``POST /api/fuel/backfill/
start``) - or starts by itself seven days after it first waited (self-healing
instead of a push). Before that nothing is fetched and nothing recomputed;
the report then honestly counts every charge as "fixed value".
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import threading
import time
from datetime import date, datetime, timedelta
from typing import Callable, Optional

from . import bridge, core

logger = logging.getLogger(__name__)

STATE_KEY = 'fuel_backfill_state'
USER_KEY = 'fuel_backfill_user'
CONSENT_KEY = 'fuel_backfill_consent'          # '' | 'yes'
CONSENT_AT_KEY = 'fuel_backfill_consent_at'
PENDING_KEY = 'fuel_backfill_pending_since'
AUTO_AFTER_DAYS = 7
BATCH = 25
PAUSE_S = 0.2                 # between two batches: readers get the database
MIN_KICK_INTERVAL_S = 600     # unforced kicks (every sync) at most this often
LOOP_TICK_S = 900
FIRST_DELAY_S = 180
POINTS_NAME = 'fuel_backfill.points.json'
STATION_RETRY_H = 24          # a station source that failed is asked again a day later
RETRY_FAILED_H = 6            # charges that failed in a run are tried again after this
#: the fields of ``fuel_backfill_state``; the run writes these and no other
RUN_FIELDS = ('phase', 'cursor', 'done', 'total', 'updated', 'kept', 'failed', 'started_at',
              'finished_at', 'last_error', 'running', 'reason', 'fetch', 'signature',
              'retry_at', 'paused')
#: the fields of ``fuel_backfill_user``; only stop() and start() write them
USER_FIELDS = ('stopped', 'stopped_at', 'started_at')
#: charge columns the fuel price depends on (day, place, car); a change
#: of anything else (CO2, price, kWh) leaves the stored row valid
CHARGE_FIELDS = ('date', 'location_lat', 'location_lon', 'vehicle_id', 'operator',
                 'location_name', 'operator_source', 'wallbox_charge_id')
#: levels that are a figure of a source (not an estimate, not the fixed value)
MEASURED = ('station', 'area', 'region', 'country', 'world')
#: ``inputs_hash`` of a stored row whose charge was edited since (day, place,
#: car): the question changed, so even a kept value may give way
EDITED = 'edited'
BACKUP_KEY = 'fuel_backfill_backup'
VEHICLE_FIELDS = ('fossil_ref_fuel', 'fossil_ref_label', 'fossil_ref_source',
                  'fossil_co2_per_km', 'fossil_l_per_100km', 'is_archived')

_lock = threading.Lock()
_state_lock = threading.RLock()   # read, change, write of the two state keys
_run_lock = threading.Lock()      # one run at a time in this process, whoever kicks it
_running = False
_again = False
_stop = threading.Event()
_last_kick = 0.0
_thread: Optional[threading.Thread] = None
_loop_started = False
_app = None
_dirty = False


# ── switches, state ─────────────────────────────────────────────────────
def env_disabled() -> bool:
    return (os.environ.get('EV_FUEL_BACKFILL') or '').strip().lower() in ('off', '0', 'false', 'no')


def _now() -> datetime:
    return datetime.now()


def _load(key: str) -> dict:
    from models.database import AppConfig
    try:
        doc = json.loads(AppConfig.get(key) or '{}')
        return doc if isinstance(doc, dict) else {}
    except (TypeError, ValueError):
        return {}


def _merge(key: str, fields: tuple, values: dict) -> dict:
    """Read ``key``, put back only ``fields`` from ``values``, write. Under
    the lock, so two writers never lose each other's fields."""
    from models.database import AppConfig
    with _state_lock:
        doc = _load(key)
        for f in fields:
            if f in values:
                doc[f] = values[f]
        AppConfig.set(key, json.dumps(doc, separators=(',', ':'), default=str))
        return doc


def load_state() -> dict:
    """The run's progress plus the user's word (``stopped_by_user``)."""
    with _state_lock:
        st = {k: v for k, v in _load(STATE_KEY).items() if k in RUN_FIELDS}
        st['stopped_by_user'] = user_stopped()
    return st


def save_state(st: dict) -> None:
    """The run saves its progress: only the run's own fields."""
    _merge(STATE_KEY, RUN_FIELDS, st)


def user_stopped() -> bool:
    """Did the user stop the run (and not start it again)? Read from the
    database every time, so it holds across workers and restarts."""
    return bool(_load(USER_KEY).get('stopped'))


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec='seconds') if dt else None


def _parse(s) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(s)) if s else None
    except ValueError:
        return None


# ── consent: the dialog, or seven days of silence ───────────────────────
def mark_pending(now: Optional[datetime] = None) -> None:
    """At boot: the run starts waiting for the confirmation now (once)."""
    from models.database import AppConfig
    if (AppConfig.get(CONSENT_KEY) or '') == 'yes':
        return
    if not AppConfig.get(PENDING_KEY):
        AppConfig.set(PENDING_KEY, _iso(now or _now()))


def give_consent(now: Optional[datetime] = None) -> None:
    from models.database import AppConfig
    AppConfig.set(CONSENT_KEY, 'yes')
    AppConfig.set(CONSENT_AT_KEY, _iso(now or _now()))


def consent(now: Optional[datetime] = None) -> dict:
    """``{'state': 'given'|'auto'|'pending', 'pending_since', 'auto_at'}``.
    ``auto`` = seven days passed without an answer: the run may start."""
    from models.database import AppConfig
    now = now or _now()
    since = _parse(AppConfig.get(PENDING_KEY))
    auto_at = since + timedelta(days=AUTO_AFTER_DAYS) if since else None
    if (AppConfig.get(CONSENT_KEY) or '') == 'yes':
        state = 'given'
    elif auto_at and now >= auto_at:
        state = 'auto'
    else:
        state = 'pending'
    return {'state': state, 'pending_since': _iso(since), 'auto_at': _iso(auto_at),
            'given_at': AppConfig.get(CONSENT_AT_KEY) or None}


def allowed(now: Optional[datetime] = None) -> bool:
    return not env_disabled() and consent(now)['state'] in ('given', 'auto')


# ── order and demand ────────────────────────────────────────────────────
def ordered_ids(active_vehicle_id=None) -> list:
    """Charge ids in working order: the active car (else the primary car)
    first, then the other cars, archived cars last; newest first inside."""
    from models.database import Charge, Vehicle, db
    archived = {v.id for v in Vehicle.query.filter_by(is_archived=True).all()}
    first = active_vehicle_id
    if not isinstance(first, int):
        try:
            from services.vehicle_figures import primary_vehicle_id
            first = primary_vehicle_id()
        except Exception:  # noqa: BLE001
            first = None
    rows = (db.session.query(Charge.id, Charge.vehicle_id)
            .order_by(Charge.date.desc(), Charge.id.desc()).all())
    rows.sort(key=lambda r: (r[1] in archived, r[1] != first))   # stable: date order kept
    return [r[0] for r in rows]


def _points_path(data_dir: Optional[str] = None) -> str:
    from .sources import runner
    return os.path.join(data_dir or runner._data_dir(), POINTS_NAME)


def _read_points(data_dir=None) -> dict:
    try:
        with open(_points_path(data_dir), encoding='utf-8') as fh:
            doc = json.load(fh)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_points(doc: dict, data_dir=None) -> None:
    path = _points_path(data_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(doc, fh, separators=(',', ':'))
    os.replace(tmp, path)


def _point_key(p) -> str:
    from .sources.stations import cell_centre
    lat, lon = cell_centre(p.lat, p.lon)
    return '%s|%.2f,%.2f' % (p.day.isoformat(), lat, lon)


def demand(ids: list) -> dict:
    """What the charges need, formed before anything is fetched:
    ``{'countries': set, 'points': {country: [Point]}}`` (points only for
    the countries a station-history adapter serves)."""
    from models.database import Charge, db
    from .sources import STATION_ADAPTERS
    from .sources.stations import Point
    station_cc = set()
    for m in STATION_ADAPTERS:
        station_cc |= set(m.COUNTRIES or ())
    countries, points = set(), {}
    seen = set()
    for i in range(0, len(ids), 200):
        for c in Charge.query.filter(Charge.id.in_(ids[i:i + 200])).all():
            cc, _reg, lat, lon = core._where(c)
            if not cc:
                continue
            countries.add(cc)
            day = core._charge_day(c)
            if cc in station_cc and lat is not None and day is not None:
                p = Point(day, lat, lon)
                k = (cc, _point_key(p))
                if k not in seen:
                    seen.add(k)
                    points.setdefault(cc, []).append(p)
        db.session.rollback()          # read only: no transaction stays open
    return {'countries': countries, 'points': points}


def _home_country() -> Optional[str]:
    try:
        from services import geo_region
        return geo_region.get_home()[0]
    except Exception:  # noqa: BLE001
        return None


# ── fetch ───────────────────────────────────────────────────────────────
def fetch_sources(need: dict, get: Optional[Callable] = None, data_dir: Optional[str] = None,
                  now: Optional[datetime] = None, stop: Optional[threading.Event] = None,
                  halt: Optional[Callable[[], bool]] = None) -> dict:
    """Ask every source once for the demand. Returns ``{'weekly': [...],
    'stations': {source: result}, 'errors': [...]}``; never raises."""
    from .sources import STATION_ADAPTERS, runner
    now = now or _now()
    halt = halt or _halt(stop)
    out = {'weekly': [], 'stations': {}, 'errors': []}
    core._end_transaction()
    try:
        if runner.auto_enabled():
            out['weekly'] = runner.run(sorted(need['countries']), bridge.sink, get=get,
                                       home=_home_country(), data_dir=data_dir, now=now)
            out['errors'] += ['%s: %s' % (r['source'], r.get('error'))
                              for r in out['weekly'] if r.get('result') == 'failed']
    except Exception as exc:  # noqa: BLE001
        out['errors'].append('weekly: %s' % str(exc)[:200])
        logger.warning('fuel prices: weekly sources failed: %s', exc)
    if not runner.auto_enabled():
        return out
    tried = _read_points(data_dir)
    spool = os.path.join(data_dir or runner._data_dir(), 'fuel_spool')
    off = runner.off_sources()
    for mod in STATION_ADAPTERS:
        if halt():
            break
        src = mod.SOURCE
        if src in off:
            continue
        mine = tried.setdefault(src, {})
        fail_until = _parse(mine.get('_fail_until'))
        if fail_until and now < fail_until:
            out['stations'][src] = {'result': 'waiting', 'until': mine['_fail_until']}
            continue
        for cc in sorted(set(mod.COUNTRIES or ()) & set(need['points'])):
            if halt():
                break
            pts = [p for p in need['points'][cc] if _point_key(p) not in mine]
            if not pts:
                out['stations'][src] = {'result': 'up_to_date'}
                continue
            report: dict = {}
            core._end_transaction()
            try:
                rows = mod.fetch({cc}, get or _station_get(), points=pts, report=report,
                                 spool_dir=spool)
                counts = bridge.sink(src, rows, mod.META, {'countries': [cc], 'stage': 1})
                done_days = set(report.get('days_done') or [p.day for p in pts])
                done_days = {d if isinstance(d, date) else core._as_date(d) for d in done_days}
                for p in pts:
                    if p.day in done_days:
                        mine[_point_key(p)] = 1
                mine.pop('_fail_until', None)
                out['stations'][src] = {'result': 'updated', 'points': len(pts), **counts}
            except Exception as exc:  # noqa: BLE001 - offline, blocked: keep what we have
                msg = str(exc)[:200] or exc.__class__.__name__
                mine['_fail_until'] = _iso(now + timedelta(hours=STATION_RETRY_H))
                out['stations'][src] = {'result': 'failed', 'error': msg}
                out['errors'].append('%s: %s' % (src, msg))
                logger.warning('fuel prices %s failed, keeping the old data: %s', src, msg)
    try:
        _write_points(tried, data_dir)
    except OSError as exc:
        logger.warning('fuel price points not saved: %s', exc)
    return out


def _station_get():
    from .sources import base
    return base.http_get


# ── compute ─────────────────────────────────────────────────────────────
def compute(ids: list, st: dict, stop: Optional[threading.Event] = None,
            save: Optional[Callable] = None, pause_s: float = PAUSE_S) -> dict:
    """``resolve`` for every charge in ``ids`` that is due, starting after
    ``st['cursor']`` and wrapping round. Updates ``st`` (cursor, done,
    updated, kept) after every batch. Returns ``st``.

    Only ``charge_fuel_ref`` and its log are written, never a charge: its
    cost, a typed or confirmed amount, an invoice or a frozen tariff price
    stay as they are (checked before every commit). A stored figure is
    kept unless the charge itself changed or a more exact one arrived
    (``decide``)."""
    _install_guard()
    _guard.on = True
    try:
        return _compute(ids, st, stop, save, pause_s)
    finally:
        _guard.on = False


def _compute(ids, st, stop, save, pause_s) -> dict:
    from models.database import Charge, Vehicle, db
    halt = _halt(stop)
    start = 0
    cur = st.get('cursor')
    if cur in ids:
        start = ids.index(cur) + 1
    order = ids[start:] + ids[:start]
    for i in range(0, len(order), BATCH):
        if halt():
            break
        part = order[i:i + BATCH]
        charges = {c.id: c for c in Charge.query.filter(Charge.id.in_(part)).all()}
        vehicles = {}
        pending = []          # (charge, ref) of this batch, not committed yet
        failed = []
        changed = kept = 0
        for cid in part:
            c = charges.get(cid)
            if c is None:
                continue
            try:
                vid = c.vehicle_id
                if vid not in vehicles:
                    vehicles[vid] = db.session.get(Vehicle, vid) if vid is not None else None
                if not core.is_current(c, vehicles[vid]):
                    ref = core.resolve(c, vehicles[vid])
                    pending.append((c, ref))
                    what = store(c, ref)
                    changed += what in ('new', 'replaced')
                    kept += what == 'kept'
            except Exception as exc:  # noqa: BLE001 - one bad row must not stop the run
                failed.append(cid)
                st['last_error'] = 'charge %s: %s' % (cid, str(exc)[:160])
                logger.warning('fuel price for charge %s failed: %s', cid, exc)
                # the rollback throws away the whole open batch: put the rows
                # already worked out back, only the bad one stays out
                db.session.rollback()
                vehicles = {}
                pending, changed, kept = _restore([p for p in pending if p[0].id != cid], failed)
            st['cursor'] = cid
            st['done'] = int(st.get('done') or 0) + 1
        try:
            _no_charge_written()
            db.session.commit()
        except Exception as exc:  # noqa: BLE001
            db.session.rollback()
            failed += [c.id for c, _ref in pending]
            pending, changed, kept = [], 0, 0
            st['last_error'] = 'batch: %s' % str(exc)[:160]
            logger.warning('fuel price batch not saved: %s', exc)
        st['updated'] = int(st.get('updated') or 0) + changed
        st['kept'] = int(st.get('kept') or 0) + kept
        if failed:
            st['failed'] = sorted(set(st.get('failed') or []) | set(failed))
        if save:
            save(st)
        if pause_s:
            time.sleep(pause_s)
    return st


def _restore(pending: list, failed: list) -> tuple:
    """After a rollback: write the batch's good rows again (same decisions,
    the rollback put every row back where it was)."""
    from models.database import db
    changed = kept = 0
    try:
        for c, ref in pending:
            what = store(c, ref)
            changed += what in ('new', 'replaced')
            kept += what == 'kept'
        return pending, changed, kept
    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        failed += [c.id for c, _ref in pending]
        logger.warning('fuel price rows of the batch not restored: %s', exc)
        return [], 0, 0


def _billed(charge) -> bool:
    return bool((getattr(charge, 'invoice_mark', None) or '').strip()
                or getattr(charge, 'invoice_item_id', None))


def _same(row, ref) -> bool:
    def r(x):
        return None if x is None else round(float(x), 4)
    return (r(row.price_local) == r(ref.price_local) and r(row.price_app) == r(ref.price_app)
            and (row.level, row.source, row.currency, row.unit, row.fuel, row.grade)
            == (ref.level, ref.source, ref.currency, ref.unit, ref.fuel, ref.grade))


def decide(row, ref, charge) -> tuple:
    """What a recalculation may do with a stored row: ``('new', None)``,
    ``('same', None)``, ``('keep', None)`` or ``('replace', reason)``.

    A value typed by hand (source ``manual``) always stays. When the charge
    itself changed (``EDITED``, other fuel, grade or app currency) the new
    answer counts. Otherwise new price data never rewrites a figure that is
    there: a measured one only gives way to a more exact level, and on a
    billed charge not even then; an estimate or the fixed value give way."""
    if row is None:
        return 'new', None
    if _same(row, ref):
        return 'same', None
    if (row.source or '') == 'manual':
        return 'keep', None
    if (row.inputs_hash == EDITED or row.fuel != ref.fuel or (row.grade or '') != (ref.grade or '')
            or (row.app_currency or '') != (ref.app_currency or '')):
        return 'replace', 'inputs'
    if row.level in MEASURED:
        if _billed(charge) or not ref.stage or not row.stage or ref.stage >= row.stage:
            return 'keep', None
        return 'replace', 'better'
    if _billed(charge) and row.level != 'fixed':
        return 'keep', None
    return 'replace', 'data'


def store(charge, ref, now: Optional[datetime] = None) -> str:
    """Write ``ref`` for ``charge`` as ``decide`` allows (no commit).
    A replacement leaves a line with the old and the new value in
    ``charge_fuel_ref_log``; a kept row only takes the new ``inputs_hash``,
    so the next run finds it current and changes nothing. Returns ``new``,
    ``same``, ``kept`` or ``replaced``."""
    from models.database import ChargeFuelRef, ChargeFuelRefLog, db
    row = db.session.get(ChargeFuelRef, charge.id)
    what, reason = decide(row, ref, charge)
    if what in ('same', 'keep'):
        row.inputs_hash = ref.inputs_hash
        return 'kept' if what == 'keep' else 'same'
    if what == 'replace':
        db.session.add(ChargeFuelRefLog(
            charge_id=charge.id, at=now or _now(), reason=reason,
            old_price=row.price_app, old_level=row.level, old_source=row.source,
            new_price=ref.price_app, new_level=ref.level, new_source=ref.source))
    core.store_ref(charge.id, ref, now=now, commit=False)
    return 'new' if what == 'new' else 'replaced'


_guard = threading.local()        # set while this thread computes
_guard_installed = False


def _install_guard() -> None:
    """Before every flush of the run's thread (also the automatic one a
    query triggers): no charge may be in it."""
    global _guard_installed
    if _guard_installed:
        return
    from sqlalchemy import event
    from models.database import db

    @event.listens_for(db.session, 'before_flush')
    def _check(session, flush_context, instances):  # noqa: ARG001
        if getattr(_guard, 'on', False):
            _no_charge_written(session)
    _guard_installed = True


def _no_charge_written(session=None) -> None:
    """The run writes fuel prices only: a charge that is new, deleted or
    changed in its session means a bug - the batch is not saved."""
    from models.database import Charge, db
    s = session if session is not None else db.session
    bad = [o for o in s.new if isinstance(o, Charge)] + [o for o in s.deleted if isinstance(o, Charge)]
    bad += [o for o in s.dirty if isinstance(o, Charge) and s.is_modified(o)]
    if bad:
        raise RuntimeError('the fuel price run must not change charges (%s)'
                           % ', '.join(str(getattr(o, 'id', '?')) for o in bad[:5]))


def backup_once(now: Optional[datetime] = None) -> dict:
    """Before the first run: one consistent copy of the database
    (``backups/ev_tracker-pre-fuel-price-<stamp>.db`` next to it). Its
    path and time stay in ``fuel_backfill_backup``; later runs find it and
    copy nothing. Raises when the copy fails, so nothing is recomputed
    without it (the beat tries again)."""
    from models.database import AppConfig, db
    from . import schema
    doc = _load(BACKUP_KEY)
    if doc.get('at'):
        return doc
    now = now or _now()
    path = schema._db_path(db)
    out = None
    if path:
        from services.db_guard import copy_live_db
        folder = os.path.join(os.path.dirname(os.path.abspath(path)), 'backups')
        os.makedirs(folder, exist_ok=True)
        out = copy_live_db(path, os.path.join(
            folder, 'ev_tracker-pre-fuel-price-%s.db' % now.strftime('%Y%m%d-%H%M%S')))
        os.chmod(out, 0o600)
        logger.info('fuel price run: safety copy %s', os.path.basename(out))
    doc = {'at': _iso(now), 'backup': out}
    AppConfig.set(BACKUP_KEY, json.dumps(doc))
    return doc


def _halt(stop: Optional[threading.Event]) -> Callable[[], bool]:
    """Stop wanted? The event of this process, or the user's stop in the
    database (another worker, or a stop given while this run was busy)."""
    def halt() -> bool:
        if stop is not None and stop.is_set():
            return True
        try:
            return user_stopped()
        except Exception:  # noqa: BLE001
            return False
    return halt


# ── the run ─────────────────────────────────────────────────────────────
def signature() -> str:
    """Cheap fingerprint of everything that makes stored rows due: price
    data generation, number/newest charges and stored rows, the fixed value,
    currency, grade, home and the comparison fuel of every car."""
    from models.database import AppConfig, Charge, ChargeFuelRef, Vehicle, db
    from sqlalchemy import func
    from services import vehicle_figures as VF
    n, top = db.session.query(func.count(Charge.id), func.max(Charge.id)).one()
    refs = db.session.query(func.count(ChargeFuelRef.charge_id)).scalar()
    cars = [(v.id, VF.fossil_fuel(v), bool(v.is_archived))
            for v in Vehicle.query.order_by(Vehicle.id).all()]
    doc = [core.generation(), n, top, refs, list(VF.fuel_price()), core.app_currency(),
           AppConfig.get(core.GRADE_KEY) or '', AppConfig.get('home_country') or '',
           AppConfig.get('home_region') or '', core.derived_home() or '', cars]
    return hashlib.sha256(json.dumps(doc, default=str).encode()).hexdigest()[:24]


def run_once(get: Optional[Callable] = None, data_dir: Optional[str] = None,
             now: Optional[datetime] = None, reason: str = 'manual',
             stop: Optional[threading.Event] = None, fetch: bool = True,
             pause_s: float = PAUSE_S, active_vehicle_id=None) -> dict:
    """One full run in the calling thread (inside an app context). The
    thread wrapper and the tests both use it. Returns the final state.
    Two triggers at the same moment make one run: the second one returns
    the state at once (``busy``)."""
    if not _run_lock.acquire(blocking=False):
        st = load_state()
        st['busy'] = True
        return st
    try:
        return _run_once(get, data_dir, now, reason, stop, fetch, pause_s, active_vehicle_id)
    finally:
        _run_lock.release()


def _run_once(get, data_dir, now, reason, stop, fetch, pause_s, active_vehicle_id) -> dict:
    global _dirty
    bridge.ensure_registered()
    now = now or _now()
    halt = _halt(stop)
    st = load_state()
    if st.get('stopped_by_user'):
        return st                      # the user's stop stands until start()
    resume = st.get('phase') in ('fetch', 'compute') and not st.get('finished_at')
    if not resume:
        st = {'cursor': None, 'done': 0, 'updated': 0, 'kept': 0, 'failed': [],
              'started_at': _iso(now)}
    st.update({'running': True, 'paused': False, 'reason': reason, 'last_error': None,
               'finished_at': None})
    _dirty = False
    ids = ordered_ids(active_vehicle_id)
    st['total'] = len(ids)
    st['phase'] = 'fetch'
    save_state(st)
    try:
        backup_once(now)               # before anything is recomputed, once
        if fetch:
            res = fetch_sources(demand(ids), get=get, data_dir=data_dir, now=now, stop=stop,
                                halt=halt)
            if res['errors']:
                st['last_error'] = '; '.join(res['errors'])[:400]
            st['fetch'] = {'weekly': [{k: r.get(k) for k in ('source', 'result', 'rows')}
                                      for r in res['weekly']],
                           'stations': res['stations']}
        if halt():
            return _paused(st)
        # one pass over all charges: after the cursor first (an interrupted
        # run goes on where it stopped), then wrapped round to the start
        st.update({'phase': 'compute', 'done': 0, 'failed': []})
        save_state(st)
        compute(ids, st, stop=stop, save=save_state, pause_s=pause_s)
        if halt():
            return _paused(st)
        failed = st.get('failed') or []
        st.update({'phase': 'idle', 'running': False, 'finished_at': _iso(_now()),
                   'cursor': None, 'signature': signature(),
                   # charges that failed are tried again later by the beat
                   'retry_at': _iso(_now() + timedelta(hours=RETRY_FAILED_H)) if failed else None})
        save_state(st)
        return st
    except Exception as exc:  # noqa: BLE001
        from models.database import db
        db.session.rollback()
        st.update({'running': False, 'last_error': str(exc)[:400]})
        save_state(st)
        logger.exception('fuel price backfill failed')
        return st


def _paused(st: dict) -> dict:
    st.update({'running': False, 'paused': True})
    save_state(st)
    st['stopped_by_user'] = user_stopped()
    return st


def _thread_main(app, reason: str) -> None:
    global _running, _again
    try:
        while True:
            with app.app_context():
                run_once(reason=reason, stop=_stop)
            with _lock:
                # a start given while this run was still busy (also right
                # after a stop) cleared the event and asked for one more pass
                if _again and not _stop.is_set():
                    _again = False
                    reason = 'again'
                    continue
                _again = False
                _running = False
                break
    except Exception:  # noqa: BLE001
        logger.exception('fuel price backfill thread')
    finally:
        with _lock:
            _running = False


def kick(app=None, reason: str = 'kick', force: bool = False) -> bool:
    """Start a run in the background when allowed. ``force`` (the start
    button, consent, a changed comparison car, an interrupted run) ignores
    the throttle - never the user's stop: while it stands nothing starts,
    only ``start`` lifts it. Returns True when a run was started or queued."""
    global _running, _again, _last_kick, _thread
    app = app or _app
    if app is None or 'pytest' in sys.modules and not getattr(app, '_fuel_backfill_threads', False):
        return False
    with app.app_context():
        if not allowed() or user_stopped():
            return False
    with _lock:
        if _running:
            # one more pass after the current one; a start (force) also
            # takes back a stop the busy run has not reached yet
            _again = True
            if force:
                _stop.clear()
            return True
        if not force and _last_kick and time.time() - _last_kick < MIN_KICK_INTERVAL_S:
            return False
        _running = True
        _last_kick = time.time()
        _stop.clear()
        _thread = threading.Thread(target=_thread_main, args=(app, reason), daemon=True,
                                   name='fuel-backfill')
        _thread.start()
        return True


def stop(now: Optional[datetime] = None) -> dict:
    """Stop the run after the current batch; it goes on later from the
    cursor (``start``). Until then nothing starts it again: not the beat,
    not a sync or a saved charge, not a restart of the app."""
    global _again
    with _lock:
        _again = False
        _stop.set()
    _merge(USER_KEY, USER_FIELDS, {'stopped': True, 'stopped_at': _iso(now or _now())})
    return status(now)


def start(app=None, now: Optional[datetime] = None) -> dict:
    """The start button / the dialog's yes: consent, lift the stop, then a
    run now (or right after the one still busy)."""
    give_consent(now)
    _merge(USER_KEY, USER_FIELDS, {'stopped': False, 'started_at': _iso(now or _now())})
    started = kick(app, reason='start', force=True)
    out = status(now)
    out['started'] = started
    return out


def is_running() -> bool:
    return _running


def status(now: Optional[datetime] = None) -> dict:
    """Progress for ``GET /api/fuel/backfill``."""
    st = load_state()
    user = _load(USER_KEY)
    total = int(st.get('total') or 0)
    done = int(st.get('done') or 0)
    stopped = bool(user.get('stopped'))
    return {'running': bool(_running), 'phase': st.get('phase') or 'idle',
            'done': done, 'total': total, 'updated': int(st.get('updated') or 0),
            'kept': int(st.get('kept') or 0), 'backup_at': _load(BACKUP_KEY).get('at'),
            'failed': len(st.get('failed') or []),
            'percent': round(min(done, total) / total * 100, 1) if total else 0.0,
            'cursor': st.get('cursor'), 'started_at': st.get('started_at'),
            'finished_at': st.get('finished_at'), 'last_error': st.get('last_error'),
            'stop_requested': stopped and bool(_running),
            'stopped_by_user': stopped, 'stopped_at': user.get('stopped_at') if stopped else None,
            'fetch': st.get('fetch') or {}, 'consent': consent(now),
            'env_disabled': env_disabled()}


# ── the beat ────────────────────────────────────────────────────────────
def tick(app) -> Optional[str]:
    """One look for the slow loop: the live source's due request, then a
    run when something changed since the last finished one (or a run was
    interrupted). Returns what was done."""
    with app.app_context():
        if not allowed():
            return None
        _live_tick()
        st = load_state()
        if st.get('stopped_by_user'):
            return None
        interrupted = st.get('phase') in ('fetch', 'compute') and not st.get('finished_at')
        retry = _parse(st.get('retry_at'))
        retry_due = bool(retry and _now() >= retry)
        if not (_dirty or interrupted or retry_due or st.get('signature') != signature()):
            return None
    return 'started' if kick(app, reason='tick', force=interrupted or retry_due) else None


def _describe(charge_id):
    """The live source's view of a charge: day, position, fuel, grade."""
    from models.database import Charge, Vehicle, db
    c = db.session.get(Charge, int(charge_id))
    if c is None:
        return None
    _cc, _reg, lat, lon = core._where(c)
    if lat is None:
        return None
    v = db.session.get(Vehicle, c.vehicle_id) if c.vehicle_id else None
    fuel = core._fuel_of(v)
    grade = core.grades_for(fuel)[0] if core.grades_for(fuel) else None
    back = {'e5': ('petrol', 'ron95'), 'e10': ('petrol', 'e10'), 'diesel': ('diesel', 'standard')}
    fg = back.get(grade)
    if fg is None:
        return None
    return {'day': core._charge_day(c), 'lat': lat, 'lon': lon, 'fuel': fg[0], 'grade': fg[1]}


def _live_tick() -> None:
    try:
        from .sources import tankerkoenig
        core._end_transaction()
        tankerkoenig.tick(_describe, bridge.sink)
    except Exception:  # noqa: BLE001
        logger.debug('live fuel price tick', exc_info=True)


def start_loop(app) -> bool:
    """The slow loop (once per process; not under the test runner) and the
    hooks on charges and cars."""
    global _loop_started, _app
    _app = app
    install_hooks()
    if _loop_started or 'pytest' in sys.modules or env_disabled():
        return False
    _loop_started = True

    def _loop():
        time.sleep(FIRST_DELAY_S)
        while True:
            try:
                tick(app)
            except Exception:  # noqa: BLE001
                logger.debug('fuel backfill loop', exc_info=True)
            time.sleep(LOOP_TICK_S)

    threading.Thread(target=_loop, daemon=True, name='fuel-backfill-loop').start()
    return True


# ── hooks: a saved charge or a changed comparison car ───────────────────
_hooks_installed = False


def _changed(target, fields) -> bool:
    from sqlalchemy import inspect
    try:
        attrs = inspect(target).attrs
        return any(attrs[f].history.has_changes() for f in fields if f in attrs)
    except Exception:  # noqa: BLE001
        return True


def install_hooks() -> None:
    """One SQLAlchemy hook for every way a charge is saved (form, sync,
    import, wallbox): new or moved charges make the stored rows due and kick
    a run after the commit; a new charge also books the live price (when the
    user switched that source on)."""
    global _hooks_installed
    if _hooks_installed:
        return
    from sqlalchemy import event
    from models.database import Charge, Vehicle, db
    _hooks_installed = True

    def _note(session, key, value):
        session.info.setdefault(key, []).append(value)

    @event.listens_for(Charge, 'after_insert')
    def _ins(mapper, connection, target):  # noqa: ARG001
        from sqlalchemy.orm import object_session
        s = object_session(target)
        if s is not None:
            _note(s, 'fuel_new', (target.id, core._as_date(target.date)))

    @event.listens_for(Charge, 'after_update')
    def _upd(mapper, connection, target):  # noqa: ARG001
        from sqlalchemy.orm import object_session
        s = object_session(target)
        if s is not None and _changed(target, CHARGE_FIELDS):
            _note(s, 'fuel_changed', target.id)
            # in the same transaction as the edit: the stored fuel price
            # answered another question, the run may replace even a kept one
            try:
                connection.execute(db.text(
                    'UPDATE charge_fuel_ref SET inputs_hash = :m WHERE charge_id = :i'),
                    {'m': EDITED, 'i': target.id})
            except Exception:  # noqa: BLE001 - a hook must never break a save
                logger.debug('fuel price row of charge %s not marked', target.id, exc_info=True)

    @event.listens_for(Vehicle, 'after_update')
    def _veh(mapper, connection, target):  # noqa: ARG001
        from sqlalchemy.orm import object_session
        s = object_session(target)
        if s is not None and _changed(target, VEHICLE_FIELDS):
            _note(s, 'fuel_car', target.id)

    @event.listens_for(db.session, 'after_commit')
    def _commit(session):
        new = session.info.pop('fuel_new', None)
        changed = session.info.pop('fuel_changed', None)
        car = session.info.pop('fuel_car', None)
        if not (new or changed or car):
            return
        mark_dirty()
        if new:
            # the session cannot run SQL inside after_commit: a fresh context
            try:
                from flask import current_app
                ctx_app = _app or current_app._get_current_object()
                with ctx_app.app_context():
                    _book_live(new)
            except Exception:  # noqa: BLE001
                logger.debug('live fuel price booking', exc_info=True)
        try:
            kick(reason='car' if car else 'charge', force=bool(car))
        except Exception:  # noqa: BLE001 - a hook must never break a save
            logger.debug('fuel backfill kick after commit', exc_info=True)

    @event.listens_for(db.session, 'after_rollback')
    def _rollback(session):
        for k in ('fuel_new', 'fuel_changed', 'fuel_car'):
            session.info.pop(k, None)


def mark_dirty() -> None:
    global _dirty
    _dirty = True


def _book_live(new: list) -> None:
    try:
        from .sources import tankerkoenig
        for cid, day in new:
            if cid is not None and day is not None:
                tankerkoenig.schedule(cid, day)
    except Exception:  # noqa: BLE001
        logger.debug('live fuel price booking', exc_info=True)


def on_vehicle_sync(app=None) -> bool:
    """The recurring beat: every vehicle sync (throttled)."""
    try:
        return kick(app, reason='sync')
    except Exception:  # noqa: BLE001
        logger.debug('fuel backfill kick on sync', exc_info=True)
        return False
