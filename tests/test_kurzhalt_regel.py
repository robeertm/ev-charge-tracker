# -*- coding: utf-8 -*-
"""Short stops and doubled stops (3.0.229).

Two real cases from a source with live data while driving (Home Assistant,
about one poll every ten minutes), replayed poll by poll. Coordinates are
moved and mirrored, the odometer is offset by 1000, the date changed — the
shape of the data is untouched.

* Morning: home → work, 17 km. One poll caught the car at 71.8 km/h (a
  fresh position mid-drive), the next poll failed (timeout), so the poll
  after came 20.5 min later. It became two drives with a "stop" of 5 s.
* Afternoon: work → stop A → stop B (66 m away, a 2 km loop) → a saved
  place → home. At A and at home the integer odometer stepped up by one
  minutes after parking while the car reported 'Silent'/'Parked'. Read as
  movement, A shrank to 50 s and home became two stops. Three polls after A
  failed, so A also ended 35 min early.

The rules pinned here, for every brand:

* a poll that shows the car moving is never where it stopped, even when
  one poll in between fails;
* an odometer step of 1 km on a parked car is no drive;
* two stops in a row at the same place with at most 1 km between them are
  one stop;
* a stop shorter than 3 minutes melts into the drive unless something
  proves it (parked status, charging, a charge record) — for sources that
  report the car while it drives; a parked-only source proves a stop by
  reporting it;
* a real 5-minute stop, a charging stop and stops of cars whose
  manufacturer reports trips stay;
* the stored log is healed with the same rules, and healing twice changes
  nothing.

Run with:  python3 -m pytest tests/test_kurzhalt_regel.py
"""
import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='evkh-'))

from flask import Flask                                              # noqa: E402

T1 = datetime(2026, 3, 10)
T2 = T1 + timedelta(days=1)
BASE = (48.20000, 11.40000)


def _p(dlat, dlon):
    # mirrored longitude: shape kept, place not
    return (round(BASE[0] + dlat, 6), round(BASE[1] - dlon, 6))


A = _p(0, 0)
B = _p(0.00049, 0.00054)          # 66 m from A
P1 = _p(0.04535, -0.12183)        # mid-drive positions
P2 = _p(0.00637, -0.00429)
FAV = _p(0.00838, 0.03366)        # saved place
ZUHAUSE = _p(-0.00735, -0.00123)
X = _p(0.00096, -0.07106)         # mid-drive, 71.8 km/h
ARBEIT = _p(0.00558, -0.20156)
ARBEIT_SAEULE = _p(0.00561, -0.20149)


def _t(day, h, m, s=0):
    return day.replace(hour=h, minute=m, second=s)


# (time, odometer, position, fix time, SoC, speed, status, odometer changed at)
ROHDATEN = [
    (_t(T1, 15, 0, 42), 1601, ARBEIT_SAEULE, _t(T1, 14, 7, 51), 58, 0.0, 'Escalated', _t(T1, 6, 35, 41)),
    (_t(T1, 15, 10, 43), 1610, P1, _t(T1, 15, 10, 29), 56, 89.2, 'Active', _t(T1, 15, 10, 12)),
    (_t(T1, 15, 20, 48), 1621, P2, _t(T1, 15, 20, 29), 53, 52.1, 'Active', _t(T1, 15, 19, 20)),
    (_t(T1, 15, 30, 49), 1623, A, _t(T1, 15, 29, 58), 52, 0.0, 'Silent', _t(T1, 15, 23, 58)),
    (_t(T1, 15, 40, 50), 1624, A, _t(T1, 15, 39, 54), 52, 0.0, 'Silent', _t(T1, 15, 32, 45)),
    # 15:50, 16:00, 16:10: polls failed
    (_t(T1, 16, 20, 56), 1626, B, _t(T1, 16, 20, 29), 51, 0.0, 'Active', _t(T1, 16, 19, 55)),
    (_t(T1, 16, 30, 59), 1626, B, _t(T1, 16, 25, 57), 51, 0.0, 'Active', _t(T1, 16, 19, 55)),
    (_t(T1, 16, 41, 5), 1628, B, _t(T1, 16, 25, 57), 50, 0.0, 'Silent', _t(T1, 16, 37, 56)),
    (_t(T1, 17, 1, 10), 1628, FAV, _t(T1, 16, 56, 52), 50, 0.0, 'Parked', _t(T1, 16, 37, 56)),
    (_t(T1, 17, 11, 13), 1632, FAV, _t(T1, 17, 3, 14), 49, 0.0, 'Silent', _t(T1, 17, 2, 58)),
    (_t(T1, 17, 31, 23), 1633, FAV, _t(T1, 17, 26, 19), 49, 0.0, 'Parked', _t(T1, 17, 24, 55)),
    (_t(T1, 21, 12, 13), 1633, FAV, _t(T1, 20, 29, 47), 49, 0.0, 'Escalated', _t(T1, 17, 24, 55)),
    (_t(T2, 6, 1, 0), 1633, ZUHAUSE, _t(T2, 5, 32, 55), 49, 0.0, 'Silent', _t(T1, 17, 24, 55)),
    (_t(T2, 6, 21, 15), 1639, X, _t(T2, 6, 21, 8), 47, 71.8, 'Active', _t(T2, 6, 20, 33)),
    # 06:31: poll failed (timeout)
    (_t(T2, 6, 41, 45), 1650, ARBEIT, _t(T2, 6, 39, 39), 44, 2.5, 'Active', _t(T2, 6, 37, 20)),
]

# Polls that changed nothing (no new row; the hook gets the latest row and
# the poll time), including the forced refresh seconds after each move.
UNVERAENDERT = [
    _t(T1, 15, 10, 50), _t(T1, 15, 20, 55), _t(T1, 15, 30, 55), _t(T1, 15, 40, 56),
    _t(T1, 16, 21, 2), _t(T1, 17, 1, 16), _t(T1, 17, 11, 19), _t(T1, 17, 21, 21),
    _t(T1, 17, 41, 30), _t(T2, 6, 11, 7), _t(T2, 6, 21, 20), _t(T2, 6, 41, 51),
    _t(T2, 6, 51, 50),
]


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
    M.AppConfig.set('favorite_locations', json.dumps(
        [{'name': 'Favorit 1', 'lat': FAV[0], 'lon': FAV[1]}]))
    return app, ctx


def _wagen(brand='homeassistant'):
    M = _m()
    v = M.Vehicle(name='Probewagen', api_brand=brand)
    M.db.session.add(v)
    M.db.session.commit()
    return v.id


def _zeile(vid, ts, odo, ort, fix, soc, speed=None, status=None, changed=None,
           charging=False):
    M = _m()
    raw = {'source': 'homeassistant'}
    if speed is not None:
        raw['speed_kmh'] = speed
    if status:
        raw['polling_status'] = status
    if changed is not None:
        raw['odometer_changed_at'] = changed.isoformat()
    s = M.VehicleSync(vehicle_id=vid, timestamp=ts, odometer_km=odo,
                      soc_percent=soc, is_charging=charging,
                      location_lat=ort[0] if ort else None,
                      location_lon=ort[1] if ort else None,
                      location_last_updated_at=fix, raw_json=json.dumps(raw))
    M.db.session.add(s)
    M.db.session.commit()
    return s


def _arbeit_seit_morgen(vid):
    M = _m()
    M.db.session.add(M.ParkingEvent(
        vehicle_id=vid, arrived_at=_t(T1, 6, 40), last_seen_at=_t(T1, 14, 50, 41),
        lat=ARBEIT_SAEULE[0], lon=ARBEIT_SAEULE[1], label='work',
        odometer_arrived=1601, odometer_departed=1601, soc_arrived=59,
        soc_departed=59))
    M.db.session.commit()


def _abspielen(vid, rohdaten=ROHDATEN, unveraendert=UNVERAENDERT, heilen=False):
    """Replay polls through the live hook (optionally with the per-sync
    consolidation app.py runs after it)."""
    from services.trips_service import update_parking_from_sync, consolidate_stops
    ereignisse = [(r[0], 'zeile', r) for r in rohdaten]
    ereignisse += [(u, 'gesehen', None) for u in unveraendert]
    ereignisse.sort(key=lambda e: e[0])
    letzte = None
    for wann, art, r in ereignisse:
        if art == 'zeile':
            letzte = _zeile(vid, *r[:5], speed=r[5], status=r[6], changed=r[7])
            update_parking_from_sync(letzte)
        elif letzte is not None:
            update_parking_from_sync(letzte, seen_at=wann)
        else:
            continue
        if heilen:
            consolidate_stops(vehicle_id=vid, days=2, now=wann)


def _halte(vid):
    M = _m()
    return (M.ParkingEvent.query.filter_by(vehicle_id=vid)
            .order_by(M.ParkingEvent.arrived_at.asc()).all())


def _fahrten(vid, seit):
    from services.trips_service import _get_trips_uncached
    out = []
    for t in _get_trips_uncached(None, seit, vid):
        f, to = t.get('from') or {}, t.get('to') or {}
        out.append((f.get('departed_at'), to.get('arrived_at'), f.get('label'),
                    to.get('label'), t.get('km')))
    return sorted(out, key=lambda x: str(x[0]))


def _iso(dt):
    return dt.isoformat()


def _schliessen(ctx):
    M = _m()
    M.db.session.remove()
    ctx.pop()


# ── the two real cases, live ───────────────────────────────────────────

def test_01_morgen_eine_fahrt_trotz_fahrt_meldung_und_ausfall():
    app, ctx = _app()
    try:
        vid = _wagen()
        _arbeit_seit_morgen(vid)
        _abspielen(vid)
        fahrten = [f for f in _fahrten(vid, _t(T1, 0, 0)) if f[0] and f[0] >= _iso(_t(T2, 0, 0))]
        assert len(fahrten) == 1, fahrten
        ab, an, von, nach, km = fahrten[0]
        assert (von, nach, km) == ('home', 'work', 17)
        assert ab == _iso(_t(T2, 6, 11, 7))
        assert an == _iso(_t(T2, 6, 41, 45))
        # no stop at the position the car passed at 71.8 km/h
        assert not [h for h in _halte(vid) if h.odometer_arrived == 1639]
    finally:
        _schliessen(ctx)


def test_02_nachmittag_kein_50_sekunden_halt_kein_doppelter_halt():
    app, ctx = _app()
    try:
        vid = _wagen()
        _arbeit_seit_morgen(vid)
        _abspielen(vid)
        halte = [h for h in _halte(vid) if h.arrived_at >= _t(T1, 7, 0)]
        kurz = [h for h in halte if h.departed_at is not None
                and (h.departed_at - h.arrived_at).total_seconds() < 180]
        assert not kurz, [(h.id, h.arrived_at, h.departed_at) for h in kurz]
        a = halte[0]
        assert a.arrived_at == _t(T1, 15, 30, 49)
        # three failed polls: departure dated back from the odometer change
        # (16:19:55 minus 2 km at 20 km/h), not the last poll at 15:40
        assert a.departed_at == _t(T1, 16, 13, 55)
        zuhause = [h for h in halte if h.label == 'home']
        assert len(zuhause) == 1, [(h.id, h.arrived_at, h.odometer_arrived) for h in zuhause]
        # v3.0.238: the poll at 17:11:13 showed the car parked; it arrived when
        # the odometer reached 1632 (17:02:58, measured arrival ~17:03)
        assert zuhause[0].arrived_at == _t(T1, 17, 2, 58)
        assert zuhause[0].odometer_departed == 1633
        fahrten = [f for f in _fahrten(vid, _t(T1, 0, 0)) if f[0] and f[0] < _iso(_t(T2, 0, 0))]
        assert [(f[2], f[3]) for f in fahrten] == [
            ('work', 'other'), ('other', 'other'), ('other', 'favorite'),
            ('favorite', 'home')], fahrten
        assert [f[4] for f in fahrten] == [22, 2, 2, 4]
    finally:
        _schliessen(ctx)


def test_03_mit_heilung_nach_jedem_sync_gleiches_ergebnis():
    app, ctx = _app()
    try:
        vid = _wagen()
        _arbeit_seit_morgen(vid)
        _abspielen(vid, heilen=True)
        fahrten = [f for f in _fahrten(vid, _t(T1, 0, 0)) if f[0]]
        assert [(f[2], f[3], f[4]) for f in fahrten] == [
            ('work', 'other', 22), ('other', 'other', 2), ('other', 'favorite', 2),
            ('favorite', 'home', 4), ('home', 'work', 17)], fahrten
    finally:
        _schliessen(ctx)


# ── the stored log as it was written, healed ─────────────────────────────

def _bestand(vid):
    """The parking events exactly as the old logic stored them (plus the
    raw syncs). Stop 705 had been moved to the home pin by hand."""
    M = _m()
    for r in ROHDATEN:
        _zeile(vid, *r[:5], speed=r[5], status=r[6], changed=r[7])
    zeilen = [
        (704, _t(T1, 6, 40), _t(T1, 15, 0), _t(T1, 14, 50, 41), ARBEIT_SAEULE, 'work', None, 1601, 1601),
        (705, _t(T1, 15, 40), _t(T1, 15, 40, 50), _t(T1, 15, 40, 50), ZUHAUSE, 'home', None, 1624, 1624),
        (706, _t(T1, 16, 20, 56), _t(T1, 16, 30, 59), _t(T1, 16, 30, 59), B, 'other', None, 1626, 1626),
        (707, _t(T1, 16, 41), _t(T1, 17, 1), _t(T1, 17, 1, 10), FAV, 'favorite', 'Favorit 1', 1628, 1628),
        (708, _t(T1, 17, 11), _t(T1, 17, 21), _t(T1, 17, 21, 21), ZUHAUSE, 'home', None, 1632, 1632),
        (709, _t(T1, 17, 31), _t(T2, 6, 11, 7), _t(T2, 6, 11, 7), ZUHAUSE, 'home', None, 1633, 1633),
        (710, _t(T2, 6, 21, 15), _t(T2, 6, 21, 20), _t(T2, 6, 21, 20), X, 'other', None, 1639, 1639),
        (711, _t(T2, 6, 41, 45), None, _t(T2, 7, 4, 56), ARBEIT, 'work', None, 1650, 1650),
    ]
    for pid, an, ab, gesehen, ort, label, fav, o1, o2 in zeilen:
        M.db.session.add(M.ParkingEvent(
            id=pid, vehicle_id=vid, arrived_at=an, departed_at=ab,
            last_seen_at=gesehen, lat=ort[0], lon=ort[1], label=label,
            favorite_name=fav, odometer_arrived=o1, odometer_departed=o2,
            soc_arrived=50, soc_departed=50))
    M.db.session.commit()


def test_04_bestand_heilen_beide_faelle():
    app, ctx = _app()
    try:
        from services.trips_service import consolidate_stops
        vid = _wagen()
        _bestand(vid)
        vorher = _fahrten(vid, _t(T1, 0, 0))
        assert len(vorher) == 7          # the broken log: 7 drives
        out = consolidate_stops(now=_t(T2, 7, 10))
        assert (out['melted'], out['merged'], out['backdated']) == (1, 1, 1), out
        ids = [h.id for h in _halte(vid)]
        assert 709 not in ids and 710 not in ids
        M = _m()
        h705 = M.db.session.get(M.ParkingEvent, 705)
        assert h705.arrived_at == _t(T1, 15, 30, 49)
        assert h705.departed_at == _t(T1, 16, 13, 55)
        h708 = M.db.session.get(M.ParkingEvent, 708)
        assert h708.departed_at == _t(T2, 6, 11, 7) and h708.odometer_departed == 1633
        nachher = _fahrten(vid, _t(T1, 0, 0))
        assert [(f[2], f[3], f[4]) for f in nachher] == [
            ('work', 'home', 23), ('home', 'other', 2), ('other', 'favorite', 2),
            ('favorite', 'home', 4), ('home', 'work', 17)], nachher
        morgen = nachher[-1]
        assert morgen[0] == _iso(_t(T2, 6, 11, 7)) and morgen[1] == _iso(_t(T2, 6, 41, 45))
    finally:
        _schliessen(ctx)


def test_05_bestand_heilen_ist_idempotent():
    app, ctx = _app()
    try:
        from services.trips_service import consolidate_stops
        vid = _wagen()
        _bestand(vid)
        consolidate_stops(now=_t(T2, 7, 10))
        stand = [(h.id, h.arrived_at, h.departed_at, h.odometer_departed) for h in _halte(vid)]
        out = consolidate_stops(now=_t(T2, 7, 10))
        assert (out['melted'], out['merged'], out['backdated'], out['departures']) == (0, 0, 0, 0)
        assert stand == [(h.id, h.arrived_at, h.departed_at, h.odometer_departed) for h in _halte(vid)]
    finally:
        _schliessen(ctx)


# ── stops that must stay ─────────────────────────────────────────────────

def _strecke(vid, halt_status, halt_dauer_min, *, charging=False, folge_min=10):
    """home → C (stop) → work, polled with a live-speed source. Returns C's
    position. The car drives at 60 km/h at one poll so the source counts as
    one that reports while driving."""
    C = _p(0.02, -0.05)
    rows = [
        (_t(T1, 9, 0), 1000, ZUHAUSE, _t(T1, 8, 58), 80, 0.0, 'Parked', None),
        (_t(T1, 9, 10), 1004, P2, _t(T1, 9, 9, 55), 79, 60.0, 'Active', None),
        (_t(T1, 9, 20), 1008, C, _t(T1, 9, 19, 50), 78, 0.0, halt_status, None),
    ]
    unv = [_t(T1, 9, 0, 30), _t(T1, 9, 20, 6)]
    if halt_dauer_min:
        unv.append(_t(T1, 9, 20) + timedelta(minutes=halt_dauer_min))
    weiter = _t(T1, 9, 20) + timedelta(minutes=halt_dauer_min + folge_min)
    rows.append((weiter, 1015, ARBEIT, weiter - timedelta(seconds=20), 76, 3.0, 'Active', None))
    M = _m()
    M.db.session.add(M.ParkingEvent(
        vehicle_id=vid, arrived_at=_t(T1, 7, 0), last_seen_at=_t(T1, 8, 50),
        lat=ZUHAUSE[0], lon=ZUHAUSE[1], label='home', odometer_arrived=1000,
        odometer_departed=1000, soc_arrived=80, soc_departed=80))
    M.db.session.commit()
    _abspielen(vid, rohdaten=rows, unveraendert=unv, heilen=True)
    if charging:
        _zeile(vid, _t(T1, 9, 20, 30), 1008, C, _t(T1, 9, 20, 25), 78,
               speed=0.0, status=halt_status, charging=True)
    return C


def test_06_echter_kurzer_halt_von_5_minuten_bleibt():
    app, ctx = _app()
    try:
        from services.trips_service import consolidate_stops
        vid = _wagen()
        _strecke(vid, 'Active', 5)
        consolidate_stops(now=_t(T1, 10, 0))
        halte = [h for h in _halte(vid) if h.odometer_arrived == 1008]
        assert len(halte) == 1
        assert (halte[0].departed_at - halte[0].arrived_at).total_seconds() >= 5 * 60
        assert len(_fahrten(vid, _t(T1, 0, 0))) == 2
    finally:
        _schliessen(ctx)


def test_07_ampel_halt_wird_eingeschmolzen():
    """Speed 0 while 'Active' at one poll, the next poll fails: the stop of a
    few seconds is a traffic light and melts into one drive."""
    app, ctx = _app()
    try:
        from services.trips_service import consolidate_stops
        vid = _wagen()
        _strecke(vid, 'Active', 0, folge_min=25)
        consolidate_stops(now=_t(T1, 10, 0))
        assert not [h for h in _halte(vid) if h.odometer_arrived == 1008]
        fahrten = _fahrten(vid, _t(T1, 0, 0))
        assert [(f[2], f[3], f[4]) for f in fahrten] == [('home', 'work', 15)]
    finally:
        _schliessen(ctx)


def test_08_ladehalt_bleibt_auch_kurz():
    app, ctx = _app()
    try:
        from services.trips_service import consolidate_stops
        vid = _wagen()
        M = _m()
        _strecke(vid, 'Active', 0, folge_min=25)
        # the same short stop, but the car charged there: stored by the old
        # logic, the healing must keep it
        M.db.session.add(M.ParkingEvent(
            vehicle_id=vid, arrived_at=_t(T1, 11, 0), departed_at=_t(T1, 11, 1),
            last_seen_at=_t(T1, 11, 1), lat=X[0], lon=X[1], label='other',
            odometer_arrived=1030, odometer_departed=1030))
        M.db.session.add(M.ParkingEvent(
            vehicle_id=vid, arrived_at=_t(T1, 11, 30), last_seen_at=_t(T1, 11, 40),
            lat=ZUHAUSE[0], lon=ZUHAUSE[1], label='home', odometer_arrived=1045,
            odometer_departed=1045))
        M.db.session.commit()
        _zeile(vid, _t(T1, 11, 0, 30), 1030, X, _t(T1, 11, 0, 20), 60,
               speed=0.0, status='Active', charging=True)
        consolidate_stops(now=_t(T1, 12, 0))
        assert [h for h in _halte(vid) if h.odometer_arrived == 1030]
        # and a charge record alone proves it too
        h = [h for h in _halte(vid) if h.odometer_arrived == 1030][0]
        M.VehicleSync.query.filter_by(vehicle_id=vid, is_charging=True).delete()
        M.db.session.add(M.Charge(vehicle_id=vid, date=date(2026, 3, 10),
                                  charge_hour=11, charge_start_min=0,
                                  charge_end_hour=11, charge_end_min=1))
        M.db.session.commit()
        consolidate_stops(now=_t(T1, 12, 0))
        assert M.db.session.get(M.ParkingEvent, h.id) is not None
    finally:
        _schliessen(ctx)


def test_09_quelle_ohne_fahrtwerte_behaelt_einmal_gesehenen_halt():
    """A source that sends a position only when parked (no speed): a stop
    seen at one poll is proven by that poll and stays."""
    app, ctx = _app()
    try:
        from services.trips_service import consolidate_stops
        M = _m()
        vid = _wagen('renault')
        for pid, an, ab, ort, label, odo in (
                (1, _t(T1, 7, 0), _t(T1, 9, 0), ZUHAUSE, 'home', 1000),
                (2, _t(T1, 9, 30), _t(T1, 9, 30, 10), X, 'other', 1010),
                (3, _t(T1, 10, 30), None, ARBEIT, 'work', 1020)):
            M.db.session.add(M.ParkingEvent(
                id=pid, vehicle_id=vid, arrived_at=an, departed_at=ab,
                last_seen_at=ab or an, lat=ort[0], lon=ort[1], label=label,
                odometer_arrived=odo, odometer_departed=odo))
        M.db.session.commit()
        _zeile(vid, _t(T1, 9, 30), 1010, X, None, 70)
        out = consolidate_stops(now=_t(T1, 11, 0))
        assert out['melted'] == 0
        assert M.db.session.get(M.ParkingEvent, 2) is not None
    finally:
        _schliessen(ctx)


def test_10_auto_mit_eigener_fahrtenquelle_bleibt_unberuehrt():
    app, ctx = _app()
    try:
        from services.trips_service import consolidate_stops
        M = _m()
        vid = _wagen('kia')
        _bestand(vid)
        M.db.session.add(M.VehicleTrip(vehicle_id=vid, trip_date=T1.date(),
                                       start_time=_t(T1, 15, 0), drive_minutes=30,
                                       distance_km=22, source='sdk_day_trip_info'))
        M.db.session.commit()
        vorher = [(h.id, h.arrived_at, h.departed_at) for h in _halte(vid)]
        out = consolidate_stops(now=_t(T2, 7, 10))
        assert out['vehicles'] == 0
        assert vorher == [(h.id, h.arrived_at, h.departed_at) for h in _halte(vid)]
    finally:
        _schliessen(ctx)


def test_11_gleicher_ort_mit_echter_runde_bleibt_getrennt():
    """Same place twice, but 3 km between: a real round trip, two stops."""
    app, ctx = _app()
    try:
        from services.trips_service import consolidate_stops
        M = _m()
        vid = _wagen()
        for pid, an, ab, odo in ((1, _t(T1, 7, 0), _t(T1, 9, 0), 1000),
                                 (2, _t(T1, 9, 20), _t(T1, 10, 0), 1003),
                                 (3, _t(T1, 10, 30), None, 1010)):
            ort = ZUHAUSE if pid < 3 else ARBEIT
            M.db.session.add(M.ParkingEvent(
                id=pid, vehicle_id=vid, arrived_at=an, departed_at=ab,
                last_seen_at=ab or an, lat=ort[0], lon=ort[1],
                label='home' if pid < 3 else 'work',
                odometer_arrived=odo, odometer_departed=odo))
        M.db.session.commit()
        out = consolidate_stops(now=_t(T1, 11, 0))
        assert out['merged'] == 0
        assert len(_halte(vid)) == 3
    finally:
        _schliessen(ctx)
