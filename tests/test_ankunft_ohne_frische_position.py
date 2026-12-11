# -*- coding: utf-8 -*-
"""Arrival without a fresh position (3.0.238).

A real morning from a source that reports through Home Assistant about once
every ten minutes, replayed poll by poll. Coordinates are moved, the
odometer is offset by 1000, the date changed — the shape of the data is
untouched.

* The car left home at about 06:23 (state 'Escalated' from 06:23:10). The
  integration delivered no reading during the drive, so the polls at 06:30
  and 06:40 still showed the old odometer with data from 05:51.
* At 06:43:20 one reading arrived: odometer +18 km (changed 06:43:21), state
  'Active', then 'Silent'/'Parked'. The poll at 06:50:15 showed the car
  parked — but the position was still the home coordinate from 04:42 (it
  never changed after the drive, not even an hour later).
* The four commutes before from home had 17 km each and all ended at work.

Before: home left at 06:40 (the stale polls confirmed the stop), the new
stop opened at 06:50:15 (the poll) as "place unknown", and the driving log
said home → unknown, 18 km in ten minutes.

The rules pinned here:

* an unchanged poll proves the stop only up to its data stamp while the
  source says the car is awake and not parked;
* a poll that shows the car parked dates the arrival back to the moment
  the odometer reached its reading;
* an unknown stop the same drive always led to shows that place in the
  driving log, marked as an estimate — never stored, and a drive of the
  same length that went elsewhere (or too few drives) means no estimate;
* a position that arrives later and is dated after the drive names the
  stop for real; one dated before never does.

Run with:  python3 -m pytest tests/test_ankunft_ohne_frische_position.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='evaf-'))

from flask import Flask                                              # noqa: E402

TAG = datetime(2026, 3, 12)
ZUHAUSE = (48.21116, 11.42010)
ARBEIT = (48.22500, 11.21900)
LADEN = (48.22930, 11.41560)


def _t(h, m, s=0, day=TAG):
    return day.replace(hour=h, minute=m, second=s)


def _m():
    import services.trips_service as T
    return sys.modules[T.ParkingEvent.__module__]


def _app():
    sys.modules.pop('services.trips_service', None)
    M = _m()
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    M.db.init_app(app)
    ctx = app.app_context()
    ctx.push()
    M.db.create_all()
    M.AppConfig.set('home_lat', str(ZUHAUSE[0]))
    M.AppConfig.set('home_lon', str(ZUHAUSE[1]))
    M.AppConfig.set('work_lat', str(ARBEIT[0]))
    M.AppConfig.set('work_lon', str(ARBEIT[1]))
    return app, ctx


def _schliessen(ctx):
    M = _m()
    M.db.session.remove()
    ctx.pop()


def _wagen():
    M = _m()
    v = M.Vehicle(name='Probewagen', api_brand='homeassistant')
    M.db.session.add(v)
    M.db.session.commit()
    return v.id


def _halt(vid, an, ab, ort, label, km, soc=70):
    M = _m()
    e = M.ParkingEvent(vehicle_id=vid, arrived_at=an, departed_at=ab,
                       last_seen_at=ab or an, lat=ort[0], lon=ort[1],
                       label=label, odometer_arrived=km, odometer_departed=km,
                       soc_arrived=soc, soc_departed=soc)
    M.db.session.add(e)
    M.db.session.commit()
    return e


def _pendeln(vid, tage=4, abweichler=False):
    """``tage`` commutes before TAG: home → work 17 km, work → home 23 km.
    Ends with the home stop that is still open on TAG's morning (km 1718).
    ``abweichler``: one more drive of 17 km from home went to the shop."""
    km = 1718 - 40 * tage
    tag0 = TAG - timedelta(days=tage)
    _halt(vid, _t(17, 0, day=tag0 - timedelta(days=1)), _t(6, 10, day=tag0),
          ZUHAUSE, 'home', km)
    for i in range(tage):
        d = tag0 + timedelta(days=i)
        _halt(vid, _t(6, 40, day=d), _t(15, 0, day=d), ARBEIT, 'work', km + 17)
        km += 40
        letzter = i == tage - 1
        if abweichler and letzter:
            _halt(vid, _t(15, 30, day=d), _t(16, 0, day=d), ZUHAUSE, 'home', km)
            _halt(vid, _t(16, 20, day=d), _t(16, 40, day=d), LADEN, 'other', km + 17)
            km = 1718
            _halt(vid, _t(17, 0, day=d), None, ZUHAUSE, 'home', km)
        elif letzter:
            _halt(vid, _t(15, 30, day=d), None, ZUHAUSE, 'home', km)
        else:
            _halt(vid, _t(15, 30, day=d), _t(6, 10, day=d + timedelta(days=1)),
                  ZUHAUSE, 'home', km)


def _raw(speed, status, data_time, odo_changed, pos_changed):
    raw = {'source': 'homeassistant', 'speed_kmh': speed, 'polling_status': status,
           'data_time': data_time.isoformat()}
    if odo_changed is not None:
        raw['odometer_changed_at'] = odo_changed.isoformat()
    if pos_changed is not None:
        raw['position_changed_at'] = pos_changed.isoformat()
    return json.dumps(raw)


def _zeile(vid, ts, km, ort, fix, soc, status, odo_changed, pos_changed, speed=0.0):
    M = _m()
    s = M.VehicleSync(vehicle_id=vid, timestamp=ts, odometer_km=km, soc_percent=soc,
                      is_charging=False, location_lat=ort[0], location_lon=ort[1],
                      location_last_updated_at=fix,
                      raw_json=_raw(speed, status, fix, odo_changed, pos_changed))
    M.db.session.add(s)
    M.db.session.commit()
    return s


def _abfrage(vid, status, data_time):
    """The unsaved sync of an unchanged poll (what app.py hands over)."""
    M = _m()
    return M.VehicleSync(vehicle_id=vid, raw_json=_raw(0.0, status, data_time, None, None))


POS_ZUHAUSE = _t(4, 42, 56)          # the home coordinate's last change
ODO_ZUHAUSE = _t(16, 47, 54, day=TAG - timedelta(days=1))
ODO_ARBEIT = _t(6, 43, 21)


def _morgen(vid, mit_status=True):
    """TAG 04:56 – 07:10 as it happened; returns the hook results."""
    from services.trips_service import update_parking_from_sync
    st = (lambda w: w) if mit_status else (lambda w: None)
    z = _zeile(vid, _t(4, 56, 15), 1718, ZUHAUSE, _t(4, 49, 43), 69, 'Silent',
               ODO_ZUHAUSE, POS_ZUHAUSE)
    update_parking_from_sync(z)
    # unchanged polls: (poll time, state, data stamp of the source)
    for wann, status, daten in [
            (_t(6, 0, 3), 'Silent', _t(5, 51, 54)),
            (_t(6, 10, 9), 'Silent', _t(5, 51, 54)),
            (_t(6, 20, 11), 'Silent', _t(5, 51, 54)),
            (_t(6, 30, 13), 'Escalated', _t(5, 51, 54)),
            (_t(6, 40, 15), 'Escalated', _t(5, 51, 54))]:
        update_parking_from_sync(z, seen_at=wann,
                                 seen_sync=_abfrage(vid, st(status), daten))
    # 06:50:15: the drive's only reading — position still the home one
    z = _zeile(vid, _t(6, 50, 15), 1736, ZUHAUSE, _t(6, 48, 54), 64,
               st('Parked'), ODO_ARBEIT, POS_ZUHAUSE)
    update_parking_from_sync(z)
    update_parking_from_sync(z, seen_at=_t(6, 50, 16),
                             seen_sync=_abfrage(vid, st('Parked'), _t(6, 48, 54)))
    z = _zeile(vid, _t(7, 0, 17), 1736, ZUHAUSE, _t(6, 48, 54), 64, st('Silent'),
               ODO_ARBEIT, POS_ZUHAUSE)
    update_parking_from_sync(z)
    update_parking_from_sync(z, seen_at=_t(7, 10, 21),
                             seen_sync=_abfrage(vid, st('Silent'), _t(6, 48, 54)))
    return z


def _halte(vid):
    M = _m()
    return (M.ParkingEvent.query.filter_by(vehicle_id=vid)
            .order_by(M.ParkingEvent.arrived_at.asc()).all())


def _fahrt_heute(vid):
    from services.trips_service import _get_trips_uncached
    heute = [t for t in _get_trips_uncached(None, TAG - timedelta(days=10), vid)
             if (t['from'].get('departed_at') or '') >= TAG.isoformat()]
    assert len(heute) == 1, heute
    return heute[0]


# ── the real morning ───────────────────────────────────────────────────

def test_01_abfahrt_nicht_aus_eingefrorenen_abfragen():
    app, ctx = _app()
    try:
        vid = _wagen()
        _pendeln(vid)
        _morgen(vid)
        zuhause = [h for h in _halte(vid) if h.odometer_arrived == 1718][0]
        # the last poll that saw the car parked, not the stale 06:40 one
        assert zuhause.departed_at == _t(6, 20, 11)
    finally:
        _schliessen(ctx)


def test_02_ankunft_aus_dem_kilometerstand_ort_bleibt_unbekannt():
    app, ctx = _app()
    try:
        vid = _wagen()
        _pendeln(vid)
        _morgen(vid)
        neu = _halte(vid)[-1]
        assert neu.departed_at is None
        assert neu.odometer_arrived == 1736
        assert neu.arrived_at == ODO_ARBEIT          # not the poll at 06:50:15
        # the home coordinate predates the drive: never the destination
        assert neu.label == 'unknown'
    finally:
        _schliessen(ctx)


def test_03_fahrtenbuch_zeigt_geschaetzten_ort():
    app, ctx = _app()
    try:
        vid = _wagen()
        _pendeln(vid)
        _morgen(vid)
        f = _fahrt_heute(vid)
        assert f['km'] == 18
        assert f['from']['label'] == 'home'
        assert f['from']['departed_at'] == _t(6, 20, 11).isoformat()
        assert f['to']['arrived_at'] == ODO_ARBEIT.isoformat()
        assert f['to']['label'] == 'work'
        assert f['to']['estimated'] is True
        assert not f['from'].get('estimated')
        # the stored stop stays honest
        assert _halte(vid)[-1].label == 'unknown'
    finally:
        _schliessen(ctx)


def test_04_spaete_position_nach_der_fahrt_benennt_den_halt():
    from services.trips_service import update_parking_from_sync
    app, ctx = _app()
    try:
        vid = _wagen()
        _pendeln(vid)
        _morgen(vid)
        z = _zeile(vid, _t(7, 30, 20), 1736, ARBEIT, _t(7, 29, 50), 64, 'Silent',
                   ODO_ARBEIT, _t(7, 29, 50))
        update_parking_from_sync(z)
        neu = _halte(vid)[-1]
        assert neu.label == 'work'
        assert neu.arrived_at == ODO_ARBEIT
        f = _fahrt_heute(vid)
        assert f['to']['label'] == 'work' and not f['to'].get('estimated')
    finally:
        _schliessen(ctx)


def test_05_position_von_vor_der_ankunft_benennt_nichts():
    from services.trips_service import update_parking_from_sync
    app, ctx = _app()
    try:
        vid = _wagen()
        _pendeln(vid)
        _morgen(vid)
        # a coordinate on the way, changed before the odometer stood still
        z = _zeile(vid, _t(7, 30, 20), 1736, LADEN, _t(7, 29, 50), 64, 'Silent',
                   ODO_ARBEIT, _t(6, 40, 0))
        update_parking_from_sync(z)
        assert _halte(vid)[-1].label == 'unknown'
    finally:
        _schliessen(ctx)


# ── the estimate stays careful ─────────────────────────────────────────

def test_06_gleich_lange_fahrt_woandershin_keine_schaetzung():
    app, ctx = _app()
    try:
        vid = _wagen()
        _pendeln(vid, abweichler=True)
        _morgen(vid)
        f = _fahrt_heute(vid)
        assert f['to']['label'] == 'unknown'
        assert not f['to'].get('estimated')
    finally:
        _schliessen(ctx)


def test_07_zu_wenige_fahrten_keine_schaetzung():
    app, ctx = _app()
    try:
        vid = _wagen()
        _pendeln(vid, tage=2)
        _morgen(vid)
        f = _fahrt_heute(vid)
        assert f['to']['label'] == 'unknown'
        assert not f['to'].get('estimated')
    finally:
        _schliessen(ctx)


def test_08_rueckfahrt_bestaetigt_die_schaetzung():
    """The drive out of the unknown stop (23 km to home, like every drive
    from work) agrees — the estimate holds on both trips."""
    from services.trips_service import update_parking_from_sync
    app, ctx = _app()
    try:
        vid = _wagen()
        _pendeln(vid)
        z = _morgen(vid)
        update_parking_from_sync(z, seen_at=_t(14, 50, 0),
                                 seen_sync=_abfrage(vid, 'Silent', _t(6, 48, 54)))
        z = _zeile(vid, _t(15, 40, 0), 1759, ZUHAUSE, _t(15, 36, 0), 58, 'Parked',
                   _t(15, 35, 30), _t(15, 36, 0))
        update_parking_from_sync(z)
        from services.trips_service import _get_trips_uncached
        heute = sorted((t for t in _get_trips_uncached(None, TAG - timedelta(days=10), vid)
                        if (t['from'].get('departed_at') or '') >= TAG.isoformat()),
                       key=lambda t: t['from']['departed_at'])
        assert [(t['from']['label'], t['to']['label'], t['km']) for t in heute] == [
            ('home', 'work', 18), ('work', 'home', 23)]
        assert heute[0]['to'].get('estimated') and heute[1]['from'].get('estimated')
        assert not heute[1]['to'].get('estimated')
    finally:
        _schliessen(ctx)


# ── unchanged polls without a state word prove the stop as before ──────

def test_09_ohne_status_wie_bisher():
    app, ctx = _app()
    try:
        vid = _wagen()
        _pendeln(vid)
        _morgen(vid, mit_status=False)
        halte = _halte(vid)
        zuhause = [h for h in halte if h.odometer_arrived == 1718][0]
        assert zuhause.departed_at == _t(6, 40, 15)    # every poll proves it
        # speed 0 without a state word still says "standing": the arrival
        # goes back to the odometer stamp
        assert halte[-1].arrived_at == ODO_ARBEIT
    finally:
        _schliessen(ctx)


def test_10_abfrage_zeigt_auto_noch_fahrend_ankunft_bleibt_abfragezeit():
    from services.trips_service import _ankunft_anker
    app, ctx = _app()
    try:
        vid = _wagen()
        M = _m()
        vorher = M.ParkingEvent(departed_at=_t(6, 20, 11))
        fahrend = M.VehicleSync(vehicle_id=vid, timestamp=_t(6, 50, 15), raw_json=_raw(
            0.0, 'Active', _t(6, 50, 0), ODO_ARBEIT, POS_ZUHAUSE))
        assert _ankunft_anker(vorher, fahrend) == _t(6, 50, 15)
        steht = M.VehicleSync(vehicle_id=vid, timestamp=_t(6, 50, 15), raw_json=_raw(
            0.0, 'Parked', _t(6, 48, 54), ODO_ARBEIT, POS_ZUHAUSE))
        assert _ankunft_anker(vorher, steht) == ODO_ARBEIT
        # an odometer stamp from before the departure is a leftover
        alt = M.VehicleSync(vehicle_id=vid, timestamp=_t(6, 50, 15), raw_json=_raw(
            0.0, 'Parked', _t(6, 48, 54), _t(6, 0, 0), POS_ZUHAUSE))
        assert _ankunft_anker(vorher, alt) == _t(6, 50, 15)
    finally:
        _schliessen(ctx)


def test_11_csv_kennzeichnet_die_schaetzung():
    """The export says '≈' in front of an estimated place."""
    src = open(os.path.join(ROOT, 'app.py'), encoding='utf-8').read()
    assert "'≈ ' + to_label" in src and "'≈ ' + from_label" in src
