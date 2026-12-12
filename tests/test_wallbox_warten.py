# -*- coding: utf-8 -*-
"""A home charge waits for its wallbox reading instead of asking to be checked.

The real cases (anonymised: places, coordinates and names invented; times,
SoC, odometer and energies as they were):

* 12.12. — a small car (27.5 kWh) charged at its own wallbox 10:11–11:59.
  The car-side detector filed the charge at 12:11, when the car reported
  "not charging", as "please check" with kWh estimated from the SoC. The
  meter's reading was ready at 12:20 (the analyzer holds a session back for
  20 min) and fetched at 12:43 (the link asked every 30 min). In between the
  owner saved the edit form: flag cleared, note still asking.
* 09.12. — the same car charged between two polls; the SoC-jump detector
  filed the charge, the reading was adopted ten hours later.
* 06.12. — a 14.99 kWh reading of the shared box belonged to the other
  household's car. This car's own readings show it cannot have taken it:
  64 % before, 58 % after, 6 km in between.

Each rule is checked from both sides.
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
ARBEIT = (52.100000, 13.300000)
WOANDERS = (52.050000, 13.150000)


@pytest.fixture
def app_ctx(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-wbwarten-')
    fresh_app_modules(('app', 'config'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'wbwarten-test')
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
        AppConfig.set('work_lat', str(ARBEIT[0]))
        AppConfig.set('work_lon', str(ARBEIT[1]))
        _link_an(True)
        yield a


def _link_an(an):
    from models.database import AppConfig
    AppConfig.set('shelly_enabled', '1' if an else '0')
    AppConfig.set('shelly_url', 'http://analyzer.invalid:8765')
    AppConfig.set('shelly_token', 'probe-link' if an else '')


def pruefe(name, ist, soll):
    print(("  OK   " if ist == soll else "  FEHL ") + name +
          "   ist=%r soll=%r" % (ist, soll))
    assert ist == soll, "%s: ist=%r soll=%r" % (name, ist, soll)


def _auto():
    from models.database import Vehicle
    return Vehicle.query.order_by(Vehicle.id.asc()).first()


def _zeile(wann, soc, odo, laedt=False, ort=HEIM, vid=None):
    from models.database import db, VehicleSync
    s = VehicleSync(vehicle_id=vid or _auto().id, timestamp=wann,
                    soc_percent=soc, odometer_km=odo, is_charging=laedt,
                    location_lat=ort[0] if ort else None,
                    location_lon=ort[1] if ort else None)
    db.session.add(s)
    db.session.commit()
    return s


def _messung(an, aus, kwh, sid, eur=None):
    from services import shelly_link as L
    L.store_charges({'wallbox': {'device_key': 'wb1'}, 'charges': [{
        'id': sid, 'device_key': 'wb1',
        'start_ts': int(an.timestamp()), 'end_ts': int(aus.timestamp()),
        'energy_kwh': kwh, 'cost_eur': eur if eur is not None else round(kwh * 0.3287, 2),
        'cost_model': 'fixed',
    }]})


def _ladungen():
    from models.database import Charge
    return Charge.query.order_by(Charge.id.asc()).all()


def _cfg():
    return {'tolerance_min': 90, 'apply_mode': 'auto'}


def _ladung_12_12(ort=HEIM):
    """The charging run of 12.12. as the hourly / 15-minute polls stored it."""
    import app as A
    _zeile(datetime(2026, 12, 12, 9, 41), 46, 273, ort=ort)
    for t, soc in ((datetime(2026, 12, 12, 10, 41), 58),
                   (datetime(2026, 12, 12, 10, 56), 67),
                   (datetime(2026, 12, 12, 11, 11), 76),
                   (datetime(2026, 12, 12, 11, 26), 85),
                   (datetime(2026, 12, 12, 11, 41), 92),
                   (datetime(2026, 12, 12, 11, 56), 99)):
        _zeile(t, soc, 281, laedt=True, ort=ort)
    ende = _zeile(datetime(2026, 12, 12, 12, 11), 100, 281, ort=ort)
    A._detect_auto_charge(ende)
    return ende


# ══════════════════════════════════════════════════════════════════════════
# 1  12.12.: the charge waits, the reading completes it
# ══════════════════════════════════════════════════════════════════════════

def test_01_home_charge_waits_for_the_wallbox_and_wakes_the_link(app_ctx):
    from services import shelly_link as L
    from services.charge_kind import WALLBOX_WAIT_NOTE, waits_for_wallbox
    L._wecker.clear()
    _ladung_12_12()
    ls = _ladungen()
    pruefe('one charge', len(ls), 1)
    c = ls[0]
    pruefe('note says it waits, not "please check"', c.notes, WALLBOX_WAIT_NOTE)
    pruefe('flag stays (kWh still an estimate)', bool(c.needs_review), True)
    pruefe('waits for the wallbox', waits_for_wallbox(c), True)
    pruefe('link woken at once', L._wecker.is_set(), True)
    pruefe('a waiting charge exists', L.gibt_wartende(), True)


def test_02_the_reading_completes_it_with_meter_kwh_cost_and_times(app_ctx):
    from services import shelly_link as L
    from services.charge_kind import waits_for_wallbox
    _ladung_12_12()
    _messung(datetime(2026, 12, 12, 10, 11), datetime(2026, 12, 12, 11, 59, 51),
             18.392, 'm1212', eur=6.05)
    t = L.match_all(_cfg())
    pruefe('matched', t['matched'], 1)
    c = _ladungen()[0]
    pruefe('measured kWh', c.kwh_loaded, 18.392)
    pruefe('measured cost', c.total_cost, 6.05)
    pruefe('note: measured', c.notes, 'Automatisch erkannt · an der Wallbox gemessen')
    pruefe('flag cleared', bool(c.needs_review), False)
    pruefe('reading tied', c.wallbox_charge_id is not None, True)
    pruefe('no wallbox reason left', 'wallbox' in (c.review_reason or ''), False)
    pruefe('no longer waiting', waits_for_wallbox(c), False)
    pruefe('meter times (10:11-11:59), not the polls (10:41-12:11)',
           (c.charge_hour, c.charge_start_min, c.charge_end_hour, c.charge_end_min),
           (10, 11, 11, 59))
    pruefe('nothing waits any more', L.gibt_wartende(), False)


# ══════════════════════════════════════════════════════════════════════════
# 2  Deadline: "please check" only when the reading really is missing
# ══════════════════════════════════════════════════════════════════════════

def test_03_no_reading_after_30_min_turns_into_please_check(app_ctx):
    from services import shelly_link as L
    from services.charge_kind import NO_SESSION_NOTE, waits_for_wallbox
    _ladung_12_12()
    ende = datetime(2026, 12, 12, 12, 11)
    pruefe('29 min: still waiting',
           L.wartende_pruefen(0, now=ende + timedelta(minutes=29)), 0)
    pruefe('31 min, analyzer still settling a session: keeps waiting',
           L.wartende_pruefen(1, now=ende + timedelta(minutes=31)), 0)
    pruefe('31 min, nothing settling: now please check',
           L.wartende_pruefen(0, now=ende + timedelta(minutes=31)), 1)
    c = _ladungen()[0]
    pruefe('note asks again', c.notes, NO_SESSION_NOTE)
    pruefe('reason says the reading is missing',
           (c.review_reason or '').split(',').count('wallbox_missing'), 1)
    pruefe('not pending any more', 'wallbox_pending' in (c.review_reason or ''), False)
    pruefe('flag set', bool(c.needs_review), True)
    pruefe('not waiting', waits_for_wallbox(c), False)
    pruefe('a second pass changes nothing',
           L.wartende_pruefen(0, now=ende + timedelta(hours=5)), 0)
    # Self-healing: the reading arrives late after all.
    _messung(datetime(2026, 12, 12, 10, 11), datetime(2026, 12, 12, 11, 59, 51),
             18.392, 'm1212late')
    L.match_all(_cfg())
    c = _ladungen()[0]
    pruefe('late reading still completes it', bool(c.needs_review), False)
    pruefe('and clears the missing reason', 'wallbox' in (c.review_reason or ''), False)


def test_04_settling_session_waits_at_most_90_min(app_ctx):
    from services import shelly_link as L
    _ladung_12_12()
    ende = datetime(2026, 12, 12, 12, 11)
    pruefe('89 min with a settling session: waiting',
           L.wartende_pruefen(1, now=ende + timedelta(minutes=89)), 0)
    pruefe('91 min: please check', L.wartende_pruefen(1, now=ende + timedelta(minutes=91)), 1)


# ══════════════════════════════════════════════════════════════════════════
# 3  Only where a reading is to be expected
# ══════════════════════════════════════════════════════════════════════════

def test_05_charge_at_work_asks_as_before(app_ctx):
    from services.charge_kind import NO_SESSION_NOTE
    _ladung_12_12(ort=ARBEIT)
    c = _ladungen()[0]
    pruefe('away from the wallbox: please check, no waiting', c.notes, NO_SESSION_NOTE)


def test_06_link_off_asks_as_before(app_ctx):
    from services.charge_kind import NO_SESSION_NOTE
    _link_an(False)
    _ladung_12_12()
    pruefe('link off: please check', _ladungen()[0].notes, NO_SESSION_NOTE)


def test_07_car_not_bound_to_the_wallbox_asks_as_before(app_ctx):
    from models.database import db
    from services.charge_kind import NO_SESSION_NOTE
    _auto().wallbox_link_enabled = False
    db.session.commit()
    _ladung_12_12()
    pruefe('unbound car: please check', _ladungen()[0].notes, NO_SESSION_NOTE)


def test_08_link_switched_off_while_waiting_does_not_wait_for_ever(app_ctx):
    from services import shelly_link as L
    from services.charge_kind import NO_SESSION_NOTE
    _ladung_12_12()
    _link_an(False)
    res = {}
    L._frist(res, None)
    # Charge ended 12:11 on 12.12.2026 — "now" is long after.
    pruefe('expired', res.get('waiting_expired'), 1)
    pruefe('please check', _ladungen()[0].notes, NO_SESSION_NOTE)


# ══════════════════════════════════════════════════════════════════════════
# 4  09.12.: a SoC-jump charge waits the same way
# ══════════════════════════════════════════════════════════════════════════

def test_09_soc_jump_charge_waits_and_falls_back_to_its_own_note(app_ctx):
    import app as A
    from services import shelly_link as L
    from services.charge_kind import WALLBOX_WAIT_NOTE, SOC_RISE_NOTE
    _zeile(datetime(2026, 12, 9, 9, 8), 53, 247)
    neu = _zeile(datetime(2026, 12, 9, 10, 8), 67, 247)
    A._detect_auto_charge_from_soc_rise(neu)
    c = _ladungen()[0]
    pruefe('waits', c.notes, WALLBOX_WAIT_NOTE)
    pruefe('still knows it is a SoC jump', 'soc_jump' in c.review_reason, True)
    L.wartende_pruefen(0, now=datetime(2026, 12, 9, 10, 40))
    pruefe('falls back to the SoC-jump note', _ladungen()[0].notes, SOC_RISE_NOTE)


def test_10_soc_jump_charge_completed_by_the_09_12_reading(app_ctx):
    import app as A
    from services import shelly_link as L
    _zeile(datetime(2026, 12, 9, 9, 8), 53, 247)
    neu = _zeile(datetime(2026, 12, 9, 10, 8), 67, 247)
    A._detect_auto_charge_from_soc_rise(neu)
    _messung(datetime(2026, 12, 9, 9, 34), datetime(2026, 12, 9, 10, 3), 4.806, 'm0912',
             eur=1.58)
    L.match_all(_cfg())
    c = _ladungen()[0]
    pruefe('measured', (c.kwh_loaded, c.total_cost, bool(c.needs_review)), (4.806, 1.58, False))
    pruefe('meter times', (c.charge_hour, c.charge_start_min, c.charge_end_hour,
                           c.charge_end_min), (9, 34, 10, 3))


# ══════════════════════════════════════════════════════════════════════════
# 5  06.12.: the other household's reading — proven not ours, left open
# ══════════════════════════════════════════════════════════════════════════

def test_11_reading_this_car_cannot_have_taken_stays_open_with_the_reason(app_ctx):
    from services import shelly_link as L
    from models.database import WallboxCharge
    _zeile(datetime(2026, 12, 4, 17, 8), 64, 235)
    _zeile(datetime(2026, 12, 7, 13, 29), 58, 241, ort=WOANDERS)
    _messung(datetime(2026, 12, 6, 15, 36), datetime(2026, 12, 6, 17, 1), 14.992, 'm0612')
    L.match_all(_cfg())
    wc = WallboxCharge.query.filter_by(source_id='m0612').one()
    pruefe('not filed here', len(_ladungen()), 0)
    pruefe('open', wc.match_state, 'unmatched')
    pruefe('says why: this car did not take it',
           'did not take it' in (wc.match_note or ''), True)


def test_12_refutation_stays_silent_on_this_cars_real_charges(app_ctx):
    from services import shelly_link as L
    from models.database import WallboxCharge
    v = _auto()
    # 12.12.: 46 % -> 100 %, 8 km, 18.39 kWh
    _zeile(datetime(2026, 12, 12, 9, 41), 46, 273)
    _zeile(datetime(2026, 12, 12, 12, 11), 100, 281)
    _messung(datetime(2026, 12, 12, 10, 11), datetime(2026, 12, 12, 11, 59, 51),
             18.392, 'a')
    # 09.12.: 53 % -> 67 %, parked, 4.81 kWh
    _zeile(datetime(2026, 12, 7, 14, 38), 53, 247)
    _zeile(datetime(2026, 12, 9, 10, 8), 67, 247)
    _messung(datetime(2026, 12, 9, 9, 34), datetime(2026, 12, 9, 10, 3), 4.806, 'b')
    for sid in ('a', 'b'):
        wc = WallboxCharge.query.filter_by(source_id=sid).one()
        pruefe('own charge %s not refuted' % sid, L.widerlegt(wc, v), None)


def test_13_standby_top_up_is_never_refuted(app_ctx):
    """Full and parked for a day, the box tops up 2 kWh: no evidence against."""
    from services import shelly_link as L
    from models.database import WallboxCharge
    _zeile(datetime(2026, 12, 1, 8, 0), 100, 300)
    _zeile(datetime(2026, 12, 2, 8, 0), 99, 300)
    _messung(datetime(2026, 12, 1, 20, 0), datetime(2026, 12, 1, 20, 40), 2.0, 'standby')
    wc = WallboxCharge.query.filter_by(source_id='standby').one()
    pruefe('silent', L.widerlegt(wc, _auto()), None)


def test_14_the_other_household_matches_its_own_charge_on_06_12(app_ctx):
    """The second instance: its car has the AC charge 15:35-17:00, 33 -> 49 %."""
    from models.database import db, Charge, Vehicle, WallboxCharge
    from services import shelly_link as L
    v = _auto()
    v.name = 'Grosswagen'
    v.battery_kwh = 80.0
    db.session.commit()
    c = Charge(vehicle_id=v.id, date=datetime(2026, 12, 6).date(), charge_hour=15,
               charge_start_min=35, charge_end_hour=17, charge_end_min=0,
               charge_type='AC', soc_from=33, soc_to=49, kwh_loaded=14.0,
               location_lat=HEIM[0], location_lon=HEIM[1], location_name='Home',
               operator='Zuhause / privat')
    db.session.add(c)
    db.session.commit()
    _messung(datetime(2026, 12, 6, 15, 36), datetime(2026, 12, 6, 17, 1), 14.992, 'm0612')
    L.match_all(_cfg())
    wc = WallboxCharge.query.filter_by(source_id='m0612').one()
    pruefe('matched to its own charge', (wc.match_state, wc.charge_id), ('matched', c.id))


def test_15_a_charge_at_work_never_takes_a_home_reading(app_ctx):
    """Same clock, other place: on a shared box that clock may be the other car's."""
    from models.database import db, Charge, WallboxCharge
    from services import shelly_link as L
    v = _auto()
    c = Charge(vehicle_id=v.id, date=datetime(2026, 12, 7).date(), charge_hour=9,
               charge_start_min=0, charge_end_hour=11, charge_end_min=0,
               charge_type='AC', soc_from=40, soc_to=80, kwh_loaded=12.0,
               location_lat=ARBEIT[0], location_lon=ARBEIT[1], location_name='Work',
               operator='Arbeit')
    db.session.add(c)
    db.session.commit()
    _messung(datetime(2026, 12, 7, 10, 11), datetime(2026, 12, 7, 11, 59), 18.0, 'mw')
    L.match_all(_cfg())
    wc = WallboxCharge.query.filter_by(source_id='mw').one()
    pruefe('not matched', wc.match_state != 'matched', True)
    pruefe('work charge untouched', db.session.get(Charge, c.id).wallbox_charge_id, None)


# ══════════════════════════════════════════════════════════════════════════
# 6  Flag and note always agree
# ══════════════════════════════════════════════════════════════════════════

def test_16_confirming_in_the_edit_form_replaces_the_apps_note(app_ctx):
    from models.database import db, Charge
    from services.charge_kind import CONFIRMED_NOTE, NO_SESSION_NOTE
    _link_an(False)
    _ladung_12_12()
    c = _ladungen()[0]
    pruefe('starts asking', c.notes, NO_SESSION_NOTE)
    cl = app_ctx.test_client()
    r = cl.post('/edit/%d' % c.id, data={
        'date': '2026-12-12', 'charge_hour': '10', 'charge_end_hour': '12',
        'kwh_loaded': str(c.kwh_loaded), 'charge_type': 'AC',
        'soc_from': str(c.soc_from), 'soc_to': str(c.soc_to),
        'notes': NO_SESSION_NOTE,
    })
    pruefe('saved', r.status_code in (200, 302), True)
    db.session.expire_all()
    c = db.session.get(Charge, c.id)
    pruefe('flag cleared', bool(c.needs_review), False)
    pruefe('note no longer asks', c.notes, CONFIRMED_NOTE)


def test_17_a_note_a_person_typed_is_kept(app_ctx):
    from models.database import db, Charge
    _link_an(False)
    _ladung_12_12()
    c = _ladungen()[0]
    cl = app_ctx.test_client()
    cl.post('/edit/%d' % c.id, data={
        'date': '2026-12-12', 'charge_hour': '10', 'kwh_loaded': str(c.kwh_loaded),
        'charge_type': 'AC', 'notes': 'mit Oma geladen',
    })
    db.session.expire_all()
    pruefe('own text kept', db.session.get(Charge, c.id).notes, 'mit Oma geladen')


def test_18_heal_makes_old_rows_agree_and_gives_todays_charge_meter_times(app_ctx):
    from models.database import db, Charge, WallboxCharge, AppConfig
    from services import shelly_link as L
    from services.charge_kind import CONFIRMED_NOTE, SOC_RISE_NOTE
    v = _auto()
    # A confirmed auto charge still saying "please check" (seen on a live install).
    alt = Charge(vehicle_id=v.id, date=datetime(2026, 12, 9).date(), charge_hour=15,
                 charge_type='DC', soc_from=36, soc_to=81, kwh_loaded=43.0,
                 needs_review=False, notes=SOC_RISE_NOTE)
    # A person's note on a confirmed charge.
    eigen = Charge(vehicle_id=v.id, date=datetime(2026, 12, 8).date(), charge_hour=9,
                   charge_type='AC', kwh_loaded=5.0, needs_review=False,
                   notes='Automatisch erkannt? nein, von Hand')
    # 12.12.: adopted at 12:43 with the poll times 10:41-12:11.
    heute = Charge(vehicle_id=v.id, date=datetime(2026, 12, 12).date(), charge_hour=10,
                   charge_start_min=41, charge_end_hour=12, charge_end_min=11,
                   charge_type='AC', soc_from=41, soc_to=100, kwh_loaded=18.392,
                   needs_review=False, review_reason='ok',
                   notes='Automatisch erkannt · an der Wallbox gemessen')
    # 30.11.: adopted before the rule changed — keeps its times.
    frueher = Charge(vehicle_id=v.id, date=datetime(2026, 11, 30).date(), charge_hour=12,
                     charge_start_min=46, charge_end_hour=13, charge_end_min=46,
                     charge_type='AC', soc_from=47, soc_to=86, kwh_loaded=11.683,
                     needs_review=False,
                     notes='Automatisch erkannt · an der Wallbox gemessen')
    db.session.add_all([alt, eigen, heute, frueher])
    db.session.commit()
    for c, (an, aus), sid, applied in (
            (heute, (datetime(2026, 12, 12, 10, 11), datetime(2026, 12, 12, 11, 59, 51)),
             'h', datetime(2026, 12, 12, 12, 43)),
            (frueher, (datetime(2026, 11, 30, 11, 50), datetime(2026, 11, 30, 12, 58)),
             'f', datetime(2026, 11, 30, 13, 48))):
        wc = WallboxCharge(device_key='wb1', source_id=sid, start_ts=int(an.timestamp()),
                           end_ts=int(aus.timestamp()), energy_kwh=c.kwh_loaded,
                           match_state='matched', charge_id=c.id, vehicle_id=v.id,
                           applied_at=applied)
        db.session.add(wc)
        db.session.commit()
        c.wallbox_charge_id = wc.id
    db.session.commit()
    pruefe('first pass', L.heile_notizen_und_zeiten(), (1, 1))
    db.session.expire_all()
    pruefe('confirmed note', db.session.get(Charge, alt.id).notes, CONFIRMED_NOTE)
    pruefe('typed note kept', db.session.get(Charge, eigen.id).notes,
           'Automatisch erkannt? nein, von Hand')
    h = db.session.get(Charge, heute.id)
    pruefe('today: meter times', (h.charge_hour, h.charge_start_min, h.charge_end_hour,
                                  h.charge_end_min), (10, 11, 11, 59))
    f = db.session.get(Charge, frueher.id)
    pruefe('older entry untouched', (f.charge_hour, f.charge_start_min), (12, 46))
    pruefe('second pass does nothing', L.heile_notizen_und_zeiten(), (0, 0))
    pruefe('flags set', (bool(AppConfig.get(L._HEIL_NOTIZ_FLAG, '')),
                         bool(AppConfig.get(L._HEIL_ZEIT_FLAG, ''))), (True, True))


def test_19_history_shows_waiting_not_review(app_ctx):
    _ladung_12_12()
    cl = app_ctx.test_client()
    html = cl.get('/history').get_data(as_text=True)
    pruefe('waiting badge', 'bi-hourglass-split' in html, True)
    pruefe('no red review badge on the row',
           'bi-exclamation-triangle-fill"></i> Prüfen' in html
           or 'bi-exclamation-triangle-fill"></i> Review' in html, False)
    d = cl.get('/api/charges/%d' % _ladungen()[0].id).get_json()
    pruefe('API says pending', d.get('wallbox_pending'), True)
