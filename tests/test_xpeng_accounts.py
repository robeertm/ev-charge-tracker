# -*- coding: utf-8 -*-
"""The tracker fetches the XPENG web energy report itself (v3.0.221).

Pure parts (vault, session check, schedule) run in-process; the app part runs
in a subprocess on a throwaway data folder (``config`` fixes DATA_DIR at
import time), with a fake opener instead of the vendor — no network.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# A cookie value that must never show up in the database in the clear.
SECRET = 'sess' + 'X' * 28


def _doc(extra=None):
    cookies = [
        {'name': 'wasxuid', 'value': '777', 'domain': '.xpeng.com', 'path': '/'},
        {'name': 'wasxuid_r', 'value': '12345678', 'domain': '.iot-web-eur.xpeng.com'},
        {'name': 'wasxid-xp_car_owner_service_oversea', 'value': SECRET,
         'domain': 'iot-web-eur.xpeng.com', 'path': '/', 'httpOnly': True},
    ]
    return {'format': 'xpeng-web-cookies/1', 'device_id': 'dev0123456789abc',
            'cookies': cookies + (extra or [])}


# ── pure ──────────────────────────────────────────────────────────────
def test_vault_roundtrip_and_key_file_mode():
    from services import session_vault as sv
    d = tempfile.mkdtemp(prefix='evct-vault-')
    try:
        tok = sv.seal('hello', data_dir=d)
        assert 'hello' not in tok
        assert sv.open_(tok, data_dir=d) == 'hello'
        key = os.path.join(d, sv.KEY_FILE)
        assert oct(os.stat(key).st_mode & 0o777) == '0o600'
        os.unlink(key)
        try:
            sv.open_(tok, data_dir=d)
            raise AssertionError('expected VaultError without the key')
        except sv.VaultError:
            pass
        sv.seal('other', data_dir=d)          # a new key …
        try:
            sv.open_(tok, data_dir=d)         # … cannot open the old token
            raise AssertionError('expected VaultError with another key')
        except sv.VaultError:
            pass
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_clean_doc_keeps_only_vendor_cookies():
    from services import xpeng_web as xw
    doc = _doc([{'name': 'other', 'value': '1', 'domain': '.example.org'},
                {'name': 'big', 'value': 'y' * 9000, 'domain': '.xpeng.com'}])
    doc['junk'] = 'dropped'
    out = xw.clean_doc(doc)
    names = {c['name'] for c in out['cookies']}
    assert 'other' not in names and 'big' not in names
    assert 'junk' not in out and out['device_id'] == 'dev0123456789abc'
    for bad, word in (({'format': 'x'}, 'bad_format'),
                      ({'format': xw.FORMAT, 'cookies': []}, 'no_cookies'),
                      ({'format': xw.FORMAT, 'cookies': [{'name': 'wasxuid', 'value': '1',
                                                          'domain': '.xpeng.com'}]},
                       'no_report_cookies')):
        try:
            xw.clean_doc(bad)
            raise AssertionError('expected BadSession')
        except xw.BadSession as exc:
            assert str(exc) == word
    bad_dev = _doc()
    bad_dev['device_id'] = 'a b;c'
    assert xw.clean_doc(bad_dev)['device_id'] == ''


def test_schedule_two_slots_with_jitter():
    from services import xpeng_accounts as xa
    acc = SimpleNamespace(id=3, enabled=True, session_enc='x', run_requested_at=None,
                          last_run_at=None)
    now = datetime(2026, 12, 7, 12, 0)
    assert xa.is_due(acc, now)                       # never ran
    slot = xa.last_slot(3, now)
    assert slot.date() == now.date() and slot.hour == 7
    assert abs((slot - datetime(2026, 12, 7, 7, 40)).total_seconds()) <= 600
    acc.last_run_at = slot
    assert not xa.is_due(acc, now)
    assert xa.is_due(acc, datetime(2026, 12, 7, 22, 0))   # evening slot passed
    # v3.0.225: a late evening run for the vendor day written after 22:00
    late = xa.last_slot(3, datetime(2026, 12, 7, 23, 59))
    assert late.hour in (23, 22) and abs((late - datetime(2026, 12, 7, 23, 20)).total_seconds()) <= 600
    early = datetime(2026, 12, 7, 6, 0)
    assert xa.last_slot(3, early).day == 6                # yesterday evening
    acc.run_requested_at = datetime(2026, 12, 7, 11, 59, 50)
    assert xa.is_due(acc, now)
    acc.enabled = False
    assert not xa.is_due(acc, now)


def test_begin_login_accepts_only_vendor_addresses():
    from services import xpeng_web as xw
    import io

    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class O:
        def __init__(self, ans):
            self.ans = ans

        def open(self, req, timeout=None):
            return R(json.dumps(self.ans).encode())

    good = {'code': 12150008, 'data': {
        'authUrl': 'https://login.xpeng.com/sso/web/loginCheck?x=1',
        'callbackUrl': 'https://iot-web-eur.xpeng.com/car-service/energy_report/webAuthSdk/callback?state=s'}}
    assert xw.begin_login(O(good))['authUrl'].startswith('https://login.xpeng.com/')
    evil = {'code': 12150008, 'data': dict(good['data'], authUrl='https://evil.example/x')}
    for ans in (evil, {'code': 200, 'data': []}):
        try:
            xw.begin_login(O(ans))
            raise AssertionError('expected ReportError')
        except xw.ReportError:
            pass


# ── app ───────────────────────────────────────────────────────────────
_PREAMBLE = r"""
import io, json, sys
sys.path.insert(0, %r)
from app import create_app
from models.database import db, AppConfig, Vehicle, EnergyDay, VendorAccount
from services import xpeng_accounts as xa, energy_days as ed
app = create_app()

class R(io.BytesIO):
    def __init__(self, data, url=''):
        super().__init__(data); self._url = url
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def geturl(self): return self._url

class Fake:
    # answers keyed by the API path; 'expired' switches every call to 12150008
    def __init__(self, days, expired=False):
        self.days, self.expired, self.paths = days, expired, []
    def __call__(self, jar):
        return self
    def open(self, req, timeout=None):
        url = req.full_url
        path = url.split('/api/energy', 1)[-1].split('?', 1)[0]
        self.paths.append(path if '/api/energy' in url else url)
        if '/api/energy' not in url:
            return R(b'<html>', 'https://login.xpeng.com/again')
        if self.expired:
            return R(json.dumps({'code': 12150008, 'data': {
                'authUrl': 'https://login.xpeng.com/sso/web/loginCheck'}}).encode())
        body = json.loads(req.data)
        if path == '/user/vehicle/list/all':
            data = [{'vin': 'LVIN0000000001234', 'vehicleTypeName': 'G6'}]
        elif path == '/user/vehicle/list':
            data = [{'vin': body['vin'], 'validEndTime': 1767600000000, 'supported': True}]
        elif path == '/report/day/preview/list':
            data = [{'date': d, 'avgDrivePower': 20.0, 'avgCircumstanceTemperature': 3}
                    for d in self.days]
        else:
            data = {'totalDriveMileage': 10.0, 'avgDriveSpeed': 40,
                    'energyUsageDetail': {'totalConsumption': 2.5,
                                          'driveTotalConsumption': 2.0,
                                          'parkingTotalConsumption': 0.5,
                                          'recycledEnergy': 0.4}}
        return R(json.dumps({'code': 200, 'data': data}).encode())

DOC = json.loads(%r)
""" % (ROOT, json.dumps(_doc()))


def _run(d, script):
    script += "\nsys.stdout.flush()\nimport os\nos._exit(0)\n"
    env = dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='xpeng-acc-test')
    p = subprocess.run([sys.executable, '-c', _PREAMBLE + script], cwd=ROOT,
                       env=env, capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr[-3000:]
    last = [ln for ln in p.stdout.splitlines() if ln.startswith('{')]
    assert last, p.stdout[-1500:] + p.stderr[-1500:]
    return json.loads(last[-1])


def test_fetch_loop_stores_days_and_seals_the_session():
    d = tempfile.mkdtemp(prefix='evct-xacc-')
    try:
        res = _run(d, r"""
out = {}
with app.app_context():
    v = Vehicle(name='Test car'); db.session.add(v); db.session.commit()
    acc = xa.save_session(v.id, DOC)
    out['due'] = xa.is_due(acc)
    days = ['2026-01-0%d' % i for i in range(1, 7)]
    fake = Fake(days)
    xa.OPENER_FACTORY = fake
    out['r1'] = xa.run_account(acc.id, pause_s=0)
    out['rows'] = EnergyDay.query.filter_by(vehicle_id=v.id).count()
    out['details1'] = sum(1 for p in fake.paths if p == '/report/day/detail')
    fake.paths.clear()
    out['r2'] = xa.run_account(acc.id, pause_s=0)
    out['details2'] = sum(1 for p in fake.paths if p == '/report/day/detail')
    acc = db.session.get(VendorAccount, acc.id)
    out['sealed_plain'] = SECRET_ in (acc.session_enc or '')
    raw = db.session.execute(db.text('SELECT session_enc FROM vendor_accounts')).scalar()
    out['db_plain'] = SECRET_ in raw
    out['state'] = ed.report_state(v.id)['session']
    out['acc'] = xa.account_for(v.id)['session']
    out['due_after'] = xa.is_due(acc)
    # expired: renewal lands on the sign-in page, not on the report
    fake.expired = True
    out['r3'] = xa.run_account(acc.id, pause_s=0)
    out['renew_tried'] = any(p.startswith('https://login.xpeng.com') for p in fake.paths)
    out['state3'] = ed.report_state(v.id)['session']
    acc = db.session.get(VendorAccount, acc.id)
    out['expired_since'] = acc.expired_since is not None
    out['rows3'] = EnergyDay.query.filter_by(vehicle_id=v.id).count()
    # tick runs nothing that is not due
    out['tick'] = xa.tick()
    # a bad document is refused, the stored one stays
    try:
        xa.save_session(v.id, {'format': 'xpeng-web-cookies/1', 'cookies': []})
        out['bad'] = 'accepted'
    except Exception as exc:
        out['bad'] = str(exc)
print(json.dumps(out, default=str))
""".replace('SECRET_', repr(SECRET)))
        assert res['due'] is True
        assert res['r1'] == 'ok' and res['rows'] == 6 and res['details1'] == 6
        assert res['r2'] == 'ok' and res['details2'] == 3     # only the last three again
        assert res['sealed_plain'] is False and res['db_plain'] is False
        assert res['state'] == 'ok' and res['acc'] == 'ok' and res['due_after'] is False
        assert res['r3'] == 'expired' and res['renew_tried'] is True
        assert res['state3'] == 'expired' and res['expired_since'] is True
        assert res['rows3'] == 6
        assert res['tick'] == []
        assert res['bad'] == 'no_cookies'
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_shell_import_reads_stdin_and_the_app_can_open_it():
    d = tempfile.mkdtemp(prefix='evct-xcli-')
    try:
        _run(d, r"""
with app.app_context():
    db.session.add(Vehicle(name='Car')); db.session.commit()
print('{}')
""")
        env = dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='xpeng-acc-test')
        p = subprocess.run([sys.executable, '-m', 'services.xpeng_session', 'import',
                            '--vehicle-id', '1'], cwd=ROOT, env=env, input=json.dumps(_doc()),
                           capture_output=True, text=True, timeout=60)
        assert p.returncode == 0, p.stderr
        assert SECRET not in p.stdout + p.stderr
        bad = subprocess.run([sys.executable, '-m', 'services.xpeng_session', 'import',
                              '--vehicle-id', '1'], cwd=ROOT, env=env, input='{"format": 1}',
                             capture_output=True, text=True, timeout=60)
        assert bad.returncode == 2
        res = _run(d, r"""
from services import session_vault
with app.app_context():
    acc = VendorAccount.query.first()
    doc = json.loads(session_vault.open_(acc.session_enc))
    print(json.dumps({'n': len(doc['cookies']), 'due': xa.is_due(acc),
                      'session': acc.last_session}))
""")
        assert res == {'n': 3, 'due': True, 'session': 'new'}
    finally:
        shutil.rmtree(d, ignore_errors=True)
