# -*- coding: utf-8 -*-
"""Trips from a source that reports about every ten minutes.

A real afternoon, replayed poll by poll (coordinates shifted, odometer
offset, date changed — the shape of the data is untouched):

  * 15:00 a drive work → home with a frozen position (the car kept
    reporting the work coordinate while the odometer climbed);
  * 16:3x home → a short stop at work → a stop in the city → a second
    stop 2 km further on → home. The position is sometimes fresh,
    sometimes frozen for half an hour while the odometer climbs.

Before 3.0.222 this afternoon became nine pieces ("work → work",
"city → city" …) and the arrival at home was missing. The rules pinned
here:

  * positions while the odometer climbs are waypoints, not stops;
  * a stop needs the odometer standing (a second poll at the same reading);
  * the arrival place is the first fresh position in the stop;
  * a stop shorter than the reporting interval is not a stop: the drive
    stays one trip and names the saved place it passed ("via work");
  * a stop without a fresh position stays an honest "unknown" — the
    coordinate that was frozen since the previous stop never names it;
  * the departure is the last moment the car was seen standing, not the
    first poll that already shows it kilometres away.

Run with:  python3 -m pytest tests/test_fahrt_zehn_minuten_meldungen.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='evzm-'))

from flask import Flask                                              # noqa: E402

TAG = datetime(2026, 3, 2)
ZUHAUSE = (48.111965, 11.719329)
ARBEIT = (48.124822, 11.519411)


def _t(h, m, s=0):
    return TAG.replace(hour=h, minute=m, second=s)


# (odometer, poll time, position, fix time, SoC) — one row per new sync
ROHDATEN = [
    (1507, _t(15, 0, 27), (48.12477, 11.51880), _t(14, 3, 13), 86),
    (1511, _t(15, 10, 31), (48.12477, 11.51880), _t(15, 3, 19), 84),
    (1525, _t(15, 20, 33), (48.12477, 11.51880), _t(15, 3, 19), 81),
    (1529, _t(15, 30, 39), (48.12477, 11.51880), _t(15, 3, 18), 80),
    (1529, _t(15, 40, 45), (48.11199, 11.71938), _t(15, 33, 20), 80),
    (1535, _t(16, 42, 23), (48.11732, 11.65266), _t(16, 42, 18), 78),
    (1535, _t(16, 42, 26), (48.11796, 11.65202), _t(16, 42, 23), 78),
    (1542, _t(16, 52, 27), (48.11896, 11.57026), _t(16, 52, 2), 77),
    (1542, _t(16, 52, 33), (48.11880, 11.56721), _t(16, 52, 27), 77),
    (1546, _t(17, 2, 35), (48.12582, 11.52043), _t(16, 59, 3), 76),
    (1550, _t(17, 12, 44), (48.12582, 11.52043), _t(17, 4, 44), 75),
    (1555, _t(17, 22, 50), (48.12582, 11.52043), _t(17, 4, 44), 74),
    (1555, _t(17, 42, 54), (48.08312, 11.49816), _t(17, 36, 22), 74),
    (1557, _t(17, 52, 54), (48.08312, 11.49816), _t(17, 43, 55), 74),
    (1557, _t(18, 2, 58), (48.08312, 11.49816), _t(17, 43, 54), 74),
    (1560, _t(18, 13, 3), (48.08312, 11.49816), _t(18, 8, 51), 72),
    (1577, _t(18, 23, 9), (48.08312, 11.49816), _t(18, 8, 51), 66),
    (1584, _t(18, 33, 12), (48.08312, 11.49816), _t(18, 8, 51), 65),
    (1584, _t(18, 43, 13), (48.11200, 11.71935), _t(18, 36, 9), 65),
]

# Polls that changed nothing (no new row, the hook gets the latest row and
# the poll time) — as the live install recorded them.
UNVERAENDERT = [_t(16, 32, 17), _t(17, 2, 40), _t(17, 12, 49), _t(17, 32, 52),
                _t(18, 13, 4), _t(18, 23, 11), _t(18, 33, 12) + timedelta(microseconds=700000)]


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


def _nachmittag(bis=None):
    """Replay the afternoon; returns the vehicle id."""
    M = _m()
    from services.trips_service import update_parking_from_sync
    v = M.Vehicle(name='Probewagen', api_brand='homeassistant')
    M.db.session.add(v)
    M.db.session.commit()
    # parked at work since the morning
    M.db.session.add(M.ParkingEvent(
        vehicle_id=v.id, arrived_at=_t(11, 12, 18), last_seen_at=_t(11, 42, 43),
        lat=48.12477, lon=11.51880, label='work', odometer_arrived=1507,
        odometer_departed=1507, soc_arrived=87, soc_departed=87))
    M.db.session.commit()
    ereignisse = [(r[1], 'zeile', r) for r in ROHDATEN]
    ereignisse += [(u, 'gesehen', None) for u in UNVERAENDERT]
    ereignisse.sort(key=lambda e: e[0])
    letzte = None
    for wann, art, r in ereignisse:
        if bis is not None and wann > bis:
            break
        if art == 'zeile':
            odo, ts, ort, fix, soc = r
            letzte = M.VehicleSync(
                vehicle_id=v.id, timestamp=ts, odometer_km=odo, soc_percent=soc,
                location_lat=ort[0], location_lon=ort[1],
                location_last_updated_at=fix,
                raw_json=json.dumps({'source': 'homeassistant'}))
            M.db.session.add(letzte)
            M.db.session.commit()
            update_parking_from_sync(letzte)
        else:
            update_parking_from_sync(letzte, seen_at=wann)
    return v.id


def _halte(vid):
    M = _m()
    return (M.ParkingEvent.query.filter_by(vehicle_id=vid)
            .order_by(M.ParkingEvent.arrived_at.asc()).all())


def _fahrten(vid):
    from services.trips_service import _get_trips_uncached
    return sorted(_get_trips_uncached(vehicle_id=vid),
                  key=lambda tr: tr['from'].get('departed_at') or '')


def test_01_nachmittag_ergibt_vier_fahrten_statt_neun_stuecke():
    """🔑 Work → home, home → city via work, city → unknown (2 km),
    unknown → home. Odometer, times and places as the data allow."""
    app, ctx = _app()
    try:
        vid = _nachmittag()
        f = _fahrten(vid)
        kurz = [(tr['from']['label'], tr['to']['label'], tr['km']) for tr in f]
        assert kurz == [('work', 'home', 22), ('home', 'other', 26),
                        ('other', 'unknown', 2), ('unknown', 'home', 27)], kurz
        assert [tr.get('via') for tr in f] == [None, [{'label': 'work', 'name': None}],
                                               None, None]
    finally:
        ctx.pop()


def test_02_abfahrt_ist_der_letzte_stand_nicht_die_erste_fahrt_meldung():
    """The first poll after leaving home already shows the car 6 km away
    with a fresh fix. The drive starts at the last poll that still saw the
    car standing at home (an unchanged poll), and the stop ends there."""
    app, ctx = _app()
    try:
        vid = _nachmittag()
        h = _halte(vid)
        zuhause = h[1]
        assert zuhause.label == 'home'
        assert zuhause.arrived_at == _t(15, 30, 39)
        assert zuhause.departed_at == _t(16, 32, 17)
        f = _fahrten(vid)
        assert f[1]['from']['departed_at'] == _t(16, 32, 17).isoformat()
        assert f[1]['to']['arrived_at'] == _t(17, 22, 50).isoformat()
        # measured, not estimated: 80 % at home (unchanged until departure)
        # → 74 % in the city
        assert f[1]['soc_used'] == 6 and not f[1]['soc_estimated']
    finally:
        ctx.pop()


def test_03_halt_erst_wenn_der_kilometerstand_steht():
    """The poll at work (one poll, the next one 4 km further) is no stop;
    the city stop opens with the first poll at its odometer and takes its
    place from the first fresh fix there; the frozen work coordinate never
    names it."""
    app, ctx = _app()
    try:
        vid = _nachmittag()
        h = _halte(vid)
        assert [(p.label, p.odometer_arrived) for p in h] == [
            ('work', 1507), ('home', 1529), ('other', 1555),
            ('unknown', 1557), ('home', 1584)]
        stadt = h[2]
        assert stadt.arrived_at == _t(17, 22, 50)
        assert (round(stadt.lat, 5), round(stadt.lon, 5)) == (48.08312, 11.49816)
        assert stadt.departed_at == _t(17, 42, 54)
        assert not any(p.label == 'work' and p.arrived_at > _t(12, 0) for p in h)
    finally:
        ctx.pop()


def test_04_zweiter_halt_ohne_frische_position_bleibt_unbekannt():
    """555 → 557: two polls ten minutes apart at the same odometer make a
    stop. Its only coordinate is the one frozen since the city stop — it
    stays unknown instead of being called the city spot again."""
    app, ctx = _app()
    try:
        vid = _nachmittag()
        h = _halte(vid)
        zweiter = h[3]
        assert zweiter.label == 'unknown'
        assert zweiter.arrived_at == _t(17, 52, 54)
        assert zweiter.departed_at == _t(18, 2, 58)
    finally:
        ctx.pop()


def test_05_ankunft_zuhause_mit_der_ersten_frischen_position():
    """The drive home ends when the odometer stands (18:33); the first fresh
    fix after that (18:36, polled 18:43) names the stop home."""
    app, ctx = _app()
    try:
        vid = _nachmittag()
        h = _halte(vid)
        assert h[-1].label == 'home'
        assert h[-1].arrived_at == _t(18, 33, 12)
        assert h[-1].departed_at is None
    finally:
        ctx.pop()


def test_06_unterwegs_kein_zehntel_stueck():
    """Mid-drive (after the 18:23 poll) there is still exactly one open stop
    and no closed stop after the city: positions on the way are waypoints."""
    app, ctx = _app()
    try:
        vid = _nachmittag(bis=_t(18, 23, 12))
        h = _halte(vid)
        offen = [p for p in h if p.departed_at is None]
        assert len(offen) == 1
        assert len([p for p in h if p.arrived_at >= _t(16, 0)]) == 3
    finally:
        ctx.pop()


def test_07_via_nur_fuer_gespeicherte_orte_nicht_fuer_strassen():
    """The fresh positions on the way out of town (streets) are not named;
    only the saved place passed is. Start and end are never "via"."""
    app, ctx = _app()
    try:
        vid = _nachmittag()
        f = _fahrten(vid)
        for tr in f:
            for v in tr.get('via') or []:
                assert v['label'] in ('home', 'work', 'favorite')
                assert v['label'] != tr['from']['label']
                assert v['label'] != tr['to']['label']
    finally:
        ctx.pop()


def test_08_fahrtenbuch_zeigt_ueber_arbeit(fresh_app_modules):
    """The trip log page prints the saved place passed under the
    destination, in the page language."""
    d = tempfile.mkdtemp(prefix='evzm-seite-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'zm-test')
    from app import create_app
    app = create_app()
    with app.app_context():
        from models.database import db, Vehicle, VehicleSync, ParkingEvent, AppConfig
        for k, v in (('home_lat', ZUHAUSE[0]), ('home_lon', ZUHAUSE[1]),
                     ('work_lat', ARBEIT[0]), ('work_lon', ARBEIT[1])):
            AppConfig.set(k, str(v))
        AppConfig.set('app_language', 'de')
        veh = Vehicle(name='Probewagen', api_brand='homeassistant', is_archived=False)
        db.session.add(veh)
        db.session.commit()
        db.session.add(ParkingEvent(
            vehicle_id=veh.id, arrived_at=_t(8, 0), last_seen_at=_t(10, 0),
            departed_at=_t(10, 0), lat=ZUHAUSE[0], lon=ZUHAUSE[1], label='home',
            odometer_arrived=100, odometer_departed=100, soc_arrived=80, soc_departed=80))
        db.session.add(ParkingEvent(
            vehicle_id=veh.id, arrived_at=_t(10, 40), last_seen_at=_t(11, 0),
            lat=48.08312, lon=11.49816, label='other', address='Lake Road',
            odometer_arrived=126, odometer_departed=126, soc_arrived=74, soc_departed=74))
        db.session.add(VehicleSync(
            vehicle_id=veh.id, timestamp=_t(10, 20), odometer_km=117, soc_percent=76,
            location_lat=48.12582, location_lon=11.52043,
            location_last_updated_at=_t(10, 17)))
        db.session.commit()
        vid = veh.id
    c = app.test_client()
    with c.session_transaction() as s:
        s['vehicle_filter'] = vid
    html = c.get('/trips').get_data(as_text=True)
    assert 'trip-via' in html
    assert 'über Arbeit' in html
