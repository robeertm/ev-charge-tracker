# -*- coding: utf-8 -*-
"""Renault's / Dacia's own charging log, read and filed (issue #6).

* the connector reads the log through the real renault-api (only the network
  is replaced) when it is told to, and a car without a log still syncs;
* a session is filed once: not again, not after it was deleted, not over an
  entry somebody typed or confirmed — an open guess of the app becomes it;
* the app's own detectors leave a filed session alone.

All data is invented.
"""
import json
import os
import sys
import types
from datetime import date, datetime, timedelta, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

AKKU = 27.5
ETA = 0.9
DAY = datetime(2026, 12, 9)


def _at(h, m=0, days=0):
    return DAY + timedelta(days=days, hours=h, minutes=m)


def _s(a, b, kwh=5.9, soc=(50, 70)):
    return {'start': int(a.timestamp()), 'end': int(b.timestamp()), 'kwh': kwh,
            'soc_from': soc[0] if soc else None, 'soc_to': soc[1] if soc else None}


def _utc(dt):
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


# ══ 1  the connector ══════════════════════════════════════════════════

@pytest.fixture
def net(monkeypatch, tmp_path):
    pytest.importorskip('renault_api')
    sys.path.insert(0, os.path.join(ROOT, 'tests'))
    import _renault_fake as fake
    from services.vehicle import connector_renault as cr
    monkeypatch.setattr(cr, 'STATE_DIR', str(tmp_path / 'renault'))
    cr._reset_memory()
    yield fake.install(monkeypatch.setattr, deep=True)
    cr._reset_memory()


def _conn():
    from services.vehicle import connector_renault as cr
    return cr.RenaultConnector({'username': 'owner@example.invalid', 'password': 'pw',
                                'locale': 'fr_FR', 'vin': ''})


def _log(*extra):
    return {'charges': [
        {'chargeStartDate': '2026-10-15T20:10:00Z', 'chargeEndDate': '2026-10-15T22:25:00Z',
         'chargeStartBatteryLevel': 50, 'chargeEndBatteryLevel': 70,
         'chargeEnergyRecovered': 5.9, 'chargeDuration': 135, 'chargeEndStatus': 'ok'},
    ] + list(extra)}


def test_the_log_is_read_when_asked_for(net):
    net['charges'] = _log(
        {'chargeStartDate': '2026-10-16T20:10:00Z', 'chargeEnergyRecovered': 1.0},     # running
        {'chargeStartDate': '2026-10-14T20:10:00Z', 'chargeEndDate': '2026-10-14T20:11:00Z',
         'chargeEnergyRecovered': 0},                                                  # nothing in
        {'chargeStartDate': '2026-10-13T21:00:00Z', 'chargeEndDate': '2026-10-13T20:00:00Z',
         'chargeEnergyRecovered': 2.0},                                                # backwards
        {'chargeStartDate': 'soon', 'chargeEndDate': None, 'chargeEnergyRecovered': 'x'},
        None)
    c = _conn()
    c.charge_days = 90
    assert c.get_status().soc_percent == 63
    want = int(datetime(2026, 10, 15, 20, 10, tzinfo=timezone.utc).timestamp())
    assert c.charge_sessions == [{'start': want, 'end': want + 135 * 60, 'kwh': 5.9,
                                  'soc_from': 50, 'soc_to': 70}]
    asked, = net['charges_asked']
    days = [datetime.strptime(asked[k], '%Y%m%d') for k in ('start', 'end')]
    assert (days[1] - days[0]).days == 90


def test_without_being_told_nothing_is_asked(net):
    net['charges'] = _log()
    c = _conn()
    c.get_status()
    assert net['charges_asked'] == [] and c.charge_sessions is None


NOT_FOUND = json.dumps({'errors': [{'errorCode': 'err.func.wired.notFound',
                                    'errorMessage': 'Not Found VF1AG000000000001'}]})


@pytest.mark.parametrize('answer', [NOT_FOUND, RuntimeError('404 for VF1AG000000000001'),
                                    {}, {'charges': None}])
def test_a_car_without_a_log_still_syncs(net, answer, caplog):
    net['charges'] = answer
    c = _conn()
    c.charge_days = 90
    with caplog.at_level('INFO'):
        assert c.get_status().soc_percent == 63
    assert len(net['charges_asked']) == 1 and c.charge_sessions is None
    line = [r.getMessage() for r in caplog.records if 'charging log' in r.getMessage()]
    assert len(line) == 1 and 'VF1AG' not in line[0]


def test_an_empty_log_is_an_answer(net):
    c = _conn()
    c.charge_days = 30
    c.get_status()
    assert len(net['charges_asked']) == 1 and c.charge_sessions == []


def test_an_impossible_battery_level_is_left_empty():
    from services.vehicle.connector_renault import parse_charges
    raw = _log()['charges'][0]
    for a, b in ((255, 70), (None, 70), (70, 50)):
        got = parse_charges([dict(raw, chargeStartBatteryLevel=a, chargeEndBatteryLevel=b)])
        assert (got[0]['soc_from'], got[0]['soc_to'], got[0]['kwh']) == (None, None, 5.9)


# ══ 2  filing ═════════════════════════════════════════════════════════

@pytest.fixture
def app(monkeypatch):
    from flask import Flask
    from models.database import db, Vehicle
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
        v = Vehicle(name='Small car', is_archived=False, auto_sync=True, api_brand='renault',
                    api_username='owner@example.invalid', api_password='pw', battery_kwh=AKKU)
        db.session.add(v)
        db.session.commit()
        yield a


def _file(*sessions):
    from services.renault_charge_import import import_sessions
    return import_sessions(1, list(sessions), AKKU, ETA)


def _rows():
    from models.database import Charge
    return Charge.query.order_by(Charge.date, Charge.charge_hour, Charge.charge_start_min).all()


def _add(a, b, **kw):
    from models.database import db, Charge
    from services import charge_kind as ck
    f = dict(vehicle_id=1, date=a.date(), charge_hour=a.hour, charge_start_min=a.minute,
             charge_end_hour=b.hour, charge_end_min=b.minute, soc_from=50, soc_to=70,
             kwh_loaded=6.11, loss_kwh=0.61, charge_type='AC', needs_review=True,
             notes=ck.NO_SESSION_NOTE)
    f.update(kw)
    c = Charge(**f)
    db.session.add(c)
    db.session.commit()
    return c


def test_a_session_is_filed_once(app):
    s = _s(_at(20, 10), _at(22, 25))
    assert _file(s)['new'] == 1
    r, = _rows()
    assert (r.date, r.charge_hour, r.charge_start_min, r.charge_end_hour, r.charge_end_min) \
        == (date(2026, 12, 9), 20, 10, 22, 25)
    assert (r.kwh_loaded, r.soc_from, r.soc_to, r.charge_type) == (5.9, 50, 70, 'AC')
    assert r.needs_review and r.notes.startswith('renault-charge:%d-%d · 20:10–22:25' % (s['start'], s['end']))
    n = _file(s, _s(_at(20, 0, 1), _at(21, 0, 1), 3.95, (70, 83)))
    assert (n['new'], n['known']) == (1, 1) and len(_rows()) == 2


def test_a_deleted_session_stays_deleted_and_a_corrected_one_corrected(app):
    from models.database import db
    a, b = _s(_at(8), _at(9)), _s(_at(20), _at(22))
    _file(a, b)
    first, second = _rows()
    db.session.delete(first)
    second.kwh_loaded, second.notes, second.date = 6.8, 'my own note', date(2026, 12, 1)
    db.session.commit()
    assert _file(a, b) == {'new': 0, 'taken_over': 0, 'known': 2, 'overlap': 0, 'implausible': 0}
    r, = _rows()
    assert (r.kwh_loaded, r.notes) == (6.8, 'my own note')


def test_an_open_guess_becomes_the_session(app):
    old = _add(_at(20, 40), _at(22, 40), odometer=247, co2_g_per_kwh=310)
    piece = _add(_at(20, 20), _at(20, 35), soc_from=50, soc_to=53, kwh_loaded=0.9)
    ids = old.id, piece.id
    assert _file(_s(_at(20, 10), _at(22, 25)))['taken_over'] == 1
    r, = _rows()
    assert r.id == ids[0]
    assert (r.kwh_loaded, r.charge_hour, r.charge_start_min, r.charge_end_min) == (5.9, 20, 10, 25)
    assert (r.odometer, r.co2_g_per_kwh) == (247, 310)
    assert r.loss_kwh != 0.61 and 'renault-charge:' in r.notes and r.needs_review


@pytest.mark.parametrize('kw', [
    {'needs_review': False},                                   # confirmed
    {'notes': 'typed by hand'},                                # typed, still open
    {'wallbox_charge_id': 7},                                  # measured
    {'invoice_mark': 'price'},                                 # billed
    {'notes': None, 'needs_review': False, 'charge_hour': None, 'charge_start_min': None,
     'charge_end_hour': None, 'charge_end_min': None},         # only a date
    {'notes': None, 'needs_review': False, 'charge_hour': 21, 'charge_start_min': None,
     'charge_end_hour': 22, 'charge_end_min': None},           # whole hours
])
def test_the_owners_entry_wins(app, kw):
    c = _add(_at(20, 30), _at(22, 30), **kw)
    before = c.to_dict()
    assert _file(_s(_at(20, 10), _at(22, 25)))['overlap'] == 1
    r, = _rows()
    assert r.to_dict() == before


def test_a_whole_hour_entry_covers_its_hour(app):
    _add(_at(13), _at(13), needs_review=False, notes=None, charge_start_min=None,
         charge_end_hour=None, charge_end_min=None)
    assert _file(_s(_at(13, 40), _at(15, 20)))['overlap'] == 1


def test_a_charge_resumed_after_two_minutes_is_not_lost(app):
    assert _file(_s(_at(10), _at(11), 2.4, (50, 58)), _s(_at(11, 2), _at(12), 2.3, (58, 66)))['new'] == 2
    assert [r.kwh_loaded for r in _rows()] == [2.4, 2.3]


def _parts():
    """One charge of an hourly read car, the way Renault logged it: four
    sessions. The app first saw it charging at 12:46."""
    return [_s(_at(11, 49), _at(12, 28), 6.05, (48, 70)), _s(_at(12, 29), _at(12, 31), 0.25, (70, 71)),
            _s(_at(12, 31), _at(12, 36), 0.8, (71, 74)), _s(_at(12, 37), _at(12, 58), 3.3, (74, 86))]


@pytest.mark.parametrize('note', ['Automatisch erkannt · an der Wallbox gemessen',
                                  'Automatisch erkannt · bestätigt'])
def test_parts_of_a_charge_the_app_saw_late_are_not_other_charges(app, note):
    _poll(_at(11, 46), 48)
    _add(_at(12, 46), _at(13, 46), soc_from=47, soc_to=86, kwh_loaded=11.683,
         needs_review=False, notes=note, wallbox_charge_id=4)
    n = _file(*_parts())
    assert (n['new'], n['overlap']) == (0, 4) and len(_rows()) == 1


def test_an_open_guess_seen_late_becomes_the_parts(app):
    _poll(_at(11, 46), 48)
    _add(_at(12, 46), _at(13, 46), soc_from=47, soc_to=86, kwh_loaded=11.6)
    n = _file(*_parts())
    assert (n['taken_over'], n['new']) == (1, 3)
    assert round(sum(r.kwh_loaded for r in _rows()), 2) == 10.4


def test_a_charge_that_was_over_before_the_last_poll_is_another_one(app):
    _poll(_at(11, 46), 48)
    _add(_at(12, 46), _at(13, 46), needs_review=False, wallbox_charge_id=4,
         notes='Automatisch erkannt · an der Wallbox gemessen')
    assert _file(_s(_at(9), _at(10), 3.0, (60, 70)))['new'] == 1


def test_another_car_and_impossible_energy(app):
    from models.database import db, Vehicle
    db.session.add(Vehicle(name='Other', is_archived=False))
    db.session.commit()
    _add(_at(20), _at(22), vehicle_id=2, needs_review=False)
    n = _file(_s(_at(20), _at(22)), _s(_at(1), _at(2), 40.0))
    assert (n['new'], n['implausible']) == (1, 1)


def test_fast_charge_and_missing_battery_level(app):
    _file(_s(_at(12), _at(12, 25), 17.0, (15, 75)), _s(_at(18), _at(19), 2.0, None))
    fast, plain = _rows()
    assert fast.charge_type == 'DC' and fast.kwh_loaded == 17.0
    assert plain.charge_type == 'AC' and plain.soc_from is None and plain.kwh_loaded == 2.0


def _car(**kw):
    from models.database import db, Vehicle
    v = db.session.get(Vehicle, 1)
    for k, x in kw.items():
        setattr(v, k, x)
    db.session.commit()


# 24 % in 23:55 min with 5.95 kWh: 14.9 kW, more than an 11 kW charger gives.
SLOW_DC = (_at(12), _at(12, 23) + timedelta(seconds=55), 5.95, (56, 80))


@pytest.mark.parametrize('car, kind', [
    (dict(brand='Renault', model='Twingo E-Tech'), 'DC'),              # known: 11 kW at most
    (dict(name='Twingo'), 'DC'),
    (dict(model='Twingo Electric', battery_kwh=21.4), 'AC'),           # the older one: 22 kW
    (dict(model='Twingo E-Tech', battery_kwh=None), 'AC'),             # which one?
    (dict(brand='Renault', model='Megane E-Tech'), 'AC'),              # 22 kW version exists
    (dict(model='Twingo E-Tech', max_ac_kw=22.0), 'AC'),               # the owner's figure wins
    (dict(model='Megane E-Tech', max_ac_kw=11.0), 'DC'),
])
def test_a_slow_fast_charge_by_the_cars_own_charger(app, car, kind):
    _car(**car)
    _file(_s(*SLOW_DC))
    row, = _rows()
    assert (row.charge_type, row.kwh_loaded, row.needs_review) == (kind, 5.95, True)
    assert ('dc_over_car' in row.review_reason) == (kind == 'DC')


@pytest.mark.parametrize('minutes, kwh, soc', [
    (109, 15.9, (40, 99)), (5, 0.8, (71, 74)), (39, 6.05, (48, 70)), (29, 4.2, (53, 68)),
])
def test_charges_at_an_11_kw_wallbox_stay_ac(app, minutes, kwh, soc):
    _car(model='Twingo E-Tech')
    _file(_s(_at(12), _at(12, minutes), kwh, soc))
    row, = _rows()
    assert row.charge_type == 'AC' and 'power_unsure' not in (row.review_reason or '')


def test_a_jump_of_the_battery_level_is_not_a_fast_charge(app):
    _car(model='Twingo E-Tech')
    _file(_s(_at(12), _at(12, 20), 3.0, (78, 100)))         # 9 kW by energy, 18 kW by SoC
    row, = _rows()
    assert row.charge_type == 'AC' and row.needs_review
    assert 'power_unsure:18' in row.review_reason


# ══ 3  when it is asked ═══════════════════════════════════════════════

def test_ninety_days_until_it_worked_then_thirty_every_six_hours(app, monkeypatch):
    from services import renault_charge_import as R
    now = [1_800_000_000.0]
    monkeypatch.setattr(R.time, 'time', lambda: now[0])
    assert R.days_to_ask(1) == 90
    R.mark_asked(1, False)
    assert R.days_to_ask(1) is None and R.days_to_ask(1, force=True) == 90
    now[0] += 6 * 3600 + 1
    assert R.days_to_ask(1) == 90
    R.mark_asked(1, True)
    now[0] += 6 * 3600 + 1
    assert R.days_to_ask(1) == 30 and R.days_to_ask(2) == 90


def test_the_background_sync_files_the_log(app, net, monkeypatch):
    """The real connector and the real sync loop; only the network and the
    status row are stand-ins."""
    from services.vehicle import connector_renault as cr, sync_service as S
    import services.vehicle as pkg
    monkeypatch.setattr(pkg, 'get_connector', lambda brand, creds: cr.RenaultConnector(creds))
    fake_app = types.ModuleType('app')
    fake_app._save_vehicle_sync = lambda status, kwh, raw_json='', vehicle_id=None: object()
    fake_app._get_charge_efficiency = lambda vehicle_id=None: ETA
    monkeypatch.setitem(sys.modules, 'app', fake_app)
    import services.co2_backfill as bf
    monkeypatch.setattr(bf, 'start_backfill', lambda app: None)
    net['charges'] = _log()
    S._do_sync(app)
    S._do_sync(app)
    assert len(net['charges_asked']) == 1          # the second read is too soon
    r, = _rows()
    assert r.kwh_loaded == 5.9 and r.vehicle_id == 1


# ══ 4  the app's own detectors ════════════════════════════════════════

@pytest.fixture
def full(fresh_app_modules, tmp_path):
    fresh_app_modules(('app', 'config'), EV_DATA_DIR=str(tmp_path),
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'renault-charges-test')
    from app import create_app
    a = create_app()
    with a.app_context():
        from models.database import db, Vehicle
        v = Vehicle.query.order_by(Vehicle.id.asc()).first()
        v.name, v.battery_kwh, v.is_archived, v.api_brand = 'Small car', AKKU, False, 'renault'
        db.session.commit()
        assert v.id == 1
        yield a


def _poll(when, soc, charging=False):
    from models.database import db, VehicleSync
    s = VehicleSync(vehicle_id=1, timestamp=when, soc_percent=soc, odometer_km=247,
                    is_charging=charging)
    db.session.add(s)
    db.session.commit()
    return s


def _state():
    return [(r.id, r.kwh_loaded, r.soc_from, r.soc_to, r.charge_hour, r.charge_end_hour, r.notes)
            for r in _rows()]


def test_the_charging_window_leaves_a_filed_session_alone(full):
    import app as A
    _file(_s(_at(20, 10), _at(22, 25)))
    before = _state()
    _poll(_at(20, 0), 50)
    _poll(_at(20, 30), 53, True)
    _poll(_at(22, 0), 68, True)
    A._detect_auto_charge(_poll(_at(22, 30), 71))
    assert _state() == before


def test_the_window_begins_at_the_last_poll_without_charging(full):
    import app as A
    _file(_s(_at(11, 49), _at(12, 28), 6.05, None))         # no battery level: time only
    before = _state()
    _poll(_at(11, 46), 48)
    _poll(_at(12, 46), 74, True)
    A._detect_auto_charge(_poll(_at(13, 46), 86))
    assert _state() == before


def test_a_session_from_the_evening_before_is_the_same_charge(full):
    import app as A
    _file(_s(_at(22, 30), _at(5, 0, 1), 12.0, (20, 62)))
    before = _state()
    _poll(_at(22, 0), 20)
    _poll(_at(0, 30, 1), 33, True)                  # first poll that saw it: next day
    A._detect_auto_charge(_poll(_at(5, 30, 1), 62))
    assert _state() == before


def test_the_soc_jump_leaves_a_filed_session_alone(full):
    import app as A
    _file(_s(_at(20, 10), _at(22, 25)))
    before = _state()
    _poll(_at(20, 0), 50)
    A._detect_auto_charge_from_soc_rise(_poll(_at(23, 0), 71))
    assert _state() == before


def test_a_session_without_battery_level_blocks_only_its_own_charge(full):
    import app as A
    _file(_s(_at(8), _at(9), 2.0, None))
    _poll(_at(20, 0), 50)
    A._detect_auto_charge_from_soc_rise(_poll(_at(23, 0), 71))
    rows = _rows()
    assert len(rows) == 2 and rows[0].kwh_loaded == 2.0
    # ... and Renault's figures for that one arrive with the next log
    assert _file(_s(_at(20, 10), _at(22, 25)))['taken_over'] == 1
    assert [r.kwh_loaded for r in _rows()] == [2.0, 5.9]


def test_the_healing_pass_keeps_renaults_energy(full):
    import app as A
    now = datetime.now().replace(second=0, microsecond=0)
    a = now - timedelta(hours=5)
    _file(_s(a, a + timedelta(hours=2), 5.9))
    A.heal_auto_charges(vehicle_id=1, days=2)
    assert _rows()[0].kwh_loaded == 5.9


def test_sync_now_files_the_log_and_keeps_its_answer(full, net, monkeypatch):
    from models.database import db, Vehicle
    from services.vehicle import connector_renault as cr
    import services.vehicle as pkg
    v = db.session.get(Vehicle, 1)
    v.api_username, v.api_password = 'owner@example.invalid', 'pw'
    db.session.commit()
    monkeypatch.setattr(pkg, 'get_connector', lambda brand, creds: cr.RenaultConnector(creds))
    net['charges'] = _log()
    r = full.test_client().post('/api/trips/sync_now')
    body = json.loads(r.data)
    assert r.status_code == 200 and body['ok'] and set(body) == {
        'ok', 'brand', 'mate', 'has_location', 'lat', 'lon', 'soc', 'odometer', 'timestamp'}
    assert [c.kwh_loaded for c in _rows()] == [5.9]
