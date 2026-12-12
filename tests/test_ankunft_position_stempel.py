# -*- coding: utf-8 -*-
"""Arrival dated at the position's own stamp (3.0.242).

Measured 11.12.2026 on an XPENG via Home Assistant: the integration keeps
the state ``Active`` for minutes after the car stopped (speed reads 0.0), so
three afternoon arrivals were dated at the poll, 5.7 to 9.9 minutes after the
odometer reached its reading and 4.7 to 8.1 minutes after the position had
changed to the destination. Coordinates are moved, odometer offset, date
changed — the shape of the data is untouched.

Pinned here:

* a fresh position after the departure, at least 300 m from the stop the car
  left, with a reported speed of zero, dates the arrival at its stamp — also
  while the state says ``Active`` and also when the stop is carried forward
  from the poll before;
* anything missing or doubtful (no stamp, a stamp from before the drive or
  older than 15 minutes, no speed or a speed, a position near the old stop,
  an unknown origin) keeps the older order: odometer stamp, then poll time;
* it dates a stop that is opened anyway: a jam (zero speed, a position that
  did not change for minutes) is still carried forward when the car drives on,
  never turned into a stop by the earlier date;
* a source without a position stamp (cloud sources) behaves as before.

Run with:  python3 -m pytest tests/test_ankunft_position_stempel.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='evpos-'))

from flask import Flask                                              # noqa: E402

TAG = datetime(2026, 3, 12)
ZUHAUSE = (48.21116, 11.42010)
ARBEIT = (48.22500, 11.21900)
UNTERWEGS = (48.2175, 11.3200)       # mid-route, far from both
NAHE_ARBEIT = (48.22580, 11.21900)   # about 90 m from the work stop
VOR_ZUHAUSE = (48.21310, 11.41800)   # about 250 m from home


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


def _arbeit_offen(vid):
    """The work stop since the morning, still open at 15:05."""
    M = _m()
    e = M.ParkingEvent(vehicle_id=vid, arrived_at=_t(6, 43, 21), departed_at=None,
                       last_seen_at=_t(15, 5, 38), lat=ARBEIT[0], lon=ARBEIT[1],
                       label='work', odometer_arrived=1000, odometer_departed=1000,
                       soc_arrived=70, soc_departed=70)
    M.db.session.add(e)
    M.db.session.commit()
    return e


def _raw(speed, status, data_time, odo_changed, pos_changed):
    raw = {'source': 'homeassistant', 'speed_kmh': speed, 'polling_status': status,
           'data_time': data_time.isoformat()}
    if odo_changed is not None:
        raw['odometer_changed_at'] = odo_changed.isoformat()
    if pos_changed is not None:
        raw['position_changed_at'] = pos_changed.isoformat()
    return json.dumps(raw)


def _zeile(vid, ts, km, ort, status, odo_changed, pos_changed, speed=0.0):
    M = _m()
    fix = pos_changed or ts
    s = M.VehicleSync(vehicle_id=vid, timestamp=ts, odometer_km=km, soc_percent=60,
                      is_charging=False, location_lat=ort[0], location_lon=ort[1],
                      location_last_updated_at=fix,
                      raw_json=_raw(speed, status, fix, odo_changed, pos_changed))
    M.db.session.add(s)
    M.db.session.commit()
    return s


def _halte(vid):
    M = _m()
    return (M.ParkingEvent.query.filter_by(vehicle_id=vid)
            .order_by(M.ParkingEvent.arrived_at.asc()).all())


# ── the real afternoon (11.12., 15:25 and 15:35) ─────────────────────────

def test_01_active_am_ziel_ankunft_am_positionsstempel():
    """Two polls, both 'Active': the stop opened at the first one is carried
    to the second, whose position changed to the destination at 15:27:34."""
    from services.trips_service import update_parking_from_sync
    app, ctx = _app()
    try:
        vid = _wagen()
        _arbeit_offen(vid)
        a = _zeile(vid, _t(15, 25, 40), 1017, VOR_ZUHAUSE, 'Active',
                   _t(15, 23, 47), _t(15, 25, 34))
        update_parking_from_sync(a)
        b = _zeile(vid, _t(15, 35, 41), 1018, ZUHAUSE, 'Active',
                   _t(15, 25, 48), _t(15, 27, 34))
        update_parking_from_sync(b)
        halte = _halte(vid)
        assert [h.label for h in halte] == ['work', 'home']
        assert halte[1].arrived_at == _t(15, 27, 34)         # not the poll 15:35:41
        assert halte[1].last_seen_at == _t(15, 35, 41)
        assert halte[0].departed_at is not None
        assert halte[0].departed_at < halte[1].arrived_at
    finally:
        _schliessen(ctx)


def test_02_ein_einziger_active_abfrage_neuer_halt():
    from services.trips_service import update_parking_from_sync
    app, ctx = _app()
    try:
        vid = _wagen()
        _arbeit_offen(vid)
        b = _zeile(vid, _t(17, 5, 56), 1018, ZUHAUSE, 'Active',
                   _t(17, 0, 14), _t(17, 1, 14))
        update_parking_from_sync(b)
        neu = _halte(vid)[-1]
        assert neu.label == 'home'
        assert neu.arrived_at == _t(17, 1, 14)
    finally:
        _schliessen(ctx)


def test_03_ohne_positionsstempel_bleibt_alles_wie_vorher():
    """A source that never names when the position changed (cloud sources)."""
    from services.trips_service import update_parking_from_sync
    app, ctx = _app()
    try:
        vid = _wagen()
        _arbeit_offen(vid)
        b = _zeile(vid, _t(17, 5, 56), 1018, ZUHAUSE, 'Active',
                   _t(17, 0, 14), None)
        update_parking_from_sync(b)
        assert _halte(vid)[-1].arrived_at == _t(17, 5, 56)   # Active: the poll
    finally:
        _schliessen(ctx)


def test_04_staustehen_wird_kein_halt_und_die_fahrt_laeuft_weiter():
    """Zero speed and a position that did not change for eight minutes (a
    jam, or data that froze) opens a stop at the poll, as always. Dated back
    to its stamp it must still be carried forward when the car drives on."""
    from services.trips_service import update_parking_from_sync
    app, ctx = _app()
    try:
        vid = _wagen()
        _arbeit_offen(vid)
        j1 = _zeile(vid, _t(15, 25, 40), 1010, UNTERWEGS, 'Active',
                    _t(15, 17, 5), _t(15, 17, 0))
        update_parking_from_sync(j1)
        mitte = _halte(vid)[-1]
        assert mitte.odometer_arrived == 1010
        assert mitte.arrived_at == _t(15, 17, 0)             # dated at the stamp
        j2 = _zeile(vid, _t(15, 35, 41), 1018, ZUHAUSE, 'Active',
                    _t(15, 35, 3), _t(15, 35, 30))
        update_parking_from_sync(j2)
        halte = _halte(vid)
        assert [h.odometer_arrived for h in halte] == [1000, 1018]
        assert halte[1].label == 'home'
        assert halte[1].arrived_at == _t(15, 35, 30)
    finally:
        _schliessen(ctx)


def test_05_parked_abfrage_nimmt_den_positionsstempel_vor_dem_kilometerstand():
    from services.trips_service import update_parking_from_sync
    app, ctx = _app()
    try:
        vid = _wagen()
        _arbeit_offen(vid)
        b = _zeile(vid, _t(15, 38, 27), 1018, ZUHAUSE, 'Parked',
                   _t(15, 35, 33), _t(15, 36, 22))
        update_parking_from_sync(b)
        assert _halte(vid)[-1].arrived_at == _t(15, 36, 22)
    finally:
        _schliessen(ctx)


# ── the rule itself ───────────────────────────────────────────────────

def _sync(ort, pos, speed=0.0, status='Active', ts=_t(15, 35, 41)):
    raw = {'speed_kmh': speed, 'polling_status': status}
    if pos is not None:
        raw['position_changed_at'] = pos.isoformat()
    return SimpleNamespace(timestamp=ts, raw_json=json.dumps(raw), captured_at=None,
                           location_lat=None if ort is None else ort[0],
                           location_lon=None if ort is None else ort[1])


def _vorher(ort=ARBEIT, ab=_t(15, 2, 17)):
    return SimpleNamespace(departed_at=ab, lat=ort[0], lon=ort[1], label='work')


def _gilt(sync, geschlossen=None, ab=_t(15, 2, 17)):
    from services.trips_service import _ankunft_position
    geschlossen = geschlossen or _vorher()
    return _ankunft_position(geschlossen, sync, ab, sync.timestamp)


def test_10_regel_gilt_bei_frischer_position_tempo_null_und_abstand():
    s = _sync(ZUHAUSE, _t(15, 27, 34))
    assert _gilt(s) == _t(15, 27, 34)


def test_11_kein_stempel_kein_tempo_oder_tempo_eins_regel_greift_nicht():
    assert _gilt(_sync(ZUHAUSE, None)) is None
    assert _gilt(_sync(ZUHAUSE, _t(15, 27, 34), speed=None)) is None
    assert _gilt(_sync(ZUHAUSE, _t(15, 27, 34), speed=1.0)) is None
    assert _gilt(_sync(ZUHAUSE, _t(15, 27, 34), speed=48.0)) is None


def test_12_stempel_vor_der_abfahrt_oder_zu_alt_oder_aus_der_zukunft():
    assert _gilt(_sync(ZUHAUSE, _t(4, 42, 56))) is None          # before the drive
    assert _gilt(_sync(ZUHAUSE, _t(15, 2, 17))) is None          # not after it
    assert _gilt(_sync(ZUHAUSE, _t(15, 19, 0))) is None          # 16 min old
    assert _gilt(_sync(ZUHAUSE, _t(15, 35, 0))) == _t(15, 35, 0)  # fresh: fine
    assert _gilt(_sync(ZUHAUSE, _t(15, 40, 0))) is None          # after the poll


def test_13_nahe_am_alten_halt_oder_ohne_bekannten_ursprung():
    assert _gilt(_sync(NAHE_ARBEIT, _t(15, 27, 34))) is None      # about 90 m
    assert _gilt(_sync(VOR_ZUHAUSE, _t(15, 27, 34))) == _t(15, 27, 34)   # 250 m from work
    assert _gilt(_sync(None, _t(15, 27, 34))) is None
    assert _gilt(_sync(ZUHAUSE, _t(15, 27, 34)),
                 geschlossen=SimpleNamespace(departed_at=_t(15, 2, 17),
                                             lat=0.0, lon=0.0, label='unknown')) is None


def test_14_anker_reihenfolge_position_dann_kilometerstand_dann_abfrage():
    from services.trips_service import _ankunft_anker
    v = _vorher()
    odo = _t(15, 25, 48)
    s = _sync(ZUHAUSE, _t(15, 27, 34))
    s.raw_json = json.dumps({'speed_kmh': 0.0, 'polling_status': 'Silent',
                             'position_changed_at': _t(15, 27, 34).isoformat(),
                             'odometer_changed_at': odo.isoformat()})
    assert _ankunft_anker(v, s) == _t(15, 27, 34)            # position first
    s.raw_json = json.dumps({'speed_kmh': 0.0, 'polling_status': 'Silent',
                             'odometer_changed_at': odo.isoformat()})
    assert _ankunft_anker(v, s) == odo                       # then the odometer
    s.raw_json = json.dumps({'speed_kmh': 0.0, 'polling_status': 'Active',
                             'odometer_changed_at': odo.isoformat()})
    assert _ankunft_anker(v, s) == s.timestamp               # 'Active': the poll
