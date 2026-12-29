"""Driving log / trips service.

Derives parking events from VehicleSync rows and groups them into trips.

Park-event lifecycle:
- A new ParkingEvent is opened the first time we see the car at a fresh
  location (>100 m from the last open one).
- The previous open event is closed (departed_at + odometer_departed +
  soc_departed) the moment movement is detected.
- The latest event for a fully-stopped car stays open with departed_at = NULL.

Trips are derived implicitly: each closed parking event has a successor
event whose arrival defines the trip end. Trip distance = odo difference.

We deliberately do NOT compute trip duration or average speed: with a
sparse polling cadence (even in smart mode) the "arrived_at" of the next
event can be up to the polling interval late, so any duration/speed
figure would mislead. Km from the odometer is rock-solid — that's what
we report.
"""
from __future__ import annotations

import bisect
import json
import logging
import math
from datetime import datetime, timedelta
from typing import Optional

from models.database import db, ParkingEvent, AppConfig, VehicleTrip

logger = logging.getLogger(__name__)


# Move thresholds (meters) — small enough to catch real movement but large
# enough that GPS noise from a stationary car doesn't open new events.
MOVE_THRESHOLD_M = 100.0
SAME_PLACE_M = 80.0  # within this radius we consider it "the same spot"

# Maximum age (minutes) of the ECU-side GPS timestamp before we treat a
# sync as "no reliable location". Hyundai/Bluelink cached responses often
# echo the last-known GPS for hours after the car went to sleep — without
# this filter the parking-event state machine reacts to those echoes as
# if they were live reports. 30 min is a generous upper bound: smart-mode
# polling runs every 10 min, so legitimate fresh data is typically 0–20
# min old. Anything older has a very high prior of being a cache echo.
STALE_GPS_MAX_MIN = 30.0

# How long an origin PE may sit without a fresh-GPS confirmation before its
# trip-render origin label degrades to ``'unknown'``. Hyundai Bluelink
# returns cache-echoed GPS with a stale ``gps_ts`` for hours while the car
# is parked, so the PE's ``last_seen_at`` is only advanced on truly fresh
# syncs. When the last fresh-GPS confirmation for the origin PE is more
# than this many minutes before ``departed_at``, we don't actually know
# whether the car was still at the labelled spot at drive start — the
# odometer being unchanged is strong circumstantial evidence, but the
# user's rule is "honest over clever": without a fresh GPS lock, render
# the origin as Unknown. Kia/UVO bumps ``last_seen_at`` on every cached
# read (its GPS is always fresh), so this never fires for Kia.
ORIGIN_SILENCE_MAX_MIN = 60.0

# A position whose coordinate did not move by more than this across an
# odometer advance was never re-measured: a real new fix after the car drove
# lands metres away, a frozen one is the same float to the last digit.
UNCHANGED_FIX_M = 1.0

# How far back the motion check looks for the car's latest odometer advance.
MOTION_LOOKBACK_H = 24.0

# A stop is only a stop once the car was seen standing at its odometer
# reading for this long. The forced refresh a few seconds after a detected
# move proves nothing.
STAND_CONFIRM_MIN = 5.0

# A stop that was never seen standing and is followed within this many
# minutes by a further odometer advance was a point the car drove through:
# it moves along with the car instead of becoming a stop of its own. Longer
# gaps may hide a real stop between two polls, so they keep the old split.
ROLL_MAX_GAP_MIN = 20.0

# A source that reports the speed while the car drives (Home Assistant
# integrations with live data, measured on an XPENG: one row every five
# seconds while driving) can show the car mid-drive at a poll. At or above
# this speed the car was moving, so that poll is never where it stopped.
MOVING_KMH = 5.0

# A stop that began at a poll where the car was moving may roll forward
# across a longer gap: one failed poll in a 10-minute cadence makes 20 min
# (measured: 20.5 min after a Home Assistant timeout cut a commute in two).
ROLL_MAX_GAP_MOVING_MIN = 60.0

# Below this a stop is not a stop unless something proves it (parked status,
# charging, a charge record). Measured on a 10-minute source: every real stop
# lasted 10 min or more, the artefacts were 5 s and 50 s (arrival poll plus
# the forced refresh seconds later), traffic lights stay under a minute.
MIN_STOP_MIN = 3.0

# Two stops at the same place in a row are one stop when the odometer moved
# by at most this much between them and the gap is short: the source's
# integer odometer ticks up once more a few minutes after parking
# (measured: +1 km 8 and 22 min after arrival while the car reported parked).
MERGE_SAME_PLACE_MAX_KM = 1
MERGE_SAME_PLACE_MAX_GAP_MIN = 60.0

# Status words a source uses for a parked car (Home Assistant XPENG
# integration: ``polling_status`` Silent / Parked, Active while driving).
PARKED_STATUSES = frozenset({'silent', 'parked'})

# ... and the status word while it drives.
DRIVING_STATUSES = frozenset({'active'})

# How far back the stop consolidation looks on start-up.
CONSOLIDATE_DAYS = 30

# v3.0.242: a poll that shows a FRESH position away from the stop the car left
# (and speed zero) dates the arrival at that position's own stamp. "Away" is
# twice the radius of a named place (``NAMED_PLACE_M``): clearly another
# place, not GPS jitter at the old one. The stamp may be at most this old —
# an older one is a frozen reading, not an arrival.
ARRIVAL_POSITION_AWAY_M = 300.0
ARRIVAL_POSITION_MAX_AGE_MIN = 15.0


def _odometer_changed_at(raw) -> Optional[datetime]:
    """When the source's odometer last changed value (naive local), if the
    connector recorded it (Home Assistant: the entity's ``last_changed``)."""
    if not raw:
        return None
    try:
        d = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None
    if not isinstance(d, dict):
        return None
    from services.vehicle.gps_time import to_local_naive
    return to_local_naive(d.get('odometer_changed_at'))


def _position_stamp(sync) -> Optional[datetime]:
    """When the source's POSITION last changed value (naive local), if the
    connector recorded it (Home Assistant: ``last_changed`` of the
    latitude/longitude entities). Unlike the sync's fix time — for a source
    like the XPENG integration only the car's last data update — it says how
    old the coordinate really is."""
    from services.vehicle.gps_time import to_local_naive
    v = _raw_dict(sync).get('position_changed_at')
    return to_local_naive(v) if v else None


POSITION_AGE_MIN_SHOWN = 5


def position_age_minutes(sync, now=None) -> Optional[int]:
    """Age in whole minutes of the car's coordinate, for the "Position vor
    18 min" hint; ``None`` when nothing should be shown.

    Only for sources that record when the position last changed (Home
    Assistant: ``position_changed_at``); push and live sources are untouched.
    Quiet for a fresh position (5 min or less) and for a parked, quiet car:
    one that reports standing, or whose odometer has not moved since the
    position changed (an unchanged coordinate is then simply correct)."""
    if sync is None:
        return None
    stamp = _position_stamp(sync)
    if stamp is None:
        return None
    from services.vehicle.gps_time import to_local_naive
    now = now or datetime.now()
    age = (now - stamp).total_seconds() / 60.0
    if age <= POSITION_AGE_MIN_SHOWN:
        return None
    if reports_standing(sync):
        return None
    odo_at = _raw_dict(sync).get('odometer_changed_at')
    odo_at = to_local_naive(odo_at) if odo_at else None
    if odo_at is not None and odo_at <= stamp:
        return None
    return int(age)


def _raw_dict(sync) -> dict:
    raw = getattr(sync, 'raw_json', None)
    if not raw:
        return {}
    try:
        d = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return {}
    return d if isinstance(d, dict) else {}


def reported_speed(sync) -> Optional[float]:
    """Speed (km/h) the source reported with this sync, ``None`` if unknown."""
    if sync is None:
        return None
    v = _raw_dict(sync).get('speed_kmh')
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _status_word(sync) -> str:
    v = _raw_dict(sync).get('polling_status')
    return str(v).strip().lower() if v else ''


def reports_standing(sync) -> bool:
    """Does this sync itself prove the car stood still?

    Speed reported as zero and, where the source names its state, a parked
    state. A zero speed during an 'Active' state is a traffic light."""
    speed = reported_speed(sync)
    if speed is None or speed >= 1.0:
        return False
    word = _status_word(sync)
    return not word or word in PARKED_STATUSES


def _arrival_sync(evt):
    """The sync that opened ``evt`` (first one at its arrival odometer)."""
    from models.database import VehicleSync
    if evt is None or evt.arrived_at is None:
        return None
    q = VehicleSync.query.filter(
        VehicleSync.timestamp >= evt.arrived_at - timedelta(seconds=1),
        VehicleSync.timestamp <= evt.arrived_at + timedelta(
            minutes=ARRIVAL_POSITION_MAX_AGE_MIN + 5))
    if evt.vehicle_id is not None:
        q = q.filter(VehicleSync.vehicle_id == evt.vehicle_id)
    if evt.odometer_arrived is not None:
        q = q.filter(VehicleSync.odometer_km == evt.odometer_arrived)
    return q.order_by(VehicleSync.timestamp.asc(), VehicleSync.id.asc()).first()


def _moving_at_poll(sync) -> bool:
    """Does this poll itself show the car driving?

    A reported speed at or above ``MOVING_KMH``, or a source that names its
    state and says it is driving ('Active' on the Home Assistant XPENG
    integration, whose speed reads 0.0 at every poll — measured 10.12.2026:
    a poll with status Active and the odometer changed 20 s before)."""
    if sync is None:
        return False
    speed = reported_speed(sync)
    if speed is not None and speed >= MOVING_KMH:
        return True
    return _status_word(sync) in DRIVING_STATUSES


def _arrived_moving(evt) -> bool:
    return _moving_at_poll(_arrival_sync(evt))


def reports_in_motion(sync) -> bool:
    """Does the source itself say the car is driving at this poll?

    The official Skoda API names the parking state (``IN_MOTION`` / ``PARKED``)
    and sends no position while the car is in motion. A poll in that state
    is no stop, whatever the odometer shows (v3.0.312)."""
    return str(_raw_dict(sync).get('parking_state') or '').upper() == 'IN_MOTION'


def reports_parked_position(sync) -> bool:
    """Is the position of this poll the car's current parking spot, said so
    by the source itself?

    The official Skoda API sends a position only while the car is parked and
    names that state; it never re-serves an older spot as a cache echo, and it
    sends no fix time we could check instead. Such a position needs no
    freshness or teleport guard — a car driving home again really is home
    again (v3.0.312). Sources without a named parking state: always False."""
    if sync is None or sync.location_lat is None or sync.location_lon is None:
        return False
    if not sync.location_lat and not sync.location_lon:
        return False
    return str(_raw_dict(sync).get('parking_state') or '').upper() == 'PARKED'


def _odo_tick_while_standing(open_evt, sync) -> bool:
    """Is a +1 km step on ``sync`` the odometer catching up on a parked car?

    Measured on an XPENG via Home Assistant: the integer odometer stepped
    623 → 624 eight minutes after arrival and 632 → 633 twenty-two minutes
    after arrival, both while the car reported 'Silent'/'Parked' at speed 0.
    Read as movement, the first rolled the stop forward to the poll after the
    step (a stop of 50 s) and the second cut one stop in two.
    """
    if open_evt is None or open_evt.departed_at is not None:
        return False
    odo = open_evt.odometer_departed or open_evt.odometer_arrived
    if odo is None or sync.odometer_km is None or sync.timestamp is None:
        return False
    if not (0 < sync.odometer_km - odo <= MERGE_SAME_PLACE_MAX_KM):
        return False
    # v3.0.236: ONE catch-up step, not a staircase. Measured 10.12.2026: 713 →
    # 714 → 715 over two polls (a 2 km drive to the shop in five minutes) was
    # taken step by step for two ticks of a parked car, so the drive and the
    # shop stop vanished. The reading may be at most ``MERGE_SAME_PLACE_MAX_KM``
    # above the one the car ARRIVED with, however many polls it took.
    if (open_evt.odometer_arrived is not None
            and sync.odometer_km - open_evt.odometer_arrived > MERGE_SAME_PLACE_MAX_KM):
        return False
    # A stop opened while the car was still rolling has no parked car to
    # catch up: the next step is the drive going on.
    if _arrived_moving(open_evt):
        return False
    speed = reported_speed(sync)
    if speed is None or speed >= 1.0:
        return False
    word = _status_word(sync)
    if word:
        if word not in PARKED_STATUSES:
            return False
    else:
        confirm = (open_evt.arrived_at or sync.timestamp) + timedelta(minutes=STAND_CONFIRM_MIN)
        if open_evt.last_seen_at is None or open_evt.last_seen_at < confirm:
            return False
    if _records_own_trips(getattr(open_evt, 'vehicle_id', None)):
        return False
    # A new fix somewhere else says the car did move.
    if (open_evt.label != 'unknown' and sync.location_lat is not None
            and sync.location_lon is not None
            and sync.location_last_updated_at is not None
            and open_evt.arrived_at is not None
            and sync.location_last_updated_at > open_evt.arrived_at
            and _haversine_m(float(open_evt.lat), float(open_evt.lon),
                             float(sync.location_lat), float(sync.location_lon))
            > SAME_PLACE_M):
        return False
    return True


def _tick_was_drive_start(open_evt, sync) -> bool:
    """Did the odometer climb on past the one step ``_odo_tick_while_standing``
    allows, shortly after that step was absorbed?

    Then the step was no catch-up: the car had begun to drive (measured
    10.12.2026: 713 → 714 at 16:05, 715 at 16:15 — the drive to the shop took
    its first kilometre as a tick). The stop's departure odometer goes back to
    the arrival reading so the trip counts every kilometre.
    """
    if open_evt is None or open_evt.departed_at is not None:
        return False
    arr, dep = open_evt.odometer_arrived, open_evt.odometer_departed
    if arr is None or dep is None or dep <= arr or sync.odometer_km is None:
        return False
    if sync.odometer_km - arr <= MERGE_SAME_PLACE_MAX_KM:
        return False
    if sync.timestamp is None or open_evt.arrived_at is None:
        return False
    # The poll that took the step: the first one at the departure reading.
    # Unchanged polls keep ``last_seen_at`` moving all night, so it cannot
    # tell how long ago that was.
    from models.database import VehicleSync
    q = VehicleSync.query.filter(VehicleSync.timestamp > open_evt.arrived_at,
                                 VehicleSync.timestamp < sync.timestamp,
                                 VehicleSync.odometer_km == dep)
    if open_evt.vehicle_id is not None:
        q = q.filter(VehicleSync.vehicle_id == open_evt.vehicle_id)
    step = q.order_by(VehicleSync.timestamp.asc()).first()
    if step is None:
        return False
    return (sync.timestamp - step.timestamp).total_seconds() / 60.0 <= ROLL_MAX_GAP_MIN


def _absorb_odo_tick(open_evt, sync, seen_at=None) -> None:
    """Keep the stop open across an odometer catch-up (see above)."""
    open_evt.odometer_departed = sync.odometer_km
    if sync.soc_percent is not None:
        open_evt.soc_departed = sync.soc_percent
    seen = max(t for t in (sync.timestamp, seen_at) if t is not None)
    if open_evt.last_seen_at is None or seen > open_evt.last_seen_at:
        open_evt.last_seen_at = seen
    db.session.commit()


def _sync_history(vehicle_id, until, since=None) -> list:
    """Odometer-bearing syncs of one car, oldest first, for the motion check."""
    from models.database import VehicleSync
    if until is None:
        return []
    since = since or (until - timedelta(hours=MOTION_LOOKBACK_H))
    q = (VehicleSync.query
         .filter(VehicleSync.timestamp >= since,
                 VehicleSync.timestamp <= until,
                 VehicleSync.odometer_km.isnot(None))
         .order_by(VehicleSync.timestamp.asc(), VehicleSync.id.asc()))
    if vehicle_id is not None:
        q = q.filter(VehicleSync.vehicle_id == vehicle_id)
    return q.all()


def fix_predates_motion(sync, history=None) -> bool:
    """Is the position on ``sync`` older than the car's latest movement?

    Some sources only take a GPS fix while the car is parked (the XPENG
    integration in Home Assistant is one): while it drives the coordinate
    stays frozen at the spot it left, its fix age is honest and still well
    inside ``STALE_GPS_MAX_MIN`` for the first half hour — and the odometer
    keeps climbing. Measured on a live install: a 22 km drive home was cut
    into three drives "work → work" because every 10-minute poll showed a
    higher odometer at the work coordinate with a fix only 7, 17 and 27 min
    old.

    The odometer is the ground truth. Find the latest advance (``a`` → ``b``,
    ``b`` may be ``sync`` itself); the car moved after ``a``. The position
    on ``sync`` cannot describe where the car is now when

      * its fix was taken at or before ``a`` (the car left after the fix),
      * its coordinate is the one ``a`` showed, to the metre (no new fix was
        ever taken across the drive), or
      * the source says its odometer changed after the fix, and that change
        is the advance seen here.

    ``history``: odometer-bearing syncs of the same car, oldest first (see
    ``_sync_history``); loaded when not given.
    """
    if sync is None or sync.location_lat is None or sync.location_lon is None:
        return False
    # v3.0.312: a position the source itself calls the parking spot (official
    # Skoda API) is current, even when it equals the one before the drive —
    # the car drove a round trip.
    if reports_parked_position(sync):
        return False
    if sync.odometer_km is None or sync.timestamp is None:
        return False
    if history is None:
        history = _sync_history(getattr(sync, 'vehicle_id', None), sync.timestamp)
    seq = [h for h in history
           if h.timestamp < sync.timestamp and h.odometer_km is not None
           and getattr(h, 'id', None) != getattr(sync, 'id', None)]
    seq.append(sync)
    a = None
    for i in range(len(seq) - 1, 0, -1):
        if seq[i].odometer_km - seq[i - 1].odometer_km >= 1:
            a = seq[i - 1]
            break
    if a is None:
        return False
    # v3.0.236: where the source says when the POSITION changed, that stamp
    # decides: the position is older than the latest drive when it changed at
    # or before the moment the odometer reached its new reading (else before
    # the poll that still showed the old one). The fix time below is only the
    # car's last data update on such a source and keeps moving while the
    # coordinate stays frozen.
    pos_at = _position_stamp(sync)
    if pos_at is not None:
        b = seq[i]
        ref = _odometer_changed_at(getattr(b, 'raw_json', None))
        if ref is None or not (a.timestamp < ref <= b.timestamp):
            ref = a.timestamp
        return pos_at <= ref
    fix = sync.location_last_updated_at
    if fix is not None and fix <= a.timestamp:
        return True
    if (a.location_lat is not None and a.location_lon is not None
            and _haversine_m(float(a.location_lat), float(a.location_lon),
                             float(sync.location_lat), float(sync.location_lon))
            <= UNCHANGED_FIX_M):
        return True
    changed = _odometer_changed_at(getattr(sync, 'raw_json', None))
    if (fix is not None and changed is not None
            and a.timestamp < changed <= sync.timestamp and fix < changed):
        return True
    return False


def _records_own_trips(vehicle_id) -> bool:
    """Does this car's manufacturer report trips (rows in ``vehicle_trips``)?

    Decided per car, like the unchanged-poll hand-over in ``app.py``: a car
    with a trip source keeps its trip reconcile exactly as before.
    """
    try:
        q = VehicleTrip.query
        if vehicle_id is not None:
            q = q.filter(VehicleTrip.vehicle_id == vehicle_id)
        return q.first() is not None
    except Exception:
        db.session.rollback()
        return True


def _drove_through(open_evt, sync) -> bool:
    """Was the open stop only a point the car drove through?

    True when the stop began at a detected movement, the car was never seen
    standing at its odometer reading (``STAND_CONFIRM_MIN``; no later sync at
    that reading, ``last_seen_at`` not carried on), and the very next poll
    within ``ROLL_MAX_GAP_MIN`` shows the odometer climbing again. Cars whose
    manufacturer reports trips are left alone: their trip reconcile knows
    the real stops.
    """
    if open_evt is None or open_evt.departed_at is not None:
        return False
    if open_evt.arrived_at is None or open_evt.odometer_arrived is None:
        return False
    if sync.odometer_km is None or sync.timestamp is None:
        return False
    if sync.odometer_km - open_evt.odometer_arrived < 1:
        return False
    gap_min = (sync.timestamp - open_evt.arrived_at).total_seconds() / 60.0
    if gap_min > ROLL_MAX_GAP_MIN:
        # v3.0.229: a stop that began with the car moving was never a stop;
        # one failed poll in between must not make it one.
        if gap_min > ROLL_MAX_GAP_MOVING_MIN or not _arrived_moving(open_evt):
            return False
    # v3.0.242: a stop opened by a poll that showed the car moving may be dated
    # back to its position stamp (``_ankunft_position``). Standing is counted
    # from the first time the car was SEEN there, the poll — a jam must not
    # become a confirmed stop because its arrival was dated minutes earlier.
    seen_from = open_evt.arrived_at
    if _arrived_moving(open_evt):
        first = _arrival_sync(open_evt)
        if first is not None and first.timestamp is not None:
            seen_from = max(seen_from, first.timestamp)
    confirm = seen_from + timedelta(minutes=STAND_CONFIRM_MIN)
    if open_evt.last_seen_at is not None and open_evt.last_seen_at >= confirm:
        return False
    if (open_evt.odometer_departed is not None
            and open_evt.odometer_departed != open_evt.odometer_arrived):
        return False
    if _records_own_trips(getattr(open_evt, 'vehicle_id', None)):
        return False
    before = _stop_before(open_evt)
    if before is None or before.departed_at is None:
        return False
    before_odo = before.odometer_departed or before.odometer_arrived
    if before_odo is None or open_evt.odometer_arrived - before_odo < 1:
        return False
    from models.database import VehicleSync
    q = VehicleSync.query.filter(
        VehicleSync.timestamp >= confirm,
        VehicleSync.timestamp < sync.timestamp,
        VehicleSync.odometer_km == open_evt.odometer_arrived)
    if open_evt.vehicle_id is not None:
        q = q.filter(VehicleSync.vehicle_id == open_evt.vehicle_id)
    return q.first() is None


def _roll_forward(open_evt, sync, lat=None, lon=None) -> ParkingEvent:
    """Move a drive-through stop along with the car (see ``_drove_through``).

    The stop now begins at this sync: arrival time, odometer and SoC are the
    ones the car shows here. With ``lat``/``lon`` (a fresh fix) it takes that
    place; without, it becomes an ``unknown`` placeholder that the first
    fresh fix after the car stopped will name (``_upgrade_unknown``). A
    position that predates the drive never names it.
    """
    _ab = sync.timestamp
    # v3.0.242: the roll-forward is where a car reported 'Active' at its
    # destination ends up (the stop opened at the poll before is carried to
    # this one) — it dates the arrival at the position stamp like a new stop.
    before = _stop_before(open_evt)
    if before is not None and before.departed_at is not None:
        _gp = _ankunft_position(before, sync, before.departed_at, sync.timestamp)
        if _gp is not None:
            _ab = _gp
    open_evt.arrived_at = _ab
    open_evt.last_seen_at = sync.timestamp
    open_evt.odometer_arrived = sync.odometer_km
    open_evt.odometer_departed = sync.odometer_km
    if sync.soc_percent is not None:
        open_evt.soc_arrived = sync.soc_percent
        open_evt.soc_departed = sync.soc_percent
    if lat is not None and lon is not None:
        label, fav_name = _classify_location(lat, lon)
        open_evt.lat, open_evt.lon = lat, lon
        open_evt.label, open_evt.favorite_name = label, fav_name
    else:
        open_evt.lat, open_evt.lon = 0.0, 0.0
        open_evt.label, open_evt.favorite_name = 'unknown', None
    open_evt.address = None
    db.session.commit()
    return open_evt


def _odo_confirmed_departure(open_evt, sync):
    """Latest sync before ``sync`` that still shows the stop's odometer.

    For a car without its own trip source an unchanged odometer proves the
    car had not left yet (the same reasoning as the unchanged-poll hand-over
    in ``app.py``). Used only where the position cannot be trusted, so the
    stop does not end hours early at its last fresh fix.
    """
    odo = open_evt.odometer_departed or open_evt.odometer_arrived
    if odo is None or open_evt.arrived_at is None or sync.timestamp is None:
        return None
    if _records_own_trips(getattr(open_evt, 'vehicle_id', None)):
        return None
    from models.database import VehicleSync
    q = VehicleSync.query.filter(
        VehicleSync.timestamp > open_evt.arrived_at,
        VehicleSync.timestamp < sync.timestamp,
        VehicleSync.odometer_km == odo)
    if open_evt.vehicle_id is not None:
        q = q.filter(VehicleSync.vehicle_id == open_evt.vehicle_id)
    row = q.order_by(VehicleSync.timestamp.desc()).first()
    return row.timestamp if row is not None else None


def _seen_standing_until(open_evt, sync):
    """The last moment the car was seen standing at ``open_evt`` before the
    move that ``sync`` shows — or ``None`` to keep the poll time.

    A source that reports every ten minutes often shows a car that is
    already several kilometres away with a fresh fix (measured: 6 km from
    home at the first poll after leaving). Dating the departure on that
    poll cut up to ten minutes off the drive and put it on the stop. When
    the odometer advanced by at least 1 km, the car left after the last
    poll that still showed it standing here: ``last_seen_at`` (advanced
    only by fresh fixes on the spot or by unchanged polls at the stop's
    odometer) or the last row at the stop's odometer, whichever is later.

    Only for cars without their own trip source: a car whose manufacturer
    reports trips gets its departure from the trip reconcile, as before.
    """
    odo = open_evt.odometer_departed or open_evt.odometer_arrived
    if (odo is None or sync.odometer_km is None or sync.timestamp is None
            or open_evt.arrived_at is None):
        return None
    if sync.odometer_km - odo < 1:
        return None
    if _records_own_trips(getattr(open_evt, 'vehicle_id', None)):
        return None
    cands = [t for t in (open_evt.last_seen_at,
                         _odo_confirmed_departure(open_evt, sync),
                         departure_after_poll_gap(open_evt, sync))
             if t is not None and open_evt.arrived_at < t < sync.timestamp]
    return max(cands) if cands else None


# Minutes per kilometre assumed when dating a departure back from the moment
# the odometer reached its new reading: 20 km/h, slower than any measured town
# segment (about 2 min/km), so the drive never comes out shorter than it was.
DRIVE_MIN_PER_KM = 3.0


def departure_after_poll_gap(stop, move_sync):
    """A later departure than the last poll at the stop, when polls failed.

    Measured: the last poll at a stop was 15:40, the next three polls failed
    (Home Assistant timeout), the poll at 16:20 showed +2 km. The car left at
    16:18; dated on the last poll the stop lasted 10 min and a 2 km drive
    took 40. The source says when its odometer reached the new reading
    (``odometer_changed_at``, Home Assistant ``last_changed``); the car
    cannot have left later than that minus the distance at 20 km/h. Only
    used when no poll between shows the car already gone, never earlier than
    the current anchor, and not for cars with their own trip source.
    """
    if stop is None or move_sync is None or move_sync.timestamp is None:
        return None
    odo = stop.odometer_departed or stop.odometer_arrived
    if odo is None or move_sync.odometer_km is None:
        return None
    dist = move_sync.odometer_km - odo
    if dist < 1:
        return None
    changed = _odometer_changed_at(getattr(move_sync, 'raw_json', None))
    if changed is None or changed > move_sync.timestamp:
        return None
    anchor = stop.departed_at
    if anchor is None or anchor >= move_sync.timestamp:
        # still open, or provisionally closed on this very poll
        anchor = stop.last_seen_at or stop.arrived_at
    if anchor is None:
        return None
    est = changed - timedelta(minutes=dist * DRIVE_MIN_PER_KM)
    if est <= anchor:
        return None
    if _records_own_trips(getattr(stop, 'vehicle_id', None)):
        return None
    from models.database import VehicleSync
    q = VehicleSync.query.filter(VehicleSync.timestamp > anchor,
                                 VehicleSync.timestamp < move_sync.timestamp,
                                 VehicleSync.odometer_km.isnot(None),
                                 VehicleSync.odometer_km != odo)
    if getattr(stop, 'vehicle_id', None) is not None:
        q = q.filter(VehicleSync.vehicle_id == stop.vehicle_id)
    if q.first() is not None:
        return None
    return est


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in meters between two coordinates."""
    R = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def _load_locations():
    """Return dict {home, work, favorites[]} from AppConfig."""
    out = {'home': None, 'work': None, 'favorites': []}
    try:
        h_lat = AppConfig.get('home_lat')
        h_lon = AppConfig.get('home_lon')
        if h_lat and h_lon:
            out['home'] = {'lat': float(h_lat), 'lon': float(h_lon),
                           'label': AppConfig.get('home_label', 'Home')}
    except (ValueError, TypeError):
        pass
    try:
        w_lat = AppConfig.get('work_lat')
        w_lon = AppConfig.get('work_lon')
        if w_lat and w_lon:
            out['work'] = {'lat': float(w_lat), 'lon': float(w_lon),
                           'label': AppConfig.get('work_label', 'Work')}
    except (ValueError, TypeError):
        pass
    try:
        favs_raw = AppConfig.get('favorite_locations', '[]')
        favs = json.loads(favs_raw)
        if isinstance(favs, list):
            for f in favs:
                if isinstance(f, dict) and 'lat' in f and 'lon' in f:
                    out['favorites'].append(f)
    except (ValueError, json.JSONDecodeError):
        pass
    return out


def _classify_location(lat: float, lon: float, locations=None):
    """Return (label, favorite_name) for a coordinate based on saved locations."""
    if locations is None:
        locations = _load_locations()
    if locations['home'] and _haversine_m(lat, lon, locations['home']['lat'],
                                          locations['home']['lon']) <= 200.0:
        return ('home', locations['home'].get('label', 'Home'))
    if locations['work'] and _haversine_m(lat, lon, locations['work']['lat'],
                                          locations['work']['lon']) <= 200.0:
        return ('work', locations['work'].get('label', 'Work'))
    for fav in locations['favorites']:
        try:
            if _haversine_m(lat, lon, float(fav['lat']), float(fav['lon'])) <= 200.0:
                return ('favorite', fav.get('name', 'Favorite'))
        except (ValueError, TypeError, KeyError):
            continue
    return ('other', None)


# A place somebody named once is recognised within this radius the next time
# the car stops there (v3.0.231).
NAMED_PLACE_M = 150.0

# A charging stop: the SoC the car had leaving it is the first reading after
# the departure when that reading is higher than the last one at the stop —
# the car charged on after the last poll. Bounds keep it to the stop itself.
CHARGE_STOP_SOC_RISE = 3          # % — smaller rises are regen / noise
CHARGE_STOP_MAX_KM = 10           # km driven until that reading
CHARGE_STOP_MAX_MIN = 30.0        # minutes after the departure
_DRIVE_KWH_PER_100KM = 18.0


def remembered_place_name(lat, lon, exclude_id=None) -> Optional[str]:
    """The name somebody gave a stop within ``NAMED_PLACE_M`` of here.

    Saved places (home, work, favourites) are recognised by
    ``_classify_location``; this covers a stop named in the driving log
    without saving it as a favourite. Latest name wins."""
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if abs(lat) < 1e-9 and abs(lon) < 1e-9:
        return None
    d = 0.002
    q = ParkingEvent.query.filter(
        ParkingEvent.label == 'other',
        ParkingEvent.favorite_name.isnot(None),
        ParkingEvent.favorite_name != '_synth',
        ParkingEvent.lat.between(lat - d, lat + d),
        ParkingEvent.lon.between(lon - 2 * d, lon + 2 * d),
    )
    if exclude_id is not None:
        q = q.filter(ParkingEvent.id != exclude_id)
    for pe in q.order_by(ParkingEvent.arrived_at.desc()).limit(20).all():
        if (pe.favorite_name or '').strip() and \
                _haversine_m(lat, lon, pe.lat, pe.lon) <= NAMED_PLACE_M:
            return pe.favorite_name.strip()
    return None


def _label_with_memory(lat, lon, exclude_id=None):
    label, fav = _classify_location(lat, lon)
    if label == 'other' and not fav:
        fav = remembered_place_name(lat, lon, exclude_id=exclude_id)
    return label, fav


def soc_leaving_charge_stop(evt, soc_departed=None):
    """(SoC, poll time) the car really left a charging stop with, or None.

    A source that polls every ten minutes catches a fast charge mid-way: the
    last reading AT the stop was 53 %, the car left with 81 % (09.12.2026).
    The first reading after the departure tells — when it is clearly higher
    than the stop's last value, close in time and only a few km on. The km
    driven up to it are added back with a plain consumption estimate."""
    if evt is None or evt.departed_at is None:
        return None
    base = soc_departed if soc_departed is not None else evt.soc_departed
    if base is None:
        return None
    from models.database import VehicleSync, Vehicle
    q = VehicleSync.query.filter(
        VehicleSync.timestamp > evt.departed_at,
        VehicleSync.timestamp <= evt.departed_at + timedelta(minutes=CHARGE_STOP_MAX_MIN),
        VehicleSync.soc_percent.isnot(None),
    )
    if evt.vehicle_id is not None:
        q = q.filter(VehicleSync.vehicle_id == evt.vehicle_id)
    s = q.order_by(VehicleSync.timestamp.asc()).first()
    if s is None or s.soc_percent < base + CHARGE_STOP_SOC_RISE:
        return None
    dep_odo = evt.odometer_departed or evt.odometer_arrived
    km = 0
    if s.odometer_km is not None and dep_odo is not None:
        km = max(s.odometer_km - dep_odo, 0)
    if km > CHARGE_STOP_MAX_KM:
        return None
    bk = None
    if evt.vehicle_id is not None:
        v = db.session.get(Vehicle, evt.vehicle_id)
        bk = v.battery_kwh if v is not None else None
    try:
        bk = float(bk or AppConfig.get('battery_kwh') or 64.0)
    except (TypeError, ValueError):
        bk = 64.0
    est = s.soc_percent + km * _DRIVE_KWH_PER_100KM / bk
    return (min(100, int(round(est))), s.timestamp)


def _abfahrt_anker(open_evt, sync):
    """Die Abfahrtszeit fuer einen Halt, den der Kilometerstand beendet.

    Erste Wahl ist ``last_seen_at``: der letzte Zeitpunkt, zu dem das Auto an
    diesem Halt BELEGT war. Das unterschaetzt die Standzeit nie und wird von
    einer nachgelieferten Koordinate nicht ueber den echten Aufbruch
    hinausgezogen.

    🔴 v3.0.153: ist ``last_seen_at`` aber nie fortgeschrieben worden, steht es
    noch auf der Ankunft — und dann ist das Ergebnis ein Halt von null
    Sekunden. Das ist nie wahr: das Auto wurde zur Ankunft dort gesehen und
    beim naechsten Mal woanders, es stand also eine positive Zeit da. Im
    Fahrtenbuch erschien stattdessen eine Fahrt, die in derselben Sekunde
    ankommt und abfaehrt, und der Halt des Tages war weg.

    🔑 Fehlt die Bestaetigung am Ort, ist der Sync, der die Bewegung beweist,
    der einzige belegte Anker. Das ueberschaetzt die Standzeit — die Fahrt
    bekommt dann die Dauer null, und genau diese Abwaegung trifft der
    Bewegungspfad weiter unten schon immer genauso (``departed_at =
    sync.timestamp``). Eine Fahrt ohne Dauer ist die gewohnte Form im Buch,
    ein HALT ohne Dauer war die Ausnahme: einer in 194 Eintraegen.
    """
    letzt = getattr(open_evt, 'last_seen_at', None)
    if letzt is not None and open_evt.arrived_at is not None \
            and letzt > open_evt.arrived_at:
        # v3.0.229: polls that failed after ``letzt`` hide a later departure.
        gesch = departure_after_poll_gap(open_evt, sync)
        return gesch if gesch is not None and gesch > letzt else letzt
    if getattr(sync, 'timestamp', None) is not None:
        return sync.timestamp
    return letzt or open_evt.arrived_at


def _positionszeit(sync):
    """The position's own capture stamp a connector stored in the raw data
    (``position_at``), as naive local time — or None."""
    raw = getattr(sync, 'raw_json', None)
    if not raw or 'position_at' not in raw:
        return None
    try:
        import json as _json
        from services.vehicle.gps_time import to_local_naive
        d = _json.loads(raw)
        return to_local_naive(d.get('position_at')) if isinstance(d, dict) else None
    except (ValueError, TypeError):
        return None


def _ankunft_anker(geschlossen, sync):
    """Die Ankunftszeit eines neuen Halts — die EINE Stelle dafuer.

    Ein Auto, das nur selten abgefragt wird, meldet seine Daten oft Stunden
    nach dem Eintreffen. Nennt der Connector die Erfassungszeit des Autos
    (``sync.captured_at``, naive Ortszeit), ist sie der bessere Anker als die
    Abfragezeit. Sie gilt aber nur, wenn sie glaubhaft ist: strikt NACH der
    Abfahrt des gerade geschlossenen Halts (sonst ein Altwert, der den neuen
    Halt vor die Fahrt zurueckdatiert) und nicht nach der Abfrage selbst
    (sonst eine Zukunftszeit). Ohne geschlossenen Halt gibt es nichts, woran
    man sie pruefen koennte — dann gilt die Abfragezeit wie bisher.
    """
    # v3.0.231: where the connector keeps the position's own stamp apart
    # (Renault: ``position_at``), that one dates the arrival — ``captured_at``
    # is the newest stamp of the snapshot and may be a later battery report.
    erfasst = _positionszeit(sync) or getattr(sync, 'captured_at', None)
    abfrage = sync.timestamp
    if abfrage is None:
        return abfrage
    ab = getattr(geschlossen, 'departed_at', None)
    if ab is None:
        return abfrage
    if not isinstance(erfasst, datetime):
        # v3.0.242: a fresh position away from the stop left, speed zero.
        gepos = _ankunft_position(geschlossen, sync, ab, abfrage)
        if gepos is not None:
            return gepos
        # v3.0.238: a source that says when its odometer reached the new
        # reading (Home Assistant ``last_changed``) and reports the car
        # standing at this poll dates the arrival there: the drive ended with
        # its last kilometre. Measured 11.12.2026: odometer 736 at 06:43:21,
        # the poll at 06:50:15 showed the car parked — the stop began seven
        # minutes before the poll. A poll that shows the car still driving
        # keeps the poll time (the drive may go on).
        erfasst = _odometer_changed_at(getattr(sync, 'raw_json', None))
        if not isinstance(erfasst, datetime) or not reports_standing(sync):
            return abfrage
    if ab < erfasst <= abfrage:
        return erfasst
    return abfrage


def _ankunft_position(geschlossen, sync, ab, abfrage) -> Optional[datetime]:
    """Arrival time from the position's own stamp, or None.

    Measured 11.12.2026 on an XPENG via Home Assistant: the integration
    reports ``Active`` for minutes after the car stopped (speed reads 0.0),
    so the poll time dated three arrivals 5.7 to 9.9 minutes late — while the
    position had changed to the destination 4.7 to 8.1 minutes before the
    poll and never again. A position that changed AFTER the departure of the
    stop just left, at least ``ARRIVAL_POSITION_AWAY_M`` away from it, with a
    reported speed of zero, is where and when the car stood still. It only
    dates a stop that is opened anyway (this function is called from the two
    places that open one); whether a jam becomes a stop is decided elsewhere
    (``_drove_through`` counts standing from the poll). No stamp, no speed, a
    stale stamp or an unknown origin: None, the older rules apply.
    """
    stamp = _position_stamp(sync)
    if stamp is None or ab is None or abfrage is None:
        return None
    if not (ab < stamp <= abfrage):
        return None
    if abfrage - stamp > timedelta(minutes=ARRIVAL_POSITION_MAX_AGE_MIN):
        return None
    speed = reported_speed(sync)
    if speed is None or speed >= 1.0:
        return None
    lat, lon = getattr(sync, 'location_lat', None), getattr(sync, 'location_lon', None)
    if lat is None or lon is None or not _valid_coord(geschlossen):
        return None
    if _haversine_m(geschlossen.lat, geschlossen.lon, lat, lon) < ARRIVAL_POSITION_AWAY_M:
        return None
    return stamp


def _data_time(sync) -> Optional[datetime]:
    """The source's own data stamp of a poll (Home Assistant XPENG:
    ``last_data_update``), naive local — or None."""
    from services.vehicle.gps_time import to_local_naive
    v = _raw_dict(sync).get('data_time')
    return to_local_naive(v) if v else None


def unchanged_poll_proves_until(seen_at, seen_sync):
    """How far an UNCHANGED poll proves the car still stood at its stop.

    Normally up to the poll time: the odometer did not move. But a source
    that names its state can say the car is awake and NOT parked while its
    data stays frozen. Measured 11.12.2026 on an XPENG via Home Assistant:
    the car left at about 06:23 (state 'Escalated' from 06:23:10), the
    integration delivered no new reading until it arrived (06:43:20), so the
    polls at 06:30 and 06:40 still showed the old odometer with data from
    05:51 — and the stop was confirmed until 06:40, the 18 km drive squeezed
    into ten minutes. Such a poll proves the stop only up to its data stamp.
    ``seen_sync`` is the (unsaved) sync built from that poll.
    """
    if seen_at is None or seen_sync is None:
        return seen_at
    word = _status_word(seen_sync)
    if not word or word in PARKED_STATUSES:
        return seen_at
    data_at = _data_time(seen_sync)
    if data_at is None or data_at >= seen_at:
        return seen_at
    return data_at


def _gesehen_um(open_evt, sync, seen_at):
    """Der Zeitpunkt, bis zu dem ein offener Halt als belegt gilt.

    Standard ist die Zeit der Zeile. Eine unveraenderte Abfrage schreibt keine
    neue Zeile; ihre Abfragezeit (``seen_at``) belegt den Halt trotzdem —
    aber nur, wenn der Kilometerstand der Abfrage dem des Halts gleicht.
    """
    if seen_at is None or sync.odometer_km is None or open_evt is None:
        return sync.timestamp
    halt_km = open_evt.odometer_departed or open_evt.odometer_arrived
    if halt_km is None or sync.odometer_km != halt_km:
        return sync.timestamp
    return seen_at if seen_at > sync.timestamp else sync.timestamp


def update_parking_from_sync(sync, seen_at=None, seen_sync=None) -> Optional[ParkingEvent]:
    """Hook called from _save_vehicle_sync after a new sync row is created.

    ``seen_at`` (optional): the poll time of an UNCHANGED poll (no new row).
    It only extends ``last_seen_at`` of the open stop — see ``_gesehen_um``.
    ``None`` keeps the behaviour exactly as before. ``seen_sync`` (optional):
    the unsaved sync of that poll; a car awake and not parked with frozen
    data proves the stop only up to its data stamp
    (``unchanged_poll_proves_until``).

    Decides whether to:
    - Open a new ParkingEvent (car arrived somewhere new)
    - Close the currently open event (car has moved)
    - Do nothing (car is moving / no GPS data / same spot)

    v2.29 multi-vehicle: every PE query is scoped to the sync's
    vehicle_id so simultaneous syncs from different cars in a fleet
    don't cross-contaminate each other's parking-state machines.
    The per-vehicle ``brand`` lookup also now reads from the Vehicle
    row (with AppConfig fallback for legacy single-car installs) so
    the Hyundai-specific branches only fire for actual Hyundai cars.
    """
    if sync is None:
        return None
    seen_at = unchanged_poll_proves_until(seen_at, seen_sync)

    veh_id = getattr(sync, 'vehicle_id', None)
    open_evt_q = ParkingEvent.query.filter(ParkingEvent.departed_at.is_(None))
    if veh_id is not None:
        open_evt_q = open_evt_q.filter(ParkingEvent.vehicle_id == veh_id)
    open_evt = open_evt_q.order_by(ParkingEvent.arrived_at.desc()).first()

    # v3.0.229: the odometer catching up by one on a parked car is no drive.
    # The stop takes the new reading and the checks below see no advance.
    if _odo_tick_while_standing(open_evt, sync):
        _absorb_odo_tick(open_evt, sync, seen_at)
    elif _tick_was_drive_start(open_evt, sync):
        # v3.0.236: the step taken for a catch-up a few minutes ago was the
        # first kilometre of this drive.
        open_evt.odometer_departed = open_evt.odometer_arrived

    # Brand lookup: Vehicle row first, AppConfig as legacy fallback.
    brand = ''
    if veh_id is not None:
        from models.database import db as _db, Vehicle
        _v = _db.session.get(Vehicle, veh_id)
        if _v is not None and _v.api_brand:
            brand = _v.api_brand.lower()
    if not brand:
        brand = (AppConfig.get('vehicle_api_brand', '') or '').lower()

    # Fresh-GPS shortcut (used for upgrade and odo-advance branches).
    # Requires ``location_last_updated_at`` to be present AND within the
    # staleness threshold. A missing gps_ts is treated as not-fresh —
    # observed on Hyundai where secondary cache-echo syncs (the same cached
    # coord re-served a minute after a stale-gps-ts primary) come back with
    # no ts at all. Accepting them as fresh would cause phantom upgrades of
    # Unknown PEs to echo coords.
    _gps_ts_bekannt = {}

    def _car_ever_reports_gps_time() -> bool:
        """Has this car EVER delivered a ``location_last_updated_at``?

        🔴 v3.0.147: until now the gate below read "this sync has no gps_ts"
        as "not fresh" for every car. That is right where a MISSING timestamp
        is the cache-echo fingerprint — the cloud re-serves the last known
        coordinate with no time of its own, and believing it would stamp a
        destination the car never reached.

        It is wrong for a connector that never sends a timestamp at all. The
        official Skoda API ships lat/lon and nothing else, on every single
        sync, and those coordinates are current. Reading that as "not fresh"
        routed every drive into the odometer rescue below, which discards the
        coordinate and files an ``unknown`` placeholder instead. Measured on a
        live install: 0 of 132 syncs carried a timestamp, so 100 % of its
        drives lost their destination — while the correct coordinate sat in
        the very same database row.

        The question is therefore not "does THIS sync carry a timestamp" but
        "does this car ever send one". A car that normally does and skips one
        is exactly the echo shape this gate exists for and stays guarded. A
        car that never does is trusted, because the coordinate is all it will
        ever send — refusing it buys no safety and costs every destination.

        Deliberately decided per CAR and not per brand: the brand string says
        which cloud answers, not which fields that cloud fills, and the same
        brand is reached through more than one connector.
        """
        if veh_id in _gps_ts_bekannt:
            return _gps_ts_bekannt[veh_id]
        from models.database import VehicleSync
        _q = VehicleSync.query.filter(
            VehicleSync.location_last_updated_at.isnot(None))
        if veh_id is not None:
            _q = _q.filter(VehicleSync.vehicle_id == veh_id)
        _gps_ts_bekannt[veh_id] = _q.first() is not None
        return _gps_ts_bekannt[veh_id]

    _bewegung = {}

    def _predates_motion() -> bool:
        """v3.0.222: the position is older than the car's latest drive
        (see ``fix_predates_motion``) — never fresh, whatever its age."""
        if 'v' not in _bewegung:
            _bewegung['v'] = fix_predates_motion(sync)
        return _bewegung['v']

    def _is_fresh_gps() -> bool:
        if sync.location_lat is None or sync.location_lon is None:
            return False
        if _position_stamp(sync) is not None:
            # v3.0.236: the position's own change stamp replaces the age of
            # the data time — a parked car's coordinate stays right for hours.
            return not _predates_motion()
        if sync.location_last_updated_at is None:
            return not _car_ever_reports_gps_time() and not _predates_motion()
        age = (sync.timestamp - sync.location_last_updated_at).total_seconds() / 60.0
        return age <= STALE_GPS_MAX_MIN and not _predates_motion()

    # Odometer-advance is ground truth: as soon as the odo reading shows
    # the car drove somewhere, close the open PE — regardless of whether
    # the reported GPS coordinate can be trusted. Runs BEFORE the stale-GPS
    # gate so Hyundai-style "odo jumped, GPS still cached at origin" syncs
    # don't get silently dropped. Polling cadence is ≤ 10 min in smart mode,
    # so sync.timestamp is within ≤ 10 min of the car's true arrival — a
    # good-enough arrived_at anchor until SDK reconcile snaps it to the
    # real trip-end moment. Hyundai-only: Kia pushes fresh GPS with every
    # update, so it never hits the "odo advanced while GPS still stale"
    # data shape that this path exists to rescue.
    # 🔴 v3.0.144: the ``brand == 'hyundai'`` restriction is GONE for the
    # no-fresh-GPS case. The claim above ("Kia pushes fresh GPS with every
    # update, so it never hits this data shape") was disproven on a live Kia
    # install on 2026-10-05: a 12 V lockout suppressed every force-refresh,
    # so the only GPS arriving was cache-echo with a stale ``gps_ts``. The
    # staleness gate below correctly dropped all of it, the move path never
    # fired, and an open ``unknown`` placeholder stayed open for 25 h while
    # the odometer advanced 57 km. The Fahrtenbuch froze at that placeholder.
    #
    # The odometer is ground truth for EVERY brand. So this branch now also
    # runs for non-Hyundai — but ONLY when this sync carries no fresh GPS.
    # With fresh GPS the proven move path below keeps handling Kia exactly as
    # before; this is a rescue for the shape that otherwise has no exit.
    if (open_evt is not None
            and sync.odometer_km is not None
            and (brand == 'hyundai' or not _is_fresh_gps())):
        last_odo = open_evt.odometer_departed or open_evt.odometer_arrived
        if (last_odo is not None and sync.odometer_km - last_odo >= 1
                and reports_in_motion(sync) and not _is_fresh_gps()):
            # v3.0.312: the source says the car is driving and sends no
            # position. The stop ends here; a placeholder opened at this poll
            # would be a "stop" in the middle of the drive that stays
            # "unknown" for good (seen: 5 of 14 stops a week). The first
            # parked poll with a position opens the real stop.
            open_evt.departed_at = _abfahrt_anker(open_evt, sync)
            recompute_pe_soc(open_evt)
            db.session.commit()
            try:
                from services.vehicle.sync_service import (
                    request_force_refresh, request_post_move_reconcile,
                )
                request_force_refresh(reason='odo_advance_in_motion',
                                      vehicle_id=veh_id)
                request_post_move_reconcile()
            except Exception:
                pass
            return None
        if last_odo is not None and sync.odometer_km - last_odo >= 1:
            # v3.0.222: the odometer is still climbing and the car was never
            # seen standing at this stop — it is driving, not parking.
            if _drove_through(open_evt, sync):
                if _is_fresh_gps():
                    return _roll_forward(open_evt, sync, float(sync.location_lat),
                                         float(sync.location_lon))
                return _roll_forward(open_evt, sync)
            open_evt.departed_at = _abfahrt_anker(open_evt, sync)
            if not _is_fresh_gps():
                # The position cannot say when the car left; an unchanged
                # odometer can (cars without their own trip source only).
                _bis = _odo_confirmed_departure(open_evt, sync)
                if _bis is not None and _bis > open_evt.departed_at:
                    open_evt.departed_at = _bis
            # Realign arrival/departure SoC with the trip-display derivation
            # (min-in-first-30min for arrival; last sync before departure for
            # departure) now that this PE is closed. The running same-place
            # updates miss the Kia/Hyundai "first post-drive sync carries
            # pre-drive SoC" echo; trip row uses the corrected values via
            # VehicleSync scan, so stored fields have to match.
            recompute_pe_soc(open_evt)
            db.session.commit()
            try:
                from services.vehicle.sync_service import (
                    request_force_refresh, request_post_move_reconcile,
                )
                request_force_refresh(reason='odo_advance', vehicle_id=veh_id)
                request_post_move_reconcile()
            except Exception:
                pass
            # Hyundai at odo-advance: the fresh-GPS sync either carries
            # (a) a CACHE ECHO of the origin coord (cloud hasn't caught
            # up with the move yet) or (b) the TRUE destination coord
            # (cloud just delivered the new fix). Before v2.28.52 we
            # assumed (a) universally and stamped the closing PE —
            # which was correct for the Home-echo morning commute case
            # but silently shifted labels by one whenever Hyundai
            # actually returned (b). One reported 23.04 chain had a
            # short Home → A hop followed by A → B
            # where the fresh-GPS at every odo-advance was the TRUE
            # destination; the closing-side stamp wrote each PE with
            # the NEXT PE's coord, shifting A/B/C
            # one step down the chain.
            #
            # New rule: stamp the NEW (just-opened) PE with the fresh
            # coord whenever it doesn't look like an echo of the spot
            # we just left. "Echo" means the fresh coord matches the
            # closing PE's own coord (if that PE is labelled) or,
            # when the closing PE is Unknown, its most recent labelled
            # predecessor. On match → open Unknown; the destination
            # will be stamped later, when Hyundai catches up, via the
            # upgrade path. No match → open a labelled PE directly.
            if _is_fresh_gps():
                new_lat = float(sync.location_lat)
                new_lon = float(sync.location_lon)
                ref_pe = open_evt if (open_evt.label and open_evt.label != 'unknown') \
                         else _previous_labelled_pe(open_evt)
                is_echo = False
                if ref_pe is not None:
                    d = _haversine_m(ref_pe.lat, ref_pe.lon, new_lat, new_lon)
                    is_echo = d <= SAME_PLACE_M
                if not is_echo:
                    return _open_event(sync, new_lat, new_lon, vorher=open_evt)
            return _open_unknown(sync, vorher=open_evt)

    # Upgrade path: if the currently open PE is an Unknown placeholder
    # (opened from an odo-advance with stale-or-missing GPS) and this
    # sync finally carries a fresh GPS fix, stamp the real location onto
    # the existing PE instead of creating a new one. The arrived_at
    # timestamp stays at the odo-advance moment (our best estimate of
    # when the car actually arrived); SDK reconcile can still snap it.
    #
    # Two echo guards ensure we don't upgrade to a Hyundai cache echo:
    #   (a) Teleport guard — fresh-GPS coord matches the most recent
    #       labelled PE (where we just came from) AND the odometer
    #       advanced between them. The car cannot have returned to a
    #       spot it already left; the coord is a stale echo.
    #   (b) Same-odo flip guard — an earlier fresh-GPS sync within
    #       this Unknown PE's own lifetime reported a DIFFERENT coord
    #       at the same odometer reading. Two disagreeing fresh-GPS
    #       fixes without any movement: at least one is an echo;
    #       refuse to pick either over the other.
    # User principle: "wenn die logik sich unsicher ist, das auto
    # kann sich ja nicht wegbeamen" — prefer Unknown over a guess.
    if (open_evt is not None
            and open_evt.label == 'unknown'
            and _is_fresh_gps()):
        new_lat = float(sync.location_lat)
        new_lon = float(sync.location_lon)
        prev_labelled = _previous_labelled_pe(open_evt)
        teleport = False
        if prev_labelled is not None:
            d = _haversine_m(prev_labelled.lat, prev_labelled.lon,
                             new_lat, new_lon)
            if d <= SAME_PLACE_M and not reports_parked_position(sync):
                this_odo = open_evt.odometer_arrived or sync.odometer_km
                prev_odo = prev_labelled.odometer_departed or prev_labelled.odometer_arrived
                if (this_odo is not None and prev_odo is not None
                        and this_odo - prev_odo >= 1):
                    teleport = True
                    # v3.0.238: the car drove on from the placeholder, and
                    # the source says the position changed after that drive
                    # (``_position_stamp``; ``_is_fresh_gps`` checked it) —
                    # it came back, no echo. Measured: home → unknown → home,
                    # the evening at home stayed unknown.
                    if (_position_stamp(sync) is not None
                            and this_odo is not None
                            and sync.odometer_km is not None
                            and sync.odometer_km - this_odo >= 1):
                        teleport = False
        flip = False
        if not teleport:
            from models.database import VehicleSync
            _eq = VehicleSync.query.filter(
                VehicleSync.timestamp >= open_evt.arrived_at,
                VehicleSync.timestamp < sync.timestamp,
                VehicleSync.location_lat.isnot(None),
                VehicleSync.location_last_updated_at.isnot(None),
            )
            if veh_id is not None:
                _eq = _eq.filter(VehicleSync.vehicle_id == veh_id)
            earlier = _eq.all()
            _hist = _sync_history(veh_id, sync.timestamp) if earlier else []
            for es in earlier:
                age = (es.timestamp - es.location_last_updated_at).total_seconds() / 60.0
                if age > STALE_GPS_MAX_MIN and _position_stamp(es) is None:
                    continue
                # v3.0.222: a fix taken before the drive is no second opinion
                # about where the car stands now.
                if fix_predates_motion(es, _hist):
                    continue
                d = _haversine_m(float(es.location_lat), float(es.location_lon),
                                 new_lat, new_lon)
                if d > SAME_PLACE_M:
                    flip = True
                    break
        if teleport or flip:
            # 🔴 v3.0.145: aber nicht um JEDEN Preis unveraendert.
            #
            # Beide Waechter sagen dasselbe: "ich traue dieser Koordinate
            # nicht". Sie sagen NICHT "das Auto steht noch hier". Bis v3.0.144
            # kehrte dieser Zweig trotzdem unveraendert zurueck — der
            # Bewegungspfad weiter unten wurde nie erreicht, und weil ``flip``
            # dauerhaft wahr bleibt, sobald der Wagen einmal gefahren ist,
            # waehrend der Platzhalter offen war, konnte der Platzhalter NIE
            # mehr geschlossen werden. Auf einer Kia-Installation hing er so
            # 25 h, waehrend der Kilometerstand um 57 km stieg, und das ganze
            # Fahrtenbuch stand an ihm.
            #
            # 🔑 Der Kilometerstand ist unabhaengig von der Koordinate. Steigt
            # er ueber den Stand des Platzhalters, ist das Auto nachweislich
            # weitergefahren — dann wird der Platzhalter geschlossen und ein
            # NEUER Platzhalter geoeffnet. Geraten wird dabei nichts: der
            # unglaubwuerdigen Koordinate wird weiter nicht geglaubt, der neue
            # Parkvorgang bleibt ``unknown``. "Honest over clever" heisst, den
            # Ort offen zu lassen — nicht, die Abfahrt zu verschweigen.
            _odo_pe = open_evt.odometer_departed or open_evt.odometer_arrived
            if (_odo_pe is not None and sync.odometer_km is not None
                    and sync.odometer_km - _odo_pe >= 1):
                if _drove_through(open_evt, sync):
                    return _roll_forward(open_evt, sync)
                open_evt.departed_at = _abfahrt_anker(open_evt, sync)
                recompute_pe_soc(open_evt)
                db.session.commit()
                try:
                    from services.vehicle.sync_service import (
                        request_force_refresh, request_post_move_reconcile,
                    )
                    request_force_refresh(reason='unknown_pe_odo_advance',
                                          vehicle_id=veh_id)
                    request_post_move_reconcile()
                except Exception:
                    pass
                return _open_unknown(sync, vorher=open_evt)
            return open_evt
        # 🔴 v3.0.153: ein Platzhalter darf nur dann nachtraeglich beschriftet
        # werden, wenn das Auto in der Zwischenzeit STAND.
        #
        # Das Nachbeschriften haelt ``arrived_at`` absichtlich auf dem
        # Odometer-Anker fest — richtig, solange die Koordinate nur spaeter
        # EINTRIFFT als die Ankunft. Sie kann aber auch von einem spaeteren
        # ORT stammen: gemessen wurde ein Platzhalter von 16:39 bei 34629 km,
        # dessen naechste Koordinate 3 h 16 min spaeter und 36 km weiter kam.
        # Der Stempel datierte die Ankunft um drei Stunden zurueck und die
        # Fahrt dazwischen verschwand aus dem Buch.
        #
        # 🔑 Beide Waechter oben sind gegen diese Form blind, und zwar aus
        # Bauart: der Teleport-Waechter vergleicht KOORDINATEN und schweigt
        # genau dann, wenn der Ort ein anderer ist; der Flip-Waechter liest
        # ``location_last_updated_at`` und findet bei einem Auto, das nie
        # einen Zeitstempel schickt, nichts zu vergleichen. Der
        # Kilometerstand ist von beidem unabhaengig und sagt es trotzdem.
        #
        # Dieselbe Begruendung wie in v3.0.145, nur mit dem anderen Ausgang:
        # dort wird der Koordinate nicht geglaubt, also bleibt der neue Halt
        # ``unknown``. Hier ist sie frisch und von keinem Waechter
        # beanstandet — dann darf der neue Halt benannt werden.
        _odo_platz = open_evt.odometer_departed or open_evt.odometer_arrived
        if (_odo_platz is not None and sync.odometer_km is not None
                and sync.odometer_km - _odo_platz >= 1):
            if _drove_through(open_evt, sync):
                return _roll_forward(open_evt, sync, new_lat, new_lon)
            open_evt.departed_at = _abfahrt_anker(open_evt, sync)
            recompute_pe_soc(open_evt)
            db.session.commit()
            try:
                from services.vehicle.sync_service import (
                    request_force_refresh, request_post_move_reconcile,
                )
                request_force_refresh(reason='unknown_pe_moved_on',
                                      vehicle_id=veh_id)
                request_post_move_reconcile()
            except Exception:
                pass
            return _open_event(sync, new_lat, new_lon, vorher=open_evt)
        _upgrade_unknown(open_evt, sync)
        return open_evt

    # Unknown PE still unknown: we can't upgrade without fresh GPS, but
    # we can still extend last_seen_at (and soc_departed) on any sync
    # whose odometer matches — the car is demonstrably still parked at
    # the unknown spot. Lets the next drive's departed_at reflect the
    # actual leave time rather than the PE-open moment.
    if (open_evt is not None
            and open_evt.label == 'unknown'
            and sync.odometer_km is not None):
        last_odo = open_evt.odometer_departed or open_evt.odometer_arrived
        if last_odo is not None and sync.odometer_km == last_odo:
            _gesehen = _gesehen_um(open_evt, sync, seen_at)
            if open_evt.last_seen_at is None or _gesehen > open_evt.last_seen_at:
                open_evt.last_seen_at = _gesehen
            if sync.soc_percent is not None:
                open_evt.soc_departed = sync.soc_percent
            db.session.commit()
            return open_evt

    # Arrival-echo correction: pull ``soc_arrived`` down to the min
    # seen within the first 30 min of the PE's lifetime, regardless of
    # this sync's GPS freshness. Kia/Hyundai's first post-drive sync
    # often carries the PRE-drive SoC as a cloud cache echo, followed
    # by a partial-fresh sync (gps_ts = None) 10-20 s later with the
    # real post-drive SoC — that partial sync is rejected by the
    # freshness gate for GPS/location purposes (correct) but its SoC
    # reading is trustworthy when its odometer matches the PE's own
    # odometer (car is provably at the destination, not mid-drive).
    # Without this patch the stored ``soc_arrived`` keeps the echo and
    # the Fahrtenbuch edit modal disagrees with the trip row's delta
    # (which already uses ``_soc_min_in`` to bypass the echo).
    if (open_evt is not None
            and open_evt.arrived_at is not None
            and open_evt.odometer_arrived is not None
            and sync.odometer_km == open_evt.odometer_arrived
            and sync.soc_percent is not None
            and open_evt.soc_arrived is not None
            and sync.soc_percent < open_evt.soc_arrived
            and (sync.timestamp - open_evt.arrived_at).total_seconds() / 60.0
                <= _ARRIVAL_SOC_WINDOW_MIN):
        open_evt.soc_arrived = sync.soc_percent
        db.session.commit()

    if sync.location_lat is None or sync.location_lon is None:
        return None

    # Staleness gate (v2.28.11). When the sync's own GPS timestamp is
    # significantly older than the sync request, the lat/lon is almost
    # certainly a cloud-cache echo of the last known position — not a
    # fresh fix. Treat it exactly like Kia's "None" GPS behaviour: ignore
    # entirely, so PE doesn't build phantom transitions out of echoes.
    if sync.location_last_updated_at is not None and _position_stamp(sync) is None:
        age_min = (sync.timestamp - sync.location_last_updated_at).total_seconds() / 60.0
        if age_min > STALE_GPS_MAX_MIN:
            return None
    # v3.0.222: and a position from before the car's latest drive is as
    # good as none, however young its fix looks.
    if _predates_motion():
        return None

    lat, lon = float(sync.location_lat), float(sync.location_lon)

    if open_evt is None:
        # No open event → open one at the current location
        return _open_event(sync, lat, lon, vorher=None)

    distance = _haversine_m(open_evt.lat, open_evt.lon, lat, lon)

    if distance <= SAME_PLACE_M:
        # Trust gate for same-place updates: only advance PE state from
        # syncs whose GPS fix is KNOWN-FRESH (gps_ts present AND within
        # the staleness threshold). A missing gps_ts is the Kia/Hyundai
        # cache-echo fingerprint: the cloud returns the origin's GPS
        # (matching this PE's coords by chance) while the car is already
        # driving, with partially-fresh telemetry (e.g. post-drive SoC)
        # riding along. Advancing soc_departed from such a sync captured
        # mid-drive SoC drops as if they happened at the origin —
        # e.g. a 50 % → 45 % Home arrival that was actually the SoC
        # drop across the commute itself. Without a fresh gps_ts we
        # cannot distinguish the two.
        # 🔴 v3.0.153: hier stand eine ZWEITE, eigene Frischepruefung, die
        # ``location_last_updated_at`` schlicht verlangte. v3.0.147 hat die
        # Frage "traegt DIESER Sync einen Zeitstempel" durch "schickt dieses
        # Auto je einen" ersetzt — aber nur in ``_is_fresh_gps``. Diese Kopie
        # blieb streng, und damit war die Behebung fuer ein Auto, dessen Wolke
        # NIE einen Zeitstempel sendet, an dieser Stelle wirkungslos: der
        # Zweig kehrte bei jedem Sync sofort zurueck, ``last_seen_at`` und
        # ``odometer_departed`` wuchsen nie mit.
        #
        # Gemessen auf vier Installationen: dort, wo die Wolke Zeitstempel
        # schickt, wurde ``last_seen_at`` bei 373 von 624, 182 von 283 und
        # 158 von 326 Haltn fortgeschrieben — auf der Installation ohne
        # Zeitstempel bei 7 von 194, und 6 davon stammen aus einem Import.
        #
        # 🔑 Die Folge war nicht nur ein fehlendes Feld. Die Odometer-Rettung
        # schliesst einen Halt bei ``last_seen_at or arrived_at``; stand
        # ``last_seen_at`` nie fort, fallen Ankunft und Abfahrt zusammen und
        # der Halt hat Dauer null. Im Fahrtenbuch erscheint dann eine Fahrt,
        # die in derselben Sekunde ankommt und abfaehrt, und die echte Fahrt
        # des Tages fehlt.
        #
        # Es gibt jetzt genau EINE Frischepruefung. Der Echo-Schutz bleibt
        # voll erhalten: wer sonst Zeitstempel liefert und einen auslaesst,
        # ist weiter abgewiesen — darum ist die Antwort ``_is_fresh_gps`` und
        # nicht "Zeitstempel egal".
        if not _is_fresh_gps():
            return open_evt

        # Odometer-jump split: if a fresh-GPS sync lands on the same
        # spot but the odometer has advanced ≥ 1 km since the last
        # at-spot reading, the car took an invisible round trip (left
        # and returned before any move was observed). Close the current
        # PE at its last confirmed at-spot timestamp and open a fresh
        # one at the same coord. The in-between window becomes a
        # clearly-marked PE gap that SDK trip-reconcile can bind a
        # matching trip to.
        last_odo = open_evt.odometer_departed or open_evt.odometer_arrived
        if (last_odo is not None
                and sync.odometer_km is not None
                and sync.odometer_km - last_odo >= 1):
            if _drove_through(open_evt, sync):
                return _roll_forward(open_evt, sync, lat, lon)
            open_evt.departed_at = _abfahrt_anker(open_evt, sync)
            recompute_pe_soc(open_evt)
            db.session.commit()
            try:
                from services.vehicle.sync_service import (
                    request_force_refresh, request_post_move_reconcile,
                )
                request_force_refresh(reason='odo_jump_split', vehicle_id=veh_id)
                request_post_move_reconcile()
            except Exception:
                pass
            return _open_event(sync, lat, lon, vorher=open_evt)

        # Car still at the same spot. Top up arrival fields that were
        # missing on open, continuously track the latest at-spot state
        # in odometer_departed/soc_departed (so they reflect "last known
        # while still here" when the move is later detected — not the
        # first sync at the new location), and bump last_seen_at.
        if open_evt.odometer_arrived is None and sync.odometer_km:
            open_evt.odometer_arrived = sync.odometer_km
        if open_evt.soc_arrived is None and sync.soc_percent:
            open_evt.soc_arrived = sync.soc_percent
        if sync.odometer_km is not None:
            open_evt.odometer_departed = sync.odometer_km
        if sync.soc_percent is not None:
            open_evt.soc_departed = sync.soc_percent
        # Only advance last_seen_at forward, never backward (matters during backfill)
        _gesehen = _gesehen_um(open_evt, sync, seen_at)
        if open_evt.last_seen_at is None or _gesehen > open_evt.last_seen_at:
            open_evt.last_seen_at = _gesehen
        db.session.commit()
        return open_evt

    if distance >= MOVE_THRESHOLD_M:
        # Odometer guard: if the car's odometer hasn't advanced since the
        # last at-spot sync, the GPS "move" is a cache echo, not a real
        # relocation. Seen on Hyundai Bluelink: cloud occasionally serves
        # a stale GPS fix with a deceptively fresh timestamp (e.g. 4 min
        # old, below the 30-min staleness gate) pointing at an earlier
        # location (morning's Work coord). The odometer is the ground
        # truth — if it hasn't moved, the car hasn't moved. Ignoring the
        # sync here keeps the current PE intact and prevents a phantom
        # PE-pair from appearing in Fahrtenbuch.
        last_odo = open_evt.odometer_departed or open_evt.odometer_arrived
        if (last_odo is not None
                and sync.odometer_km is not None
                and abs(sync.odometer_km - last_odo) < 1):
            return open_evt
        # v3.0.222: a fresh fix on the way, while the odometer keeps
        # climbing — the stop opened at the previous poll moves along.
        if _drove_through(open_evt, sync):
            return _roll_forward(open_evt, sync, lat, lon)
        # Close the PE at this sync's timestamp — the first sync at the
        # NEW location. That over-estimates drive-time (real departure
        # was earlier) but is never poisoned by a cache-echo that
        # advanced ``last_seen_at`` past the true leave moment. For
        # Kia/Hyundai the reconciler snaps ``departed_at`` to the SDK
        # trip start shortly afterwards anyway; for brands without
        # tripinfo this is the safest single-sync-sourced anchor.
        open_evt.departed_at = sync.timestamp
        # Cars without their own trip source: the odometer says the car
        # had already driven when this fix was taken, so it left after the
        # last moment it was seen standing here, not at this poll.
        _ab = _seen_standing_until(open_evt, sync)
        if _ab is not None:
            open_evt.departed_at = _ab
        if open_evt.odometer_departed is None and sync.odometer_km is not None:
            open_evt.odometer_departed = sync.odometer_km
        if open_evt.soc_departed is None and sync.soc_percent is not None:
            open_evt.soc_departed = sync.soc_percent
        recompute_pe_soc(open_evt)
        db.session.commit()
        # Ask the sync service to schedule an immediate force-refresh on
        # the next tick so curr.arrived_at / soc_arrived / odometer_arrived
        # at the new location reflect a fresh reading, not whatever stale
        # cached state the periodic sync happened to pull.
        try:
            from services.vehicle.sync_service import (
                request_force_refresh, request_post_move_reconcile,
            )
            request_force_refresh(reason='motion_detected', vehicle_id=veh_id)
            # Kick off a one-shot SDK backfill + reconcile so the
            # finished trip's departed_at/arrived_at snap to SDK times
            # immediately instead of waiting until the 03:00 nightly
            # task. Regen/SoC lookups then see the correct timestamps.
            request_post_move_reconcile()
        except Exception:
            pass
        return _open_event(sync, lat, lon, vorher=open_evt)

    return open_evt


def release_stuck_parking_events(vehicle_id=None) -> int:
    """Close open parking events the car has provably driven away from.

    A placeholder opened by :func:`_open_unknown` carries sentinel coords and
    waits for a sync with *fresh* GPS to stamp the real location onto it. When
    fresh GPS stops arriving — measured on a live Kia install on 2026-10-05,
    where a 12 V lockout suppressed every force-refresh for 25 h — it waits
    forever, and because it is the open PE the whole trip log stops there.

    The odometer is the way out: if the newest sync shows the car has driven
    on, the event provably belongs to the past and is closed at its
    ``last_seen_at``. Without that proof it stays open — an event for a car
    that really is still standing there must not be swept away.

    🔴 v3.0.152: until now this was restricted to ``label == 'unknown'``, and
    that restriction never carried any weight. The odometer is what decides,
    and it says the same thing about a stay that carries a real address: the
    car is 4661 km further on, so it did not stay. Measured on a live install
    whose backfill left a named stay open from May — superseded by 176 later
    events and still shown as ongoing. The label describes WHERE the car
    stood, not whether it is still there.

    Note the restriction was never a safeguard either: the odometer test alone
    protects the genuinely current event, because a car that has not moved
    since the event opened shows a difference of zero. Checked across four
    live installs before the change: exactly one event was affected, and every
    current one stayed open.

    Returns the number of events closed.
    """
    from models.database import VehicleSync
    q = ParkingEvent.query.filter(ParkingEvent.departed_at.is_(None))
    if vehicle_id is not None:
        q = q.filter(ParkingEvent.vehicle_id == vehicle_id)
    befreit = 0
    for pe in q.all():
        odo_pe = pe.odometer_departed or pe.odometer_arrived
        if odo_pe is None:
            continue
        sq = VehicleSync.query.filter(VehicleSync.odometer_km.isnot(None))
        if pe.vehicle_id is not None:
            sq = sq.filter(VehicleSync.vehicle_id == pe.vehicle_id)
        neuester = sq.order_by(VehicleSync.timestamp.desc()).first()
        if neuester is None or neuester.odometer_km - odo_pe < 1:
            continue
        pe.departed_at = pe.last_seen_at or pe.arrived_at
        befreit += 1
    if befreit:
        db.session.commit()
    return befreit


def _open_event(sync, lat: float, lon: float, *, vorher) -> ParkingEvent:
    """``vorher`` is the stop just closed (or None); it dates the arrival."""
    label, fav_name = _label_with_memory(lat, lon)
    # Initialize odometer_departed / soc_departed to the arrival values
    # so even a one-sync parking event has meaningful "when-leaving" data.
    # Same-place syncs will overwrite with newer at-spot values until the
    # car moves.
    evt = ParkingEvent(
        vehicle_id=getattr(sync, 'vehicle_id', None),
        arrived_at=_ankunft_anker(vorher, sync),
        last_seen_at=sync.timestamp,
        lat=lat,
        lon=lon,
        label=label,
        favorite_name=fav_name,
        odometer_arrived=sync.odometer_km,
        odometer_departed=sync.odometer_km,
        soc_arrived=sync.soc_percent,
        soc_departed=sync.soc_percent,
    )
    db.session.add(evt)
    db.session.commit()
    return evt


def repariere_halte_ohne_dauer(vehicle_id=None) -> int:
    """Einen Halt, der zu Dauer null zusammengefallen ist, am Beweis aufziehen.

    Hinterlassenschaft der zweiten Frischepruefung (siehe v3.0.153 in
    ``update_parking_from_sync``): stand ``last_seen_at`` nie fort, schloss die
    Odometer-Rettung den Halt auf seine eigene Ankunftszeit. Im Fahrtenbuch
    steht dann eine Fahrt, die in derselben Sekunde ankommt und abfaehrt, und
    die echte Fahrt des Tages fehlt.

    🔑 Geraten wird nichts. Die Abfahrt wird nur auf einen Sync gesetzt, der
    das Auto NACHWEISLICH noch an diesem Halt zeigt: dieselbe Koordinate
    (innerhalb ``SAME_PLACE_M``), derselbe Kilometerstand wie bei der Ankunft,
    und zeitlich vor dem naechsten Halt desselben Autos. Gibt es keinen
    solchen Sync, bleibt der Halt unveraendert — ein Halt von null Sekunden
    kann auch einfach die Wahrheit sein.

    Trockenlauf ueber vier Installationen vor der Aenderung: 79 Halte mit
    Dauer null, davon 6 mit Beweis (die laengste Korrektur 23 h, die kuerzeste
    5 s), 73 ohne Beweis und damit unberuehrt.

    Gibt die Zahl der korrigierten Halte zurueck.
    """
    from models.database import VehicleSync
    q = ParkingEvent.query.filter(
        ParkingEvent.departed_at.isnot(None),
        ParkingEvent.departed_at == ParkingEvent.arrived_at)
    if vehicle_id is not None:
        q = q.filter(ParkingEvent.vehicle_id == vehicle_id)
    korrigiert = 0
    for pe in q.order_by(ParkingEvent.arrived_at.asc()).all():
        if pe.lat is None or pe.lon is None or pe.odometer_arrived is None:
            continue
        naechster = (ParkingEvent.query
                     .filter(ParkingEvent.vehicle_id == pe.vehicle_id,
                             ParkingEvent.arrived_at > pe.arrived_at)
                     .order_by(ParkingEvent.arrived_at.asc()).first())
        sq = (VehicleSync.query
              .filter(VehicleSync.vehicle_id == pe.vehicle_id,
                      VehicleSync.timestamp > pe.arrived_at,
                      VehicleSync.location_lat.isnot(None),
                      VehicleSync.location_lon.isnot(None),
                      VehicleSync.odometer_km == pe.odometer_arrived))
        if naechster is not None:
            sq = sq.filter(VehicleSync.timestamp < naechster.arrived_at)
        beweis = None
        for s in sq.order_by(VehicleSync.timestamp.desc()).all():
            if _haversine_m(pe.lat, pe.lon, float(s.location_lat),
                            float(s.location_lon)) <= SAME_PLACE_M:
                beweis = s
                break
        if beweis is None:
            continue
        pe.departed_at = beweis.timestamp
        if pe.last_seen_at is None or beweis.timestamp > pe.last_seen_at:
            pe.last_seen_at = beweis.timestamp
        if beweis.odometer_km is not None:
            pe.odometer_departed = beweis.odometer_km
        if beweis.soc_percent is not None:
            pe.soc_departed = beweis.soc_percent
        recompute_pe_soc(pe)
        db.session.commit()
        korrigiert += 1
    return korrigiert


def repariere_zurueckdatierte_ankunft(vehicle_id=None) -> int:
    """Einen LAUFENDEN Halt, dessen Ort erst viel spaeter eintraf, richtigstellen.

    Hinterlassenschaft des Nachbeschriftens (siehe v3.0.153 in
    ``update_parking_from_sync``): auf einen Platzhalter wurde eine Koordinate
    gestempelt, die erst Stunden und Kilometer spaeter kam. Gemessen: Ankunft
    um 3 h 16 min zurueckdatiert, die Fahrt von 36 km dazwischen fehlte.

    🔴 Bewusst nur der OFFENE Halt, und das ist eine Eigenschaft, keine
    gewaehlte Zahl. Der Trockenlauf fand dieselbe Form auch auf zwei
    GESCHLOSSENEN Halten einer anderen Installation — dort mit einem einzigen
    Kilometer Unterschied. Ein Kilometer ist genau das Rauschband, das dieses
    Modul anderswo selbst als "keine Bewegung" liest, und die Endpunkte eines
    geschlossenen Halts sind ausserdem schon am SDK-Fahrtenabgleich
    ausgerichtet. Sie umzuschreiben waere gegen den Abgleich gearbeitet und
    waere geraten, nicht repariert. Der laufende Halt dagegen ist von keinem
    Abgleich beruehrt und sein Fehler wirkt weiter.

    Ergebnis ist genau das, was der korrigierte Code selbst erzeugt haette:
    der Halt faellt auf einen namenlosen Platzhalter zurueck und wird zu
    seinem eigenen Zeitpunkt geschlossen, und der benannte Halt beginnt an
    dem Sync, der das Auto dort zum ersten Mal zeigt.

    Gibt die Zahl der richtiggestellten Halte zurueck.
    """
    from models.database import VehicleSync
    q = ParkingEvent.query.filter(ParkingEvent.departed_at.is_(None))
    if vehicle_id is not None:
        q = q.filter(ParkingEvent.vehicle_id == vehicle_id)
    gerichtet = 0
    for pe in q.all():
        if (pe.lat is None or pe.lon is None or pe.odometer_arrived is None
                or pe.label in (None, 'unknown')):
            continue
        if abs(pe.lat) < 1e-9 and abs(pe.lon) < 1e-9:
            continue                      # Sentinel — kein Ort zum Pruefen
        erster = None
        for s in (VehicleSync.query
                  .filter(VehicleSync.vehicle_id == pe.vehicle_id,
                          VehicleSync.timestamp >= pe.arrived_at,
                          VehicleSync.location_lat.isnot(None),
                          VehicleSync.location_lon.isnot(None))
                  .order_by(VehicleSync.timestamp.asc()).all()):
            if _haversine_m(pe.lat, pe.lon, float(s.location_lat),
                            float(s.location_lon)) <= SAME_PLACE_M:
                erster = s
                break
        if erster is None or erster.timestamp <= pe.arrived_at:
            continue
        if (erster.odometer_km is None
                or erster.odometer_km - pe.odometer_arrived < 1):
            continue                      # das Auto stand — nichts zu richten
        # Der benannte Halt beginnt dort, wo das Auto zum ersten Mal belegt ist.
        neu = ParkingEvent(
            vehicle_id=pe.vehicle_id,
            arrived_at=erster.timestamp,
            last_seen_at=pe.last_seen_at
                if (pe.last_seen_at and pe.last_seen_at > erster.timestamp)
                else erster.timestamp,
            departed_at=None,
            lat=pe.lat, lon=pe.lon, label=pe.label,
            favorite_name=pe.favorite_name, address=pe.address,
            odometer_arrived=erster.odometer_km,
            odometer_departed=erster.odometer_km,
            soc_arrived=erster.soc_percent,
            soc_departed=erster.soc_percent,
        )
        # Und der Abschnitt davor faellt auf das zurueck, was er wirklich war:
        # ein Kilometerstand ohne Ort, geschlossen zu seiner eigenen Zeit.
        pe.lat = 0.0
        pe.lon = 0.0
        pe.label = 'unknown'
        pe.favorite_name = None
        pe.address = None
        pe.departed_at = pe.last_seen_at \
            if (pe.last_seen_at and pe.last_seen_at < erster.timestamp) \
            else pe.arrived_at
        db.session.add(neu)
        db.session.commit()
        recompute_pe_soc(pe)
        recompute_pe_soc(neu)
        db.session.commit()
        gerichtet += 1
    return gerichtet


def _open_unknown(sync, *, vorher) -> ParkingEvent:
    """Open a placeholder PE when an odo-advance closed the previous one
    but no fresh GPS is available to anchor the new location. Coords are
    sentinel (0,0) and label is 'unknown'. A later fresh-GPS sync
    upgrades it via ``_upgrade_unknown``."""
    evt = ParkingEvent(
        vehicle_id=getattr(sync, 'vehicle_id', None),
        arrived_at=_ankunft_anker(vorher, sync),
        last_seen_at=sync.timestamp,
        lat=0.0,
        lon=0.0,
        label='unknown',
        favorite_name=None,
        odometer_arrived=sync.odometer_km,
        odometer_departed=sync.odometer_km,
        soc_arrived=sync.soc_percent,
        soc_departed=sync.soc_percent,
    )
    db.session.add(evt)
    db.session.commit()
    return evt


def _upgrade_unknown(evt: ParkingEvent, sync) -> None:
    """Fill in real coords and label on an Unknown PE from a fresh-GPS
    sync. Keeps ``arrived_at`` (the odo-advance anchor) — the fresh-GPS
    sync may be many minutes after actual arrival. SDK reconcile can
    still snap arrived_at to the true trip-end moment."""
    lat, lon = float(sync.location_lat), float(sync.location_lon)
    label, fav_name = _label_with_memory(lat, lon, exclude_id=evt.id)
    evt.lat = lat
    evt.lon = lon
    evt.label = label
    evt.favorite_name = fav_name
    evt.address = None  # will be populated by geocode loop
    if evt.last_seen_at is None or sync.timestamp > evt.last_seen_at:
        evt.last_seen_at = sync.timestamp
    if sync.soc_percent is not None:
        evt.soc_departed = sync.soc_percent
    db.session.commit()


def _stamp_closed_pe(evt: ParkingEvent, sync) -> None:
    """Retroactively stamp the fresh-GPS coord + classified label onto
    a just-closed Unknown PE. Used by the Hyundai 1-step-behind rule
    at odo-advance: Hyundai Bluelink's fresh-GPS at the moment of a
    detected drive represents the car's LAST known location (where it
    was DURING the closing PE's lifetime), not the drive's destination.
    So when the open PE was Unknown — opened because its own arrival
    sync had no fresh GPS — this later odo-advance is our chance to
    reveal what spot it actually was. Only timestamps stay untouched;
    the whole identity (coord/label/name) gets written in place."""
    lat, lon = float(sync.location_lat), float(sync.location_lon)
    label, fav_name = _label_with_memory(lat, lon, exclude_id=evt.id)
    evt.lat = lat
    evt.lon = lon
    evt.label = label
    evt.favorite_name = fav_name
    evt.address = None


def recompute_pe_soc(evt: ParkingEvent, soc_lookup=None) -> bool:
    """Align a PE's ``soc_arrived`` / ``soc_departed`` with the values
    that the trip display would derive from ``VehicleSync``.

    Two data-quality problems the raw state-machine capture leaves behind:

    1. **Arrival echo.** Kia/Hyundai clouds often return the pre-drive SoC
       on the very first sync at the new odometer — fresh GPS + new
       odometer + stale SoC. Seconds later the real post-drive SoC lands.
       The PE is opened from that first sync and sticks with the echo
       unless a same-place update beats the trust gate. ``_soc_min_in``
       over the first 30 min of arrival window picks the lowest reading
       — i.e. the real post-drive SoC — because any in-window charging
       pulse would only drag it further below and comes back above later.

    2. **Departure gating.** The same trust gate blocks SoC updates on
       any same-place sync whose ``gps_ts`` is missing (the partial-echo
       fingerprint). That's correct for coord updates but under-reports
       ``soc_departed`` at drives where only the partial syncs carried
       real post-parked SoC. ``_soc_before(departed_at)`` scans raw
       VehicleSync regardless of gps_ts, which is what the trip
       ``start_soc`` uses — so aligning ``soc_departed`` to it matches
       what the user sees in the Fahrtenbuch row.

    Returns True if either field changed.
    """
    if evt is None or evt.arrived_at is None:
        return False
    if soc_lookup is None:
        soc_lookup = _load_soc_lookup()
    soc_lookup = _lookup_of(soc_lookup, evt.vehicle_id)

    changed = False
    window_end = evt.arrived_at + timedelta(minutes=_ARRIVAL_SOC_WINDOW_MIN)
    if evt.departed_at is not None and evt.departed_at < window_end:
        window_end = evt.departed_at
    new_arr = _soc_min_in(soc_lookup, evt.arrived_at, window_end)
    if new_arr is not None and new_arr != evt.soc_arrived:
        evt.soc_arrived = new_arr
        changed = True

    if evt.departed_at is not None:
        new_dep = _soc_before(soc_lookup, evt.departed_at)
        # Fallback: when no strictly-before sync exists (e.g. the PE
        # never saw a fresh-gps-ts reading so ``_soc_before`` skips its
        # own in-lifetime syncs too), keep the running soc_departed the
        # state machine collected — better than blanking it out.
        if new_dep is not None and new_dep != evt.soc_departed:
            evt.soc_departed = new_dep
            changed = True
        # v3.0.231: a charging stop is left with the SoC the charge reached,
        # not with the last poll taken while it was still running.
        _left = soc_leaving_charge_stop(evt)
        if _left is not None and _left[0] > (evt.soc_departed or 0):
            evt.soc_departed = _left[0]
            changed = True

    return changed


def repair_all_pe_soc() -> dict:
    """One-shot maintenance: walk every PE and run ``recompute_pe_soc``.

    Returns ``{'checked': N, 'fixed': M}``.
    """
    soc_lookup = _load_soc_lookup()
    events = ParkingEvent.query.order_by(ParkingEvent.arrived_at.asc()).all()
    fixed = 0
    for evt in events:
        if recompute_pe_soc(evt, soc_lookup):
            fixed += 1
    if fixed:
        db.session.commit()
    return {'checked': len(events), 'fixed': fixed}


def _previous_labelled_pe(evt: ParkingEvent) -> Optional[ParkingEvent]:
    """Most recent ParkingEvent ending before ``evt`` that has a real
    label (not ``'unknown'``, not ``None``) and real coords. Used by
    the 1-step-behind repeat-echo guard to compare a candidate stamp
    coord against the last confirmed location.

    v2.29: scoped to ``evt.vehicle_id`` so a Skoda's predecessors don't
    pollute a Niro's repeat-echo guard.
    """
    q = (ParkingEvent.query
         .filter(ParkingEvent.id != evt.id)
         .filter(ParkingEvent.departed_at.isnot(None))
         .filter(ParkingEvent.label.isnot(None))
         .filter(ParkingEvent.label != 'unknown')
         .filter(ParkingEvent.arrived_at < evt.arrived_at))
    if evt.vehicle_id is not None:
        q = q.filter(ParkingEvent.vehicle_id == evt.vehicle_id)
    return q.order_by(ParkingEvent.arrived_at.desc()).first()




def get_parking_events(limit: Optional[int] = None,
                       since: Optional[datetime] = None,
                       vehicle_id: Optional[int] = None):
    q = ParkingEvent.query.order_by(ParkingEvent.arrived_at.desc())
    if vehicle_id is not None:
        # v3.0.280: filter before the limit — the newest 200 of the whole
        # fleet left an archived car's stops out of its own page
        q = q.filter(ParkingEvent.vehicle_id == vehicle_id)
    if since:
        q = q.filter(ParkingEvent.arrived_at >= since)
    if limit:
        q = q.limit(limit)
    return q.all()


class _Lookup(list):
    """Sorted (timestamp, value) rows plus the timestamp column, built once.

    The per-trip helpers below used to rebuild ``[r[0] for r in lookup]`` on
    every call, which is quadratic for a long history."""

    def __init__(self, rows):
        super().__init__(rows)
        self.keys = [r[0] for r in self]


class _PerCar:
    """Readings split by vehicle (v3.0.234). Two active cars have
    overlapping SoC / regen series; one shared series let a trip of car A
    pick up a reading of car B. ``of(vehicle_id)`` gives that car's sorted
    ``_Lookup``; a missing id (legacy rows without a vehicle) gets all rows."""

    def __init__(self, rows):
        by_car, every = {}, []
        for ts, val, vid in rows:
            by_car.setdefault(vid, []).append((ts, val))
            every.append((ts, val))
        self._by_car = {k: _Lookup(v) for k, v in by_car.items()}
        self._all = _Lookup(every)

    def of(self, vehicle_id):
        if vehicle_id is None:
            return self._all
        return self._by_car.get(vehicle_id) or _Lookup([])

    def __bool__(self):
        return bool(self._all)


def _lookup_of(lookup, vehicle_id):
    """The per-car series of a ``_PerCar`` (plain lookups pass through)."""
    return lookup.of(vehicle_id) if isinstance(lookup, _PerCar) else lookup


def _keys_of(lookup):
    keys = getattr(lookup, 'keys', None)
    return keys if keys is not None else [r[0] for r in lookup]


def _load_regen_lookup():
    """Return a list of (timestamp, cumulative_kwh) for all vehicle syncs
    that have a cumulative regen value, sorted ascending. Used for O(log n)
    per-trip lookups via bisect."""
    from models.database import VehicleSync
    rows = (db.session.query(VehicleSync.timestamp,
                             VehicleSync.regen_cumulative_kwh,
                             VehicleSync.vehicle_id)
            .filter(VehicleSync.regen_cumulative_kwh.isnot(None))
            .order_by(VehicleSync.timestamp.asc(), VehicleSync.id.asc())
            .all())
    return _PerCar(rows)


def _cum_regen_at(lookup, ts, strict=False):
    """Return cumulative regen at (or strictly before, if strict=True) ts.
    None if no data before ts."""
    if not lookup or ts is None:
        return None
    keys = _keys_of(lookup)
    idx = (bisect.bisect_left(keys, ts) if strict else bisect.bisect_right(keys, ts)) - 1
    if idx < 0:
        return None
    return lookup[idx][1]


def _cum_regen_at_with_ts(lookup, ts, strict=False):
    """Same as ``_cum_regen_at`` but also returns the snapped row's
    timestamp so callers can detect a wide gap between the trip endpoint
    and the sync row backing the cumulative reading. (None, None) when
    no row qualifies."""
    if not lookup or ts is None:
        return (None, None)
    keys = _keys_of(lookup)
    idx = (bisect.bisect_left(keys, ts) if strict else bisect.bisect_right(keys, ts)) - 1
    if idx < 0:
        return (None, None)
    return lookup[idx]


def _cum_regen_at_or_after(lookup, ts):
    """Return cumulative regen at the first sync with ts >= ``ts``.

    Used for trip-end regen after v2.28.20 started snapping
    ``curr.arrived_at`` to the SDK-derived physical arrival moment
    (which is typically EARLIER than the first at-destination sync).
    ``_cum_regen_at`` would then return the last pre-drive sync's
    cumulative value — making regen look like zero. We want the first
    post-arrival regen reading instead."""
    if not lookup or ts is None:
        return None
    keys = _keys_of(lookup)
    idx = bisect.bisect_left(keys, ts)
    if idx >= len(lookup):
        return None
    return lookup[idx][1]


def _cum_regen_at_or_after_with_ts(lookup, ts):
    """Tuple variant of ``_cum_regen_at_or_after`` for gap detection."""
    if not lookup or ts is None:
        return (None, None)
    keys = _keys_of(lookup)
    idx = bisect.bisect_left(keys, ts)
    if idx >= len(lookup):
        return (None, None)
    return lookup[idx]


def _load_soc_lookup():
    """Return (ts, soc_percent) for every VehicleSync that carries SoC,
    sorted ascending. Used to find the last known SoC strictly before a
    trip's departure timestamp — which is the only way to recover the
    SoC *at origin* as the car leaves, because ParkingEvent.soc_departed
    is captured by the first sync at the *new* location (post-trip)."""
    from models.database import VehicleSync
    rows = (db.session.query(VehicleSync.timestamp, VehicleSync.soc_percent,
                             VehicleSync.vehicle_id)
            .filter(VehicleSync.soc_percent.isnot(None))
            .order_by(VehicleSync.timestamp.asc(), VehicleSync.id.asc())
            .all())
    return _PerCar(rows)


def _soc_before(lookup, ts):
    """Most recent SoC strictly before ts. None if no earlier sync."""
    if not lookup or ts is None:
        return None
    keys = _keys_of(lookup)
    idx = bisect.bisect_left(keys, ts) - 1
    if idx < 0:
        return None
    return lookup[idx][1]


def _soc_before_with_ts(lookup, ts):
    """Tuple variant of ``_soc_before`` for gap detection."""
    if not lookup or ts is None:
        return (None, None)
    keys = _keys_of(lookup)
    idx = bisect.bisect_left(keys, ts) - 1
    if idx < 0:
        return (None, None)
    return lookup[idx]


def _soc_min_in(lookup, start_ts, end_ts):
    """Lowest SoC seen in the half-open window [start_ts, end_ts]. None
    if no syncs in that window.

    Used to find the real trip-end SoC when the first at-destination
    sync is a stale cache echo carrying the pre-drive SoC. Kia e-GMP
    and Hyundai Bluelink both exhibit this: after a drive ends, the
    server's first response to our poll sometimes still reports the
    SoC value it held before the drive (the ECU has uploaded fresh
    GPS / odometer but not yet the fresh SoC). A minute or two later
    the true post-drive SoC lands. Taking the minimum over a short
    window after arrival catches the real value and ignores the echo.
    Charging at the destination only pulls the minimum *lower* than
    soc_arrived briefly — by the time SoC recovers above soc_arrived
    the window is usually closed — so this stays safe there too.
    """
    if not lookup or start_ts is None or end_ts is None:
        return None
    keys = _keys_of(lookup)
    lo = bisect.bisect_left(keys, start_ts)
    hi = bisect.bisect_right(keys, end_ts)
    if lo >= hi:
        return None
    return min(lookup[i][1] for i in range(lo, hi))


def _soc_min_in_with_ts(lookup, start_ts, end_ts):
    """Tuple variant of ``_soc_min_in`` for gap detection. Returns
    (timestamp, soc) of the row that produced the minimum. (None, None)
    if the window is empty."""
    if not lookup or start_ts is None or end_ts is None:
        return (None, None)
    keys = _keys_of(lookup)
    lo = bisect.bisect_left(keys, start_ts)
    hi = bisect.bisect_right(keys, end_ts)
    if lo >= hi:
        return (None, None)
    best_idx = min(range(lo, hi), key=lambda i: lookup[i][1])
    return lookup[best_idx]


_SDK_STATS_MATCH_TOLERANCE_MIN = 20
_ARRIVAL_SOC_WINDOW_MIN = 30
# Beyond this gap between a trip endpoint and the nearest sync row, the
# cum-regen / SoC measurements are too far apart from the actual drive
# moment to be trustworthy — we estimate from km × static rate instead.
# 30 min covers normal smart-mode 10-min cadence with two missed samples;
# a longer gap usually means the bg-loop was wedged or the sync stream
# was otherwise interrupted.
_SYNC_GAP_TOLERANCE_MIN = 30


def _find_sdk_stats(sdk_rows, pe_departed_at, exclude_ids=None):
    """Find the SDK trip whose start_time is closest to this PE-pair's
    departure, within ±20 min, skipping any IDs in ``exclude_ids``.

    Returns the matching VehicleTrip row or None.

    The exclude_ids dedup prevents one SDK trip from attaching to two
    PE pairs when a phantom PE (e.g. GPS jitter creating a spurious
    home→elsewhere→home split) sits near the real trip. After v2.28.12
    reconcile, real PE pairs have ``prev.departed_at`` == ``sdk.start_time``
    exactly, so the phantom has no chance of outscoring the real pair
    — it only wins when it's the only candidate. Tightened from the
    pre-v2.28.15 60-min tolerance, which was routinely catching the
    wrong SDK trip when drives were closely spaced.
    """
    if not sdk_rows or pe_departed_at is None:
        return None
    excluded = exclude_ids or set()
    tol = timedelta(minutes=_SDK_STATS_MATCH_TOLERANCE_MIN)
    best = None
    best_delta = tol + timedelta(seconds=1)
    # A row list sorted by start time (``_SdkList``) is entered at the window
    # instead of being read from the start for every stop.
    starts = getattr(sdk_rows, 'starts', None)
    if starts is not None:
        lo = bisect.bisect_left(starts, pe_departed_at - tol)
        hi = bisect.bisect_right(starts, pe_departed_at + tol)
        candidates = sdk_rows[lo:hi]
    else:
        candidates = sdk_rows
    for t in candidates:
        if t.id in excluded:
            continue
        delta = abs(t.start_time - pe_departed_at)
        if delta <= tol and delta < best_delta:
            best, best_delta = t, delta
    return best


def _unknown_endpoint_dict(include_departed: bool = False,
                           time_override: Optional[datetime] = None,
                           address: Optional[str] = None):
    """Stub for SDK-fallback trips on historical days where no polling
    data exists. label='unknown' lets the template render 'Ort unbekannt'.
    With ``address`` (a place name the trip's source gave as text, e.g.
    Leapmotor Mate's export) the stub is labelled 'other' and shows it —
    still without coordinates."""
    return {
        'id': None, 'lat': None, 'lon': None,
        'label': 'other' if address else 'unknown', 'name': None,
        'address': address or None,
        'arrived_at': time_override.isoformat() if time_override else None,
        **({'departed_at': time_override.isoformat() if time_override else None}
           if include_departed else {}),
    }


def unknown_duration_window(prev, curr):
    """(last sighting at the origin, first sighting at the destination) when
    the trip's duration cannot be known, else None.

    Unknown means: departure and arrival are the same second (a source that
    is polled thinly dates both at the poll that saw the car moved) and the
    last sighting at the origin lies more than the poll tolerance before it.
    """
    dep, arr = prev.departed_at, curr.arrived_at
    if dep is None or arr is None or abs((arr - dep).total_seconds()) > 1:
        return None
    seen = prev.last_seen_at or prev.arrived_at
    if seen is None or seen > arr:
        return None
    if (arr - seen).total_seconds() / 60.0 <= _SYNC_GAP_TOLERANCE_MIN:
        return None
    return seen, arr


def _event_to_dict(evt, include_departed: bool = False,
                   time_override: Optional[datetime] = None):
    """Shape a ParkingEvent into the dict the trips UI expects.

    ``time_override`` is used when an SDK-only trip borrows this PE's
    location label/address but the actual departure/arrival time comes
    from the SDK trip, not the PE (e.g. a round trip within one Home
    PE where the car left and returned without generating a new PE).
    """
    # v3.0.8: home / work labels are translated at render time
    # (``t('trips.home')`` / ``t('trips.work')``) so the UI stays
    # consistent with the active language. Old PEs still carry the
    # historical ``favorite_name`` ("Home" / "Zu Hause" / "Arbeit"),
    # which produced a mix of languages on a single page when the user
    # switched UI language or migrated installs. Drop the stored name
    # for these two labels so the template's translation fallback
    # always wins; ``label='favorite'`` keeps its name (user-defined).
    name = evt.favorite_name
    if evt.label in ('home', 'work'):
        name = None
    if name == '_synth':
        # v3.0.10 internal synth marker — never expose to clients.
        name = None
    out = {
        'id': evt.id,
        'lat': evt.lat, 'lon': evt.lon,
        'label': evt.label, 'name': name,
        'address': evt.address,
        'arrived_at': (time_override.isoformat() if time_override is not None
                       else (evt.arrived_at.isoformat() if evt.arrived_at else None)),
    }
    if include_departed:
        out['departed_at'] = (time_override.isoformat() if time_override is not None
                              else (evt.departed_at.isoformat() if evt.departed_at else None))
    return out


class _EvList(list):
    """List of ParkingEvent rows that may carry a precomputed index."""


class _SdkList(list):
    """VehicleTrip rows in start-time order, with those times at hand."""

    def __init__(self, rows=()):
        super().__init__(rows)
        self.starts = [r.start_time for r in self]


# A waypoint only counts as "via" a saved place when its fix was taken
# during the drive and is at most this old at its poll.
VIA_FIX_MAX_MIN = STALE_GPS_MAX_MIN


def _load_via_points(events, locations=None) -> dict:
    """Polls taken DURING a drive at a saved place (home, work, favourite).

    A source that reports about every ten minutes does not show a short
    stop as a stop: one poll at the place, the next one already further on.
    The trip log keeps such a drive as one trip (see ``_drove_through``)
    and names the saved place it passed as "via …" instead of cutting the
    drive into pieces. Only cars without their own trip source — a car whose
    manufacturer reports trips has its stops from there.

    Returns ``{vehicle_id: [(timestamp, odometer, fix, label, name, lat,
    lon), …]}``, oldest first. Only polls with a position at a saved place
    and an odometer; whether a point lies inside a drive is decided per trip
    in ``_via_for_trip``.
    """
    if not events:
        return {}
    if locations is None:
        locations = _load_locations()
    if not (locations.get('home') or locations.get('work')
            or locations.get('favorites')):
        return {}
    from models.database import VehicleSync
    vids = {e.vehicle_id for e in events}
    out = {}
    for vid in vids:
        if _records_own_trips(vid):
            continue
        first = min((e.arrived_at for e in events
                     if e.vehicle_id == vid and e.arrived_at is not None),
                    default=None)
        if first is None:
            continue
        q = (db.session.query(VehicleSync.timestamp, VehicleSync.odometer_km,
                              VehicleSync.location_last_updated_at,
                              VehicleSync.location_lat, VehicleSync.location_lon)
             .filter(VehicleSync.timestamp >= first,
                     VehicleSync.odometer_km.isnot(None),
                     VehicleSync.location_lat.isnot(None),
                     VehicleSync.location_lon.isnot(None)))
        if vid is not None:
            q = q.filter(VehicleSync.vehicle_id == vid)
        pts = []
        for ts, odo, fix, lat, lon in q.order_by(VehicleSync.timestamp.asc()):
            label, name = _classify_location(float(lat), float(lon), locations)
            if label not in ('home', 'work', 'favorite'):
                continue
            pts.append((ts, odo, fix, label, name, float(lat), float(lon)))
        if pts:
            out[vid] = pts
    return out


def _same_place(evt, label, name, lat, lon) -> bool:
    if evt is None:
        return False
    if evt.label in ('home', 'work') and evt.label == label:
        return True
    if evt.label == 'favorite' and label == 'favorite' and evt.favorite_name == name:
        return True
    if evt.lat and evt.lon:
        return _haversine_m(float(evt.lat), float(evt.lon), lat, lon) <= 200.0
    return False


def _via_for_trip(points, prev, curr) -> list:
    """Saved places a drive passed between ``prev`` and ``curr``.

    A point belongs to the drive when its poll lies between departure and
    arrival, its odometer strictly between the trip's start and end (the car
    had driven and was not there yet), and its fix was taken after the
    departure and is fresh at the poll. The start and end places themselves
    are never "via". Consecutive repeats of one place count once.
    """
    if not points or prev.departed_at is None or curr.arrived_at is None:
        return []
    start_km = (prev.odometer_departed if prev.odometer_departed is not None
                else prev.odometer_arrived)
    end_km = curr.odometer_arrived
    if start_km is None or end_km is None or end_km - start_km < 2:
        return []
    keys = [p[0] for p in points]
    i = bisect.bisect_right(keys, prev.departed_at)
    via = []
    while i < len(points) and points[i][0] < curr.arrived_at:
        ts, odo, fix, label, name, lat, lon = points[i]
        i += 1
        if not (start_km < odo < end_km):
            continue
        if fix is not None:
            if fix <= prev.departed_at:
                continue
            if (ts - fix).total_seconds() / 60.0 > VIA_FIX_MAX_MIN:
                continue
        if _same_place(prev, label, name, lat, lon) or _same_place(curr, label, name, lat, lon):
            continue
        entry = {'label': label, 'name': None if label in ('home', 'work') else name}
        if not via or via[-1] != entry:
            via.append(entry)
    return via


def _find_pe_containing(events, ts):
    """First PE whose [arrived_at, departed_at or +infinity] contains
    ``ts`` (inclusive on both ends). Returns None when no PE covers ts."""
    spans = getattr(events, '_spans', None)
    if spans is None:
        # plain values once: reading a mapped attribute per stop and per trip
        # was a large share of the driving log's time
        spans = [(pe.arrived_at, pe.departed_at) for pe in events]
        try:
            events._spans = spans
        except AttributeError:
            pass
    for i, (arrived, departed) in enumerate(spans):
        if arrived is None:
            continue
        if arrived > ts and isinstance(events, _EvList):
            return None                 # sorted by arrival: nothing later covers ts
        if arrived <= ts and (departed is None or ts <= departed):
            return events[i]
    return None


_SDK_DEST_MAX_GAP_HOURS = 12


def _find_pe_after(events, ts, max_gap_hours: float = _SDK_DEST_MAX_GAP_HOURS):
    """First PE whose ``arrived_at`` is at or after ``ts`` AND within
    ``max_gap_hours`` of it. Returns None when no PE opens close enough
    in time.

    The gap matters because the SDK-only fallback uses this to infer a
    Skoda/Kia trip's destination from a later parking event. Without
    the cap, the FIRST PE the install ever created becomes the "Nach"
    field of every historical SDK trip that predates it — even by
    weeks — which is what the user sees on a fresh Skoda host whose
    PE timeline is still empty. 12 h covers the worst case (a trip
    ending late evening followed by the smart-window night sleep and
    the next morning's first sync) without bleeding across days.
    """
    from datetime import timedelta as _td
    cap = ts + _td(hours=max_gap_hours)
    # ``events`` is sorted by arrived_at (NULLs first in SQLite): jump to the
    # first candidate instead of scanning the whole timeline per trip.
    arrivals = getattr(events, '_arrivals', None)
    if arrivals is None:
        arrivals = [(pe.arrived_at is not None, pe.arrived_at) for pe in events]
        try:
            events._arrivals = arrivals
        except AttributeError:
            pass
    i = bisect.bisect_left(arrivals, (True, ts))
    while i < len(events):
        a = events[i].arrived_at
        if a is not None:
            return events[i] if a <= cap else None
        i += 1
    return None


def get_trips(limit: Optional[int] = None,
              since: Optional[datetime] = None,
              vehicle_id: Optional[int] = None):
    """Unified trip feed, computed once per request.

    A page such as the dashboard or the driving log asked for the same
    list two or three times (summary, regen buckets, the list itself).
    The full list is kept for the rest of the request and ``limit`` only
    cuts it; across requests ``services.kept`` holds it until a row changes.
    Outside a request nothing is cached."""
    try:
        from flask import g, has_request_context
        if not has_request_context():
            raise RuntimeError
        cache = g.__dict__.setdefault('_trips_cache', {})
    except Exception:
        return _get_trips_uncached(limit, since, vehicle_id)
    key = (since, vehicle_id)
    if key not in cache:
        def work():
            return _get_trips_uncached(None, since, vehicle_id)
        if since is None:
            from services import kept
            cache[key] = kept.get('trips', vehicle_id, work)
        else:
            cache[key] = work()
    trips = cache[key]
    return list(trips[:limit] if limit else trips)


def _cars_with_trips() -> list:
    """Ids of the cars the log knows; empty while rows without a car exist
    (they are assigned at the start, ``services.orphan_rows``)."""
    ids = {v for m in (ParkingEvent, VehicleTrip)
           for (v,) in db.session.query(m.vehicle_id).distinct().all()}
    return [] if None in ids else sorted(ids)


def _get_trips_uncached(limit: Optional[int] = None,
                        since: Optional[datetime] = None,
                        vehicle_id: Optional[int] = None):
    """Unified trip feed.

    Source of truth: ParkingEvent pairs (same as pre-v2.24). SDK data
    only surfaces on days with zero PE coverage, as a historical
    backfill fallback. Where a PE pair's departure aligns with an SDK
    row, the SDK row's stats (drive/idle minutes, avg/max speed) ride
    along on the polled trip for extra detail.

    Trips are sorted newest-first.

    ``vehicle_id`` (v2.29): None for fleet-wide; int for one car.
    """
    if vehicle_id is None:
        cars = _cars_with_trips()
        if len(cars) > 1:
            # One log per car, then merged: neighbouring stops of two cars
            # are no trip, and a day one car has stops for says nothing
            # about the trips of another.
            trips = [t for car in cars for t in _get_trips_uncached(None, since, car)]
            trips.sort(key=lambda t: t['from'].get('departed_at') or t['to'].get('arrived_at') or '',
                       reverse=True)
            return trips[:limit] if limit else trips

    ev_q = ParkingEvent.query.order_by(ParkingEvent.arrived_at.asc())
    if since:
        ev_q = ev_q.filter(ParkingEvent.arrived_at >= since)
    if vehicle_id is not None:
        ev_q = ev_q.filter(ParkingEvent.vehicle_id == vehicle_id)
    events = _EvList(ev_q.all())

    sdk_q = VehicleTrip.query.order_by(VehicleTrip.start_time.asc())
    if since:
        sdk_q = sdk_q.filter(VehicleTrip.start_time >= since)
    if vehicle_id is not None:
        sdk_q = sdk_q.filter(VehicleTrip.vehicle_id == vehicle_id)
    sdk_rows = _SdkList(sdk_q.all())

    regen_lookup = _load_regen_lookup()
    soc_lookup = _load_soc_lookup()

    # Prefer the vehicle in hand. The same function already scopes its
    # queries by vehicle_id two lines above, then asked the legacy key
    # what brand it was — which describes the first vehicle only.
    brand = ''
    if vehicle_id is not None:
        from models.database import db as _db, Vehicle as _Vb
        _vb = _db.session.get(_Vb, vehicle_id)
        if _vb is not None and _vb.api_brand:
            brand = _vb.api_brand.lower()
    if not brand:
        brand = (AppConfig.get('vehicle_api_brand', '') or '').lower()

    # Static fallback for trips where the SDK regen delta resolves to
    # None (the car missed a sync window around either trip endpoint, or
    # the brand doesn't report regen at all). km × the user's configured
    # rate. v2.29: per-vehicle when scoped, else first non-archived
    # vehicle's rate, else legacy AppConfig.
    static_recup_rate = 0.086
    static_battery_kwh = 64.0   # build default; overridden by Vehicle.battery_kwh
    static_consumption_kwh_per_km = 0.18  # ~18 kWh/100km, typical EV
    try:
        from models.database import db as _db, Vehicle, VehicleSync
        _vrow = None
        if vehicle_id is not None:
            _vrow = _db.session.get(Vehicle, vehicle_id)
        else:
            _vrow = (Vehicle.query.filter_by(is_archived=False)
                     .order_by(Vehicle.id.asc()).first())
        # v3.0.224: the car's own rate (setting, energy report, default) —
        # the flat legacy setting only ever described the primary car.
        if _vrow is not None:
            from services.vehicle_figures import static_recup_rate as _srate
            static_recup_rate = _srate(_vrow.id)[0]
        elif AppConfig.get('recuperation_kwh_per_km'):
            static_recup_rate = float(AppConfig.get('recuperation_kwh_per_km', '0.086'))
        if _vrow is not None and _vrow.battery_kwh:
            static_battery_kwh = float(_vrow.battery_kwh)
        # Live consumption rate: prefer the most recent SDK 30-day rolling
        # average for the active vehicle, fall back to the global default.
        # The 30-day SDK value already smooths over weather / driving-style
        # variance, so it's the closest proxy we have to the trip's
        # actual energy consumption when no near-trip sync row is
        # available to read SoC delta from.
        sync_q = VehicleSync.query.filter(
            VehicleSync.consumption_30d_kwh_per_100km.isnot(None)
        )
        if vehicle_id is not None:
            sync_q = sync_q.filter(VehicleSync.vehicle_id == vehicle_id)
        latest_with_consumption = (sync_q.order_by(VehicleSync.timestamp.desc())
                                   .first())
        if latest_with_consumption is not None and latest_with_consumption.consumption_30d_kwh_per_100km:
            static_consumption_kwh_per_km = float(latest_with_consumption.consumption_30d_kwh_per_100km) / 100.0
    except (ValueError, TypeError, Exception):
        pass

    trips = []
    pe_covered_dates = set()
    # Saved places a drive passed ("via …"), see _load_via_points.
    try:
        via_points = _load_via_points(events)
    except Exception:
        db.session.rollback()
        via_points = {}
    used_sdk_ids: set = set()

    # Primary: ParkingEvent pairs.
    soc_all, regen_all = soc_lookup, regen_lookup
    for prev, curr in zip(events, events[1:]):
        if prev.departed_at is None:
            continue
        # Each trip reads its own car's series only.
        soc_lookup = _lookup_of(soc_all, prev.vehicle_id)
        regen_lookup = _lookup_of(regen_all, prev.vehicle_id)

        # Trip km: prefer odometer_departed (last at-spot reading) as the
        # origin km — it's the reading we're most confident reflects the
        # actual pre-drive odometer. Fall back to odometer_arrived for
        # events written before v2.28.3, which may still have stale
        # *_departed columns from the v2.24–v2.28.2 capture bug.
        km = None
        start_km = prev.odometer_departed if prev.odometer_departed is not None else prev.odometer_arrived
        if start_km is not None and curr.odometer_arrived is not None:
            km = max(curr.odometer_arrived - start_km, 0)

        # SoC / regen reliability check — both readings depend on a
        # vehicle_sync row landing reasonably close to each trip endpoint.
        # When the bg-loop is wedged or the smart window is closed for
        # other reasons, sync rows are absent across the whole drive
        # window and the snapped readings end up referring to syncs that
        # are *hours* away from the actual trip moment. The cum-regen
        # delta then represents many trips' worth of regen, which gets
        # attributed to whichever single trip happens to span that
        # multi-hour window. Same for SoC. v3.0.8 detects this by
        # checking how far the snapped sync row is from the trip
        # endpoint; beyond ``_SYNC_GAP_TOLERANCE_MIN`` we fall back to
        # km × static rate / km × static consumption.
        ts_dep_regen, cum_dep = _cum_regen_at_with_ts(
            regen_lookup, prev.departed_at, strict=True
        )
        ts_arr_regen, cum_arr = _cum_regen_at_or_after_with_ts(
            regen_lookup, curr.arrived_at
        )
        regen_dep_gap = (
            (prev.departed_at - ts_dep_regen).total_seconds() / 60.0
            if ts_dep_regen is not None else None
        )
        regen_arr_gap = (
            (ts_arr_regen - curr.arrived_at).total_seconds() / 60.0
            if ts_arr_regen is not None else None
        )
        regen_unreliable = (
            cum_dep is None or cum_arr is None
            or (regen_dep_gap is not None and regen_dep_gap > _SYNC_GAP_TOLERANCE_MIN)
            or (regen_arr_gap is not None and regen_arr_gap > _SYNC_GAP_TOLERANCE_MIN)
        )

        # Trip SoC consumption: _soc_before(departed_at) is primary.
        # Reads from VehicleSync directly — catches SoC updates that the
        # v2.28.11 staleness filter blocked from advancing PE.soc_departed
        # (e.g. PV-charging the car while it sleeps at home: the SoC on
        # every cached-echo sync is fresh even though the GPS is stale,
        # so it's in VehicleSync but never made it into PE). Without this,
        # start_soc would be stuck on the arrival SoC and a 100→85 %
        # drive after overnight charge would render as 0 % consumption.
        # Fallbacks kick in only when no earlier sync row exists at all.
        ts_start_soc, start_soc = _soc_before_with_ts(soc_lookup, prev.departed_at)
        # v3.0.222: a departure anchored ON the last poll that still showed
        # the car at its stop (odometer-confirmed, see
        # ``_odo_confirmed_departure``) is that poll's own moment. "Strictly
        # before" then skips the very reading that belongs to the stop and,
        # for a car that writes rows only when something changes, lands an
        # hour back and turns a measured drive into an estimate. Used only
        # when the strict lookup is unusable, and never when the departure
        # poll is also the arrival poll (that one is already past the drive).
        if (prev.departed_at is not None and curr.arrived_at is not None
                and prev.departed_at < curr.arrived_at
                and (ts_start_soc is None
                     or (prev.departed_at - ts_start_soc).total_seconds() / 60.0
                     > _SYNC_GAP_TOLERANCE_MIN)):
            _genau = _soc_before_with_ts(
                soc_lookup, prev.departed_at + timedelta(microseconds=1))
            if _genau[0] == prev.departed_at and _genau[1] is not None:
                ts_start_soc, start_soc = _genau
        if start_soc is None:
            start_soc = prev.soc_departed
        if start_soc is None:
            start_soc = prev.soc_arrived
        _charged_on = None
        # Trip-end SoC: MIN over the first 30 min at destination, not
        # just the arrival sync. First arrival sync often carries a
        # stale cache-echo SoC (same value the car had before the drive)
        # while the true post-drive SoC lands 1–10 min later. See
        # _soc_min_in docstring.
        ts_end_soc, end_soc = _soc_min_in_with_ts(
            soc_lookup,
            curr.arrived_at,
            curr.arrived_at + timedelta(minutes=_ARRIVAL_SOC_WINDOW_MIN),
        )
        if end_soc is None:
            end_soc = curr.soc_arrived
        # v3.0.231: the SoC rose across a drive — the car charged on at its
        # stop after the last poll there (fast charge, 10-minute polls). The
        # start is what it left with, not that last poll.
        if (start_soc is not None and end_soc is not None
                and end_soc >= start_soc + CHARGE_STOP_SOC_RISE):
            _charged_on = soc_leaving_charge_stop(prev, start_soc)
            if _charged_on is not None:
                start_soc, ts_start_soc = _charged_on[0], _charged_on[1]
        soc_dep_gap = (
            (prev.departed_at - ts_start_soc).total_seconds() / 60.0
            if ts_start_soc is not None else None
        )
        # The start reading was taken during this stop and the car
        # was seen standing there, unchanged, until the departure (an
        # unchanged poll writes no row, but it proves nothing changed — the
        # state of charge included). Then the reading is the one at the
        # departure, however long ago its row was written.
        if (soc_dep_gap is not None and soc_dep_gap > _SYNC_GAP_TOLERANCE_MIN
                and prev.arrived_at is not None and prev.last_seen_at is not None
                and prev.arrived_at <= ts_start_soc <= prev.departed_at
                and prev.departed_at <= prev.last_seen_at):
            soc_dep_gap = 0.0
        soc_unreliable = (
            ts_start_soc is None or ts_end_soc is None
            or (soc_dep_gap is not None and soc_dep_gap > _SYNC_GAP_TOLERANCE_MIN)
        )

        soc_used = None
        soc_estimated = False
        if soc_unreliable:
            if km and static_battery_kwh:
                soc_used = round(
                    km * static_consumption_kwh_per_km / static_battery_kwh * 100.0,
                    1,
                )
                soc_estimated = True
        elif start_soc is not None and end_soc is not None:
            soc_used = max(start_soc - end_soc, 0)

        regen_kwh = None
        regen_estimated = False
        if regen_unreliable:
            if km:
                regen_kwh = round(km * static_recup_rate, 2)
                regen_estimated = True
        else:
            regen_kwh = round(max(cum_arr - cum_dep, 0), 2)
            # Fallback to km × configured static rate when measurement
            # comes back as a flat zero. Zero on a real drive is
            # broken-measurement-shaped (e.g. cum_dep snapped to a sync
            # AFTER drive start, so cum_arr - cum_dep collapsed to 0);
            # any real km of driving recuperates non-zero. Cell stays
            # empty only when km itself is unknown.
            if regen_kwh == 0 and km:
                regen_kwh = round(km * static_recup_rate, 2)
                regen_estimated = True

        trip = {
            'from': _event_to_dict(prev, include_departed=True),
            'to':   _event_to_dict(curr),
            'km': km,
            'soc_used': soc_used,
            'soc_estimated': soc_estimated,
            'regen_kwh': regen_kwh,
            'regen_estimated': regen_estimated,
            'source': 'polled',
            'vehicle_id': prev.vehicle_id,
        }
        _via = _via_for_trip(via_points.get(prev.vehicle_id), prev, curr)
        if _via:
            trip['via'] = _via

        # Hyundai silence degradation: if the origin PE's last fresh-GPS
        # confirmation is more than ORIGIN_SILENCE_MAX_MIN before the trip's
        # departure, the stored label ("B" / "Home" / …) reflects
        # where the car was at its *last confirmed* GPS fix — not
        # necessarily where it is now. Hyundai Bluelink routinely echoes
        # the last GPS for 8+ hours overnight with a stale ``gps_ts`` that
        # our state machine correctly refuses to advance ``last_seen_at``
        # from. At render time, honestly surface that ambiguity as Unknown
        # instead of carrying the label forward. Only applies to Hyundai;
        # Kia/UVO's GPS is always fresh.
        #
        # Exception: if the odometer is stable (odometer_arrived ==
        # odometer_departed) across the full PE lifetime, the car
        # demonstrably didn't move even though we had no fresh-GPS
        # contact. Odo is monotonic and accurate once reported — a
        # stable reading over hours is strong evidence the car stayed
        # put, so keep the original label instead of pretending we
        # don't know where the car was.
        if brand == 'hyundai' and prev.departed_at:
            last_ok = prev.last_seen_at or prev.arrived_at
            if last_ok:
                silence_min = (prev.departed_at - last_ok).total_seconds() / 60.0
                odo_stable = (prev.odometer_arrived is not None
                              and prev.odometer_departed is not None
                              and prev.odometer_arrived == prev.odometer_departed)
                if silence_min > ORIGIN_SILENCE_MAX_MIN and not odo_stable:
                    # Preserve timestamps/id; mask label + coords + name.
                    trip['from'] = {
                        **trip['from'],
                        'label': 'unknown',
                        'name': None,
                        'address': None,
                        'lat': None,
                        'lon': None,
                    }

        # Best-effort SDK stats attach. Not required — a polled trip
        # stands on its own. One SDK trip binds to at most one PE pair
        # (see used_sdk_ids), so phantom PE pairs — e.g. GPS-jitter
        # "trips" of 0 km on top of a real drive — no longer steal
        # the real drive's stats.
        sdk = _find_sdk_stats(sdk_rows, prev.departed_at, exclude_ids=used_sdk_ids)
        if sdk is not None:
            trip['drive_min'] = sdk.drive_minutes
            trip['idle_min'] = sdk.idle_minutes
            trip['avg_speed_kmh'] = sdk.avg_speed_kmh
            trip['max_speed_kmh'] = sdk.max_speed_kmh
            trip['sdk_source'] = sdk.source
            used_sdk_ids.add(sdk.id)
            # MySkoda surfaces regen + consumption as a daily aggregate;
            # the trip_fetch attaches it to every VehicleTrip of that
            # day. When present, override the km × static_recup_rate
            # estimate with km × (daily regen / 100) — closer to the
            # car's own measurement.
            sdk_regen_rate = getattr(sdk, 'regen_kwh_per_100km', None)
            if sdk_regen_rate is not None and km:
                trip['regen_kwh'] = round(km * float(sdk_regen_rate) / 100.0, 2)
                trip['regen_estimated'] = True

        # v3.0.243: arrival and departure on the same second with a long gap
        # since the last sighting = a thin source, not a 0-minute drive.
        if trip.get('drive_min') is None:
            _win = unknown_duration_window(prev, curr)
            if _win is not None:
                trip['duration_unknown'] = True
                trip['seen_between'] = [_win[0].isoformat(), _win[1].isoformat()]

        # Phantom filter: drop 0-km "trips" that no SDK trip confirms.
        # These are GPS-jitter artefacts (the car briefly appearing at a
        # distant spot for a handful of seconds, then back where it
        # actually was) that leave behind a spurious PE pair. Underlying
        # PE rows stay in the database — only the driving-log rendering
        # hides them. A real drive would either move the odometer OR get
        # a matching SDK trip-info record, usually both.
        if (km in (0, None)) and trip.get('drive_min') is None:
            continue

        pe_covered_dates.add(prev.departed_at.date())
        trips.append(trip)

    # Fallback: show SDK-only trips on days where polling produced no
    # pairs at all (historical backfill or Hyundai's sparse-GPS
    # mornings). Endpoints are inferred from the surrounding PE
    # context when possible:
    #
    #   - The PE containing ``sdk.start_time`` supplies the origin
    #     (car was confirmed parked there when the drive began).
    #   - The PE containing ``sdk.end_time``, or the first PE opened
    #     after it, supplies the destination.
    #
    # If both anchors resolve to the SAME PE (e.g. a round trip that
    # left and returned to Home before any new PE was opened), we
    # render origin = destination = that PE's location — the trip is
    # visually a "Home → Home" loop, which is more informative than
    # "unknown → unknown". Falls back to unknown when no PE covers the
    # time window at all.
    # Loaded once: the full timeline does not change between SDK rows.
    all_events = (ParkingEvent.query
                  .order_by(ParkingEvent.arrived_at.asc())
                  .all()) if since else events
    all_events = _EvList(all_events)
    for row in sdk_rows:
        if row.trip_date in pe_covered_dates:
            continue
        start = row.start_time
        total_min = (row.drive_minutes or 0) + (row.idle_minutes or 0)
        end = start + timedelta(minutes=total_min) if total_min > 0 else start

        # Inference walks the FULL PE timeline (not the since-filtered
        # ``events`` list), otherwise a PE that opened before ``since``
        # but still covers the SDK trip's timestamp would be invisible
        # to the inference and the trip would degrade to
        # "unknown → other" even though its origin PE exists.
        origin_pe = _find_pe_containing(all_events, start)
        dest_pe = _find_pe_containing(all_events, end) or _find_pe_after(all_events, end)

        # A place name the source gave as text (Leapmotor Mate) is only the
        # fallback: a side the parking history resolves keeps its stop.
        start_place = getattr(row, 'start_place', None)
        end_place = getattr(row, 'end_place', None)
        from_dict = (_event_to_dict(origin_pe, include_departed=True, time_override=start)
                     if origin_pe is not None
                     else _unknown_endpoint_dict(include_departed=True, time_override=start,
                                                 address=start_place))
        to_time = end if total_min > 0 else None
        to_dict = (_event_to_dict(dest_pe, time_override=to_time)
                   if dest_pe is not None
                   else _unknown_endpoint_dict(include_departed=False, time_override=to_time,
                                               address=end_place))
        soc_from = getattr(row, 'start_soc', None)
        soc_to = getattr(row, 'end_soc', None)
        soc_used = (round(max(soc_from - soc_to, 0), 1)
                    if soc_from is not None and soc_to is not None else None)
        if soc_used is not None and soc_used == int(soc_used):
            soc_used = int(soc_used)    # "−7%", not "−7.0%"

        sdk_km = round(row.distance_km, 1) if row.distance_km is not None else None
        # Prefer the day-aggregate regen rate from MySkoda when present
        # (myskoda rows carry ``regen_kwh_per_100km``); fall back to the
        # vehicle's configured static rate otherwise.
        sdk_regen_rate = getattr(row, 'regen_kwh_per_100km', None)
        if sdk_km and sdk_regen_rate is not None:
            sdk_regen = round(sdk_km * float(sdk_regen_rate) / 100.0, 2)
        elif sdk_km:
            sdk_regen = round(sdk_km * static_recup_rate, 2)
        else:
            sdk_regen = None
        trips.append({
            'from': from_dict,
            'to':   to_dict,
            'km': sdk_km,
            'soc_used': soc_used,
            'soc_from': soc_from,
            'soc_to': soc_to,
            'regen_kwh': sdk_regen,
            'regen_estimated': sdk_regen is not None,
            'source': 'sdk',
            'sdk_source': row.source,
            'vehicle_id': row.vehicle_id,
            'sdk_trip_id': row.id,
            'drive_min': row.drive_minutes,
            'idle_min': row.idle_minutes,
            'avg_speed_kmh': row.avg_speed_kmh,
            'max_speed_kmh': row.max_speed_kmh,
            'inferred_endpoints': (origin_pe is not None or dest_pe is not None),
        })

    def _sort_key(t):
        return t['from'].get('departed_at') or t['to'].get('arrived_at') or ''
    trips.sort(key=_sort_key, reverse=True)

    if limit:
        trips = trips[:limit]
    # v3.0.231: stops a charge happened at say so ("Fast charging · …").
    try:
        from services.charge_kind import mark_charging_stops
        mark_charging_stops(trips)
    except Exception as e:
        logger.debug(f"charging stops not marked: {e}")
    # v3.0.238: an unknown stop the same drive always led to shows that
    # place, marked as an estimate.
    try:
        mark_route_estimates(trips)
    except Exception as e:
        db.session.rollback()
        logger.debug(f"route estimates not marked: {e}")
    return trips


def get_trip_summary(since: Optional[datetime] = None,
                     vehicle_id: Optional[int] = None):
    """Aggregate trip statistics: total km, count, home<->work split, regen."""
    trips = get_trips(since=since, vehicle_id=vehicle_id)
    total_km = sum(t['km'] for t in trips if t['km'])
    home_work_km = sum(
        t['km'] for t in trips
        if t['km'] and {t['from']['label'], t['to']['label']} == {'home', 'work'}
    )
    total_regen = sum(t['regen_kwh'] for t in trips if t.get('regen_kwh'))
    regen_km = sum(t['km'] for t in trips if t.get('regen_kwh') and t.get('km'))
    return {
        'count': len(trips),
        'total_km': round(total_km, 1) if total_km else 0,
        'home_work_km': round(home_work_km, 1) if home_work_km else 0,
        'avg_km': round(total_km / len(trips), 1) if trips and total_km else 0,
        'total_regen_kwh': round(total_regen, 2) if total_regen else 0,
        'regen_per_km': round(total_regen / regen_km, 4) if regen_km else 0,
    }


def reclassify_all_events():
    """Re-run classification on every event (e.g. after the user changed
    home/work coordinates)."""
    locations = _load_locations()
    events = ParkingEvent.query.all()
    for evt in events:
        # v3.0.231: a placeholder without a position stays a placeholder
        # (its 0/0 sentinel is no place), and a name somebody gave a stop
        # that is no saved place survives the re-run.
        if evt.label == 'unknown' or not _valid_coord(evt):
            continue
        label, fav_name = _classify_location(evt.lat, evt.lon, locations)
        if label == 'other' and evt.label == 'other' and evt.favorite_name:
            fav_name = evt.favorite_name
        evt.label = label
        evt.favorite_name = fav_name
    db.session.commit()
    return len(events)


def backfill_parking_events(wipe_existing: bool = False) -> dict:
    """Replay every VehicleSync row chronologically through the parking hook.

    Used to retroactively build the driving log from a database that was
    populated before the parking hook existed (or after a long sync history
    where the hook only fired occasionally).

    Returns a summary dict ``{'syncs_processed': N, 'events_after': M}``.
    """
    from models.database import VehicleSync

    if wipe_existing:
        ParkingEvent.query.delete()
        db.session.commit()

    syncs = (VehicleSync.query
             .filter(VehicleSync.location_lat.isnot(None),
                     VehicleSync.location_lon.isnot(None))
             .order_by(VehicleSync.timestamp.asc())
             .all())
    for s in syncs:
        update_parking_from_sync(s)

    return {
        'syncs_processed': len(syncs),
        'events_after': ParkingEvent.query.count(),
    }


def rebuild_parking_events_since(since, vehicle_id=None, max_days=30) -> dict:
    """Replay only the GPS syncs *after* ``since`` through the parking hook.

    The existing :func:`backfill_parking_events` is all-or-nothing: without
    ``wipe_existing`` it replays the entire history on top of what is already
    there, and with it every label, address and favourite the owner ever set is
    gone. Neither is usable when the log simply stopped growing at a point in
    time and the raw syncs after it are intact.

    This replays a window and nothing else. ``since`` is exclusive, so the sync
    that produced the last known event is not processed again — replaying it
    would open a duplicate of an event that is already closed.

    Returns ``{'syncs_processed', 'events_before', 'events_after'}``.
    """
    from datetime import timedelta
    from models.database import VehicleSync
    vorher = ParkingEvent.query.count()
    if since is None:
        return {'syncs_processed': 0, 'events_before': vorher,
                'events_after': vorher, 'skipped': 'no_anchor'}
    untergrenze = since
    q = (VehicleSync.query
         .filter(VehicleSync.location_lat.isnot(None),
                 VehicleSync.location_lon.isnot(None),
                 VehicleSync.timestamp > untergrenze,
                 # Ein Nachtrag ueber Monate ist kein Nachtrag mehr. Die Grenze
                 # haelt den Wiederlauf klein und vorhersagbar.
                 VehicleSync.timestamp <= since + timedelta(days=max_days))
         .order_by(VehicleSync.timestamp.asc()))
    if vehicle_id is not None:
        q = q.filter(VehicleSync.vehicle_id == vehicle_id)
    syncs = q.all()
    for s in syncs:
        update_parking_from_sync(s)
    return {'syncs_processed': len(syncs), 'events_before': vorher,
            'events_after': ParkingEvent.query.count()}


def replay_gap_for_every_vehicle(max_days=30) -> dict:
    """Find every vehicle whose log stopped growing and replay its gap.

    The signature of a stalled log is precise: the newest parking event is
    **closed** and there are GPS syncs after it. While the newest event is still
    open the log is live and there is nothing to replay — so this is a no-op on
    a healthy install, which is what makes it safe to run on startup.
    """
    from models.database import VehicleSync
    raus = {}
    vids = [r[0] for r in db.session.query(ParkingEvent.vehicle_id).distinct().all()]
    for vid in vids:
        q = ParkingEvent.query
        if vid is not None:
            q = q.filter(ParkingEvent.vehicle_id == vid)
        neuester = q.order_by(ParkingEvent.arrived_at.desc()).first()
        if neuester is None or neuester.departed_at is None:
            continue                      # Buch laeuft — nichts nachzutragen
        anker = (neuester.departed_at or neuester.last_seen_at
                 or neuester.arrived_at)
        sq = VehicleSync.query.filter(VehicleSync.location_lat.isnot(None),
                                      VehicleSync.timestamp > anker)
        if vid is not None:
            sq = sq.filter(VehicleSync.vehicle_id == vid)
        if sq.count() == 0:
            continue                      # keine Rohdaten nach dem Ende
        raus[vid] = rebuild_parking_events_since(anker, vehicle_id=vid,
                                                 max_days=max_days)
    return raus


# v3.0.196: how far back the self-heal looks for ``unknown`` placeholders.
# Covers a regression that goes unnoticed for weeks; older stays are left
# alone so a boot never walks the whole history.
HEAL_UNKNOWN_DAYS = 45

# v3.0.207: how far past a stay's recorded departure a sync at the same
# odometer reading may still count as evidence for it (see heal_unknown_stops).
HEAL_WINDOW_GRACE = timedelta(hours=2)


# How much of its own history the newer cached feed must have matched before
# a stay may take its position without other proof (see heal_unknown_stops).
FEED_TRUST_MIN_PAIRS = 10
FEED_TRUST_MIN_SHARE = 0.85
FEED_TRUST_DAYS = 30
_feed_trust_cache: dict = {}


def newer_feed_trusted(vehicle_id, now: Optional[datetime] = None) -> tuple:
    """Has THIS car's newer cached feed proven itself? -> (bool, pairs, agree)

    A pair is a newer-feed poll followed within 10 min, at the same odometer
    reading, by a poll with a fresh GPS fix (the forced refresh after a
    drive). It agrees when both positions lie within ``SAME_PLACE_M``.
    Trusted from ``FEED_TRUST_MIN_PAIRS`` pairs with at least
    ``FEED_TRUST_MIN_SHARE`` agreeing, over the last ``FEED_TRUST_DAYS``.
    Cached per car for an hour — it reads raw payloads.
    """
    from models.database import VehicleSync
    from services.vehicle.gps_time import location_time_from_raw, raw_is_newer_feed
    now = now or datetime.now()
    hit = _feed_trust_cache.get(vehicle_id)
    if hit and abs((now - hit[0]).total_seconds()) < 3600:
        return hit[1]
    q = (VehicleSync.query
         .filter(VehicleSync.timestamp >= now - timedelta(days=FEED_TRUST_DAYS),
                 VehicleSync.timestamp <= now,
                 VehicleSync.location_lat.isnot(None),
                 VehicleSync.location_lon.isnot(None))
         .order_by(VehicleSync.timestamp.asc()))
    if vehicle_id is not None:
        q = q.filter(VehicleSync.vehicle_id == vehicle_id)
    pairs = agree = 0
    last_feed = None
    for s in q.all():
        pos = (float(s.location_lat), float(s.location_lon))
        if raw_is_newer_feed(s.raw_json):
            last_feed = (s.timestamp, s.odometer_km, pos)
            continue
        fix_ts = location_time_from_raw(s.raw_json) or s.location_last_updated_at
        if fix_ts is None:
            continue
        if not (-5 <= (s.timestamp - fix_ts).total_seconds() / 60.0 <= STALE_GPS_MAX_MIN):
            continue
        if (last_feed is not None and last_feed[1] == s.odometer_km
                and (s.timestamp - last_feed[0]).total_seconds() <= 600):
            pairs += 1
            if _haversine_m(*last_feed[2], *pos) <= SAME_PLACE_M:
                agree += 1
        last_feed = None
    res = (pairs >= FEED_TRUST_MIN_PAIRS and agree >= FEED_TRUST_MIN_SHARE * pairs,
           pairs, agree)
    _feed_trust_cache[vehicle_id] = (now, res)
    return res


def _stop_before(evt: ParkingEvent) -> Optional[ParkingEvent]:
    """The stop right before ``evt`` (any label), same car."""
    q = (ParkingEvent.query
         .filter(ParkingEvent.id != evt.id)
         .filter(ParkingEvent.arrived_at < evt.arrived_at))
    if evt.vehicle_id is not None:
        q = q.filter(ParkingEvent.vehicle_id == evt.vehicle_id)
    return q.order_by(ParkingEvent.arrived_at.desc()).first()


def heal_unknown_stops(vehicle_id=None, days: float = HEAL_UNKNOWN_DAYS,
                       now: Optional[datetime] = None) -> dict:
    """Put a real place on ``unknown`` placeholders the raw syncs can prove.

    A placeholder is opened when the odometer shows the car drove somewhere
    but the sync carries no GPS fix the freshness gate trusts. The live hook
    upgrades it as soon as a later sync of the SAME stay brings a fresh fix.
    When that was misjudged at the time — the 2026-11 case: the Kia/Hyundai
    library moved to a newer cached feed, the app could no longer read any
    fix time, and every drive ended at "Unknown location" — the raw rows
    still hold the answer. This reads them again with today's rules.

    A pure database pass (no network), idempotent, touching only
    placeholders: ``label == 'unknown'`` on the sentinel coordinate. Only
    syncs of the stay count: inside its time window and at the odometer
    reading the car arrived with (< 1 km off) — a fix taken after the car
    moved on describes the next stop. Two kinds of proof, in this order:

      1. **A fresh fix** — the car's own fix time (from the raw dump, which
         holds the library's correctly converted value, else from the row)
         at most ``STALE_GPS_MAX_MIN`` before the poll. All fresh fixes of
         the stay must agree (``SAME_PLACE_M``), and the fix must not sit on
         the previous labelled stop when the odometer advanced since
         (teleport echo). Exactly the live upgrade's guards.
      2. **An observed update** — the newer cached feed has no usable fix
         time and right after a drive often still reports the previous
         parking spot (``gps_time.is_newer_feed``). But when its position
         CHANGES while the odometer stands still, the cloud has caught up
         with this very stay: the position after the last change is where
         the car stands. The teleport guard applies here too.
      3. **A feed that has proven itself** — how far the newer feed can be
         trusted differs per car: measured over a week, one car's feed
         matched its own fresh fixes to the metre in 22 of 25 polls, another
         car's in 2 of 24. ``newer_feed_trusted`` asks exactly that of this
         car's own recent history. Only for a car that passes, a stay whose
         feed position never moved takes that position — unless it is the
         position of the stop right before (the echo a lagging feed
         produces).

    Everything else stays ``unknown``: a wrong place is worse than an honest
    gap. An open stay heals from feed positions only once the feed has said
    the same thing twice in a row. Runs on every boot and after every sync (see app.py), so a
    stay heals as soon as the proof exists. Addresses for healed stays come
    from the regular geocoder (rate-limited, cached; failed lookups are
    retried by its maintenance loop with back-off).

    Returns ``{'checked', 'healed', 'healed_fix', 'healed_update',
    'healed_trusted_feed', 'no_proof', 'disagree', 'echo', 'open'}`` — ``open`` lists
    ``(event id, reason)`` for every placeholder left as it was.
    """
    from models.database import VehicleSync
    from services.vehicle.gps_time import location_time_from_raw, raw_is_newer_feed

    now = now or datetime.now()
    out = {'checked': 0, 'healed': 0, 'healed_fix': 0, 'healed_update': 0,
           'healed_trusted_feed': 0, 'healed_positioned': 0,
           'removed_in_motion': 0,
           'no_proof': 0, 'disagree': 0, 'echo': 0, 'open': []}
    q = (ParkingEvent.query
         .filter(ParkingEvent.label == 'unknown',
                 ParkingEvent.lat == 0.0, ParkingEvent.lon == 0.0,
                 ParkingEvent.arrived_at >= now - timedelta(days=days))
         .order_by(ParkingEvent.arrived_at.asc()))
    if vehicle_id is not None:
        q = q.filter(ParkingEvent.vehicle_id == vehicle_id)
    pending = [pe.id for pe in q.all()]

    # v3.0.207: a stay can be labelled ``unknown`` while it already holds a
    # real position (any path that wrote the coordinates but not the label).
    # Such a row needs no proof — the place is known — only its label and
    # address, which the regular geocoder then fills. The sentinel-only pass
    # above never looked at it, so it stayed "Unknown location" for good.
    q2 = (ParkingEvent.query
          .filter(ParkingEvent.label == 'unknown',
                  ParkingEvent.lat.isnot(None), ParkingEvent.lon.isnot(None),
                  db.or_(ParkingEvent.lat != 0.0, ParkingEvent.lon != 0.0),
                  ParkingEvent.arrived_at >= now - timedelta(days=days)))
    if vehicle_id is not None:
        q2 = q2.filter(ParkingEvent.vehicle_id == vehicle_id)
    positioned = [pe.id for pe in q2.all()]
    locations = _load_locations() if (pending or positioned) else None
    for pe_id in positioned:
        pe = db.session.get(ParkingEvent, pe_id)
        if pe is None or pe.label != 'unknown':
            continue
        pe.label, pe.favorite_name = _classify_location(pe.lat, pe.lon, locations)
        pe.address = None          # filled by the geocoder
        db.session.commit()
        out['checked'] += 1
        out['healed'] += 1
        out['healed_positioned'] += 1

    def _echo(pe, lat, lon) -> bool:
        prev = _previous_labelled_pe(pe)
        if prev is None or _haversine_m(prev.lat, prev.lon, lat, lon) > SAME_PLACE_M:
            return False
        prev_odo = prev.odometer_departed or prev.odometer_arrived
        return (pe.odometer_arrived is not None and prev_odo is not None
                and pe.odometer_arrived - prev_odo >= 1)

    for pe_id in pending:
        pe = db.session.get(ParkingEvent, pe_id)
        if pe is None or pe.label != 'unknown':
            continue
        out['checked'] += 1
        end = pe.departed_at or now
        # v3.0.207: the stay's own time window is only an estimate — arrival
        # and departure are often the vendor's trip times, which can sit
        # minutes before the first sync that shows the car at the stay's
        # odometer reading (2026-11: a stay of 16 min whose only fresh fix
        # came 3 min after its "departure"). The odometer is the real
        # boundary: a sync at the arrival reading belongs to the stay until
        # the first one that shows the car moved on. Bounded by
        # ``HEAL_WINDOW_GRACE`` so a stuck odometer never reaches far.
        sq = (VehicleSync.query
              .filter(VehicleSync.timestamp >= pe.arrived_at,
                      VehicleSync.timestamp <= end + HEAL_WINDOW_GRACE,
                      VehicleSync.location_lat.isnot(None),
                      VehicleSync.location_lon.isnot(None))
              .order_by(VehicleSync.timestamp.asc()))
        if pe.vehicle_id is not None:
            sq = sq.filter(VehicleSync.vehicle_id == pe.vehicle_id)
        fresh, feed = [], []
        _confirmed = []     # v3.0.312: positions the source itself calls parked
        _rows = sq.all()
        _hist = (_sync_history(pe.vehicle_id, _rows[-1].timestamp,
                               since=pe.arrived_at - timedelta(hours=MOTION_LOOKBACK_H))
                 if _rows else [])
        for s in _rows:
            if s.timestamp > end:
                # Past the recorded departure only the odometer ties a sync
                # to this stay: same reading, and no sync before it showed
                # the car gone.
                if (s.odometer_km is None or pe.odometer_arrived is None
                        or abs(s.odometer_km - pe.odometer_arrived) >= 1):
                    break
            if (s.odometer_km is not None and pe.odometer_arrived is not None
                    and abs(s.odometer_km - pe.odometer_arrived) >= 1):
                continue
            if not s.location_lat and not s.location_lon:
                continue
            pos = (float(s.location_lat), float(s.location_lon))
            if raw_is_newer_feed(s.raw_json):
                feed.append(pos)
                continue
            # v3.0.312: a source that names the parked state itself (official
            # Skoda API) needs no fix time: its position is the parking spot.
            if reports_parked_position(s):
                fresh.append(pos)
                _confirmed.append(pos)
                continue
            # The raw dump first: rows written before v3.0.196 stored a fix
            # time the app had mis-read (the forced GPS feed's UTC clock
            # taken for local time). The library's parsed value is truthful.
            if _position_stamp(s) is not None:
                # v3.0.236: the position's own change stamp — fresh when it
                # did not predate the latest drive, however old it is.
                if not fix_predates_motion(s, _hist):
                    fresh.append(pos)
                continue
            fix_ts = (location_time_from_raw(s.raw_json)
                      or s.location_last_updated_at)
            if fix_ts is None:
                continue
            age = (s.timestamp - fix_ts).total_seconds() / 60.0
            # v3.0.222: a fix from before the drive is no proof of the stay.
            if -5 <= age <= STALE_GPS_MAX_MIN and not fix_predates_motion(s, _hist):
                fresh.append(pos)

        if fresh:
            lat, lon = fresh[0]
            if any(_haversine_m(lat, lon, la, lo) > SAME_PLACE_M
                   for la, lo in fresh[1:]):
                out['disagree'] += 1
                out['open'].append((pe.id, 'disagree'))
                continue
            kind = 'healed_fix'
        elif not feed:
            out['no_proof'] += 1
            out['open'].append((pe.id, 'no_proof'))
            continue
        else:
            # An open stay may still be catching up: wait until the feed has
            # said the same thing twice in a row.
            if pe.departed_at is None and (
                    len(feed) < 2 or _haversine_m(*feed[-2], *feed[-1]) > SAME_PLACE_M):
                out['no_proof'] += 1
                out['open'].append((pe.id, 'no_proof'))
                continue
            changed = any(_haversine_m(a[0], a[1], b[0], b[1]) > SAME_PLACE_M
                          for a, b in zip(feed, feed[1:]))
            lat, lon = feed[-1]
            if changed:
                kind = 'healed_update'
            elif newer_feed_trusted(pe.vehicle_id, now)[0]:
                # Not an echo of the stop right before this one — the one
                # failure shape a lagging feed produces.
                before = _stop_before(pe)
                if (before is not None and before.label != 'unknown'
                        and _haversine_m(before.lat, before.lon, lat, lon) <= SAME_PLACE_M):
                    out['echo'] += 1
                    out['open'].append((pe.id, 'echo'))
                    continue
                kind = 'healed_trusted_feed'
            else:
                out['no_proof'] += 1
                out['open'].append((pe.id, 'no_proof'))
                continue
        if not (fresh and len(_confirmed) == len(fresh)) and _echo(pe, lat, lon):
            out['echo'] += 1
            out['open'].append((pe.id, 'echo'))
            continue
        label, fav_name = _classify_location(lat, lon, locations)
        pe.lat = lat
        pe.lon = lon
        pe.label = label
        pe.favorite_name = fav_name
        pe.address = None          # filled by the geocoder
        db.session.commit()
        out['healed'] += 1
        out[kind] += 1

    # v3.0.312: a placeholder opened by a poll the source called IN_MOTION and
    # that no later poll at the same odometer reading ever named was never a
    # stop — the car was driving. Old versions filed one for every such poll
    # (seen: 5 of 14 stops in one week). It goes; the drive
    # then runs from the stop before to the stop after.
    for pe_id, reason in list(out['open']):
        if reason != 'no_proof':
            continue
        pe = db.session.get(ParkingEvent, pe_id)
        if pe is None or pe.label != 'unknown' or pe.lat != 0.0 or pe.lon != 0.0:
            continue
        if not reports_in_motion(_arrival_sync(pe)):
            continue
        logger.info("v3.0.312: removing mid-drive placeholder stop %s "
                    "(vehicle %s, %s .. %s, odometer %s)", pe.id, pe.vehicle_id,
                    pe.arrived_at, pe.departed_at, pe.odometer_arrived)
        db.session.delete(pe)
        db.session.commit()
        out['removed_in_motion'] += 1
        out['open'].remove((pe_id, reason))
    return out


# ── v3.0.229: one rule for short stops and doubled stops ────────────────

def _valid_coord(evt) -> bool:
    return (evt.label != 'unknown' and evt.lat is not None and evt.lon is not None
            and not (abs(evt.lat) < 1e-9 and abs(evt.lon) < 1e-9))


# An ``unknown`` stop (no fresh position after the car parked) may show the
# place the very same drive always led to — marked as an estimate, never
# stored. Measured 11.12.2026 on an XPENG via Home Assistant: the integration
# sent no coordinate at all after the morning commute, while the four commutes
# before from the same start had 17 km each and all ended at the same saved
# place (this one 18 km).
ROUTE_MIN_MATCHES = 3
ROUTE_KM_TOLERANCE = 1
ROUTE_HISTORY_DAYS = 90


def _place_key(evt):
    """What makes two stops 'the same place' for the route estimate."""
    if evt is None or not _valid_coord(evt):
        return None
    if evt.label in ('home', 'work'):
        return (evt.label,)
    if evt.label == 'favorite' and evt.favorite_name:
        return ('favorite', evt.favorite_name)
    return ('at', float(evt.lat), float(evt.lon))


def _same_place_key(a, b) -> bool:
    if a is None or b is None:
        return False
    if a[0] == 'at' and b[0] == 'at':
        return _haversine_m(a[1], a[2], b[1], b[2]) <= NAMED_PLACE_M
    return a == b


def _leg_km(a, b):
    start = a.odometer_departed if a.odometer_departed is not None else a.odometer_arrived
    if start is None or b.odometer_arrived is None:
        return None
    return b.odometer_arrived - start


def _route_vote(matches):
    """The one place every matching drive ended at, ``False`` when they
    disagree, ``None`` when there are too few to say."""
    if not matches:
        return None
    key = _place_key(matches[-1])
    if not all(_same_place_key(_place_key(m), key) for m in matches):
        return False
    return matches[-1] if len(matches) >= ROUTE_MIN_MATCHES else None


def route_place_estimates(vehicle_id, stop_ids) -> dict:
    """Estimated places for ``unknown`` stops from the car's own routine.

    A stop counts when the drive INTO it started at a known place and every
    one of at least ``ROUTE_MIN_MATCHES`` earlier drives from that place with
    the same distance (± ``ROUTE_KM_TOLERANCE`` km, the integer odometer)
    ended at one and the same place — and, where the drive OUT of it is
    known too, that side agrees (same rule backwards). One drive of the same
    length that went elsewhere and there is no estimate. Returns
    ``{stop_id: ParkingEvent of the latest matching destination}``.
    """
    ids = {i for i in stop_ids if i is not None}
    if not ids:
        return {}
    first = (db.session.query(db.func.min(ParkingEvent.arrived_at))
             .filter(ParkingEvent.id.in_(ids)).scalar())
    if first is None:
        return {}
    # The history is the car's own, the days before the earliest such stop
    # (and everything after it).
    q = ParkingEvent.query.filter(
        ParkingEvent.arrived_at >= first - timedelta(days=ROUTE_HISTORY_DAYS))
    if vehicle_id is not None:
        q = q.filter(ParkingEvent.vehicle_id == vehicle_id)
    stops = q.order_by(ParkingEvent.arrived_at.asc(), ParkingEvent.id.asc()).all()
    # Each stop's place once, and the distance compared first: both used to be
    # worked out again for every drive and every unknown stop.
    keys = [_place_key(pe) for pe in stops]
    legs = []
    for a, b, k_a, k_b in zip(stops, stops[1:], keys, keys[1:]):
        km = _leg_km(a, b) if a.departed_at is not None else None
        if km is not None and km >= 1:
            legs.append((a, b, km, k_a, k_b))
    out = {}
    for i, u in enumerate(stops):
        if u.id not in ids or u.label != 'unknown':
            continue
        votes = []
        prev = stops[i - 1] if i > 0 else None
        if prev is not None and prev.departed_at is not None:
            k_from, km_in = keys[i - 1], _leg_km(prev, u)
            if k_from is not None and km_in is not None and km_in >= 1:
                votes.append(_route_vote([
                    b for a, b, km, k_a, k_b in legs
                    if abs(km - km_in) <= ROUTE_KM_TOLERANCE
                    and b is not u and k_b is not None
                    and _same_place_key(k_a, k_from)]))
        nxt = stops[i + 1] if i + 1 < len(stops) else None
        if nxt is not None and u.departed_at is not None:
            k_to, km_out = keys[i + 1], _leg_km(u, nxt)
            if k_to is not None and km_out is not None and km_out >= 1:
                votes.append(_route_vote([
                    a for a, b, km, k_a, k_b in legs
                    if abs(km - km_out) <= ROUTE_KM_TOLERANCE
                    and a is not u and k_a is not None
                    and _same_place_key(k_b, k_to)]))
        if any(v is False for v in votes):
            continue
        places = [v for v in votes if v is not None]
        if not places:
            continue
        if not all(_same_place_key(_place_key(p), _place_key(places[0])) for p in places):
            continue
        out[u.id] = places[0]
    return out


def mark_route_estimates(trips) -> None:
    """Put the estimated place (``route_place_estimates``) on driving-log
    endpoints that are ``unknown`` stops; the endpoint says ``estimated``."""
    wanted = {}
    for tr in trips:
        if tr.get('source') != 'polled':
            continue
        for side in ('from', 'to'):
            ep = tr.get(side) or {}
            if ep.get('id') and ep.get('label') == 'unknown':
                wanted.setdefault(tr.get('vehicle_id'), set()).add(ep['id'])
    if not wanted:
        return
    found = {}
    for vid, ids in wanted.items():
        found.update(route_place_estimates(vid, ids))
    if not found:
        return
    for tr in trips:
        if tr.get('source') != 'polled':
            continue
        for side in ('from', 'to'):
            ep = tr.get(side) or {}
            src = found.get(ep.get('id')) if ep.get('label') == 'unknown' else None
            if src is None:
                continue
            ep.update({
                'label': src.label,
                'name': (None if src.label in ('home', 'work')
                         else (src.favorite_name if src.favorite_name != '_synth' else None)),
                'address': src.address if src.label == 'other' else None,
                'lat': src.lat, 'lon': src.lon,
                'estimated': True,
            })


def _source_reports_live_speed(vehicle_id, now) -> bool:
    """Did this car's source ever report it driving (speed above walking
    pace) in the last 30 days? Only such a source can show a car mid-drive;
    a source that sends a position only once the car is parked never does,
    and there a single sighting is the proof of a stop."""
    from models.database import VehicleSync
    q = VehicleSync.query.filter(
        VehicleSync.timestamp >= now - timedelta(days=30),
        VehicleSync.raw_json.like('%"speed_kmh"%'))
    if vehicle_id is not None:
        q = q.filter(VehicleSync.vehicle_id == vehicle_id)
    for s in q.order_by(VehicleSync.timestamp.desc()).limit(2000):
        sp = reported_speed(s)
        if sp is not None and sp >= MOVING_KMH:
            return True
    return False


def _syncs_between(vehicle_id, start, end):
    from models.database import VehicleSync
    q = VehicleSync.query.filter(VehicleSync.timestamp >= start,
                                 VehicleSync.timestamp <= end)
    if vehicle_id is not None:
        q = q.filter(VehicleSync.vehicle_id == vehicle_id)
    return q.order_by(VehicleSync.timestamp.asc(), VehicleSync.id.asc()).all()


def _charge_overlaps(vehicle_id, start, end) -> bool:
    """Is a charge recorded inside [start, end] (± 5 min)?"""
    from models.database import Charge
    lo, hi = start - timedelta(minutes=5), end + timedelta(minutes=5)
    q = Charge.query.filter(Charge.date >= lo.date() - timedelta(days=1),
                            Charge.date <= hi.date())
    if vehicle_id is not None:
        q = q.filter(Charge.vehicle_id == vehicle_id)
    for c in q.all():
        if c.charge_hour is None:
            continue
        c0 = datetime.combine(c.date, datetime.min.time()) + timedelta(
            hours=c.charge_hour, minutes=c.charge_start_min or 0)
        if c.charge_end_hour is None:
            c1 = c0
        else:
            c1 = datetime.combine(c.date, datetime.min.time()) + timedelta(
                hours=c.charge_end_hour, minutes=c.charge_end_min or 0)
            if c1 < c0:
                c1 += timedelta(days=1)
        if c0 <= hi and c1 >= lo:
            return True
    return False


def _stop_is_proven(stop) -> bool:
    """A stop shorter than ``MIN_STOP_MIN`` still counts when the car said
    it was parked there, or it charged there."""
    syncs = _syncs_between(stop.vehicle_id, stop.arrived_at,
                           stop.departed_at or stop.arrived_at)
    for s in syncs:
        if s.is_charging or (s.charge_power_kw or 0) > 0:
            return True
        if reports_standing(s) and _status_word(s):
            return True
    return _charge_overlaps(stop.vehicle_id, stop.arrived_at,
                            stop.departed_at or stop.arrived_at)


def _backdate_tick_arrival(prev, stop) -> bool:
    """Move a stop's arrival back to the poll before an odometer catch-up.

    The car stood at the same spot at speed 0 one kilometre earlier on the
    odometer; the stop began there (see ``_odo_tick_while_standing``)."""
    if (prev is None or prev.departed_at is None or stop.arrived_at is None
            or stop.odometer_arrived is None):
        return False
    syncs = _syncs_between(stop.vehicle_id, prev.departed_at,
                           stop.arrived_at + timedelta(minutes=10))
    arr = next((s for s in syncs
                if s.timestamp >= stop.arrived_at - timedelta(seconds=1)
                and s.odometer_km == stop.odometer_arrived), None)
    if arr is None or not reports_standing(arr):
        return False
    before = [s for s in syncs
              if prev.departed_at < s.timestamp < stop.arrived_at
              and s.timestamp < arr.timestamp]
    if not before:
        return False
    cand = before[-1]
    if (cand.odometer_km is None
            or not (0 < stop.odometer_arrived - cand.odometer_km
                    <= MERGE_SAME_PLACE_MAX_KM)):
        return False
    if not reports_standing(cand):
        return False
    if None in (cand.location_lat, cand.location_lon,
                arr.location_lat, arr.location_lon):
        return False
    if _haversine_m(float(cand.location_lat), float(cand.location_lon),
                    float(arr.location_lat), float(arr.location_lon)) > SAME_PLACE_M:
        return False
    stop.arrived_at = cand.timestamp
    return True


def _same_place_pair(first, second) -> bool:
    if first.departed_at is None or second.arrived_at is None:
        return False
    if not (_valid_coord(first) and _valid_coord(second)):
        return False
    if _haversine_m(float(first.lat), float(first.lon),
                    float(second.lat), float(second.lon)) > SAME_PLACE_M:
        return False
    a = first.odometer_departed or first.odometer_arrived
    b = second.odometer_arrived
    if a is None or b is None or not (0 <= b - a <= MERGE_SAME_PLACE_MAX_KM):
        return False
    gap = (second.arrived_at - first.departed_at).total_seconds() / 60.0
    return -1.0 <= gap <= MERGE_SAME_PLACE_MAX_GAP_MIN


def _merge_into(first, second) -> None:
    first.departed_at = second.departed_at
    seen = [t for t in (first.last_seen_at, second.last_seen_at) if t is not None]
    first.last_seen_at = max(seen) if seen else first.last_seen_at
    odo = second.odometer_departed if second.odometer_departed is not None \
        else second.odometer_arrived
    if odo is not None:
        first.odometer_departed = odo
    if second.soc_departed is not None:
        first.soc_departed = second.soc_departed
    if first.label == 'other' and second.label in ('home', 'work', 'favorite'):
        first.label, first.favorite_name = second.label, second.favorite_name
    if not first.address and second.address:
        first.address = second.address
    db.session.delete(second)


def consolidate_stops(vehicle_id=None, days: float = CONSOLIDATE_DAYS,
                      now: Optional[datetime] = None, dry_run: bool = False) -> dict:
    """Apply the stop rules to the stored driving log (idempotent).

    1. An odometer catch-up on a parked car does not start the stop late
       (``_backdate_tick_arrival``), and failed polls do not end it early
       (``departure_after_poll_gap``).
    2. Two stops in a row at the same place, at most 1 km apart on the
       odometer and at most an hour apart, are one stop.
    3. A stop shorter than ``MIN_STOP_MIN`` that nothing proves (parked
       status, charging, a charge record) is a point the car drove through:
       it melts into the drive. Only for sources that report the car while
       it drives; a source that sends a position only when parked proves a
       stop by sending it.

    Cars whose manufacturer reports trips (Kia, Hyundai, Skoda) are left
    alone: their trip list is the record of where the ignition went off.
    Runs on every start for ``days`` and after every sync for the last days.
    """
    now = now or datetime.now()
    since = now - timedelta(days=days)
    out = {'backdated': 0, 'departures': 0, 'merged': 0, 'melted': 0,
           'vehicles': 0, 'changes': []}
    vq = db.session.query(ParkingEvent.vehicle_id).filter(
        ParkingEvent.arrived_at >= since)
    if vehicle_id is not None:
        vq = vq.filter(ParkingEvent.vehicle_id == vehicle_id)
    vids = sorted({r[0] for r in vq.distinct().all()},
                  key=lambda v: (v is None, v or 0))
    for vid in vids:
        if _records_own_trips(vid):
            continue
        out['vehicles'] += 1
        live_speed = _source_reports_live_speed(vid, now)
        for _round in range(200):
            q = ParkingEvent.query.filter(ParkingEvent.vehicle_id == vid) \
                if vid is not None else ParkingEvent.query.filter(
                    ParkingEvent.vehicle_id.is_(None))
            anchor = (q.filter(ParkingEvent.arrived_at < since)
                      .order_by(ParkingEvent.arrived_at.desc(),
                                ParkingEvent.id.desc()).first())
            evts = (q.filter(ParkingEvent.arrived_at >= since)
                    .order_by(ParkingEvent.arrived_at.asc(),
                              ParkingEvent.id.asc()).all())
            if anchor is not None:
                evts = [anchor] + evts
            changed = False
            if live_speed:
                for prev, stop in zip(evts, evts[1:]):
                    if stop.arrived_at >= since and _backdate_tick_arrival(prev, stop):
                        out['backdated'] += 1
                        out['changes'].append(('backdated', stop.id,
                                               stop.arrived_at.isoformat()))
                        changed = True
            for stop, nxt in zip(evts, evts[1:]):
                if stop.departed_at is None or nxt.arrived_at < since:
                    continue
                est = departure_after_poll_gap(stop, _arrival_sync(nxt))
                if (est is not None and est > stop.departed_at
                        and est < nxt.arrived_at):
                    stop.departed_at = est
                    out['departures'] += 1
                    out['changes'].append(('departure', stop.id, est.isoformat()))
                    changed = True
            for first, second in zip(evts, evts[1:]):
                if second.arrived_at >= since and _same_place_pair(first, second):
                    out['merged'] += 1
                    out['changes'].append(('merged', second.id, first.id))
                    _merge_into(first, second)
                    changed = True
                    break
            if not changed and live_speed:
                for prev, stop, nxt in zip(evts, evts[1:], evts[2:]):
                    if (stop.arrived_at < since or stop.departed_at is None
                            or prev.departed_at is None):
                        continue
                    dur = (stop.departed_at - stop.arrived_at).total_seconds() / 60.0
                    if dur >= MIN_STOP_MIN or _stop_is_proven(stop):
                        continue
                    out['melted'] += 1
                    out['changes'].append(('melted', stop.id, prev.id, nxt.id))
                    db.session.delete(stop)
                    changed = True
                    break
            if not changed:
                break
            db.session.flush()
        if dry_run:
            db.session.rollback()
        else:
            db.session.commit()
    if out['backdated'] or out['departures'] or out['merged'] or out['melted']:
        logger.info("consolidate_stops%s: %s", ' (dry run)' if dry_run else '',
                    {k: v for k, v in out.items() if k != 'changes'})
    return out


def count_missing_addresses() -> int:
    """Stops that have a real place but no address yet (retry candidates)."""
    return (ParkingEvent.query
            .filter(ParkingEvent.address.is_(None))
            .filter(ParkingEvent.label != 'unknown')
            .count())


def geocode_missing_events(limit: int = 50, offset: int = 0) -> int:
    """Resolve addresses for parking events that don't yet have one.

    Called by the maintenance loop and from /api/trips/geocode_missing, which
    the trips page asks for when a stop has no address yet.
    Hits Nominatim with the in-service 1.1s rate limiter + permanent DB cache,
    so repeat calls are cheap. Returns the number of events that got filled in.
    """
    from services.geocode_service import reverse
    from models.database import AppConfig as _AppConfig

    rows = (ParkingEvent.query
            .filter(ParkingEvent.address.is_(None))
            .filter(ParkingEvent.label != 'unknown')
            .order_by(ParkingEvent.arrived_at.desc())
            .offset(offset)
            .limit(limit)
            .all())
    if not rows:
        return 0

    # v3.0.111: snapshot to plain tuples and commit after every single
    # event, so the session is CLEAN whenever ``reverse()`` runs.
    #
    # The previous version assigned ``evt.address`` inside the loop and
    # committed once at the end. That left a dirty ORM object in the
    # session across the next ``reverse()`` call — whose own cache
    # lookup triggers an autoflush, which issues the pending UPDATE and
    # thereby opens a write transaction. SQLAlchemy then held that
    # transaction open through Nominatim's 1.1 s rate-limit sleep plus
    # an 8 s HTTP timeout, per event — and the /trips page dispatches
    # this with limit=200. So one page load could hold the write lock
    # for the better part of half an hour, during which:
    #   * every other writer thread is blocked outright (the open
    #     transaction holds RESERVED), and
    #   * once the accumulated dirty pages spill the page cache the
    #     lock escalates to EXCLUSIVE and readers are locked out too,
    #     failing with "database is locked" — including the
    #     ``_auth_guard`` AppConfig read that every endpoint runs.
    #
    # WAL mode (see models.database.init_sqlite_pragmas) covers the
    # reader half, but holding a write transaction open across network
    # I/O is wrong on its own terms: it starves the other writer
    # threads for the whole walk regardless of journal mode.
    pending = [(e.id, e.lat, e.lon) for e in rows]
    lang = _AppConfig.get('app_language', 'de')
    if lang not in ('de', 'en', 'fr', 'es', 'it', 'nl'):   # v3.0.155: "auto"
        from services.i18n import get_language
        lang = get_language()
    filled = 0
    for evt_id, lat, lon in pending:
        try:
            addr = reverse(lat, lon, language=lang)
            if not addr:
                continue
            evt = db.session.get(ParkingEvent, evt_id)
            if evt is None:
                continue  # deleted while we were out on the network
            evt.address = addr
            db.session.commit()
            filled += 1
        except Exception:
            db.session.rollback()
            continue
    return filled


def is_brand_supports_location(brand: str) -> bool:
    """Cheap helper to ask the feature matrix without a circular import."""
    try:
        from services.vehicle.feature_matrix import get_features
        return get_features(brand).get('location') in ('yes', 'partial')
    except Exception:
        return False
