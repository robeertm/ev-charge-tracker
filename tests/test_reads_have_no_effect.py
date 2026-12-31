# -*- coding: utf-8 -*-
"""A reading request (GET) has no effect.

services/origin_guard.py checks writing requests only. That is enough as
long as no read stores anything, starts work, or asks the car's maker. This
file opens every GET route of the app, taken from its URL map, on the demo
data with a connected car and writes down what happens while it answers: SQL
that writes, threads started, connections opened, questions to the car's
connector. A new route is covered without touching this file.

What may still happen is listed in ``ALLOWED`` with its reason. No network:
every connection is refused and noted.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: path -> what it may do. None of it depends on what the caller asks for.
ALLOWED = {
    # The day's outside temperature at home and the monthly means, asked once
    # and kept (table weather_cache, a public service without a key).
    '/api/range': {'sql weather_cache', 'net archive-api.open-meteo.com'},
    '/api/weather/correlation': {'sql weather_cache', 'net archive-api.open-meteo.com'},
    # A map picture has to be a GET; the copy on disk is limited in size.
    '/tiles/1/1/1.png': {'net tile.openstreetmap.org'},
    # The owner's own charge meter in the home network, read for a curve.
    '/api/wallbox/charge/1/curve': set(),
    # Is the sign-in window (a container of the same stack) there?
    '/xpeng/connect': {'net ev-signin-helper'},
    '/api/xpeng/connect/helper': {'net ev-signin-helper'},
}

_SCRIPT = r"""
import json, os, re, sys, threading, socket
ROOT = %r
sys.path.insert(0, ROOT)
from flask import has_request_context, request
from sqlalchemy import event
from sqlalchemy.engine import Engine
from app import create_app
from models.database import AppConfig, Vehicle, VehicleSync, db
from services.vehicle.base import VehicleConnector, VehicleStatus
from services.vehicle.registry import describe, register

seen, where = {}, {'path': None}
def note(what):
    if where['path']:
        seen.setdefault(where['path'], set()).add(what)

@event.listens_for(Engine, 'before_cursor_execute')
def _sql(conn, cursor, statement, *a):
    m = re.match(r'\s*(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|UPDATE|DELETE\s+FROM|REPLACE\s+INTO|ALTER\s+TABLE|CREATE\s+TABLE)\s+"?(\w+)',
                 statement, re.I)
    if m and has_request_context():
        note('sql ' + m[1])

_start = threading.Thread.start
def start(self):
    # (a library may use a timer of its own, e.g. while drawing a PDF)
    if has_request_context() and sys._getframe(1).f_code.co_filename.startswith(ROOT):
        note('thread ' + self.name.split('-')[0])
        return                              # noted, not run
    return _start(self)
threading.Thread.start = start

def refuse(host):
    if has_request_context():
        note('net %%s' %% (host,))
    raise OSError('no network in this test')
socket.getaddrinfo = lambda host, *a, **k: refuse(host)
socket.create_connection = lambda address, *a, **k: refuse(address[0])

from services import station_data
_later = station_data._spawn
def later(*a, **k):
    if has_request_context():
        note('job station data')
        return
    return _later(*a, **k)
station_data._spawn = later

class Stub(VehicleConnector):
    asked = []
    def authenticate(self): return True
    def test_connection(self): return True
    def get_status(self, force=False):
        note('car'); Stub.asked.append(force)
        return VehicleStatus(soc_percent=55, odometer_km=40000, is_charging=False,
                             battery_12v_percent=80, vehicle_name='Stub', raw_data={})
    @staticmethod
    def credential_fields():
        return [{'key': 'username', 'label': 'u', 'type': 'text', 'label_key': 'cred.email'},
                {'key': 'password', 'label': 'p', 'type': 'password', 'label_key': 'cred.password'}]
    @classmethod
    def brand_name(cls): return 'Stub'
describe('stub', Stub)
register('stub', Stub)

app = create_app()
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import seed_demo
seed_demo.baue(app)
import services.vehicle.token_fetch as tf
tf.get_state = lambda: {'running': False, 'token': 'captured-in-this-test', 'status': '', 'error': None}
with app.app_context():
    v = Vehicle.query.order_by(Vehicle.id).first()
    v.api_brand, v.api_username, v.api_password, v.is_archived, v.auto_sync = 'stub', 'u', 'before', False, False
    db.session.commit()
    vid = v.id
    AppConfig.set('entsoe_api_key', 'x')
c = app.test_client()
H = {'Accept-Language': 'de-CH,de;q=0.9'}

# the very first browser tells language area and currency, once
where['path'] = 'first visit'
c.get('/login', headers=H)
where['path'] = None

def counters():
    with app.app_context():
        rows = VehicleSync.query.count()
        token = db.session.get(Vehicle, vid).api_password
        days = AppConfig.get('dash_history_days')
        count = [r.value for r in AppConfig.query.filter(AppConfig.key.like('%%api_counter%%')).order_by(AppConfig.key)]
        return [rows, token, days, count]

before = counters()
codes = {}
def ask(path, query=''):
    where['path'] = path
    r = c.get(path + query, headers=H)
    codes[path + query] = r.status_code
    r.get_data(); r.close()
    where['path'] = None
    return r

for rule in app.url_map.iter_rules():
    if 'GET' not in rule.methods or rule.websocket or rule.endpoint == 'static':
        continue
    path = re.sub(r'<int:vid>', str(vid), rule.rule)
    path = re.sub(r'<int:[^>]+>', '1', path)
    path = re.sub(r'<[^>]+>', 'x', path)
    ask(path)
for path, query in (('/api/vehicle/status', '?force=1&confirm_low_12v=1'),
                    ('/api/vehicle/history', '?days=7&persist=1'),
                    ('/api/vehicle/token/status', '?vehicle_id=%%d' %% vid),
                    ('/api/vehicle/token/status', ''),
                    ('/api/ice/suggest', '?vehicle_id=%%d' %% vid),
                    ('/pricing', '?tab=places'), ('/pricing', '?tab=tariffs'),
                    ('/pricing', '?tab=discounts'), ('/pricing', '?tab=invoices'),
                    ('/trips', '?n=200'), ('/report/energy', '?range=all'),
                    ('/api/report', '?preset=all'), ('/logout', '')):
    ask(path, query)
after = counters()
status = c.get('/api/vehicle/status', headers=H).get_json()
gone = {p: c.get(p).status_code for p in ('/api/co2/2026-01-01', '/api/locations/reverse?lat=1&lon=1',
                                          '/api/locations/operator?lat=1&lon=1')}

# the same things asked for with a POST do happen
live = c.post('/api/vehicle/status?force=1&confirm_low_12v=1', headers=H).get_json()
c.post('/api/vehicle/history?days=7', headers=H)
c.post('/api/vehicle/token/status?vehicle_id=%%d' %% vid, headers=H)
print('JSON>' + json.dumps({
    'seen': {k: sorted(v) for k, v in seen.items()}, 'codes': codes, 'before': before, 'after': after,
    'posted': counters(), 'asked': Stub.asked, 'status': status, 'live': live, 'gone': gone}, default=str))
sys.stdout.flush()
os._exit(0)
"""


@pytest.fixture(scope='module')
def saw():
    d = tempfile.mkdtemp(prefix='evct-reads-')
    try:
        env = dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='reads-test', EV_GEO_BORDERS='off',
                   EV_FX_RATES='off', EV_FUEL_BACKFILL='off')   # the seed writes the fuel prices itself
        p = subprocess.run([sys.executable, '-c', _SCRIPT % ROOT], env=env, cwd=ROOT,
                           capture_output=True, text=True, timeout=400)
        line = [ln for ln in p.stdout.splitlines() if ln.startswith('JSON>')]
        assert line, p.stdout[-800:] + p.stderr[-3000:]
        return json.loads(line[-1][5:])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_no_reading_route_has_an_effect(saw):
    seen = dict(saw['seen'])
    first = set(seen.pop('first visit', []))
    assert first <= {'sql app_config', 'sql charges'}, first
    assert len(saw['codes']) > 70, len(saw['codes'])
    crashed = {p: c for p, c in saw['codes'].items() if c >= 500}
    assert not crashed, crashed
    bad = {p: sorted(set(w) - ALLOWED.get(p, set())) for p, w in seen.items()
           if set(w) - ALLOWED.get(p, set())}
    assert not bad, json.dumps(bad, indent=1)


def test_the_stored_state_stays_as_it_was(saw):
    assert saw['before'] == saw['after']
    assert saw['asked'] == [True], 'only the POST at the end asks the car'


def test_a_read_answers_with_the_stored_readings(saw):
    st = saw['status']
    assert st['stored'] is True and st['soc'] is not None and st['odometer']
    assert 'is_charging' in st and 'error' not in st
    assert set(saw['gone'].values()) == {405}


def test_the_same_with_a_post_does_happen(saw):
    rows, token, days, count = saw['posted']
    assert saw['live']['soc'] == 55 and saw['live']['odometer'] == 40000
    assert rows == saw['before'][0] + 1 and count != saw['before'][3]
    assert token == 'captured-in-this-test' and days == '7'
