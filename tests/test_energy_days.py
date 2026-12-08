# -*- coding: utf-8 -*-
"""Daily energy report: import endpoint, page, and the fetch helper.

The app part runs in a subprocess on a throwaway data folder (``config``
fixes DATA_DIR at import time), like test_readonly_api.py. The helper part
is pure: no network, a fake opener records what would have been sent.
"""
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _env(d):
    return dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='energy-test')


_PREAMBLE = """
import json, sys
sys.path.insert(0, %r)
from app import create_app
from models.database import db, AppConfig, Vehicle, EnergyDay
app = create_app()
client = app.test_client()
def post(payload, token=None):
    h = {'Authorization': 'Bearer ' + token} if token else {}
    r = client.post('/api/energy-days/import', json=payload, headers=h)
    return {'code': r.status_code, 'body': r.get_json(silent=True)}
""" % ROOT

DAY = {'day': '2026-01-05', 'km': 18.8, 'kwh_per_100km': 23.1, 'kwh_total': 6.1,
       'kwh_drive': 5.7, 'kwh_park': 0.4, 'kwh_recovered': 1.9,
       'avg_speed_kmh': 45.5, 'avg_temp_c': -2.0,
       'drive_categories': [{'type': '__evSys', 'kwh': 5.1}, {'type': '__others', 'kwh': 0.6}],
       'park_categories': [{'type': '__battRecharging', 'kwh': 0.1}],
       'source_updated_at': '2026-01-06T05:39:16+00:00'}
DAY2 = dict(DAY, day='2026-01-04', km=49.4, kwh_per_100km=21.7, kwh_total=12.4,
            kwh_drive=11.2, kwh_park=1.2, kwh_recovered=2.8, avg_speed_kmh=62.4,
            avg_temp_c=0.9)


def _run(d, script):
    # Background threads of the app would keep the interpreter alive after
    # the result is printed; leave as soon as it is out.
    script += "\nsys.stdout.flush()\nimport os\nos._exit(0)\n"
    p = subprocess.run([sys.executable, '-c', _PREAMBLE + script], cwd=ROOT,
                       env=_env(d), capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr[-3000:]
    last = [ln for ln in p.stdout.splitlines() if ln.startswith('{')]
    assert last, p.stdout[-1500:] + p.stderr[-1500:]
    return json.loads(last[-1])


def test_import_and_page():
    d = tempfile.mkdtemp(prefix='evct-energy-')
    try:
        first = _run(d, """
from services.auth_service import set_credentials
with app.app_context():
    set_credentials('owner', 'owner-password-123')
    AppConfig.set('vehicle_sync_enabled', 'false')
    vid = Vehicle.query.order_by(Vehicle.id).first().id
print(json.dumps({'vid': vid, 'no_token': post({'vehicle_id': vid, 'days': []})}))
""")
        assert first['no_token']['code'] == 404      # switched off without a token
        vid = first['vid']
        cli = subprocess.run([sys.executable, '-m', 'services.energy_import_token', 'new'],
                             cwd=ROOT, env=_env(d), capture_output=True, text=True, timeout=60)
        assert cli.returncode == 0, cli.stderr
        token = cli.stdout.strip()
        assert len(token) >= 40 and token not in cli.stderr

        out = _run(d, """
tok = %(tok)r
vid = %(vid)d
day, day2 = %(day)r, %(day2)r
res = {}
res['anon'] = post({'vehicle_id': vid, 'days': [day]})
res['wrong'] = post({'vehicle_id': vid, 'days': [day]}, 'x' * 43)
res['first'] = post({'source': 'xpeng_web', 'vehicle_id': vid, 'session': 'ok', 'days': [day, day2]}, tok)
res['again'] = post({'vehicle_id': vid, 'days': [day, day2]}, tok)
res['fix'] = post({'vehicle_id': vid, 'days': [dict(day2, km=50.0)]}, tok)
res['bad_day'] = post({'vehicle_id': vid, 'days': [dict(day, day='05.01.2026')]}, tok)
res['bad_num'] = post({'vehicle_id': vid, 'days': [dict(day, km=-1)]}, tok)
res['bad_cat'] = post({'vehicle_id': vid, 'days': [dict(day, drive_categories=[{'type': 'x y', 'kwh': 1}])]}, tok)
res['bad_vehicle'] = post({'vehicle_id': 999, 'days': [day]}, tok)
res['expired'] = post({'vehicle_id': vid, 'session': 'expired', 'days': []}, tok)
with app.app_context():
    res['rows'] = EnergyDay.query.count()
    res['state'] = json.loads(AppConfig.get('vehicle_%%d_energy_report_xpeng_web' %% vid))
r = client.get('/report/energy')
res['page_anon'] = [r.status_code, r.headers.get('Location', '')]
client.post('/login', data={'username': 'owner', 'password': 'owner-password-123'})
r = client.get('/report/energy?range=all')
res['page'] = [r.status_code, r.get_data(as_text=True)]
r = client.get('/report')
res['nav'] = [r.status_code, 'href="/report/energy"' in r.get_data(as_text=True)]
print(json.dumps(res))
""" % {'tok': token, 'vid': vid, 'day': DAY, 'day2': DAY2})
    finally:
        shutil.rmtree(d, ignore_errors=True)

    assert out['anon']['code'] == 401 and out['wrong']['code'] == 401
    assert out['first']['body'] == {'ok': True, 'inserted': 2, 'updated': 0, 'unchanged': 0}
    assert out['again']['body']['unchanged'] == 2           # same day twice = no duplicate
    assert out['fix']['body']['updated'] == 1                # vendor corrected a day
    for k, code in (('bad_day', 'bad_day'), ('bad_num', 'bad_km'),
                    ('bad_cat', 'bad_categories'), ('bad_vehicle', 'unknown_vehicle')):
        assert out[k]['code'] == 400 and out[k]['body']['error'] == code, k
    assert out['rows'] == 2
    assert out['state']['session'] == 'expired' and out['state']['since']
    assert out['state']['last_ok_at']
    assert out['page_anon'][0] == 302 and '/login' in out['page_anon'][1]
    code, html = out['page']
    assert code == 200
    # v3.0.225: the day's average is kWh / km (6.1 / 18.8 = 32.4), not the
    # vendor's moving-only figure 23.1
    for frag in ('32,4', '18,8', '6,1', '5,7', '0,4', '1,9', '45,5', '-2,0',
                 'Elektrisches Antriebssystem', 'Nachladen 12-V-Batterie'):
        assert frag in html, frag
    assert 'Anmeldung für den Energiebericht abgelaufen' in html
    assert out['nav'] == [200, True]           # report tab once data exists (v3.0.220)
    assert 'href="/report/energy"' in html


# ── fetch helper (pure) ───────────────────────────────────────────────
def _helper():
    spec = importlib.util.spec_from_file_location(
        'xpeng_energy_fetch', os.path.join(ROOT, 'tools', 'xpeng_energy_fetch.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_helper_maps_the_vendor_day():
    X = _helper()
    detail = {'totalDriveMileage': '18.8', 'avgDriveSpeed': 45.5, 'updateTime': 1767677956000,
              'drivePowerDetailsByDays': {'avgPowerOfThisCycle': 23.1},
              'energyUsageDetail': {'totalConsumption': 6.1, 'driveTotalConsumption': 5.7,
                                    'parkingTotalConsumption': 0.4, 'recycledEnergy': 1.9,
                                    'driveConsumptionThisCycle': [{'type': '__evSys', 'value': '5.1'}],
                                    'parkingConsumptionThisCycle': [{'type': '__others', 'value': None}]}}
    day = X.to_day({'date': '2026-01-05', 'avgDrivePower': 23.0, 'avgCircumstanceTemperature': -2},
                   detail)
    assert day['day'] == '2026-01-05' and day['km'] == 18.8 and day['kwh_per_100km'] == 23.1
    assert (day['kwh_total'], day['kwh_drive'], day['kwh_park'], day['kwh_recovered']) == (6.1, 5.7, 0.4, 1.9)
    assert day['avg_speed_kmh'] == 45.5 and day['avg_temp_c'] == -2.0
    assert day['drive_categories'] == [{'type': '__evSys', 'kwh': 5.1}]
    assert day['park_categories'] == []
    assert day['source_updated_at'].startswith('2026-01-06')


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Opener:
    def __init__(self, answers):
        self.answers, self.sent = list(answers), []

    def open(self, req, timeout=None):
        self.sent.append(req)
        return _Resp(json.dumps(self.answers.pop(0)).encode())


def _session(tmp):
    p = os.path.join(tmp, 'cookies.json')
    with open(p, 'w') as fh:
        json.dump({'format': 'xpeng-web-cookies/1', 'device_id': 'dev0123456789abc',
                   'cookies': [{'name': 'wasxuid_r', 'value': '12345678',
                                'domain': '.iot-web-eur.xpeng.com', 'path': '/'}]}, fh)
    return p


def test_helper_posts_like_the_page_and_detects_expiry():
    X = _helper()
    tmp = tempfile.mkdtemp(prefix='evct-xpw-')
    try:
        doc, jar = X.load_session(_session(tmp))
        rep = X.Report(doc, jar, 'Europe/Berlin')
        rep.opener = _Opener([{'code': 200, 'data': [{'vin': 'V1', 'vehicleTypeName': 'A'}]},
                              {'code': 12150008, 'data': {'authUrl': 'https://login.example/x'}}])
        assert rep.vehicles_all()[0]['vin'] == 'V1'
        req = rep.opener.sent[0]
        body = json.loads(req.data)
        assert body['preUid'] == '12345678' and body['redirectUrl'].endswith('/energy_report/home')
        assert 'preUid=12345678' in req.full_url and 'redirectUrl=' in req.full_url
        assert req.get_header('Xp-uid') == '12345678'
        assert req.get_header('Xp-deviceid') == 'dev0123456789abc'
        try:
            rep.day_list('V1', 0)
            raise AssertionError('expected SessionExpired')
        except X.SessionExpired as exc:
            assert exc.args[0]['authUrl'].startswith('https://')
        # the page's device-id cookie is added from the file
        assert any(c.name == X.APP_ID for c in jar)
        X.save_session(os.path.join(tmp, 'cookies.json'), doc, jar)
        assert oct(os.stat(os.path.join(tmp, 'cookies.json')).st_mode & 0o777) == '0o600'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_summary_and_temperature_trend():
    sys.path.insert(0, ROOT)
    from types import SimpleNamespace as R
    from services import energy_days as ed
    rows = [R(km=k, kwh_per_100km=c, avg_temp_c=tc, avg_speed_kmh=50.0, kwh_total=k * c / 100,
              kwh_drive=k * c / 100, kwh_park=0.5, kwh_recovered=1.0, categories_json=None)
            for k, c, tc in ((50, 20.0, 10), (40, 21.0, 6), (60, 22.0, 2), (30, 23.0, -2),
                             (20, 24.0, -6), (0, 0.0, None))]
    s = ed.summarize(rows)
    assert s['days'] == 6 and s['driving_days'] == 5 and s['km'] == 200
    assert s['avg_speed_kmh'] == 50.0
    assert 20.0 < s['kwh_per_100km'] < 24.0
    tr = ed.temperature_trend(rows)
    assert tr['points'] == 5 and tr['slope'] == -0.25    # 1 kWh/100 km per 4 °C
    assert ed.temperature_trend(rows[:3]) is None


def test_scatter_axis_ticks_keep_the_decimals_their_step_needs():
    """v3.0.222: the temperature scatter is server SVG now; a 2.5 step must
    print 17.5/22.5, not rounded neighbours that look evenly spaced."""
    from services import energy_days as ed
    ticks, nd = ed._nice_ticks(19.0, 25.2)
    assert ticks == [17.5, 20.0, 22.5, 25.0, 27.5] and nd == 1
    assert ed._nice_ticks(-2.0, 10.5) == ([-5.0, 0.0, 5.0, 10.0, 15.0], 0)
    plot = ed.scatter_plot(
        [{'x': -2.0, 'y': 25.2, 'd': '01.12.', 'km': 30.0},
         {'x': 10.5, 'y': 19.0, 'd': '09.11.', 'km': 79.0}],
        {'slope': -0.3, 'intercept': 22.0})
    assert all(0 <= p['cx'] <= 100 and 0 <= p['cy'] <= 100 for p in plot['points'])
    assert plot['yticks'][0][1] == 0.0 and plot['yticks'][-1][1] == 100.0
    assert ed.scatter_plot([], None) is None
