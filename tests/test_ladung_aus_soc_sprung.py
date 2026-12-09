# -*- coding: utf-8 -*-
"""A charge between two polls: found from the SoC jump, timed by the wallbox.

The real case (anonymised): a small car read from its brand's cloud every
hour stood for two days at 53 %. Every hourly poll answered "unchanged" and
— by design — wrote no row. Then the car charged for half an hour at the
home wallbox, between two polls. The next poll showed 67 % at the same
odometer. Nothing was filed:

* the SoC-jump detector looked back 36 h for the reading before the rise;
  the last ROW was 43.5 h old (the polls in between had left no trace);
* the wallbox link refused the reading 09:34–10:03 as "nothing shows which
  car was the one charging" — its proof needed a row at most 90 min before
  the start;
* the poll that brought 67 % carried the capture time of the car's position
  (two days old) instead of the battery's.

The second instance (another car at the same wallbox, read every 10 min)
stored the same reading twice: the analyzer answered once from its live
samples (end 10:03:48) and later from its minute data (end 10:03:00).

Each rule is checked from both sides: it fires on the real case and stays
quiet where it must. Dates, places and coordinates are invented.
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

AKKU = 27.5
HEIM = (52.000000, 13.000000)
WB_AN = datetime(2026, 12, 9, 9, 34)
WB_AUS = datetime(2026, 12, 9, 10, 3)


@pytest.fixture
def app_ctx(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-socsprung-')
    fresh_app_modules(('app', 'config'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'socsprung-test')
    from app import create_app
    a = create_app()
    with a.app_context():
        from models.database import db, Vehicle, AppConfig
        v = Vehicle.query.order_by(Vehicle.id.asc()).first()
        v.name = 'Kleinwagen'
        v.battery_kwh = AKKU
        v.is_archived = False
        v.api_brand = 'renault'
        v.wallbox_link_enabled = True
        db.session.commit()
        AppConfig.set('home_lat', str(HEIM[0]))
        AppConfig.set('home_lon', str(HEIM[1]))
        AppConfig.set('home_label', 'Home')
        yield a


def pruefe(name, ist, soll):
    print(("  OK   " if ist == soll else "  FEHL ") + name +
          "   ist=%r soll=%r" % (ist, soll))
    assert ist == soll, "%s: ist=%r soll=%r" % (name, ist, soll)


def _auto():
    from models.database import Vehicle
    return Vehicle.query.order_by(Vehicle.id.asc()).first()


def _zweites_auto(name='Zweitwagen', akku=80.0):
    from models.database import db, Vehicle
    v = Vehicle(name=name, battery_kwh=akku, api_brand='homeassistant',
                wallbox_link_enabled=True, is_archived=False)
    db.session.add(v)
    db.session.commit()
    return v


def _zeile(wann, soc, odo, vid=None, bestaetigt=None, ort=HEIM, erfasst=None):
    """A stored reading, as the sync loop writes it."""
    from models.database import db, VehicleSync
    s = VehicleSync(vehicle_id=vid or _auto().id, timestamp=wann,
                    soc_percent=soc, odometer_km=odo, is_charging=False,
                    location_lat=ort[0] if ort else None,
                    location_lon=ort[1] if ort else None,
                    confirmed_at=bestaetigt, captured_at=erfasst)
    db.session.add(s)
    db.session.commit()
    return s


def _messung(an=WB_AN, aus=WB_AUS, kwh=4.806, sid='m1', eur=1.58):
    from services import shelly_link as L
    L.store_charges({'wallbox': {'device_key': 'wb1'}, 'charges': [{
        'id': sid, 'device_key': 'wb1',
        'start_ts': int(an.timestamp()), 'end_ts': int(aus.timestamp()),
        'energy_kwh': kwh, 'cost_eur': eur, 'cost_model': 'fixed',
    }]})


def _ladungen(vid=None):
    from models.database import Charge
    q = Charge.query
    if vid is not None:
        q = q.filter(Charge.vehicle_id == vid)
    return q.order_by(Charge.id.asc()).all()


def _status(soc, odo):
    from services.vehicle.base import VehicleStatus
    return VehicleStatus(soc_percent=soc, odometer_km=odo,
                         estimated_range_km=soc * 3,
                         location_lat=HEIM[0], location_lon=HEIM[1])


def _cfg():
    return {'tolerance_min': 90, 'apply_mode': 'auto'}


# ══════════════════════════════════════════════════════════════════════════
# 1  Charge from the SoC jump alone
# ══════════════════════════════════════════════════════════════════════════

def test_01_hourly_unchanged_polls_confirm_the_row_and_the_jump_files_a_charge(app_ctx):
    """The real sync path: two days of unchanged hourly polls, then the jump."""
    import app as A
    uhr = {'t': datetime(2026, 12, 7, 14, 38)}
    alt = A._poll_clock
    A._poll_clock = lambda: uhr['t']
    try:
        A._save_vehicle_sync(_status(53, 247), AKKU, vehicle_id=_auto().id)
        # Stored rows get the wall clock — pin the first row to the poll.
        from models.database import db, VehicleSync
        r0 = VehicleSync.query.order_by(VehicleSync.id.desc()).first()
        r0.timestamp = uhr['t']
        db.session.commit()
        t = uhr['t']
        while t < datetime(2026, 12, 9, 9, 8):
            t += timedelta(hours=1)
            uhr['t'] = min(t, datetime(2026, 12, 9, 9, 8))
            A._save_vehicle_sync(_status(53, 247), AKKU, vehicle_id=_auto().id)
        pruefe('unchanged polls write no row', VehicleSync.query.count(), 1)
        pruefe('the row knows its last confirmation',
               VehicleSync.query.first().confirmed_at, datetime(2026, 12, 9, 9, 8))
        uhr['t'] = datetime(2026, 12, 9, 10, 8)
        neu = A._build_vehicle_sync(_status(67, 247), AKKU, vehicle_id=_auto().id)
        neu.timestamp = uhr['t']
        db.session.add(neu)
        db.session.commit()
        A._detect_auto_charge_from_soc_rise(neu)
    finally:
        A._poll_clock = alt
    ls = _ladungen()
    pruefe('one charge', len(ls), 1)
    c = ls[0]
    pruefe('SoC from', c.soc_from, 53)
    pruefe('SoC to', c.soc_to, 67)
    pruefe('starts at the last poll that showed 53 %',
           (c.date, c.charge_hour, c.charge_start_min),
           (datetime(2026, 12, 9).date(), 9, 8))
    pruefe('ends at the poll that showed 67 %',
           (c.charge_end_hour, c.charge_end_min), (10, 8))
    pruefe('needs review', bool(c.needs_review), True)
    pruefe('says it came from a SoC jump', 'soc_jump' in (c.review_reason or ''), True)
    pruefe('a one-hour bracket is no wide window',
           'time_window' in (c.review_reason or ''), False)


def test_02_without_confirmations_a_parked_jump_after_43_hours_is_still_a_charge(app_ctx):
    """The stored rows of the real case, before confirmations existed."""
    import app as A
    _zeile(datetime(2026, 12, 7, 14, 29), 56, 242)
    _zeile(datetime(2026, 12, 7, 14, 38), 53, 247)
    neu = _zeile(datetime(2026, 12, 9, 10, 8), 67, 247)
    A._detect_auto_charge_from_soc_rise(neu)
    ls = _ladungen()
    pruefe('one charge', len(ls), 1)
    c = ls[0]
    pruefe('SoC window', (c.soc_from, c.soc_to), (53, 67))
    pruefe('cut to the last 23 h before the top reading',
           (c.date, c.charge_hour, c.charge_end_hour),
           (datetime(2026, 12, 8).date(), 11, 10))
    pruefe('and says the time is only a bracket',
           'time_window' in (c.review_reason or ''), True)


def test_03_a_moved_car_keeps_the_old_rules(app_ctx):
    """Odometer changed: 8 % and 36 h as before."""
    import app as A
    _zeile(datetime(2026, 12, 7, 14, 38), 53, 247)
    neu = _zeile(datetime(2026, 12, 9, 10, 8), 67, 260)
    A._detect_auto_charge_from_soc_rise(neu)
    pruefe('43 h apart with a drive in between: nothing', len(_ladungen()), 0)


def test_04_small_rises(app_ctx):
    """3 % and 1 kWh at an unchanged odometer; a dip that recovers is no charge."""
    import app as A
    # 3 % of 27.5 kWh is 0.83 kWh — under 1 kWh: not a charge.
    _zeile(datetime(2026, 12, 1, 8, 0), 50, 100)
    neu = _zeile(datetime(2026, 12, 1, 12, 0), 53, 100)
    A._detect_auto_charge_from_soc_rise(neu)
    pruefe('+3 % = 0.83 kWh: nothing', len(_ladungen()), 0)
    # +4 % = 1.1 kWh: a charge.
    neu = _zeile(datetime(2026, 12, 1, 16, 0), 54, 100)
    A._detect_auto_charge_from_soc_rise(neu)
    pruefe('+4 % = 1.1 kWh: a charge', len(_ladungen()), 1)


def test_05_a_dip_that_comes_back_is_the_bms_not_a_charge(app_ctx):
    import app as A
    _zeile(datetime(2026, 12, 2, 8, 0), 60, 300)
    _zeile(datetime(2026, 12, 2, 12, 0), 56, 300)       # cold night, estimate drops
    neu = _zeile(datetime(2026, 12, 2, 16, 0), 60, 300)  # warm again
    A._detect_auto_charge_from_soc_rise(neu)
    pruefe('60 -> 56 -> 60 without moving: nothing', len(_ladungen()), 0)
    neu = _zeile(datetime(2026, 12, 2, 20, 0), 66, 300)
    A._detect_auto_charge_from_soc_rise(neu)
    pruefe('a real charge after the dip still counts', len(_ladungen()), 1)


# ══════════════════════════════════════════════════════════════════════════
# 2  SoC jump plus wallbox reading
# ══════════════════════════════════════════════════════════════════════════

def test_06_reading_already_there_gives_the_charge_its_real_time(app_ctx):
    import app as A
    from services import shelly_link as L
    _messung()
    _zeile(datetime(2026, 12, 7, 14, 38), 53, 247)
    neu = _zeile(datetime(2026, 12, 9, 10, 8), 67, 247)
    A._detect_auto_charge_from_soc_rise(neu)
    c = _ladungen()[0]
    pruefe('start from the meter', (c.charge_hour, c.charge_start_min), (9, 34))
    pruefe('end from the meter', (c.charge_end_hour, c.charge_end_min), (10, 3))
    pruefe('no wide-window note', 'time_window' in (c.review_reason or ''), False)
    tally = L.match_all(_cfg(), 'wb1')
    pruefe('the reading matches', tally['matched'], 1)
    from models.database import db, Charge, WallboxCharge
    c = db.session.get(Charge, c.id)
    wc = WallboxCharge.query.first()
    pruefe('tied together', (wc.charge_id, c.wallbox_charge_id), (c.id, wc.id))
    pruefe('energy from the meter', c.kwh_loaded, 4.806)
    pruefe('cost from the meter', round(c.total_cost or 0, 2), 1.58)
    pruefe('measured, no longer asks to be checked', bool(c.needs_review), False)
    pruefe('SoC kept', (c.soc_from, c.soc_to), (53, 67))


def test_07_reading_arriving_after_the_jump_narrows_the_window(app_ctx):
    """Live order: the poll sees the jump first, the reading settles later."""
    import app as A
    from services import shelly_link as L
    _zeile(datetime(2026, 12, 9, 8, 8), 53, 247,
           bestaetigt=datetime(2026, 12, 9, 9, 8))
    neu = _zeile(datetime(2026, 12, 9, 10, 8), 67, 247,
                 erfasst=datetime(2026, 12, 9, 10, 4))
    A._detect_auto_charge_from_soc_rise(neu)
    c = _ladungen()[0]
    pruefe('window from the polls (end = car capture time)',
           (c.charge_hour, c.charge_start_min, c.charge_end_hour, c.charge_end_min),
           (9, 8, 10, 4))
    _messung()
    tally = L.match_all(_cfg(), 'wb1')
    pruefe('matched', tally['matched'], 1)
    from models.database import db, Charge
    c = db.session.get(Charge, c.id)
    pruefe('narrowed to the meter',
           (c.charge_hour, c.charge_start_min, c.charge_end_hour, c.charge_end_min),
           (9, 34, 10, 3))
    pruefe('energy from the meter', c.kwh_loaded, 4.806)


def test_08_route_d_files_the_reading_when_the_jump_is_too_small(app_ctx):
    """The meter is the proof: one reading between two readings of a parked
    car at home whose SoC rose — even by 2 %, under every detector bar."""
    from services import shelly_link as L
    _zeile(datetime(2026, 12, 7, 14, 38), 53, 247)
    _zeile(datetime(2026, 12, 9, 10, 8), 55, 247)
    _messung(kwh=4.8)
    tally = L.match_all(_cfg(), 'wb1')
    pruefe('filed from the reading', tally.get('created'), 1)
    c = _ladungen()[0]
    pruefe('the meter window', (c.charge_hour, c.charge_start_min), (9, 34))


# ══════════════════════════════════════════════════════════════════════════
# 3  Two cars, one wallbox
# ══════════════════════════════════════════════════════════════════════════

def test_09_two_linked_cars_only_the_one_with_the_jump_gets_the_reading(app_ctx):
    import app as A
    from services import shelly_link as L
    zweit = _zweites_auto()
    # The second car is read every 10 min and neither moves nor gains: one
    # row, confirmed by every poll, and the next row only after a drive.
    _zeile(datetime(2026, 12, 9, 8, 0), 70, 5000, vid=zweit.id,
           bestaetigt=datetime(2026, 12, 9, 10, 50))
    _zeile(datetime(2026, 12, 9, 11, 0), 69, 5006, vid=zweit.id)
    _messung()
    _zeile(datetime(2026, 12, 7, 14, 38), 53, 247)
    neu = _zeile(datetime(2026, 12, 9, 10, 8), 67, 247)
    A._detect_auto_charge_from_soc_rise(neu)
    tally = L.match_all(_cfg(), 'wb1')
    pruefe('matched once', tally['matched'], 1)
    pruefe('the small car has it', len(_ladungen(_auto().id)), 1)
    pruefe('the second car has nothing', len(_ladungen(zweit.id)), 0)


def test_10_the_other_instance_without_a_jump_leaves_the_reading_open(app_ctx):
    """The second instance knows only its own car, which did not gain."""
    from services import shelly_link as L
    from models.database import db
    v = _auto()
    v.battery_kwh = 80.0
    db.session.commit()
    _zeile(datetime(2026, 12, 9, 8, 0), 70, 5000,
           bestaetigt=datetime(2026, 12, 9, 10, 50))
    _zeile(datetime(2026, 12, 9, 11, 0), 69, 5006)
    _messung()
    tally = L.match_all(_cfg(), 'wb1')
    pruefe('unmatched', tally['unmatched'], 1)
    pruefe('nothing filed', len(_ladungen()), 0)


def test_11_two_cars_with_a_jump_in_the_same_window_are_not_guessed(app_ctx):
    from services import shelly_link as L
    zweit = _zweites_auto(akku=27.5)
    for vid in (_auto().id, zweit.id):
        _zeile(datetime(2026, 12, 7, 14, 38), 53, 247, vid=vid)
        _zeile(datetime(2026, 12, 9, 10, 8), 55, 247, vid=vid)
    _messung()
    tally = L.match_all(_cfg(), 'wb1')
    pruefe('nothing filed', len(_ladungen()), 0)
    from models.database import WallboxCharge
    pruefe('the reason names both',
           'more than one car' in (WallboxCharge.query.first().match_note or ''), True)


# ══════════════════════════════════════════════════════════════════════════
# 4  The capture time of a snapshot
# ══════════════════════════════════════════════════════════════════════════

def test_12_capture_time_is_the_newer_of_position_and_battery():
    from services.vehicle.connector_renault import capture_time
    pos = '2026-12-07T13:34:03Z'           # parked two days ago
    akku = '2026-12-09T09:03:51Z'          # the charge's SoC
    pruefe('battery wins when newer', capture_time(pos, akku).isoformat(),
           '2026-12-09T09:03:51+00:00')
    pruefe('position wins when newer',
           capture_time('2026-12-09T09:10:00Z', akku).isoformat(),
           '2026-12-09T09:10:00+00:00')
    pruefe('one missing', capture_time(None, akku).isoformat(),
           '2026-12-09T09:03:51+00:00')
    pruefe('both missing', capture_time(None, None), None)


def test_13_the_arrival_still_uses_the_position_stamp(app_ctx):
    import json
    from services.trips_service import _ankunft_anker

    class _Halt:
        departed_at = datetime(2026, 12, 9, 8, 0)

    class _Zeile:
        timestamp = datetime(2026, 12, 9, 10, 52)
        captured_at = datetime(2026, 12, 9, 10, 40)        # battery report later
        raw_json = json.dumps({'position_at': '2026-12-09T09:11:05+00:00'})

    erwartet = datetime.fromisoformat('2026-12-09T09:11:05+00:00').astimezone().replace(tzinfo=None)
    pruefe('arrival from the position', _ankunft_anker(_Halt, _Zeile), erwartet)


# ══════════════════════════════════════════════════════════════════════════
# 5  Twins and the look-back
# ══════════════════════════════════════════════════════════════════════════

def test_14_one_charge_answered_twice_is_one_reading(app_ctx):
    from services import shelly_link as L
    from models.database import WallboxCharge
    _messung(aus=datetime(2026, 12, 9, 10, 3, 48), kwh=5.116, sid='live')
    _messung(aus=WB_AUS, kwh=4.806, sid='minute')
    rows = WallboxCharge.query.all()
    pruefe('one row', len(rows), 1)
    pruefe('the fuller answer stays', rows[0].energy_kwh, 5.116)


def test_15_stored_twins_are_folded(app_ctx):
    from models.database import db, WallboxCharge
    from services import shelly_link as L
    for sid, aus, kwh in (('live', datetime(2026, 12, 9, 10, 3, 48), 5.116),
                          ('minute', WB_AUS, 4.806)):
        db.session.add(WallboxCharge(device_key='wb1', source_id=sid,
                                     start_ts=int(WB_AN.timestamp()),
                                     end_ts=int(aus.timestamp()),
                                     energy_kwh=kwh, match_state='unmatched'))
    # a separate charge later that day stays
    db.session.add(WallboxCharge(device_key='wb1', source_id='abend',
                                 start_ts=int(datetime(2026, 12, 9, 18, 0).timestamp()),
                                 end_ts=int(datetime(2026, 12, 9, 19, 0).timestamp()),
                                 energy_kwh=7.0, match_state='unmatched'))
    db.session.commit()
    pruefe('one folded', L.merge_twins(), 1)
    pruefe('two left', WallboxCharge.query.count(), 2)
    pruefe('the fuller one stays', WallboxCharge.query.filter_by(source_id='live').count(), 1)
    pruefe('second pass: nothing', L.merge_twins(), 0)


def test_15b_a_fuller_twin_hands_its_numbers_to_the_matched_reading(app_ctx):
    from models.database import db, Charge, WallboxCharge
    from services import shelly_link as L
    c = Charge(vehicle_id=_auto().id, date=datetime(2026, 12, 7).date(),
               charge_hour=4, charge_start_min=38, charge_end_hour=5,
               charge_end_min=41, charge_type='AC', soc_from=60, soc_to=70,
               needs_review=False)
    db.session.add(c)
    db.session.commit()
    an = datetime(2026, 12, 7, 4, 38)
    fest = WallboxCharge(device_key='wb1', source_id='minute',
                         start_ts=int(an.timestamp()),
                         end_ts=int(datetime(2026, 12, 7, 5, 41).timestamp()),
                         energy_kwh=3.349, cost_eur=1.0, match_state='matched',
                         charge_id=c.id, vehicle_id=c.vehicle_id)
    db.session.add(fest)
    db.session.commit()
    L.apply_measurement(fest, c, AKKU, 0.9)
    db.session.add(WallboxCharge(device_key='wb1', source_id='live',
                                 start_ts=int(an.timestamp()) + 3,
                                 end_ts=int(datetime(2026, 12, 7, 5, 41, 16).timestamp()),
                                 energy_kwh=3.38, cost_eur=1.01,
                                 match_state='unmatched'))
    db.session.commit()
    pruefe('one folded', L.merge_twins(), 1)
    rows = WallboxCharge.query.all()
    pruefe('one row, still tied to the charge', [(r.charge_id, r.energy_kwh) for r in rows],
           [(c.id, 3.38)])
    pruefe('the charge carries the fuller figure', db.session.get(Charge, c.id).kwh_loaded, 3.38)


def test_16_look_back_files_the_missed_charge_once_and_never_overwrites(app_ctx):
    import app as A
    from models.database import db, Charge
    _messung()
    _zeile(datetime(2026, 12, 7, 14, 38), 53, 247)
    _zeile(datetime(2026, 12, 9, 10, 8), 67, 247)
    _zeile(datetime(2026, 12, 9, 10, 52), 66, 250)
    # an earlier jump the owner typed in by hand
    _zeile(datetime(2026, 12, 3, 8, 0), 40, 200)
    _zeile(datetime(2026, 12, 3, 12, 0), 80, 200)
    hand = Charge(vehicle_id=_auto().id, date=datetime(2026, 12, 3).date(),
                  charge_hour=9, charge_end_hour=11, charge_type='AC',
                  soc_from=41, soc_to=80, kwh_loaded=12.0, needs_review=False)
    db.session.add(hand)
    db.session.commit()
    jetzt = datetime(2026, 12, 9, 18, 0)
    r = A.heal_missed_charges(now=jetzt)
    pruefe('one charge filed', r['created'], 1)
    neu = [c for c in _ladungen() if c.id != hand.id]
    pruefe('it is the jump of the 9th', (neu[0].soc_from, neu[0].soc_to,
                                         neu[0].charge_hour, neu[0].charge_start_min),
           (53, 67, 9, 34))
    hand = db.session.get(Charge, hand.id)
    pruefe('the typed charge untouched', (hand.soc_from, hand.kwh_loaded,
                                          bool(hand.needs_review)), (41, 12.0, False))
    pruefe('second pass: nothing new', A.heal_missed_charges(now=jetzt)['created'], 0)


# ══════════════════════════════════════════════════════════════════════════
# 6  Cadence
# ══════════════════════════════════════════════════════════════════════════

def test_17_plugged_in_car_is_read_every_15_minutes_within_the_budget(app_ctx):
    import json
    from models.database import AppConfig
    from services.vehicle import sync_service as S
    vid = _auto().id
    from models.database import db
    v = _auto()
    v.auto_sync = True
    db.session.commit()
    pruefe('not plugged: no tight cadence', S.plugged_cadence_secs(), None)
    AppConfig.set(f'vehicle_{vid}_last_poll', json.dumps({'plugged_in': True}))
    pruefe('plugged: 15 min', S.plugged_cadence_secs(), 15 * 60)
    d_key, c_key = S.counter_keys(vid)
    AppConfig.set(d_key, datetime.now().date().isoformat())
    AppConfig.set(c_key, str(S.PLUGGED_BUDGET_MAX))
    pruefe('budget used up: back to the base cadence', S.plugged_cadence_secs(), None)


def test_18_smart_mode_reads_the_cloud_at_night(app_ctx, monkeypatch):
    from models.database import AppConfig
    from services.vehicle import sync_service as S
    AppConfig.set('vehicle_sync_mode', 'smart')
    AppConfig.set('vehicle_sync_interval_hours', '2')
    AppConfig.set('smart_active_start_hour', '6')
    AppConfig.set('smart_active_end_hour', '22')

    class _Uhr(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 9, 23, 30)
    monkeypatch.setattr(S, 'datetime', _Uhr)
    monkeypatch.setattr(S, '_last_bg_sync_at', None)
    sleep_s, should = S._compute_sleep_secs(app_ctx)
    pruefe('a read is due at night', should, True)
    pruefe('next one after the base interval', sleep_s, 2 * 3600)
    pruefe('the window is closed (cloud only, never wake)',
           S.smart_window_open(datetime(2026, 12, 9, 23, 30)), False)
    monkeypatch.setattr(S, '_last_bg_sync_at', datetime(2026, 12, 9, 23, 0))
    sleep_s, should = S._compute_sleep_secs(app_ctx)
    pruefe('half an hour later: not yet', should, False)
    pruefe('sleeps until due', sleep_s, 90 * 60)
