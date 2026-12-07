# -*- coding: utf-8 -*-
"""Live values: taking over an xpengtoolkit set-up from the "Add XPENG" page.

The page sends the files the driver picked (a folder, single files, or a zip
or tar of them) to ``POST /api/xpeng/live/import``. These tests pin down:

* only known file names are taken, by base name, from folders and archives;
  links, oversized entries, broken archives and packed bombs are refused
  without unpacking more than the limits,
* nothing is stored until the whole set fits AND the driver ticked that the
  other client of the session is stopped (one session, one client),
* a complete set stores the app profile and the sign-in sealed, switches the
  car to the live access and asks for a first refresh,
* the answer never echoes a token.

Everything is generated at test time (``tests/_xpeng_app_fake.py``); nothing of
XPENG's is in here.
"""
import base64
import gzip
import io
import json
import os
import secrets
import sys
import tarfile
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tests'))

# Imported here, before any test swaps the app modules: re-importing the
# certificate library inside a test would mix two copies of its classes.
from cryptography import x509                                    # noqa: E402,F401
from cryptography.hazmat.primitives import serialization         # noqa: E402,F401
from cryptography.hazmat.primitives.asymmetric import ec, rsa    # noqa: E402,F401
from cryptography.x509.oid import ExtendedKeyUsageOID            # noqa: E402,F401

import _xpeng_app_fake as fake                                   # noqa: E402
from services import xpeng_app_import as takeover                # noqa: E402


# ── material ──────────────────────────────────────────────────────────
def _profile_files(tmp_path) -> dict:
    """xpengtoolkit's certificate folder and integration file, made up."""
    material = fake.make_material(tmp_path)
    src = (f"APP_SECRET = {secrets.token_hex(16)!r}\n"
           f"PROD_RSA_PUBLIC_KEY_B64 = {material['profile']['app']['password_key']!r}\n"
           "DEFAULT_APP_CONFIG = {\n"
           "    'AppId': 'test_app',\n"
           "    'Client': 've=1.0;br=x;di=placeholder;t=0',\n"
           "    'ExtraHeaders': 'Accept: x\\nUser-Agent: app/1.0 (1; model; Android; 16; maker; store)',\n"
           "    'LoginBaseUrl': 'https://127.0.0.1:1234',\n"
           "}\n")
    return {'ca-chain.crt': material['ca_pem'], 'client-cert-0.pem': material['client_cert_pem'],
            'client-key.pem': material['client_key_pem'], 'xpeng_api.py': src}


def _token_doc():
    return {'accessToken': 'eyJ' + 'test.' + secrets.token_hex(12),
            'refreshToken': 'eyJ' + 'test.' + secrets.token_hex(12), 'uid': '4242'}


def _tenant(dev):
    keys = {str(i): base64.b64encode(os.urandom(16)).decode() for i in range(10)}
    return {'deviceId': dev, 'keys': keys, 'teeId': secrets.token_hex(32), 'version': 2}


def _signin_files(vin=None) -> dict:
    dev = secrets.token_hex(16)
    tokens = _token_doc()
    if vin:
        tokens['vin'] = vin
    return {'xpeng_tokens.json': json.dumps({'json': tokens}),
            'xpeng_tenant.json': json.dumps(_tenant(dev)), 'device_id.txt': dev + '\n'}


def _parts(files: dict, folder='xpengtoolkit'):
    return [(f'{folder}/{name}', text.encode()) for name, text in files.items()]


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return buf.getvalue()


def _tar(entries, gz=False) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz' if gz else 'w') as tf:
        for name, data, typ in entries:
            ti = tarfile.TarInfo(name)
            if typ is not None:
                ti.type, ti.linkname = typ, '/etc/hostname'
                tf.addfile(ti)
                continue
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


# ── collecting ────────────────────────────────────────────────────────
def test_only_known_names_are_taken_from_a_folder():
    found = takeover.collect([
        ('xpengtoolkit/xpeng_tokens.json', b'{"a": 1}'),
        ('xpengtoolkit/certs/ca-chain.crt', b'ca'),
        ('xpengtoolkit/README.md', b'ignored'),
        ('xpengtoolkit/__pycache__/xpeng_api.cpython-312.pyc', b'\x00\x01'),
    ])
    assert found == {'tokens': '{"a": 1}', 'ca_chain': 'ca'}


def test_the_page_and_the_server_agree_on_what_to_send():
    for name in ('a/xpeng_tokens.json', 'device_id.txt', 'core.config_entries',
                 'set.zip', 'set.tar.gz', 'SET.TGZ', 'set.tar'):
        assert takeover.is_wanted(name), name
    for name in ('photo.jpg', 'xpeng_tokens.json.bak', 'notes.txt'):
        assert not takeover.is_wanted(name), name
    page = open(os.path.join(ROOT, 'templates', 'xpeng_connect.html'), encoding='utf-8').read()
    for name in takeover.KNOWN:
        assert name in page, f'the page filter does not know {name}'


def test_zip_and_tar_gz_are_unpacked_by_base_name(tmp_path):
    files = {'xpengtoolkit/certs/ca-chain.crt': 'ca', 'xpengtoolkit/xpeng_tenant.json': '{}',
             'xpengtoolkit/other.txt': 'x'}
    assert takeover.collect([('set.zip', _zip(files))]) == {'ca_chain': 'ca', 'tenant': '{}'}
    tgz = _tar([('certs/client-key.pem', b'key', None), ('device_id.txt', b'dev', None),
                ('xpeng_tokens.json', b'', tarfile.SYMTYPE)], gz=True)
    # the link is ignored (never followed), the two regular files are taken
    assert takeover.collect([('set.tgz', tgz)]) == {'client_key': 'key', 'device_id': 'dev'}


def test_oversized_broken_and_packed_bombs_are_refused(monkeypatch):
    big = b'x' * (takeover.MAX_FILE + 1)
    with pytest.raises(takeover.TakeoverError) as ei:
        takeover.collect([('xpeng_api.py', big)])
    assert ei.value.word == 'file_too_large' and ei.value.missing == ['xpeng_api.py']
    with pytest.raises(takeover.TakeoverError) as ei:
        takeover.collect([('set.zip', _zip({'xpeng_api.py': big.decode()}))])
    assert ei.value.word == 'file_too_large'
    with pytest.raises(takeover.TakeoverError) as ei:
        takeover.collect([('set.zip', b'PK\x03\x04 not really a zip')])
    assert ei.value.word == 'bad_archive'
    with pytest.raises(takeover.TakeoverError) as ei:
        takeover.collect([('set.tar.gz', b'\x1f\x8b\x08 broken')])
    assert ei.value.word == 'bad_archive'
    # A small gzip that unpacks into far more than the ceiling stops at it.
    monkeypatch.setattr(takeover, 'MAX_UNPACKED', 64 * 1024)
    bomb = gzip.compress(b'\0' * (4 * 1024 * 1024))
    assert len(bomb) < 64 * 1024
    with pytest.raises(takeover.TakeoverError) as ei:
        takeover.collect([('set.tgz', bomb)])
    assert ei.value.word == 'file_too_large'
    with pytest.raises(takeover.TakeoverError) as ei:
        takeover.collect([('a.txt', b'')] * (takeover.MAX_PARTS + 1))
    assert ei.value.word == 'too_many_files'


def test_two_different_copies_of_one_file_are_not_guessed():
    same = takeover.collect([('a/device_id.txt', b'abc\n'), ('b/device_id.txt', b'abc')])
    assert same == {'device_id': 'abc\n'}
    with pytest.raises(takeover.TakeoverError) as ei:
        takeover.collect([('a/device_id.txt', b'abc'), ('backup/device_id.txt', b'old')])
    assert ei.value.word == 'duplicate_files' and ei.value.missing == ['device_id.txt']


# ── the route ─────────────────────────────────────────────────────────
@pytest.fixture
def env(fresh_app_modules, tmp_path):
    data = tmp_path / 'data'
    data.mkdir()
    fresh_app_modules(('app', 'config', 'models', 'services.trips_service'),
                      EV_DATA_DIR=str(data),
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'xpeng-import-test')
    from app import create_app
    app = create_app()
    with app.app_context():
        from models.database import AppConfig, Vehicle, db
        AppConfig.set('vehicle_sync_enabled', 'false')
        # A fresh app seeds car #1 itself; give it another source first.
        v = Vehicle.query.order_by(Vehicle.id).first()
        if v is None:
            v = Vehicle(name='Probewagen')
            db.session.add(v)
        v.api_brand, v.api_username = 'kia', 'old-user'
        db.session.commit()
        assert v.id == 1
    yield app


def _post(app, files: dict, *, moved=True, vehicle_id=1, origin=None, raw_parts=None):
    data = {'vehicle_id': str(vehicle_id)}
    if moved:
        data['moved'] = '1'
    parts = raw_parts if raw_parts is not None else _parts(files)
    data['files'] = [(io.BytesIO(blob), name.rsplit('/', 1)[-1]) for name, blob in parts]
    headers = {'Origin': origin} if origin else {}
    r = app.test_client().post('/api/xpeng/live/import', data=data, headers=headers,
                               content_type='multipart/form-data')
    return r.status_code, r.get_json(), r.get_data(as_text=True)


def _stored(app):
    from models.database import Vehicle, VendorAccount, db
    from services import xpeng_app_profile as profile
    with app.app_context():
        v = db.session.get(Vehicle, 1)
        acc = VendorAccount.query.filter_by(vehicle_id=1, source='xpeng_app').first()
        return profile.exists(), acc is not None, v.api_brand


def test_nothing_is_stored_until_the_set_fits_and_the_move_is_confirmed(env, tmp_path):
    prof, signin = _profile_files(tmp_path), _signin_files()
    code, j, _ = _post(env, {**prof, **signin}, moved=False)
    assert (code, j['error']) == (400, 'move_not_confirmed')
    assert _stored(env) == (False, False, 'kia')

    code, j, _ = _post(env, {**prof, **signin}, origin='https://evil.example')
    assert code == 403 and _stored(env) == (False, False, 'kia')

    part = {k: v for k, v in prof.items() if k != 'client-key.pem'}
    code, j, _ = _post(env, {**part, **signin})
    assert (code, j['error'], j['missing']) == (400, 'profile_incomplete', ['client-key.pem'])

    code, j, _ = _post(env, signin)
    assert (code, j['error']) == (400, 'no_profile_files')
    assert set(j['missing']) == set(prof)

    code, j, _ = _post(env, {**prof, 'device_id.txt': signin['device_id.txt']})
    assert (code, j['error']) == (400, 'signin_incomplete')
    assert j['missing'] == ['xpeng_tenant.json', 'xpeng_tokens.json']

    code, j, _ = _post(env, prof)
    assert (code, j['error']) == (400, 'no_signin_files')

    code, j, _ = _post(env, {}, raw_parts=[('photo.jpg', b'\xff\xd8')])
    assert (code, j['error']) == (400, 'nothing_found')

    bad = dict(prof, **{'client-key.pem': fake.make_material(tmp_path)['client_key_pem']})
    code, j, _ = _post(env, {**bad, **signin})
    assert (code, j['error'], j['detail']) == (400, 'profile_bad', 'key_mismatch')
    assert _stored(env) == (False, False, 'kia')


def test_a_complete_set_switches_the_car_to_live_values(env, tmp_path):
    from services.vehicle import sync_service
    prof, signin = _profile_files(tmp_path), _signin_files()
    tokens = json.loads(signin['xpeng_tokens.json'])['json']
    zipped = _zip({f'xpengtoolkit/{k}': v for k, v in {**prof, **signin}.items()})
    sync_service._force_refresh_pending.pop(1, None)
    code, j, text = _post(env, {}, raw_parts=[('xpengtoolkit.zip', zipped)])
    assert code == 200 and j['ok'] is True and j['profile'] is True and j['vehicle_id'] == 1
    assert _stored(env) == (True, True, 'xpeng_app')
    assert sync_service._force_refresh_pending.get(1) == 'xpeng_live_import'
    for secret in (tokens['accessToken'], tokens['refreshToken']):
        assert secret not in text

    # A new sign-in later needs only its own files: the stored profile stays.
    from services import xpeng_app_profile as profile
    with env.app_context():
        before = profile.load()['source']['sha256']
    code, j, _ = _post(env, _signin_files())
    assert code == 200 and j['profile'] is False
    with env.app_context():
        assert profile.load()['source']['sha256'] == before


def test_home_assistant_entries_are_matched_by_the_cars_vin(env, tmp_path):
    from models.database import Vehicle, db
    prof = _profile_files(tmp_path)
    vin_a, vin_b = fake.new_vin(), fake.new_vin()

    def entry(vin):
        dev = secrets.token_hex(16)
        return {'domain': 'xpeng', 'options': {'configured_device_id': dev},
                'data': {'login_tokens': json.dumps(_token_doc()),
                         'tenant_data': json.dumps(_tenant(dev)), 'vin': vin}}
    entries = json.dumps({'data': {'entries': [entry(vin_a), entry(vin_b)]}})
    code, j, _ = _post(env, {**prof, 'core.config_entries': entries})
    assert (code, j['error']) == (400, 'several_entries')
    with env.app_context():
        db.session.get(Vehicle, 1).api_vin = vin_b
        db.session.commit()
    code, j, _ = _post(env, {**prof, 'core.config_entries': entries})
    assert code == 200 and j['vin_tail'] == vin_b[-4:]


def test_the_page_offers_pick_tick_take_over_and_folds_the_commands(env):
    html = env.test_client().get('/xpeng/connect').get_data(as_text=True)
    for must in ('id="xpc-xt-pick-files"', 'id="xpc-xt-moved"', 'id="xpc-xt-go" disabled',
                 'webkitdirectory'):
        assert must in html, must
    card = html[html.index('id="xpc-xt"'):]
    # the shell lines exist only inside the closed "advanced" part of the card
    adv = card.index('<details class="xpc-more xpc-adv mt-1">')
    assert card.index('import-xpengtoolkit') > adv
    assert 'docker exec' not in card[:adv]
