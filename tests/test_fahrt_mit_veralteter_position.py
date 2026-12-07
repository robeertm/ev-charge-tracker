# -*- coding: utf-8 -*-
"""A drive whose GPS position stays frozen must end up as ONE trip.

Some sources only take a GPS fix while the car is parked (the XPENG
integration in Home Assistant is one). While the car drives, the coordinate
stays at the spot it left, its fix age is honest and still inside the 30-min
freshness window for the first half hour — and the odometer keeps climbing.
Measured on a live install: a 22 km drive home became three drives
"work → work" (4 + 14 + 4 km), and the arrival at home was never recognised,
although the very next poll carried a fresh fix at home.

The rule this pins down:
  * while the odometer climbs, the car drives — no stop, whatever position
    is reported;
  * the drive ends when the odometer stands; the destination is the first
    fresh fix after that, stamped onto the stop when it arrives;
  * a position from before the drive never names a stop.

Coordinates and figures are invented; only the shape of the failure is real.

Run with:  python3 -m pytest tests/test_fahrt_mit_veralteter_position.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='evvp-'))

from flask import Flask                                              # noqa: E402

TAG = datetime(2026, 3, 2)
ARBEIT = (48.1000, 11.5000)          # where the car stood all day
ARBEIT_2 = (48.1012, 11.5003)        # the last fix there, ~130 m away
ZUHAUSE = (48.2000, 11.7000)         # where the drive ends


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


def _auto(marke='homeassistant'):
    M = _m()
    v = M.Vehicle(name='Probewagen', api_brand=marke)
    M.db.session.add(v)
    M.db.session.commit()
    return v


def _t(h, m, s=0):
    return TAG.replace(hour=h, minute=m, second=s)


def _halt(vid, ort, odo, an, gesehen, etikett='work', ab=None):
    M = _m()
    pe = M.ParkingEvent(vehicle_id=vid, arrived_at=an, last_seen_at=gesehen,
                        departed_at=ab, lat=ort[0], lon=ort[1], label=etikett,
                        odometer_arrived=odo, odometer_departed=odo,
                        soc_arrived=87, soc_departed=86)
    M.db.session.add(pe)
    M.db.session.commit()
    return pe


def _sync(vid, odo, wann, ort, fix, soc, odo_geaendert=None):
    M = _m()
    raw = {'source': 'homeassistant'}
    if odo_geaendert is not None:
        raw['odometer_changed_at'] = odo_geaendert.astimezone().isoformat()
    s = M.VehicleSync(vehicle_id=vid, timestamp=wann, odometer_km=odo,
                      soc_percent=soc, location_lat=ort[0], location_lon=ort[1],
                      location_last_updated_at=fix, raw_json=json.dumps(raw))
    M.db.session.add(s)
    M.db.session.commit()
    return s


def _abruf(s, nachfrage=True):
    """One poll as the app runs it: the hook on the new row, and — when the
    hook detected motion — the forced refresh seconds later, unchanged."""
    from services.trips_service import update_parking_from_sync
    update_parking_from_sync(s)
    if nachfrage:
        update_parking_from_sync(s, seen_at=s.timestamp + timedelta(seconds=3))


def _halte(vid):
    M = _m()
    return (M.ParkingEvent.query.filter_by(vehicle_id=vid)
            .order_by(M.ParkingEvent.arrived_at.asc()).all())


def _heimfahrt(vid, ort_unterwegs=ARBEIT_2, jitter=False, odo_zeit=False):
    """The drive home as the live install saw it, poll by poll."""
    fix_vorher = _t(14, 3)
    fix_abfahrt = _t(15, 3, 18)
    rows = [
        # still parked; the last fix is an hour old
        (507, _t(15, 0, 27), ort_unterwegs, fix_vorher, 86, None),
        # driving: fix from the moment of departure, odometer climbs
        (511, _t(15, 10, 31), ort_unterwegs, fix_abfahrt, 84, _t(15, 7, 55)),
        (525, _t(15, 20, 33), ort_unterwegs, fix_abfahrt, 81, _t(15, 17, 56)),
        (529, _t(15, 30, 39), ort_unterwegs, fix_abfahrt, 80, _t(15, 27, 57)),
        # stopped; the first fresh fix after the stop is home
        (529, _t(15, 40, 45), ZUHAUSE, _t(15, 33, 20), 80, _t(15, 27, 57)),
    ]
    for i, (odo, wann, ort, fix, soc, geaendert) in enumerate(rows):
        if jitter and 1 <= i <= 3:
            ort = (ort[0] + 0.00003 * i, ort[1])      # ~3 m per poll
        _abruf(_sync(vid, odo, wann, ort, fix, soc,
                     odo_geaendert=geaendert if odo_zeit else None))


# ── 1. The reported case ──────────────────────────────────────────────

def test_01_veraltete_position_ergibt_eine_fahrt_mit_richtigem_ziel():
    """🔑 Three in-between polls with a frozen position and a climbing
    odometer, a fresh fix after the stop: exactly one drive, work → home,
    507 → 529 km, SoC 86 → 80, arriving with the first standing poll."""
    app, ctx = _app()
    try:
        v = _auto()
        _halt(v.id, ARBEIT, 507, an=_t(11, 12), gesehen=_t(11, 42))
        _heimfahrt(v.id)
        halte = _halte(v.id)
        assert len(halte) == 2, [(h.label, h.odometer_arrived) for h in halte]
        start, ziel = halte
        assert start.label == 'work'
        assert start.departed_at == _t(15, 0, 27), start.departed_at
        assert ziel.label == 'home', ziel.label
        assert ziel.departed_at is None
        assert ziel.arrived_at == _t(15, 30, 39)
        assert ziel.odometer_arrived == 529
        assert ziel.soc_arrived == 80

        from services.trips_service import get_trips
        fahrten = get_trips(vehicle_id=v.id)
        assert len(fahrten) == 1, fahrten
        f = fahrten[0]
        assert f['km'] == 22
        assert f['from']['label'] == 'work'
        assert f['to']['label'] == 'home'
        # measured, not estimated: the departure sits on the last poll at
        # the stop, and that poll's SoC is the start value
        assert f['soc_used'] == 6, f
        assert not f['soc_estimated']
    finally:
        ctx.pop()


def test_02_ohne_nachfrage_genauso():
    """Same drive without the forced refresh after each move."""
    app, ctx = _app()
    try:
        v = _auto()
        _halt(v.id, ARBEIT, 507, an=_t(11, 12), gesehen=_t(11, 42))
        from services.trips_service import update_parking_from_sync
        for odo, wann, ort, fix, soc in [
                (507, _t(15, 0, 27), ARBEIT_2, _t(14, 3), 86),
                (511, _t(15, 10, 31), ARBEIT_2, _t(15, 3, 18), 84),
                (525, _t(15, 20, 33), ARBEIT_2, _t(15, 3, 18), 81),
                (529, _t(15, 30, 39), ARBEIT_2, _t(15, 3, 18), 80),
                (529, _t(15, 40, 45), ZUHAUSE, _t(15, 33, 20), 80)]:
            update_parking_from_sync(_sync(v.id, odo, wann, ort, fix, soc))
        labels = [h.label for h in _halte(v.id)]
        assert labels == ['work', 'home'], labels
    finally:
        ctx.pop()


def test_03_zitternde_koordinate_mit_km_zeit_der_quelle():
    """The frozen position may wobble by a few metres; the source's own
    odometer change time still shows the fix predates the drive."""
    app, ctx = _app()
    try:
        v = _auto()
        _halt(v.id, ARBEIT, 507, an=_t(11, 12), gesehen=_t(11, 42))
        _heimfahrt(v.id, jitter=True, odo_zeit=True)
        labels = [h.label for h in _halte(v.id)]
        assert labels == ['work', 'home'], labels
    finally:
        ctx.pop()


def test_04_bevor_die_frische_position_kommt_ist_das_ziel_unbekannt():
    """Until the first fresh fix after the stop, the arrival stays an honest
    ``unknown`` — never the work spot the frozen position points at."""
    app, ctx = _app()
    try:
        v = _auto()
        _halt(v.id, ARBEIT, 507, an=_t(11, 12), gesehen=_t(11, 42))
        from services.trips_service import update_parking_from_sync
        for odo, wann, soc in [(507, _t(15, 0, 27), 86), (511, _t(15, 10, 31), 84),
                               (525, _t(15, 20, 33), 81), (529, _t(15, 30, 39), 80)]:
            fix = _t(14, 3) if odo == 507 else _t(15, 3, 18)
            update_parking_from_sync(_sync(v.id, odo, wann, ARBEIT_2, fix, soc))
        # standing, the frozen fix is still under 30 min old
        update_parking_from_sync(_sync(v.id, 529, _t(15, 32), ARBEIT_2, _t(15, 3, 18), 79))
        halte = _halte(v.id)
        assert [h.label for h in halte] == ['work', 'unknown']
        assert halte[-1].odometer_arrived == 529
    finally:
        ctx.pop()


# ── 2. What must stay as it was ───────────────────────────────────────

def test_05_ein_echter_halt_bleibt_ein_halt():
    """The car stood at an unknown place (odometer unchanged for 10 min),
    then drove on: that stop stays a stop of its own."""
    app, ctx = _app()
    try:
        v = _auto()
        _halt(v.id, ARBEIT, 507, an=_t(11, 12), gesehen=_t(11, 42))
        from services.trips_service import update_parking_from_sync
        fix = _t(15, 3, 18)
        for odo, wann, soc in [(507, _t(15, 0, 27), 86), (511, _t(15, 10, 31), 84),
                               (511, _t(15, 20, 33), 83), (525, _t(15, 30, 39), 81)]:
            update_parking_from_sync(_sync(v.id, odo, wann, ARBEIT_2,
                                           _t(14, 3) if odo == 507 else fix, soc))
        halte = _halte(v.id)
        assert [h.odometer_arrived for h in halte] == [507, 511, 525]
        assert halte[1].departed_at is not None
    finally:
        ctx.pop()


def test_06_auto_mit_eigener_fahrtenquelle_unveraendert():
    """A car whose manufacturer reports trips keeps the old behaviour (its
    trip reconcile knows the real stops): no stop moves along."""
    app, ctx = _app()
    try:
        M = _m()
        v = _auto(marke='kia')
        M.db.session.add(M.VehicleTrip(vehicle_id=v.id, trip_date=TAG.date(),
                                       start_time=_t(8, 0), drive_minutes=30,
                                       distance_km=10))
        M.db.session.commit()
        _halt(v.id, ARBEIT, 507, an=_t(11, 12), gesehen=_t(11, 42))
        from services.trips_service import update_parking_from_sync
        for odo, wann, soc in [(507, _t(15, 0, 27), 86), (511, _t(15, 10, 31), 84),
                               (525, _t(15, 20, 33), 81)]:
            update_parking_from_sync(_sync(v.id, odo, wann, ARBEIT_2,
                                           _t(14, 3) if odo == 507 else _t(15, 3, 18), soc))
        assert [h.odometer_arrived for h in _halte(v.id)] == [507, 511, 525]
    finally:
        ctx.pop()


def test_07_frische_position_nach_der_fahrt_ist_frisch():
    """The motion check must not swallow a real new fix: after the drive a
    fix at a new place, taken after the odometer change, is fresh."""
    app, ctx = _app()
    try:
        v = _auto()
        from services.trips_service import fix_predates_motion
        a = _sync(v.id, 500, _t(9, 0), ARBEIT, _t(8, 58), 80)
        b = _sync(v.id, 520, _t(9, 30), ZUHAUSE, _t(9, 28), 75)
        assert fix_predates_motion(b) is False
        # no movement at all: nothing to predate
        c = _sync(v.id, 520, _t(9, 40), ZUHAUSE, _t(9, 28), 75)
        assert fix_predates_motion(c) is False
        assert a is not None
    finally:
        ctx.pop()


def test_08_fix_vor_der_bewegung_ist_veraltet():
    app, ctx = _app()
    try:
        v = _auto()
        from services.trips_service import fix_predates_motion
        _sync(v.id, 500, _t(9, 0), ARBEIT, _t(8, 58), 80)
        # new coordinate, but its fix is older than the last still poll
        b = _sync(v.id, 520, _t(9, 30), ZUHAUSE, _t(8, 59), 75)
        assert fix_predates_motion(b) is True
        # same coordinate to the metre across a 4 km advance
        _sync(v.id, 520, _t(9, 40), ARBEIT_2, _t(9, 35), 75)
        d = _sync(v.id, 524, _t(9, 50), ARBEIT_2, _t(9, 45), 74)
        assert fix_predates_motion(d) is True
    finally:
        ctx.pop()


def test_09_selbstheilung_stempelt_keine_eingefrorene_position():
    """``heal_unknown_stops`` reads the stay's syncs again. A frozen position
    from before the drive at the arrival odometer is no proof of the stay."""
    app, ctx = _app()
    try:
        v = _auto()
        _halt(v.id, ARBEIT, 507, an=_t(11, 12), gesehen=_t(11, 42))
        from services.trips_service import update_parking_from_sync, heal_unknown_stops
        for odo, wann, soc in [(507, _t(15, 0, 27), 86), (511, _t(15, 10, 31), 84),
                               (529, _t(15, 20, 33), 80)]:
            fix = _t(14, 3) if odo == 507 else _t(15, 3, 18)
            update_parking_from_sync(_sync(v.id, odo, wann, ARBEIT_2, fix, soc))
        heal_unknown_stops(vehicle_id=v.id, days=3650, now=_t(15, 25))
        assert [h.label for h in _halte(v.id)] == ['work', 'unknown']
    finally:
        ctx.pop()
