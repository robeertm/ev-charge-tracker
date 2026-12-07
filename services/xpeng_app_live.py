# -*- coding: utf-8 -*-
"""Live values of an XPENG car: listen to the app's live feed, never talk.

Two sources, both read-only:

* **The live feed** — XPENG's broker pushes the car's state to the account's
  own topic while the car is awake (driving, charging, just parked). This
  module *subscribes* to that one topic and nothing else. It never publishes:
  every message an app publishes there is a command to the car (the wake-up
  among them), so the client object handed out here has its ``publish``
  replaced by a function that refuses.
* **The cloud's last known state** ("widget" read, REST) — fills in while the
  feed is silent, e.g. a car parked for the night. A cloud read cannot wake
  the car.

Rules learned from xpengtoolkit (MIT, see THIRD-PARTY-NOTICES.md) and kept:

* frames arrive in pieces; sections are merged one by one;
* an odometer behind the highest one seen is an old frame replayed — the
  whole frame is ignored; ``-1`` means "no value";
* a position marked invalid (``coordValid`` false) keeps the previous fix; the
  age of the position is the age of the last *valid* fix, not of the last
  message;
* the cloud state is merged only while the feed's energy values are older than
  five minutes, never when its odometer is behind, and never its door, window,
  trunk or mode sections (the feed is the authority for those);
* charging = state 2, or power flowing on a plugged-in car (third-party
  wallboxes the car does not admit to);
* the broker announces "signed in elsewhere" (service 17, code 4003007) — the
  feed goes quiet for five minutes instead of fighting for the session.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone

log = logging.getLogger(__name__)

TOPIC = 'Xmart/Msg/User/{uid}'
STATE_SERVICE = 19
KICK_SERVICE, KICK_CODE = 17, 4003007
#: Feed considered stale for energy values after this long.
ENERGY_STALE_S = 300
#: Silence after which the feed is reconnected while the car is active …
SILENCE_ACTIVE_S = 300
#: … and while it is parked (a sleeping car does not talk anyway).
SILENCE_PARKED_S = 1800
KICK_GRACE_S = 300
WIDGET_EVERY_S = 300
WIDGET_PARKED_EVERY_S = 3600
#: Cloud-state sections the feed is the authority for.
WIDGET_SKIP = frozenset({'door', 'window', 'ext', 'trunkPower', 'timer'})
PLUGGED_STATES = frozenset({1, 2, 3})


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None                      # NaN → None


def _bool(v):
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ('1', 'true', 'yes', 'valid'):
        return True
    if s in ('0', 'false', 'no', 'invalid', ''):
        return False
    return None


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec='seconds')


def _aware(ts: float | None):
    return None if ts is None else datetime.fromtimestamp(ts, timezone.utc)


def charging_from(charge: dict, power_kw: float | None) -> tuple[bool, bool]:
    """(plugged in, charging) from an ``instant.charge`` section."""
    state = _num((charge or {}).get('charging_state'))
    state = int(state) if state is not None else None
    gun, conn = (charge or {}).get('charge_gun_status'), (charge or {}).get('charge_connector_status')
    if state in PLUGGED_STATES:
        plugged = True
    elif gun is None and conn is None:
        plugged = _num((charge or {}).get('slow_charge_port_status')) == 2
    elif gun is not None and _num(gun) not in (None, 0):
        plugged = True
    else:
        plugged = _num(conn) in (1, 2, 3, 4, 5, 6)
    charging = state == 2 or (plugged and power_kw is not None and power_kw > 0)
    return plugged, charging


class LiveState:
    """The merged state of one car, from feed frames and cloud reads."""

    def __init__(self, vin: str | None = None, clock=time.time):
        self.vin = (vin or '').upper() or None
        self._clock = clock
        self.lock = threading.RLock()
        self.instant: dict[str, dict] = {}
        self.interval: dict[str, dict] = {}
        self.frame_at: float | None = None       # last accepted feed frame
        self.energy_at: float | None = None      # last feed frame with charge/odometer
        self.charge_iv_at: float | None = None   # last interval.charge (power)
        self.widget_at: float | None = None      # last cloud state merged
        self.widget_tried_at: float | None = None
        self.max_odometer: float | None = None
        self.fix: tuple[float, float] | None = None
        self.fix_at: float | None = None
        self.speed_kmh: float | None = None
        self.kicked_until = 0.0
        self.frames = 0
        self.rejected = 0

    # .. feed ..........................................................
    def apply_frame(self, payload) -> str:
        """Merge one feed message. Returns what it was:

        ``state`` (merged), ``kick`` (signed in elsewhere), ``replay``,
        ``other`` (not for us / not a state frame) or ``bad``.
        """
        try:
            doc = json.loads(payload) if isinstance(payload, (bytes, str)) else payload
        except (ValueError, UnicodeDecodeError):
            return 'bad'
        if not isinstance(doc, dict):
            return 'bad'
        content = doc.get('msg_content') if isinstance(doc.get('msg_content'), dict) else {}
        st = _num(doc.get('service_type'))
        code = _num(content.get('code', doc.get('code')))
        if st == KICK_SERVICE and code == KICK_CODE:
            with self.lock:
                self.kicked_until = self._clock() + KICK_GRACE_S
            return 'kick'
        if st != STATE_SERVICE or _num(doc.get('msg_type')) != 1:
            return 'other'
        if code is not None and code not in (0, 200):
            return 'other'
        target = str(doc.get('target_id') or '').upper()
        if self.vin and target and target != self.vin:
            return 'other'
        instant = content.get('instant') if isinstance(content.get('instant'), dict) else {}
        interval = content.get('interval') if isinstance(content.get('interval'), dict) else {}
        if not instant and not interval:
            return 'other'
        now = self._clock()
        with self.lock:
            odo = _num((instant.get('odometer') or {}).get('total_mileage'))
            if odo is not None and odo >= 0:
                if self.max_odometer is not None and odo < self.max_odometer:
                    self.rejected += 1
                    return 'replay'
            for sec, vals in instant.items():
                if isinstance(vals, dict):
                    vals = dict(vals)
                    if sec == 'odometer' and _num(vals.get('total_mileage')) is not None \
                            and _num(vals.get('total_mileage')) < 0:
                        vals.pop('total_mileage')
                    self.instant.setdefault(sec, {}).update(vals)
            for sec, vals in interval.items():
                if isinstance(vals, dict):
                    self.interval.setdefault(sec, {}).update(vals)
            if odo is not None and odo >= 0:
                self.max_odometer = max(odo, self.max_odometer or 0)
            if 'charge' in instant or 'odometer' in instant:
                self.energy_at = now
            if isinstance(interval.get('charge'), dict):
                self.charge_iv_at = now
            drive = interval.get('drive') if isinstance(interval.get('drive'), dict) else None
            if drive is not None:
                self._apply_position(drive, now)
            self.frame_at = now
            self.frames += 1
        return 'state'

    def _apply_position(self, drive: dict, now: float) -> None:
        sp = _num(drive.get('speed'))
        if sp is not None and sp >= 0:
            self.speed_kmh = sp
        lat, lon = _num(drive.get('latitude')), _num(drive.get('longitude'))
        if lat is None or lon is None:
            return
        valid = _bool(drive.get('coordValid')) if 'coordValid' in drive else None
        if valid is False:
            return                                   # keep the previous fix and its age
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            return
        self.fix, self.fix_at = (lat, lon), now

    # .. cloud state ....................................................
    def energy_stale(self) -> bool:
        return self.energy_at is None or self._clock() - self.energy_at > ENERGY_STALE_S

    def apply_widget(self, widget: dict) -> str:
        """Merge the cloud's last known state. Returns ``merged``, ``fresh``
        (the feed is newer), ``behind`` (an older snapshot), ``empty``."""
        if not isinstance(widget, dict) or not widget:
            return 'empty'
        with self.lock:
            if not self.energy_stale():
                return 'fresh'
            odo = _num((widget.get('odometer') or {}).get('total_mileage'))
            if odo is not None and odo < 0:
                return 'empty'
            if odo is not None and self.max_odometer is not None and odo < self.max_odometer:
                return 'behind'
            merged = False
            for sec, vals in widget.items():
                if not isinstance(vals, dict) or sec in WIDGET_SKIP:
                    continue
                vals = dict(vals)
                held = self.instant.get(sec) or {}
                if sec == 'odometer':
                    # The cloud reports range in its own standard; keep the
                    # car's when they differ.
                    if (held.get('range_type') is not None and vals.get('range_type') is not None
                            and held.get('range_type') != vals.get('range_type')):
                        vals.pop('avalible_driving_distance', None)
                        vals.pop('range_type', None)
                self.instant.setdefault(sec, {}).update(vals)
                merged = True
            if odo is not None:
                self.max_odometer = max(odo, self.max_odometer or 0)
            if merged:
                self.widget_at = self._clock()
            return 'merged' if merged else 'empty'

    # .. reading .......................................................
    def active(self) -> bool:
        """Driving or charging, as far as the merged state knows."""
        with self.lock:
            return self.driving() or self.charging()[1]

    def driving(self) -> bool:
        drive = self.instant.get('drive') or {}
        ext = self.instant.get('ext') or {}
        if _num(ext.get('vehicleMode')) == 2:            # 2 = driving
            return True
        shift = drive.get('shift_state')
        # Pushes send letters, the cloud state small numbers: 0 N, 1 D, 2 R, 3/4 P.
        if isinstance(shift, str) and shift.strip():
            s = shift.strip().upper()
            if s in ('D', 'R'):
                return True
            if s == 'P':
                return False
        elif isinstance(shift, (int, float)) and not isinstance(shift, bool):
            if int(shift) in (1, 2):
                return True
            if int(shift) in (3, 4):
                return False
        return (self.speed_kmh or 0) > 3

    def charge_power_kw(self) -> float | None:
        if self.charge_iv_at is None or self._clock() - self.charge_iv_at > 2 * ENERGY_STALE_S:
            return None
        p = _num((self.interval.get('charge') or {}).get('power'))
        return p if p is not None and p >= 0 else None

    def charging(self) -> tuple[bool, bool]:
        return charging_from(self.instant.get('charge') or {}, self.charge_power_kw())

    def snapshot(self) -> dict:
        with self.lock:
            return {'instant': json.loads(json.dumps(self.instant)),
                    'interval': json.loads(json.dumps(self.interval))}

    def fix_age_s(self) -> float | None:
        return None if self.fix_at is None else max(0.0, self._clock() - self.fix_at)

    def has_data(self) -> bool:
        return bool(self.instant)

    def to_status(self, *, name: str | None = None, model: str | None = None):
        """A :class:`VehicleStatus` the sync model files like any other."""
        from services.vehicle.base import VehicleStatus, plausible_percent
        with self.lock:
            charge = self.instant.get('charge') or {}
            odo = self.instant.get('odometer') or {}
            ivc = self.interval.get('charge') or {}
            soc = plausible_percent(_num(charge.get('battery_soc')))
            km = _num(odo.get('total_mileage'))
            rng = _num(odo.get('avalible_driving_distance'))
            power = self.charge_power_kw()
            plugged, charging = self.charging()
            data_at = max([t for t in (self.frame_at, self.widget_at) if t is not None],
                          default=None)
            status = VehicleStatus(
                soc_percent=int(round(soc)) if soc is not None else None,
                odometer_km=int(km) if km is not None and km >= 0 else None,
                is_charging=bool(charging),
                is_plugged_in=bool(plugged),
                charge_power_kw=round(power, 2) if power is not None else None,
                estimated_range_km=int(round(rng)) if rng is not None and rng >= 0 else None,
                charge_limit_ac=(int(_num(charge.get('max_range_charge')))
                                 if plausible_percent(_num(charge.get('max_range_charge'))) is not None
                                 else None),
                est_charge_duration_min=(int(_num(charge.get('time_to_complete_charge_min')))
                                         if charging and (_num(charge.get('time_to_complete_charge_min')) or 0) > 0
                                         else None),
                location_lat=self.fix[0] if self.fix else None,
                location_lon=self.fix[1] if self.fix else None,
                last_updated=_iso(data_at),
                vehicle_name=name,
                vehicle_model=model,
                distance_unit='km',
                captured_at=_aware(data_at),
                raw_data={
                    'source': 'xpeng_app',
                    'feed_frame_at': _iso(self.frame_at),
                    'cloud_state_at': _iso(self.widget_at),
                    'fix_at': _iso(self.fix_at),
                    'fix_age_s': (round(self.fix_age_s()) if self.fix_age_s() is not None else None),
                    'speed_kmh': self.speed_kmh,
                    'charging_state': charge.get('charging_state'),
                    'charge_voltage_v': _num(ivc.get('voltage')),
                    'charge_current_a': _num(ivc.get('electricity')),
                    'shift_state': (self.instant.get('drive') or {}).get('shift_state'),
                    'vehicle_mode': (self.instant.get('ext') or {}).get('vehicleMode'),
                    'driving': self.driving(),
                    'lock_status_known': False,
                },
            )
            if self.fix_at is not None:
                status.location_last_updated_at = _aware(self.fix_at)
            return status


# ── the feed connection ───────────────────────────────────────────────
def _refuse_publish(*_a, **_k):
    raise PermissionError('read-only: this client never publishes')


def paho_factory(client_id: str):
    import paho.mqtt.client as mqtt
    try:
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id,
                        clean_session=True, protocol=mqtt.MQTTv311)
    except AttributeError:                           # paho < 2
        c = mqtt.Client(client_id=client_id, clean_session=True, protocol=mqtt.MQTTv311)
    return c


class LiveFeed:
    """One account's feed in a background thread, plus the cloud fallback.

    ``client`` is a :class:`services.xpeng_app_api.XpengAppClient`.
    ``on_event(kind)`` is called (outside the lock) when something worth an
    immediate sync happened: ``charging``, ``plug``, ``driving`` changes.
    ``on_ended()`` once when the sign-in is gone for good.
    """

    def __init__(self, client, vin: str, *, vehicle_type_code: str | None = None,
                 factory=None, clock=time.time, sleep=time.sleep,
                 on_event=None, on_ended=None):
        self.client = client
        self.vin = vin
        self.vehicle_type_code = vehicle_type_code
        self.state = LiveState(vin, clock=clock)
        self._factory = factory or paho_factory
        self._clock, self._sleep = clock, sleep
        self._on_event, self._on_ended = on_event, on_ended
        self._stop = threading.Event()
        self._end_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.connected = False
        self.ended = False
        self.last_error: str | None = None
        self.connects = 0
        self._last_sig = None

    # .. lifecycle .....................................................
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name='xpeng-live', daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=5)

    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # .. events ........................................................
    def _signature(self):
        plugged, charging = self.state.charging()
        return (plugged, charging, self.state.driving())

    def _check_events(self) -> None:
        sig = self._signature()
        old, self._last_sig = self._last_sig, sig
        if old is None or old == sig or not self._on_event:
            return
        kinds = [k for k, a, b in zip(('plug', 'charging', 'driving'), old, sig) if a != b]
        for k in kinds:
            try:
                self._on_event(k)
            except Exception:  # noqa: BLE001 — a failing hook must not kill the feed
                log.exception('xpeng live: event hook failed')

    def _end(self) -> None:
        with self._end_lock:                         # feed thread and sync may both get here
            if self.ended:
                return
            self.ended = True
        self._stop.set()
        if self._on_ended:
            try:
                self._on_ended()
            except Exception:  # noqa: BLE001
                log.exception('xpeng live: ended hook failed')

    # .. cloud fallback ................................................
    def poll_cloud(self, *, force: bool = False) -> str:
        """Read the cloud's last known state when the feed is stale."""
        from services.xpeng_app_api import SessionEnded, XpengAppError
        st = self.state
        if not force and not st.energy_stale():
            return 'fresh'
        every = WIDGET_EVERY_S if (st.active() or not st.has_data()) else WIDGET_PARKED_EVERY_S
        now = self._clock()
        if not force and st.widget_tried_at is not None and now - st.widget_tried_at < every:
            return 'skipped'
        st.widget_tried_at = now
        try:
            widget = self.client.vehicle_state(self.vin, self.vehicle_type_code)
        except SessionEnded:
            self._end()
            return 'ended'
        except XpengAppError as exc:
            self.last_error = str(exc)
            return 'error'
        res = st.apply_widget(widget)
        if res == 'merged':
            self._check_events()
        return res

    # .. the feed thread ...............................................
    def _silence_limit(self) -> int:
        return SILENCE_ACTIVE_S if self.state.active() else SILENCE_PARKED_S

    def _run(self) -> None:
        from services.xpeng_app_api import SessionEnded, XpengAppError
        backoff = 15
        while not self._stop.is_set():
            wait = self.state.kicked_until - self._clock()
            if wait > 0:
                self._stop.wait(min(wait, 30))
                continue
            try:
                creds = self.client.mqtt_account()
            except SessionEnded:
                self._end()
                return
            except XpengAppError as exc:
                self.last_error = str(exc)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 600)
                continue
            ok = self._session(creds)
            backoff = 15 if ok else min(backoff * 2, 600)
            if not self._stop.is_set():
                self._stop.wait(5 if ok else backoff)

    def _session(self, creds: dict) -> bool:
        """One broker connection until silence, a drop or stop. True if it
        delivered at least one frame."""
        from services import xpeng_app_profile
        host, _, port = creds['server'].rpartition(':')
        host, port = host or creds['server'], int(port or 8885)
        uid = str(self.client.session.get('uid') or '')
        topic = TOPIC.format(uid=uid)
        got = {'frames': 0, 'rc': None}
        c = self._factory(creds['client_id'])
        c.publish = _refuse_publish                   # read-only, by construction
        c.username_pw_set(creds['username'], creds['password'])
        c.tls_set_context(xpeng_app_profile.ssl_context(
            self.client.profile, extra_ca=getattr(self.client, '_extra_ca', None)))

        def on_connect(cl, _ud, _flags, rc, *_rest):
            code = getattr(rc, 'value', rc)
            got['rc'] = code
            if code == 0:
                self.connected = True
                cl.subscribe(topic, qos=1)
            else:
                self.last_error = f'refused_{code}'

        def on_message(_cl, _ud, msg):
            if msg.topic != topic:
                return
            kind = self.state.apply_frame(msg.payload)
            if kind == 'state':
                got['frames'] += 1
                self._check_events()
            elif kind == 'kick':
                got['rc'] = 'kick'

        def on_disconnect(*_a):
            self.connected = False

        c.on_connect, c.on_message, c.on_disconnect = on_connect, on_message, on_disconnect
        started = self._clock()
        try:
            c.connect(host, port, keepalive=60)
        except Exception as exc:  # noqa: BLE001
            self.last_error = type(exc).__name__
            return False
        self.connects += 1
        try:
            while not self._stop.is_set():
                rc = c.loop(timeout=1.0)
                if getattr(rc, 'value', rc) not in (0, None):
                    break
                if got['rc'] not in (None, 0):
                    break
                last = self.state.frame_at if self.state.frame_at and self.state.frame_at > started \
                    else started
                if self._clock() - last > self._silence_limit():
                    break
        finally:
            self.connected = False
            try:
                c.disconnect()
            except Exception:  # noqa: BLE001
                pass
        return got['frames'] > 0


# ── one feed per account, shared by the short-lived connector objects ──
_feeds: dict[str, LiveFeed] = {}
_feeds_lock = threading.Lock()


def get_feed(key: str) -> LiveFeed | None:
    with _feeds_lock:
        return _feeds.get(key)


def put_feed(key: str, feed: LiveFeed) -> LiveFeed:
    with _feeds_lock:
        old = _feeds.get(key)
        if old is not None and old is not feed:
            old.stop()
        _feeds[key] = feed
        return feed


def drop_feed(key: str) -> None:
    with _feeds_lock:
        old = _feeds.pop(key, None)
    if old is not None:
        old.stop()


def stop_all() -> None:
    with _feeds_lock:
        feeds = list(_feeds.values())
        _feeds.clear()
    for f in feeds:
        f.stop()
