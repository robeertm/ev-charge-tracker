# -*- coding: utf-8 -*-
"""Extra readings of the car: next service, tyres, charge, software (v3.0.270).

Pure parts (the Home Assistant mapping, cleaning, the service picture) run in
process; the pages run in a subprocess on a throwaway data folder, like
test_dashboard_caps.py (``config`` fixes DATA_DIR at import time).
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services.vehicle import connector_homeassistant as H  # noqa: E402
from services.vehicle import extras as X  # noqa: E402

WRITTEN = '2026-12-14T06:00:00+00:00'


def _st(eid, state, **attrs):
    return {'entity_id': eid, 'state': state, 'attributes': attrs, 'last_updated': WRITTEN}


def g6(more=()):
    """A G6 as the XPENG integration publishes it (values from the real catalogue)."""
    st = [
        _st('sensor.xpeng_g6_battery', '62', unit_of_measurement='%', device_class='battery'),
        _st('sensor.xpeng_g6_odometer', '885', unit_of_measurement='km', device_class='distance'),
        _st('sensor.xpeng_g6_next_maintenance', '325 days', next_date='2027-11-04 11:00:58',
            days_remaining=325, km_remaining=19115, range_distance=3000, range_days=60),
        _st('sensor.xpeng_g6_tyre_pressure_front_left', '264', unit_of_measurement='kPa'),
        _st('sensor.xpeng_g6_tyre_pressure_front_right', '267', unit_of_measurement='kPa'),
        _st('sensor.xpeng_g6_tyre_pressure_rear_left', '270', unit_of_measurement='kPa'),
        _st('sensor.xpeng_g6_tyre_pressure_rear_right', '267', unit_of_measurement='kPa'),
        _st('sensor.xpeng_g6_max_charge', '100', unit_of_measurement='%'),
        _st('sensor.xpeng_g6_charge_time_remaining', '0', unit_of_measurement='min'),
        _st('sensor.xpeng_g6_charge_current_limit', '32', unit_of_measurement='A'),
        _st('sensor.xpeng_g6_ota_update', 'Up to date', current_version='5.12.0.8905',
            auto_upgrade='enabled'),
        _st('sensor.xpeng_g6_ota_status', 'Up to date'),
        _st('sensor.xpeng_g6_xos_version', 'XOS 5.12.0.8905'),
        _st('sensor.xpeng_g6_parked_consumption', '0.8', unit_of_measurement='kWh'),
        _st('sensor.xpeng_g6_last_data_update', '2026-12-14T05:41:15+00:00', device_class='timestamp',
            age_seconds=2145),
        _st('binary_sensor.xpeng_g6_credentials_valid', 'on'),
    ]
    st.extend(more)
    return st


class _Ctx:
    def __init__(self, r):
        self.r = r

    def __enter__(self):
        return self.r

    def __exit__(self, *a):
        return False


@pytest.fixture
def ha(monkeypatch, tmp_path):
    monkeypatch.setattr(H, 'STATE_DIR', str(tmp_path))

    def install(states):
        def fake(req, timeout=None):
            body = {'message': 'API running.'} if req.full_url.endswith('/api/') else states
            return _Ctx(io.BytesIO(json.dumps(body).encode()))
        monkeypatch.setattr(H.urllib.request, 'urlopen', fake)
    return install


def _status():
    return H.HomeAssistantConnector({'username': 'http://10.0.0.5:8123', 'password': 't',
                                     'vin': 'xpeng_g6'}).get_status()


# ── the mapping (pure) ────────────────────────────────────────────────
def test_g6_service_tyres_charge_software_are_read(ha):
    ha(g6())
    ex = _status().extras
    assert ex['service_days'] == 325 and ex['service_km'] == 19115
    assert ex['service_date'] == '2027-11-04'
    assert ex['service_warn_km'] == 3000 and ex['service_warn_days'] == 60
    assert (ex['tyre_fl_kpa'], ex['tyre_fr_kpa'], ex['tyre_rl_kpa'], ex['tyre_rr_kpa']) == (264, 267, 270, 267)
    assert ex['charge_limit_pct'] == 100 and ex['charge_current_limit_a'] == 32
    assert ex['ota_version'] == '5.12.0.8905' and ex['ota_auto'] is True
    assert ex['parked_kwh_today'] == 0.8
    assert ex['data_at'].startswith('2026-12-14T05:41:15') and ex['credentials_valid'] is True


def test_charge_limit_fills_the_tile_that_waits_for_it(ha):
    ha(g6())
    assert _status().charge_limit_ac == 100


def test_a_car_without_such_entities_has_no_extras(ha):
    ha([_st('sensor.xpeng_g6_battery', '62', unit_of_measurement='%', device_class='battery'),
        _st('sensor.xpeng_g6_odometer', '885', unit_of_measurement='km', device_class='distance')])
    assert X.clean(_status().extras) == {}


def test_tyre_units_are_normalised_and_junk_is_dropped(ha):
    ha([_st('sensor.xpeng_g6_battery', '62', unit_of_measurement='%', device_class='battery'),
        _st('sensor.xpeng_g6_tire_pressure_front_left', '2.6', unit_of_measurement='bar'),
        _st('sensor.xpeng_g6_tire_pressure_rear_right', '38', unit_of_measurement='psi'),
        _st('sensor.xpeng_g6_tyre_pressure_front_right', 'unavailable', unit_of_measurement='kPa')])
    ex = X.clean(_status().extras)
    assert ex['tyre_fl_kpa'] == 260 and round(ex['tyre_rr_kpa']) == 262
    assert 'tyre_fr_kpa' not in ex


def test_clean_rejects_implausible_values():
    assert X.clean({'tyre_fl_kpa': 9999, 'aux_v': 3, 'service_date': 'soon', 'service_km': 'x',
                    'unknown_key': 1, 'ota_version': ' 5.1 '}) == {'ota_version': '5.1'}


# ── the pages (subprocess) ────────────────────────────────────────────
_SCRIPT = r"""
import json, re, sys
from datetime import date, datetime, timedelta
sys.path.insert(0, %(root)r)
from app import create_app
from models.database import db, AppConfig, Vehicle, VehicleSync, VehicleExtraPoint
from services.vehicle import extras as X
from services.vehicle.base import VehicleStatus
app = create_app()
c = app.test_client()
res = {}
with app.app_context():
    AppConfig.set('vehicle_sync_enabled', 'false')
    a = Vehicle.query.order_by(Vehicle.id).first()
    a.name, a.api_brand, a.api_username, a.api_password, a.auto_sync = (
        'Test G6', 'homeassistant', 'http://127.0.0.1:9', 'dummy', False)
    b = Vehicle(name='Test Niro', api_brand='kia', api_username='u@example.invalid',
                api_password='dummy', auto_sync=False)
    db.session.add(b); db.session.commit()
    aid, bid = a.id, b.id
    db.session.add(VehicleSync(vehicle_id=aid, timestamp=datetime.now() - timedelta(hours=1),
                               soc_percent=62, odometer_km=885))
    db.session.commit()
    today = date.today()
    def status(odo=885, days=325, km=19115, kpa=(264, 267, 270, 267), ver='5.12.0.8905'):
        s = VehicleStatus(soc_percent=62, odometer_km=odo)
        s.extras = {'service_days': days, 'service_km': km,
                    'service_date': (today + timedelta(days=days)).isoformat(),
                    'service_warn_km': 3000, 'service_warn_days': 60,
                    'tyre_fl_kpa': kpa[0], 'tyre_fr_kpa': kpa[1], 'tyre_rl_kpa': kpa[2], 'tyre_rr_kpa': kpa[3],
                    'charge_limit_pct': 100, 'charge_current_limit_a': 32, 'ota_version': ver,
                    'ota_status': 'Up to date', 'ota_auto': True, 'parked_kwh_today': 0.8,
                    'data_at': datetime.now(__import__('datetime').timezone.utc).isoformat(), 'credentials_valid': True}
        return s
    X.record(aid, status())
    X.record(aid, status())                       # a second poll: no second point
    res['points_after_two_polls'] = VehicleExtraPoint.query.filter_by(vehicle_id=aid).count()
    v = X.view(aid)
    res['service'] = {k: v['service'][k] for k in ('state', 'days', 'km', 'due_km', 'percent')}
    res['tyres_ok'] = not v['tyres']['any_low']
    res['no_view_for_niro'] = X.view(bid) is None

def pages(vid):
    c.post('/api/vehicles/select', json={'vehicle_id': vid})
    return [c.get('/').get_data(as_text=True), c.get('/maintenance').get_data(as_text=True)]

dash, maint = pages(aid)
res['dash_cards'] = [i for i in ('vxService', 'vxTyres', 'vxCharge', 'vxSystem') if 'id="%%s"' %% i in dash]
res['dash_has_dates'] = (today + timedelta(days=325)).strftime('%%d.%%m.') in dash and 'bar' in dash
res['maint_service_only'] = ['id="vxService"' in maint, 'id="vxTyres"' in maint]
res['dash_banner'] = 'vx-banner' in dash
d2, m2 = pages(bid)
res['niro_cards'] = [i for i in ('vxService', 'vxTyres', 'vxCharge', 'vxSystem', 'vehicleExtras') if i in d2 or i in m2]
res['api'] = c.get('/api/vehicle/extras?vehicle_id=%%d' %% aid).get_json()['extras']['service']['state']

# a service that falls due soon, and one that is overdue: banner, state, colours
with app.app_context():
    X.record(aid, status(odo=17000, days=40, km=3000))
    soon = X.view(aid)['service']
    res['soon'] = [soon['state'], soon['days'], soon['km']]
    # the car moves its target: a service was done -> history, progress restarts from there
    X.record(aid, status(odo=20100, days=360, km=19900))
    after = X.view(aid)['service']
    res['after'] = [after['state'], after['percent'], len(after['history'])]
    X.record(aid, status(odo=40100, days=-3, km=-100))
    res['overdue'] = X.view(aid)['service']['state']
dash, maint = pages(aid)
res['banner_due'] = ['alert-danger' in dash and 'vx-banner' in dash, 'seit 3 Tagen' in dash or '3 Tage' in dash]
fleet = pages('all')[0]
res['fleet_cards'] = 'vehicleExtras' in fleet
res['fleet_banner'] = 'vx-banner' in fleet and 'Test G6' in fleet
# tyres
with app.app_context():
    X.record(aid, status(kpa=(150, 267, 270, 267)))
    res['tyre_low'] = X.view(aid)['tyres']['any_low']
res['tyre_low_page'] = 'border-danger' in pages(aid)[0]
print(json.dumps(res))
"""


def _run():
    d = tempfile.mkdtemp(prefix='evct-vx-')
    try:
        script = _SCRIPT % {'root': ROOT} + "\nsys.stdout.flush()\nimport os\nos._exit(0)\n"
        p = subprocess.run([sys.executable, '-c', script], cwd=ROOT,
                           env=dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='vx-test'),
                           capture_output=True, text=True, timeout=240)
        assert p.returncode == 0, p.stderr[-3000:]
        last = [ln for ln in p.stdout.splitlines() if ln.startswith('{')]
        assert last, p.stdout[-1500:] + p.stderr[-1500:]
        return json.loads(last[-1])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_pages_show_the_sections_the_car_delivers_and_nothing_else():
    r = _run()
    assert r['service'] == {'state': 'ok', 'days': 325, 'km': 19115, 'due_km': 20000, 'percent': 11}
    assert r['points_after_two_polls'] == 7, 'tyres 4 + service km + service day + software: once, not per poll'
    assert r['tyres_ok'] and r['no_view_for_niro']
    assert r['dash_cards'] == ['vxService', 'vxTyres', 'vxCharge', 'vxSystem']
    assert r['dash_has_dates'] and not r['dash_banner']          # on schedule: no reminder
    assert r['maint_service_only'] == [True, False]
    assert r['niro_cards'] == [], 'a car without such data gets no empty card'
    assert r['api'] == 'ok'


def test_reminder_when_soon_or_due_and_progress_restarts_after_a_service():
    r = _run()
    assert r['soon'] == ['soon', 40, 3000]
    assert r['after'][0] == 'ok' and r['after'][2] == 2, 'the moved target is a service: history shows it'
    assert r['after'][1] < 5, 'progress restarts from the odometer at the move'
    assert r['overdue'] == 'due'
    assert r['banner_due'][0]
    assert not r['fleet_cards'] and r['fleet_banner'], 'the fleet view shows reminders, not cards'
    assert r['tyre_low'] and r['tyre_low_page']


def test_vehicle_error_has_its_own_line():
    """The car's error text must not be written into the refresh button: it
    squeezed the sync chip, the hint and the live button into one row at
    phone width."""
    html = open(os.path.join(os.path.dirname(__file__), '..', 'templates', 'dashboard.html'), encoding='utf-8').read()
    assert 'id="vehicleError"' in html and 'id="vehicleErrorText"' in html
    assert "activeBtn.innerHTML = '<i class=\"bi bi-exclamation-triangle\"></i> ' + d.error" not in html
