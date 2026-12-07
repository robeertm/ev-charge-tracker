# -*- coding: utf-8 -*-
"""Every figure about a car comes from THAT car (v3.0.224).

Found on a real installation: the first car (archived, 93 000 km, NMC,
recuperation 0.086 kWh/km set) and a new LFP car with nothing set. The new
car's dashboard showed 15 t of CO2 "saved" after 580 km (the old car's
odometer divided by the new car's kWh), a battery line of a flat
100 kg/kWh and a recuperation rate measured on the old car. Single-car
installations were hit too: a car tracked from 56 000 km had the absolute
odometer as "km driven" and showed 2.8 kWh/100 km.

The combinations below are the ones the fix has to hold for: one NMC car
tracked late, two cars with one archived, an LFP car without any values,
a vendor energy report, miles. The rendered pages run in a subprocess on a
throwaway data folder (``config`` fixes DATA_DIR at import time).
"""
import json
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

from models.database import (db, AppConfig, Charge, EnergyDay, ParkingEvent,  # noqa: E402
                             Vehicle, VehicleSync)
from services import stats_service as S  # noqa: E402
from services import vehicle_figures as F  # noqa: E402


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


def _charge(vid, d, kwh, odo=None, cost=None, co2=None, soc=(None, None), loss=None,
            eur=None):
    db.session.add(Charge(vehicle_id=vid, date=d, kwh_loaded=kwh, odometer=odo,
                          total_cost=cost if cost is not None else round(kwh * 0.3, 2),
                          eur_per_kwh=eur if eur is not None else 0.3,
                          co2_kg=co2 if co2 is not None else round(kwh * 0.4, 2),
                          soc_from=soc[0], soc_to=soc[1], loss_kwh=loss,
                          charge_type='AC'))


def _old_and_new():
    """Archived first car with a long history and a counter, new LFP car
    with nothing set — the real constellation, without its data."""
    old = Vehicle(name='Old', api_brand='kia', battery_kwh=64.8, battery_kwh_gross=67.3,
                  recuperation_kwh_per_km=0.086, battery_co2_per_kwh=100.0,
                  fossil_co2_per_km=164.0, battery_chemistry='nmc622', is_archived=True)
    new = Vehicle(name='New', api_brand='homeassistant', battery_kwh=80.0,
                  battery_kwh_gross=80.8, battery_chemistry='lfp')
    db.session.add_all([old, new]); db.session.commit()
    # old car: 2021-2026, odometer 81 000 → 93 000, regen counter syncs
    d0 = date(2026, 3, 1)
    for i in range(40):
        _charge(old.id, d0 + timedelta(days=5 * i), 45.0, odo=81000 + 300 * i,
                eur=0.12 if i == 3 else 0.35)
    base = datetime.now() - timedelta(days=60)   # inside the 90-day window
    for i in range(30):
        db.session.add(VehicleSync(vehicle_id=old.id, timestamp=base + timedelta(days=i),
                                   odometer_km=82000 + 100 * i,
                                   regen_cumulative_kwh=500 + 2 * i))
    # new car: 5 charges, 92 → 506 km, then a sync at 584 km / 65 %
    for d, odo, kwh, soc, loss in ((date(2026, 11, 10), 92, 45.4, (44, 91), 7.8),
                                    (date(2026, 12, 1), 230, 44.3, (37, 85), 5.9),
                                    (date(2026, 12, 2), 286, 41.2, (63, 100), 11.6),
                                    (date(2026, 12, 6), 485, 15.0, (33, 49), 2.2),
                                    (date(2026, 12, 7), 506, 44.8, (41, 87), 8.0)):
        _charge(new.id, d, kwh, odo=odo, soc=soc, loss=loss)
    db.session.add(VehicleSync(vehicle_id=new.id, timestamp=datetime(2026, 12, 6, 20),
                               odometer_km=489, soc_percent=49))
    db.session.add(VehicleSync(vehicle_id=new.id, timestamp=datetime(2026, 12, 7, 18),
                               odometer_km=584, soc_percent=65))
    db.session.commit()
    return old, new


# ── two cars, one archived ─────────────────────────────────────────────
def test_new_car_saves_only_what_its_own_km_can_save(app):
    old, new = _old_and_new()
    c = S.get_chart_data(vehicle_id=new.id)
    saved = c['cumulative_co2_savings'][-1]
    fossil_own_km = 584 * 0.164                      # every km it ever drove
    assert saved < fossil_own_km, saved               # was 15 t
    be = c['co2_breakeven']
    assert not be['reached'] and be['remaining_kg'] > 5000


def test_battery_line_is_the_cars_own_pack_and_chemistry(app):
    old, new = _old_and_new()
    c = S.get_chart_data(vehicle_id=new.id)
    assert c['battery_production_co2'] == round(80.8 * F.BATTERY_CO2_DEFAULTS['lfp'])
    assert c['co2_breakeven']['battery']['source'] == 'lfp'
    # the old car keeps its own entered value
    c_old = S.get_chart_data(vehicle_id=old.id)
    assert c_old['battery_production_co2'] == round(67.3 * 100)
    assert c_old['co2_breakeven']['battery']['source'] == 'vehicle'


def test_new_car_never_gets_the_old_cars_recuperation(app):
    old, new = _old_and_new()
    rate, src = S.get_recup_rate_kwh_per_km(vehicle_id=new.id)
    # nothing known about the new car: a share of ITS OWN consumption,
    # never the old car's 0.086 or its measured counter
    b = F.km_basis(new.id, battery_kwh=80.0)
    assert src == 'default' and rate == round(F.RECUP_DEFAULT_SHARE / b['km_per_kwh'], 4)
    assert rate != 0.086
    # the old car's counter is measured for the old car only
    rate_old, src_old = S.get_recup_rate_kwh_per_km(vehicle_id=old.id)
    assert src_old == 'measured'
    s = S.get_summary_stats(vehicle_id=new.id)
    assert s['recup_rate_source'] == 'default'
    assert s['km_basis'] == 584 - 92 and s['total_km'] == 584
    assert s['total_recuperation'] == round(492 * rate, 1)


def test_new_car_ratios_use_its_tracked_km_and_stored_energy(app):
    old, new = _old_and_new()
    s = S.get_summary_stats(vehicle_id=new.id)
    assert s['km_basis_ok']
    # 190.7 kWh charged, 16 % more SoC at the end than at the start stays
    # in the battery → consumption from what was used, over 492 km
    assert 25 < s['consumption_with_recup'] < 39
    assert s['cost_per_100km'] < 0.3 * 190.7 / 492 * 100
    assert s['charge_cycles'] == round((190.7 - 35.5) / 80.0)


def test_highlights_stay_with_the_car_on_screen(app):
    from services.highlights_service import get_highlights
    old, new = _old_and_new()
    h_new = get_highlights(vehicle_id=new.id)
    assert h_new['cheapest_charge']['eur_per_kwh'] == 0.3      # not the old car's 0.12
    assert h_new['biggest_charge']['kwh'] == 45.4
    assert get_highlights()['cheapest_charge']['eur_per_kwh'] == 0.12   # fleet view


def test_fleet_month_is_each_cars_own_odometer_span(app):
    old = Vehicle(name='A', api_brand='kia'); new = Vehicle(name='B', api_brand='kia')
    db.session.add_all([old, new]); db.session.commit()
    _charge(old.id, date(2026, 11, 2), 30, odo=93400)
    _charge(old.id, date(2026, 11, 8), 30, odo=93537)
    _charge(new.id, date(2026, 11, 10), 40, odo=92)
    _charge(new.id, date(2026, 11, 20), 40, odo=180)
    db.session.commit()
    nov = [m for m in S.get_monthly_stats() if m['month'] == 11][0]
    assert nov['km'] == 137 + 88                     # was 93 537 − 92


def test_archived_first_car_does_not_read_the_new_cars_mirror(app):
    old = Vehicle(name='Old', api_brand='kia', is_archived=True)
    new = Vehicle(name='New', api_brand='homeassistant')
    db.session.add_all([old, new]); db.session.commit()
    # the flat settings mirror the PRIMARY car (the new one)
    AppConfig.set('battery_soh_baseline', '125')
    AppConfig.set('fossil_co2_per_km', '150')
    assert F.primary_vehicle_id() == new.id
    assert S.get_soh_baseline(new.id) == 125.0
    assert S.get_soh_baseline(old.id) == 100.0
    assert F.fossil_g_per_km(old) == F.FOSSIL_DEFAULT_G_PER_KM
    assert F.fossil_g_per_km(new) == 150.0


# ── one NMC car, tracking started late ─────────────────────────────────
def test_single_nmc_car_tracked_from_56000_km(app):
    v = Vehicle(name='Six', api_brand='hyundai', battery_kwh=77.4, battery_chemistry=None)
    db.session.add(v); db.session.commit()
    for i in range(20):
        _charge(v.id, date(2026, 8, 18) + timedelta(days=5 * i), 50.0, odo=56600 + 300 * i)
    db.session.commit()
    s = S.get_summary_stats(vehicle_id=v.id)
    assert s['total_km'] == 56600 + 300 * 19                  # odometer tile
    assert s['km_basis'] == 300 * 19
    assert 15 < s['consumption_with_recup'] < 18              # was 1.7 kWh/100 km
    c = S.get_chart_data(vehicle_id=v.id)
    assert c['co2_breakeven']['battery']['source'] == 'nmc_assumed'
    assert c['battery_production_co2'] == round(77.4 * F.BATTERY_CO2_DEFAULTS['nmc'])


def test_incomplete_charge_history_is_not_a_2_kwh_car(app):
    v = Vehicle(name='Sparse', api_brand='hyundai', battery_kwh=72.6)
    db.session.add(v); db.session.commit()
    _charge(v.id, date(2023, 1, 20), 40.0, odo=533)
    _charge(v.id, date(2026, 12, 1), 40.0, odo=59451)       # years of charges missing
    db.session.commit()
    s = S.get_summary_stats(vehicle_id=v.id)
    assert not s['km_basis_ok']
    assert s['consumption_with_recup'] == 0 and s['cost_per_100km'] == 0
    # the fuel-car comparison falls back to the documented km/kWh
    assert s['fossil_co2_kg'] == round(80.0 * F.KM_PER_KWH_DEFAULT * 0.164, 2)


# ── LFP car without any values, with and without an energy report ──────
def test_lfp_car_without_values_gets_documented_defaults(app):
    v = Vehicle(name='Small', api_brand='renault', battery_kwh=27.5, battery_chemistry='lfp')
    db.session.add(v); db.session.commit()
    _charge(v.id, date(2026, 10, 31), 15.0, odo=39)
    _charge(v.id, date(2026, 11, 30), 15.0, odo=212)
    db.session.commit()
    assert F.battery_co2_per_kwh(v) == (75.0, 'lfp')
    rate, src = S.get_recup_rate_kwh_per_km(vehicle_id=v.id)
    assert src == 'default' and rate == round(F.RECUP_DEFAULT_SHARE * 30.0 / 173, 4)
    # no plausible own ratio at all → the documented share of 18 kWh/100 km
    w = Vehicle(name='Empty', api_brand='renault', battery_chemistry='lfp')
    db.session.add(w); db.session.commit()
    assert S.get_recup_rate_kwh_per_km(vehicle_id=w.id) == (F.RECUP_DEFAULT_KWH_PER_KM, 'default')
    assert F.fossil_g_per_km(v) == F.FOSSIL_DEFAULT_G_PER_KM


def _report_days(vid, n=30, km=20.0, rec=1.3, today=None):
    today = today or date.today()
    for d in range(1, n + 1):
        db.session.add(EnergyDay(vehicle_id=vid, day=today - timedelta(days=d), source='xpeng_web',
                                 km=km, kwh_recovered=rec, kwh_total=5.0))
    # a glitch day (recovered more than plausible) and a parked day
    db.session.add(EnergyDay(vehicle_id=vid, day=today - timedelta(days=n + 1) + timedelta(days=0),
                             source='other', km=2.0, kwh_recovered=3.0))
    db.session.commit()


def test_recuperation_rate_follows_the_energy_report(app):
    v = Vehicle(name='G6', api_brand='homeassistant', battery_kwh=80.0, battery_chemistry='lfp')
    db.session.add(v); db.session.commit()
    _report_days(v.id)
    assert F.report_recup_rate(v.id) == round(1.3 / 20.0, 4)
    assert F.refresh_auto_recup_rate(v.id) is True
    db.session.commit()
    assert v.recuperation_kwh_per_km == round(1.3 / 20.0, 4)
    assert S.get_recup_rate_kwh_per_km(vehicle_id=v.id) == (round(1.3 / 20.0, 4), 'report')
    # idempotent: nothing new → nothing written
    assert F.refresh_auto_recup_rate(v.id) is False
    # rolling: newer days move it
    EnergyDay.query.filter_by(vehicle_id=v.id).delete(); db.session.commit()
    _report_days(v.id, rec=1.0)
    assert F.refresh_auto_recup_rate(v.id) is True
    assert v.recuperation_kwh_per_km == 0.05


def test_a_typed_in_recuperation_rate_is_never_overwritten(app):
    v = Vehicle(name='G6', api_brand='homeassistant', recuperation_kwh_per_km=0.07)
    db.session.add(v); db.session.commit()
    _report_days(v.id)
    assert F.refresh_auto_recup_rate(v.id) is False
    assert v.recuperation_kwh_per_km == 0.07
    assert S.get_recup_rate_kwh_per_km(vehicle_id=v.id) == (0.07, 'configured')


def test_too_few_report_days_give_no_rate(app):
    v = Vehicle(name='G6', api_brand='homeassistant')
    db.session.add(v); db.session.commit()
    _report_days(v.id, n=2)
    assert F.report_recup_rate(v.id) is None
    assert F.refresh_auto_recup_rate(v.id) is False and v.recuperation_kwh_per_km is None


# ── rendered pages: archived car invisible, km and miles ───────────────
_SCRIPT = r"""
import json, re, sys
from datetime import date, datetime, timedelta
sys.path.insert(0, %(root)r)
from app import create_app
from models.database import db, AppConfig, Vehicle, VehicleSync, Charge, VehicleTrip
app = create_app()
c = app.test_client()
with app.app_context():
    AppConfig.set('vehicle_sync_enabled', 'false')
    old = Vehicle.query.order_by(Vehicle.id).first()
    old.name, old.api_brand, old.auto_sync = 'Old Car', 'kia', False
    old.battery_kwh, old.recuperation_kwh_per_km, old.battery_co2_per_kwh = 64.8, 0.086, 100.0
    new = Vehicle(name='New Car', api_brand='homeassistant', api_username='http://127.0.0.1:9',
                  api_password='dummy', auto_sync=False, battery_kwh=80.0,
                  battery_kwh_gross=80.8, battery_chemistry='lfp')
    db.session.add(new); db.session.commit()
    oid, nid = old.id, new.id
    for i in range(30):
        db.session.add(Charge(vehicle_id=oid, date=date(2026, 3, 1) + timedelta(days=5 * i),
                              kwh_loaded=45.0, eur_per_kwh=0.11 if i == 2 else 0.35,
                              total_cost=45 * 0.35, co2_kg=18.0, odometer=81000 + 300 * i,
                              charge_type='AC'))
    db.session.add(VehicleTrip(vehicle_id=oid, trip_date=date(2026, 6, 1),
                               start_time=datetime(2026, 6, 1, 8), drive_minutes=180,
                               distance_km=241.0))
    for d, odo, kwh, soc in ((date.today() - timedelta(days=20), 92, 45.4, (44, 91)),
                             (date.today() - timedelta(days=5), 300, 44.3, (37, 85)),
                             (date.today() - timedelta(days=1), 506, 44.8, (41, 87))):
        db.session.add(Charge(vehicle_id=nid, date=d, kwh_loaded=kwh, eur_per_kwh=0.3,
                              total_cost=round(kwh * 0.3, 2), co2_kg=round(kwh * 0.44, 2),
                              odometer=odo, soc_from=soc[0], soc_to=soc[1], charge_type='AC'))
    db.session.add(VehicleSync(vehicle_id=nid, timestamp=datetime.now() - timedelta(hours=2),
                               odometer_km=584, soc_percent=65))
    old.is_archived = True
    db.session.commit()
    from app import mirror_primary_vehicle_to_legacy_config
    mirror_primary_vehicle_to_legacy_config(new); db.session.commit()

res = {}
c.post('/api/vehicles/select', json={'vehicle_id': nid})
for unit in ('km', 'mi'):
    with app.app_context():
        AppConfig.set('distance_unit', unit)
    h = c.get('/').get_data(as_text=True)
    # the vehicle picker lists every car (archived ones marked) — that is
    # the way to switch, not a figure; everything else must not name it
    h = re.sub(r'(?s)<li><a class="dropdown-item vehicle-picker-item.*?</li>', '', h)
    i = h.find('id="co2Breakeven"')
    line = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', h[i:h.find('</div>', i)])) if i >= 0 else ''
    j = h.find('Old Car')
    res.setdefault('old_ctx', h[max(0, j - 300):j + 80] if j >= 0 else '')
    res[unit] = {'line': line, 'old_name': 'Old Car' in h,
                 'battery': re.search(r'const batteryProductionCo2 = ([0-9.]+);', h).group(1)}
with app.app_context():
    AppConfig.set('distance_unit', 'km')
res['hl'] = c.get('/api/highlights').get_json()['highlights']
res['range'] = c.get('/api/range').get_json()
r = c.get('/report/export.pdf')
res['pdf'] = [r.status_code, r.headers.get('Content-Disposition', '')]
res['report_all'] = c.get('/api/report?preset=all').get_json().get('label')
print(json.dumps(res))
"""


def _run():
    d = tempfile.mkdtemp(prefix='evct-own-')
    try:
        script = _SCRIPT % {'root': ROOT} + "\nsys.stdout.flush()\nimport os\nos._exit(0)\n"
        p = subprocess.run([sys.executable, '-c', script], cwd=ROOT,
                           env=dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='own-test'),
                           capture_output=True, text=True, timeout=240)
        assert p.returncode == 0, p.stderr[-3000:]
        last = [ln for ln in p.stdout.splitlines() if ln.startswith('{')]
        assert last, p.stdout[-1500:] + p.stderr[-1500:]
        return json.loads(last[-1])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_dashboard_of_the_new_car_in_km_and_miles():
    out = _run()
    km, mi = out['km'], out['mi']
    for view in (km, mi):
        assert float(view['battery']) == 6060.0       # 80.8 kWh x LFP 75 kg/kWh
        assert 'LFP' in view['line'] and '6.060' in view['line'], view['line']
        assert not view['old_name'], out['old_ctx']   # the archived car is nowhere on the page
    # miles: the distance in the break-even line follows the owner's unit
    assert 'mi' in km['line'].split() or 'km' in km['line'].split()
    if 'km' in km['line'].split():
        assert 'mi' in mi['line'].split() and 'km' not in mi['line'].split(), mi['line']
    # highlights: none of the archived car's records
    hl = out['hl']
    assert hl['cheapest_charge']['eur_per_kwh'] == 0.3
    assert 'longest_trip' not in hl or hl['longest_trip']['km'] != 241.0
    # range calculator: the new car's battery
    assert out['range'].get('battery_kwh') == 80.0, out['range']
    # the PDF is about the new car
    assert out['pdf'][0] == 200 and 'New_Car' in out['pdf'][1], out['pdf']


def test_sync_capacity_is_the_cars_own_never_another_cars(app):
    from config import Config
    first = Vehicle(name='First', api_brand='kia', battery_kwh=None)
    second = Vehicle(name='Second', api_brand='kia', battery_kwh=None)
    db.session.add_all([first, second]); db.session.commit()
    AppConfig.set('battery_kwh', '58')                      # mirrors the primary car
    assert F.own_battery_kwh(first) == 58.0
    assert F.own_battery_kwh(second) == float(Config.BATTERY_CAPACITY_KWH)
    second.battery_kwh = 80.0
    assert F.own_battery_kwh(second) == 80.0
