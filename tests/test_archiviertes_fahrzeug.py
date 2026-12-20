# -*- coding: utf-8 -*-
"""An archived car shows its own last data and nothing of the active car
(v3.0.280).

Found on a real two-car installation (archived Kia, active newer car): with
the Kia picked, the dashboard asked the vendor account for it on every load
("no vehicle in the account") and showed "Sync OK / Cached / Live", the
"position and trip log stalled for 40 days ... 12 V ... force refresh"
banner, a "SoH" of 80 → 131 % that was a three-month energy counter drawn
into the range tile above it, and the log page streamed the active car's
live lines. These tests pin the archived state, the filtering both ways and
the self-heal of the stored data.
"""
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import (db, AppConfig, Charge, ParkingEvent,  # noqa: E402
                             Vehicle, VehicleSync)


@pytest.fixture
def app():
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
        yield a
        db.session.remove()
        db.drop_all()


def _raw(total, soh=None):
    """The vendor answer as the Kia/Hyundai connector stores it."""
    return json.dumps({'ev_battery_soh_percentage': soh,
                       'total_power_consumed': total}, default=str)


def _two_cars():
    old = Vehicle(name='Old Car', api_brand='kia', battery_kwh=64.8,
                  is_archived=True, acquired_at=date(2021, 7, 2),
                  retired_at=date(2026, 11, 9))
    new = Vehicle(name='New Car', api_brand='homeassistant', battery_kwh=80.0,
                  acquired_at=date(2026, 11, 2))
    db.session.add_all([old, new]); db.session.commit()
    t0 = datetime(2026, 10, 1, 8)
    for i in range(40):                               # Oct 1 → Nov 9
        db.session.add(VehicleSync(
            vehicle_id=old.id, timestamp=t0 + timedelta(days=i),
            soc_percent=50 + i % 40, odometer_km=93000 + 10 * i,
            estimated_range_km=200 + i, battery_12v_percent=55,
            location_lat=51.1, location_lon=13.9,
            battery_soh_percent=round(700000 / 10 / 1000 / 64.8 * 100, 1),
            raw_json=_raw(700000)))
    for i in range(5):
        db.session.add(VehicleSync(
            vehicle_id=new.id, timestamp=datetime(2026, 12, 15, 8) + timedelta(days=i),
            soc_percent=70, odometer_km=1000 + 30 * i, estimated_range_km=380))
    db.session.commit()
    return old, new


# ── the archived state ─────────────────────────────────────────────────
def test_archive_info_and_last_values_are_the_cars_own(app):
    from services import vehicle_archive as A
    old, new = _two_cars()
    assert A.info(new.id) is None
    info = A.info(old.id)
    assert info['since'] == '2026-11-09' and info['since_text'] == '09.11.2026'
    assert info['last_data_at'].startswith('2026-11-09')
    vals = A.last_values(old.id)
    assert vals['odometer_km'] == 93390 and vals['synced_at'].startswith('2026-11-09')
    assert vals['lat'] == 51.1


def test_history_window_of_an_archived_car_ends_at_its_last_data(app):
    from services.stats_service import get_vehicle_history
    old, new = _two_cars()
    h = get_vehicle_history(days=30, vehicle_id=old.id)
    assert h is not None and h['summary']['count'] == 31      # Oct 10 → Nov 9
    assert all(ts < '2026-11-10' for ts in h['series']['timestamps'])
    # the active car keeps the window from today
    hn = get_vehicle_history(days=30, vehicle_id=new.id)
    assert hn is None or all(ts >= '2026-12' for ts in hn['series']['timestamps'])


def test_parking_events_filtered_before_the_limit(app):
    from services.trips_service import get_parking_events
    old, new = _two_cars()
    db.session.add(ParkingEvent(vehicle_id=old.id, arrived_at=datetime(2026, 5, 1),
                                lat=51.0, lon=13.0))
    for i in range(5):
        db.session.add(ParkingEvent(vehicle_id=new.id, arrived_at=datetime(2026, 12, 1 + i),
                                    lat=51.0, lon=13.0))
    db.session.commit()
    got = get_parking_events(limit=3, vehicle_id=old.id)
    assert [e.vehicle_id for e in got] == [old.id]


def test_weather_correlation_takes_only_the_picked_car(app, monkeypatch):
    from services import weather_service as W
    old, new = _two_cars()
    db.session.add(Charge(vehicle_id=old.id, date=date(2026, 10, 5), kwh_loaded=40.0,
                          charge_type='AC'))
    db.session.add(Charge(vehicle_id=new.id, date=date(2026, 12, 5), kwh_loaded=55.0,
                          charge_type='AC'))
    db.session.commit()
    monkeypatch.setattr(W, '_get_home_coords', lambda: (51.0, 13.0))
    monkeypatch.setattr(W, 'fetch_range', lambda a, b, lat, lon: {
        d.isoformat(): 5.0 for d in (date(2026, 10, 5), date(2026, 12, 5))})
    rows = W.get_consumption_temperature_correlation(vehicle_id=old.id)
    assert [r['label'] for r in rows] == ['10/2026'] and rows[0]['kwh'] == 40.0
    rows = W.get_consumption_temperature_correlation(vehicle_id=new.id)
    assert [r['label'] for r in rows] == ['12/2026']


# ── the log follows the car ────────────────────────────────────────────
def test_log_lines_carry_the_car_and_filter_both_ways():
    from services import log_service as L
    L.install()
    L.clear()
    lg = logging.getLogger('test.archiv')
    lg.setLevel(logging.INFO)
    lg.info('app line')
    with L.vehicle_context(1):
        lg.info('old car line')
    with L.vehicle_context(2):
        lg.info('new car line')
    msgs = lambda es: [e['message'] for e in es if e['logger'] == 'test.archiv']
    assert msgs(L.get_entries(vehicle_id=2)) == ['app line', 'new car line']
    assert msgs(L.get_entries(vehicle_id=1, only_vehicle=True)) == ['old car line']
    assert msgs(L.get_entries()) == ['app line', 'old car line', 'new car line']


# ── self-heal ──────────────────────────────────────────────────────────
def test_counter_soh_is_cleared_with_protocol_native_soh_stays(app):
    from sqlalchemy import text
    from services import vehicle_data_heal as H
    old, new = _two_cars()
    native = VehicleSync(vehicle_id=old.id, timestamp=datetime(2026, 9, 1),
                         battery_soh_percent=96.0, raw_json=_raw(650000, soh=96.0))
    odd = VehicleSync(vehicle_id=old.id, timestamp=datetime(2026, 9, 2),
                      battery_soh_percent=95.0, raw_json=_raw(650000))  # ≠ 64.8 kWh
    db.session.add_all([native, odd]); db.session.commit()
    calls = []
    r = H.run(backup_fn=lambda: calls.append(1) or 'copy')
    assert r['derived_soh'] == {'cleared': 40, 'kept': 1, 'unclear': 0}
    assert calls == [1] and r['backup'] == 'copy'
    assert VehicleSync.query.filter(VehicleSync.vehicle_id == old.id,
                                    VehicleSync.battery_soh_percent.isnot(None)).count() == 2
    logged = db.session.execute(text(
        "SELECT count(*), min(old_value) FROM data_heal_log WHERE kind='derived_soh'")).one()
    assert logged[0] == 40 and float(logged[1]) == 108.0
    assert json.loads(AppConfig.get('data_heal_last'))['derived_soh']['cleared'] == 40
    # idempotent: a second start changes nothing and takes no copy
    r2 = H.run(backup_fn=lambda: calls.append(2))
    assert r2['derived_soh']['cleared'] == 0 and calls == [1]


def test_counter_soh_with_a_former_battery_setting_is_found_by_its_fingerprint(app):
    from services import vehicle_data_heal as H
    v = Vehicle(name='Kona', api_brand='hyundai', battery_kwh=77.4)
    db.session.add(v); db.session.commit()
    for i in range(25):                 # configured 72.6 kWh back then
        tot = 1_050_000 + 3000 * i
        db.session.add(VehicleSync(vehicle_id=v.id, timestamp=datetime(2026, 8, 1) + timedelta(hours=i),
                                   battery_soh_percent=round(tot / 10 / 1000 / 72.6 * 100, 1),
                                   raw_json=_raw(tot)))
    # a lone value with no fingerprint stays
    db.session.add(VehicleSync(vehicle_id=v.id, timestamp=datetime(2026, 9, 1),
                               battery_soh_percent=97.0, raw_json=_raw(800000)))
    db.session.commit()
    r = H.clear_derived_soh(dry_run=True)
    assert r['cleared'] == 25 and r['kept'] == 1, r


def test_rows_after_retirement_move_only_with_odometer_proof(app):
    from services import vehicle_data_heal as H
    old, new = _two_cars()
    wrong = VehicleSync(vehicle_id=old.id, timestamp=datetime(2026, 12, 1, 9),
                        odometer_km=210, soc_percent=60)              # 210 km after 93 390
    unclear = VehicleSync(vehicle_id=old.id, timestamp=datetime(2026, 12, 2, 9),
                          soc_percent=61)                             # no odometer
    charge = Charge(vehicle_id=old.id, date=date(2026, 12, 3), kwh_loaded=40,
                    odometer=260, charge_type='AC')
    same_day = Charge(vehicle_id=old.id, date=date(2026, 11, 9), kwh_loaded=30,
                      odometer=93390, charge_type='AC')                # on the day: stays
    db.session.add_all([wrong, unclear, charge, same_day]); db.session.commit()
    r = H.run()
    assert r['after_retirement']['moved'] == {'vehicle_syncs': 1, 'charges': 1}
    assert r['after_retirement']['unclear'] == {'vehicle_syncs': 1}
    assert db.session.get(VehicleSync, wrong.id).vehicle_id == new.id
    assert db.session.get(Charge, charge.id).vehicle_id == new.id
    assert db.session.get(VehicleSync, unclear.id).vehicle_id == old.id
    assert db.session.get(Charge, same_day.id).vehicle_id == old.id
    assert H.run()['after_retirement']['moved'] == {}


def test_no_successor_when_two_cars_were_active(app):
    from services import vehicle_data_heal as H
    old, new = _two_cars()
    db.session.add(Vehicle(name='Third', api_brand='skoda_api', acquired_at=date(2026, 1, 1)))
    db.session.add(VehicleSync(vehicle_id=old.id, timestamp=datetime(2026, 12, 1),
                               odometer_km=210))
    db.session.commit()
    r = H.reassign_after_retirement(dry_run=True)
    assert r['moved'] == {} and r['unclear'] == {'vehicle_syncs': 1}


# ── rendered pages (subprocess: ``config`` fixes DATA_DIR at import) ────
_SCRIPT = r"""
import json, logging, re, sys
from datetime import date, datetime, timedelta
sys.path.insert(0, %(root)r)
from app import create_app
from models.database import db, AppConfig, Vehicle, VehicleSync, Charge, EnergyDay
import services.vehicle as SV
calls = []
def _no_vendor(*a, **k):
    calls.append(a[:1])
    raise RuntimeError('vendor must not be asked')
SV.get_connector = _no_vendor
app = create_app()
c = app.test_client()
with app.app_context():
    AppConfig.set('vehicle_sync_enabled', 'false')
    old = Vehicle.query.order_by(Vehicle.id).first()
    old.name, old.model, old.api_brand = 'Old Car', 'Old Model', 'kia'
    old.api_username, old.api_password, old.auto_sync = 'u', 'p', False
    old.battery_kwh = 64.8
    new = Vehicle(name='New Car', api_brand='homeassistant', api_username='http://127.0.0.1:9',
                  api_password='dummy', auto_sync=False, battery_kwh=80.0)
    db.session.add(new); db.session.commit()
    oid, nid = old.id, new.id
    t0 = datetime(2026, 10, 20, 8)
    for i in range(20):
        db.session.add(VehicleSync(vehicle_id=oid, timestamp=t0 + timedelta(days=i),
                                   soc_percent=89, odometer_km=93500 + i,
                                   estimated_range_km=310, battery_12v_percent=40,
                                   location_lat=51.1, location_lon=13.9))
    for i in range(10):
        db.session.add(VehicleSync(vehicle_id=nid, timestamp=datetime.now() - timedelta(hours=10 - i),
                                   soc_percent=70, odometer_km=1100 + i, estimated_range_km=380,
                                   location_lat=52.5, location_lon=13.4))
    db.session.add(Charge(vehicle_id=oid, date=date(2026, 11, 8), kwh_loaded=34.0,
                          odometer=93537, charge_type='AC', eur_per_kwh=0.3, total_cost=10.2))
    db.session.add(Charge(vehicle_id=nid, date=date.today() - timedelta(days=1), kwh_loaded=55.0,
                          odometer=1145, charge_type='DC', eur_per_kwh=0.5, total_cost=27.5))
    for i in range(3):
        db.session.add(EnergyDay(vehicle_id=nid, day=date.today() - timedelta(days=3 + i),
                                 km=50.0, kwh_drive=9.0, kwh_park=0.5, kwh_total=9.5))
    old.is_archived, old.retired_at = True, date(2026, 11, 9)
    db.session.commit()
    from app import mirror_primary_vehicle_to_legacy_config
    mirror_primary_vehicle_to_legacy_config(new); db.session.commit()

from services.log_service import vehicle_context
lg = logging.getLogger('archtest')
with vehicle_context(nid):
    lg.warning('NEWCAR-LIVE-LINE')
with vehicle_context(oid):
    lg.warning('OLDCAR-LINE')

res = {}
c.post('/api/vehicles/select', json={'vehicle_id': oid})
h = c.get('/').get_data(as_text=True)
res['old_dash'] = {
    'archived_card': 'id="vehicleArchivedCard"' in h,
    'archived_line': re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', h[h.find('id="vehicleArchivedLine"'):][:400])),
    'live_card': 'id="vehicleLiveCard"' in h, 'force_btn': 'id="btnForceVehicle"' in h,
    'health_poll': 'pollSyncHealth' in h, 'new_name': 'New Car' in re.sub(
        r'(?s)<li><a class="dropdown-item vehicle-picker-item.*?</li>', '', h),
    'map_when': 'id="vhMapWhen"' in h,
}
res['old_status'] = c.get('/api/vehicle/status').get_json()
res['old_health'] = c.get('/api/sync/health').get_json()
res['old_sync_now'] = c.post('/api/trips/sync_now').status_code
lh = c.get('/logs').get_data(as_text=True)
res['old_logs'] = {'notice': 'id="logsArchived"' in lh, 'rows': lh.count('<tr>') - 1,
                   'stream': 'id="logView"' in lh}
res['old_api_logs'] = [e['message'] for e in c.get('/api/logs').get_json()['entries']
                       if e['logger'] == 'archtest']
eh = c.get('/report/energy').get_data(as_text=True)
res['old_energy'] = {'new_name': '· New Car' in eh, 'old_name': '· Old Car' in eh}
ih = c.get('/input').get_data(as_text=True)
res['old_input_hint'] = re.findall(r'name="odometer"[^>]*placeholder="([^"]*)"', ih) or \
    re.findall(r'placeholder="([^"]*)"[^>]*name="odometer"', ih)
oh = c.get('/obd').get_data(as_text=True)
_sel = oh[oh.find('name="vehicle"'):]
_sel = _sel[:_sel.find('</select>')]
res['old_obd_selected'] = re.findall(r'<option value="(\d+)"[^>]*selected', _sel)

c.post('/api/vehicles/select', json={'vehicle_id': nid})
h2 = c.get('/').get_data(as_text=True)
res['new_dash'] = {'live_card': 'id="vehicleLiveCard"' in h2,
                   'archived_card': 'id="vehicleArchivedCard"' in h2}
res['new_api_logs'] = [e['message'] for e in c.get('/api/logs').get_json()['entries']
                       if e['logger'] == 'archtest']
res['new_logs_stream'] = 'id="logView"' in c.get('/logs').get_data(as_text=True)
res['calls'] = len(calls)
res['ids'] = [oid, nid]
print(json.dumps(res, default=str))
"""


def _run():
    d = tempfile.mkdtemp(prefix='evct-arch-')
    try:
        script = _SCRIPT % {'root': ROOT} + "\nsys.stdout.flush()\nimport os\nos._exit(0)\n"
        p = subprocess.run([sys.executable, '-c', script], cwd=ROOT,
                           env=dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='arch-test'),
                           capture_output=True, text=True, timeout=240)
        assert p.returncode == 0, p.stderr[-3000:]
        last = [ln for ln in p.stdout.splitlines() if ln.startswith('{')]
        assert last, p.stdout[-1500:] + p.stderr[-1500:]
        return json.loads(last[-1])
    finally:
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(scope='module')
def pages():
    return _run()


def test_archived_car_shows_no_data_of_the_active_car(pages):
    d = pages['old_dash']
    assert d['archived_card'] and not d['live_card'] and not d['force_btn']
    assert not d['health_poll']                   # no sync chip, no 12 V / GPS banner
    assert 'Archiviert seit 09.11.2026' in d['archived_line'] or \
        'Archived since 09.11.2026' in d['archived_line'], d['archived_line']
    assert not d['new_name']                      # the active car is nowhere on the page
    assert d['map_when']                          # map says from when the position is
    st = pages['old_status']
    assert st['archived'] is True and st['soc'] == 89 and st['odometer'] == 93519
    assert pages['calls'] == 0                    # no vendor was asked
    hl = pages['old_health']
    assert hl['status'] == 'archived' and not hl['low_12v_lockout']
    assert hl['fresh_gps_age_hours'] is None
    assert pages['old_sync_now'] == 409
    assert pages['old_energy'] == {'new_name': False, 'old_name': True}
    assert pages['old_input_hint'] and '93' in pages['old_input_hint'][0], pages['old_input_hint']
    assert pages['old_obd_selected'] == [str(pages['ids'][0])], pages['old_obd_selected']


def test_log_page_of_the_archived_car(pages):
    lg = pages['old_logs']
    assert lg['notice'] and not lg['stream'] and lg['rows'] == 10
    assert pages['old_api_logs'] == ['OLDCAR-LINE']


def test_active_car_sees_none_of_the_archived_car(pages):
    assert pages['new_dash'] == {'live_card': True, 'archived_card': False}
    assert pages['new_api_logs'] == ['NEWCAR-LIVE-LINE']
    assert pages['new_logs_stream']
