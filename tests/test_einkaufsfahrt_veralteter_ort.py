# -*- coding: utf-8 -*-
"""A short shopping trip must not vanish, and the stop at home gets its place.

A real afternoon of a Home Assistant XPENG, replayed poll by poll (places
invented, times and odometer readings as measured on 10.12.2026):

  * 15:35 the car arrives home from work; a poll every ten minutes;
  * 16:05 the odometer steps 713 → 714, 16:10 → 715 (a 2 km drive to the
    shop, status 'Active' for five minutes) — but the polls saw 'Silent' and
    speed 0.0, and each step alone looked like the parked car's odometer
    catching up by one;
  * 16:35 the position finally changes to the shop (the integration serves
    the old coordinate for 25 min after parking) — the odometer reads 715 as
    it did at 16:15, which the old guard took for a cache echo;
  * 16:45 the poll catches the drive home (status 'Active', odometer changed
    20 s before), 16:48 the car stands at 718; the position entity still
    holds the shop for hours (its own change stamp is 16:35).

What the rules pinned here say:

  * catch-up steps are ONE step from the arrival reading, never a staircase;
  * a stop that opened while the car was driving moves along instead of
    becoming a stop of its own (status word 'Active' counts as driving);
  * the position's own change stamp (``position_changed_at``) says how old
    the coordinate is — the data time of the car never does;
  * a stop without a trustworthy place stays an honest 'unknown' until the
    first position that changed after the car stood still — then it is named.

Run with:  python3 -m pytest tests/test_einkaufsfahrt_veralteter_ort.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='evek-'))

from flask import Flask                                              # noqa: E402

TAG = datetime(2026, 12, 10)
ZUHAUSE = (48.200000, 11.700000)
ARBEIT = (48.100000, 11.500000)
LADEN = (48.215000, 11.696000)       # ~1.7 km from home


def _t(h, m, s=0):
    return TAG.replace(hour=h, minute=m, second=s)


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


def _iso(dt):
    return dt.astimezone().isoformat() if dt is not None else None


# (poll, odometer, SoC, position, position changed, data time, odometer
#  changed, status) — one row per new sync, as the integration delivered it
ZEILEN = [
    (_t(15, 8, 22), 690, 76, ARBEIT, _t(6, 40), _t(15, 5, 23), _t(6, 33, 40), 'Parked'),
    (_t(15, 18, 23), 702, 73, ARBEIT, _t(6, 40), _t(15, 5, 22), _t(15, 15, 31), 'Silent'),
    (_t(15, 28, 25), 710, 71, ARBEIT, _t(6, 40), _t(15, 5, 22), _t(15, 25, 32), 'Silent'),
    (_t(15, 38, 27), 713, 71, ZUHAUSE, _t(15, 36, 22), _t(15, 36, 32), _t(15, 35, 33), 'Parked'),
    # the +1 steps of the drive to the shop, polled while 'Silent'
    (_t(16, 5, 50), 714, 70, ZUHAUSE, _t(15, 36, 22), _t(16, 5, 23), _t(16, 5, 36), 'Silent'),
    (_t(16, 15, 51), 715, 70, ZUHAUSE, _t(15, 36, 22), _t(16, 5, 23), _t(16, 10, 36), 'Silent'),
    # the position changes to the shop 25 min after the car stood still
    (_t(16, 35, 56), 715, 70, LADEN, _t(16, 35, 29), _t(16, 35, 48), _t(16, 10, 36), 'Escalated'),
    # the drive home: polled while 'Active', odometer changed 20 s before
    (_t(16, 45, 58), 717, 69, LADEN, _t(16, 35, 29), _t(16, 42, 28), _t(16, 45, 38), 'Active'),
    # standing at home (718); the position entity still holds the shop
    (_t(16, 56, 4), 718, 69, LADEN, _t(16, 35, 29), _t(16, 48, 29), _t(16, 47, 54), 'Silent'),
]

# polls that changed nothing (no new row): the hook gets the latest row + time
UNVERAENDERT = [_t(15, 48, 28), _t(15, 58, 30), _t(16, 25, 54), _t(17, 6, 5), _t(19, 6, 33)]

# later: the position entity finally moves to home while the car stands
SPAETER = (_t(19, 36, 40), 718, 69, ZUHAUSE, _t(19, 30, 12), _t(19, 30, 20), _t(16, 47, 54), 'Parked')


def _zeile(vid, z):
    M = _m()
    wann, odo, soc, ort, pos_gew, daten, odo_gew, status = z
    raw = {'source': 'homeassistant', 'speed_kmh': 0.0, 'polling_status': status,
           'odometer_changed_at': _iso(odo_gew), 'position_changed_at': _iso(pos_gew)}
    s = M.VehicleSync(vehicle_id=vid, timestamp=wann, odometer_km=odo,
                      soc_percent=soc, location_lat=ort[0], location_lon=ort[1],
                      location_last_updated_at=daten, raw_json=json.dumps(raw))
    M.db.session.add(s)
    M.db.session.commit()
    return s


def _tag(bis=None, mit_spaeter=False):
    """Replay the afternoon; returns the vehicle id."""
    M = _m()
    from services.trips_service import update_parking_from_sync
    v = M.Vehicle(name='Probewagen', api_brand='homeassistant')
    M.db.session.add(v)
    M.db.session.commit()
    M.db.session.add(M.ParkingEvent(
        vehicle_id=v.id, arrived_at=_t(6, 40, 15), last_seen_at=_t(15, 8, 22),
        lat=ARBEIT[0], lon=ARBEIT[1], label='work', odometer_arrived=690,
        odometer_departed=690, soc_arrived=77, soc_departed=77))
    M.db.session.commit()
    ereignisse = [(z[0], 'zeile', z) for z in ZEILEN]
    ereignisse += [(u, 'gesehen', None) for u in UNVERAENDERT]
    if mit_spaeter:
        ereignisse.append((SPAETER[0], 'zeile', SPAETER))
    ereignisse.sort(key=lambda e: e[0])
    letzte = None
    for wann, art, z in ereignisse:
        if bis is not None and wann > bis:
            break
        if art == 'zeile':
            letzte = _zeile(v.id, z)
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


def test_01_fahrt_zum_laden_geht_nicht_im_halt_zuhause_unter():
    """🔑 713 → 714 → 715 over two polls is a drive, not two odometer ticks:
    the stop at home ends at the first step, the shop is a stop of its own."""
    app, ctx = _app()
    try:
        vid = _tag()
        h = _halte(vid)
        zuhause = [p for p in h if p.label == 'home'][0]
        assert zuhause.odometer_arrived == 713
        assert zuhause.departed_at is not None
        assert _t(16, 5, 0) <= zuhause.departed_at <= _t(16, 10, 0), zuhause.departed_at
        assert zuhause.odometer_departed in (713, 714)
    finally:
        ctx.pop()


def test_02_halt_laden_mit_dem_neuen_ort_trotz_gleichem_kilometerstand():
    """Two polls at 715 (16:15 and 16:35), the position changes in between:
    the stop at the shop is kept, with the shop's place, 16:15 – ~16:40."""
    app, ctx = _app()
    try:
        vid = _tag()
        h = _halte(vid)
        laden = [p for p in h if p.label == 'other'][0]
        assert (round(laden.lat, 4), round(laden.lon, 4)) == LADEN
        assert laden.odometer_arrived == 715
        # v3.0.238: the poll at 16:15:51 showed the car parked; the stop began
        # when the odometer reached 715 (16:10:36), not at the poll
        assert laden.arrived_at == _t(16, 10, 36)
        assert _t(16, 35, 56) <= laden.departed_at <= _t(16, 45, 38), laden.departed_at
    finally:
        ctx.pop()


def test_03_stehender_halt_zuhause_bekommt_keinen_alten_ort_und_wird_nicht_zu_frueh_eroeffnet():
    """The poll at 16:45 sees the car still driving (status Active, odometer
    changed 20 s before): no stop opens there. The stop begins at the poll that
    sees the odometer standing (16:56), without a place — the shop coordinate that the
    entity still holds never names it."""
    app, ctx = _app()
    try:
        vid = _tag()
        h = _halte(vid)
        letzter = h[-1]
        assert letzter.departed_at is None
        assert letzter.label == 'unknown' and (letzter.lat, letzter.lon) == (0.0, 0.0)
        assert letzter.odometer_arrived == 718
        assert letzter.arrived_at == _t(16, 56, 4)
        # exactly one stop per place: work, home, shop, home
        assert [p.label for p in h] == ['work', 'home', 'other', 'unknown']
    finally:
        ctx.pop()


def test_04_zwei_fahrten_mit_den_gemessenen_strecken():
    app, ctx = _app()
    try:
        vid = _tag()
        f = _fahrten(vid)
        kurz = [(tr['from']['label'], tr['to']['label'], tr['km']) for tr in f]
        assert kurz == [('work', 'home', 23), ('home', 'other', 2),
                        ('other', 'unknown', 3)], kurz
    finally:
        ctx.pop()


def test_05_der_halt_zuhause_wird_benannt_sobald_der_ort_sich_aendert():
    """The first position change after the car stood still names the stop —
    with the saved place, and it never stays on the 0/0 sentinel."""
    app, ctx = _app()
    try:
        vid = _tag(mit_spaeter=True)
        h = _halte(vid)
        assert [p.label for p in h] == ['work', 'home', 'other', 'home']
        assert (round(h[-1].lat, 4), round(h[-1].lon, 4)) == ZUHAUSE
        assert h[-1].arrived_at == _t(16, 56, 4)
        assert h[-1].departed_at is None
        assert not [p for p in h if p.lat == 0.0 and p.lon == 0.0]
    finally:
        ctx.pop()


def test_06_heilung_aus_den_rohdaten_nennt_den_halt_nach_dem_positionsstempel():
    """The healing pass gives the same answer when the proof only arrives
    later: a sync of the stay whose position changed after the car stood."""
    app, ctx = _app()
    try:
        vid = _tag()
        M = _m()
        from services.trips_service import heal_unknown_stops
        # the position change arrives as a row the live hook did not see
        _zeile(vid, SPAETER)
        res = heal_unknown_stops(vehicle_id=vid, now=_t(20, 0))
        assert res['healed'] == 1, res
        letzter = _halte(vid)[-1]
        assert letzter.label == 'home'
        assert (round(letzter.lat, 4), round(letzter.lon, 4)) == ZUHAUSE
    finally:
        ctx.pop()


def test_07_ein_einzelner_tick_bleibt_ein_tick():
    """The rule the staircase fix keeps: ONE +1 step on a parked car (status
    Parked, nothing else changed) is no drive."""
    app, ctx = _app()
    try:
        M = _m()
        from services.trips_service import update_parking_from_sync
        v = M.Vehicle(name='Probewagen', api_brand='homeassistant')
        M.db.session.add(v)
        M.db.session.commit()
        M.db.session.add(M.ParkingEvent(
            vehicle_id=v.id, arrived_at=_t(15, 35), last_seen_at=_t(15, 38),
            lat=ZUHAUSE[0], lon=ZUHAUSE[1], label='home', odometer_arrived=713,
            odometer_departed=713, soc_arrived=71, soc_departed=71))
        M.db.session.commit()
        z = (_t(15, 48, 10), 714, 71, ZUHAUSE, _t(15, 36, 22), _t(15, 36, 32),
             _t(15, 47, 50), 'Parked')
        update_parking_from_sync(_zeile(v.id, z))
        h = _halte(v.id)
        assert len(h) == 1 and h[0].departed_at is None and h[0].odometer_departed == 714
    finally:
        ctx.pop()
