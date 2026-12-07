# -*- coding: utf-8 -*-
"""Test bench for the read-only XPENG live connector (app cloud + live feed).

What runs here, and what does not:

* The XPENG cloud is replaced by ``tests/_xpeng_app_fake.py``: a real HTTPS
  server on 127.0.0.1 that demands a client certificate and verifies the
  request envelope exactly like the cloud does (outer signature, encrypted
  authorization block, inner signature, token bytes). Certificates, keys,
  secrets, tenant and tokens are all generated at test time, so the bench
  contains nothing of XPENG's.
* The live feed (MQTT) is replaced by a fake client; the connector must only
  ever subscribe, never publish.
* The sync model is the real one: an in-memory app (fresh ``app`` / ``config``
  / ``models`` modules, a throw-away data folder) files the snapshots through
  ``app._save_vehicle_sync`` and the trip log / parking events are read back.
* No network beyond 127.0.0.1, no paho-mqtt import.

Run with:  python3 -m pytest -q tests/test_xpeng_app_live.py
"""
import base64
import io
import json
import os
import re
import secrets
import sys
import tarfile
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tests'))

import _xpeng_app_fake as fake                                   # noqa: E402
from services import xpeng_app_accounts as accounts              # noqa: E402
from services import xpeng_app_api as api                        # noqa: E402
from services import xpeng_app_live as live                      # noqa: E402
from services import xpeng_app_profile as profile_mod            # noqa: E402


# ── fixtures ──────────────────────────────────────────────────────────
@pytest.fixture
def cloud(tmp_path):
    material = fake.make_material(tmp_path)
    c = fake.FakeXpengCloud(material)
    yield c
    c.stop()


def _client(cloud, **kw):
    prof = profile_mod.validate(cloud.profile_doc())
    return api.XpengAppClient(prof, cloud.session_doc(),
                              extra_ca=cloud.material['ca_pem'], timeout=10, **kw)


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _frame(vin, instant=None, interval=None, **kw):
    return fake.state_frame(vin, instant=instant, interval=interval, **kw)


VIN = 'TEST00000000000001'


# ── 1. the envelope ───────────────────────────────────────────────────
def test_envelope_signatures_and_token_extension_are_accepted(cloud):
    client = _client(cloud)
    cars = client.vehicles()
    assert [c['vin'] for c in cars] == [cloud.vin]
    assert cars[0]['vehicleTypeCode'] == cloud.vehicle_type_code
    assert cloud.count(fake.PATH_VEHICLES) == 1
    assert cloud.failures() == [], cloud.failures()


def test_fetch_tenant_yields_the_ten_keys_of_the_server(cloud):
    client = api.XpengAppClient(profile_mod.validate(cloud.profile_doc()),
                                {'device_id': cloud.device_id},
                                extra_ca=cloud.material['ca_pem'], timeout=10)
    tenant = client.fetch_tenant()
    assert tenant['teeId'] == cloud.tee_id and tenant['version'] == 2
    got = {int(i): base64.b64decode(k) for i, k in tenant['keys'].items()}
    assert len(got) == 10 and got == cloud.keys
    assert cloud.failures() == []


def test_a_request_without_a_client_certificate_is_refused(cloud):
    """The server demands mutual TLS; a client without a certificate never gets an answer."""
    import ssl
    import urllib.error
    import urllib.request
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cadata=cloud.material['ca_pem'])
    req = urllib.request.Request(f'https://127.0.0.1:{cloud.port}/x', data=b'{}', method='POST')
    with pytest.raises((urllib.error.URLError, ssl.SSLError, ConnectionError, OSError)):
        urllib.request.urlopen(req, timeout=5, context=ctx).read()
    assert cloud.requests == []


# ── 2./3. refresh ─────────────────────────────────────────────────────
def test_expired_access_is_refreshed_once_and_the_new_pair_is_used(cloud):
    stored = []
    client = _client(cloud, on_tokens=stored.append)
    before = client.session['access_token']
    cloud.expire_access()
    state = client.vehicle_state(cloud.vin, cloud.vehicle_type_code)
    assert state['charge']['battery_soc'] == 55
    assert cloud.count(fake.PATH_REFRESH) == 1
    assert len(stored) == 1
    assert stored[0]['access_token'] != before
    assert stored[0]['access_token'] == cloud.access_block
    assert json.loads(cloud.bodies[fake.PATH_STATE])['vin'] == cloud.vin
    # a later call carries the new token, the server validates it
    assert client.vehicles()
    assert cloud.count(fake.PATH_REFRESH) == 1
    assert cloud.failures() == [], cloud.failures()


def test_session_ended_raises_and_does_not_retry_forever(cloud):
    cloud.mode = 'ended'
    cloud.expire_access()
    client = _client(cloud)
    with pytest.raises(api.SessionEnded):
        client.vehicle_state(cloud.vin)
    assert cloud.count(fake.PATH_REFRESH) == 1
    assert cloud.count(fake.PATH_STATE) == 1          # the one answered with the expiry code
    assert cloud.failures() == []


# ── 4. feed frames → status ───────────────────────────────────────────
def test_feed_frames_become_a_status_and_an_invalid_fix_keeps_the_old_position():
    clock = Clock()
    st = live.LiveState(VIN, clock=clock)
    kind = st.apply_frame(json.dumps(_frame(
        VIN,
        instant={'charge': {'battery_soc': 55.4, 'charging_state': 2},
                 'odometer': {'total_mileage': 12345.6, 'avalible_driving_distance': 280.4}},
        interval={'charge': {'power': 7.2, 'voltage': 231, 'electricity': 31},
                  'drive': {'latitude': 48.1, 'longitude': 11.5, 'coordValid': True}})))
    assert kind == 'state'
    s = st.to_status()
    assert s.soc_percent == 55 and s.odometer_km == 12345 and s.estimated_range_km == 280
    assert s.is_plugged_in is True and s.is_charging is True
    assert s.charge_power_kw == 7.2
    assert (s.location_lat, s.location_lon) == (48.1, 11.5)
    fix_time = datetime.fromtimestamp(clock.t, timezone.utc)
    assert s.location_last_updated_at == fix_time
    assert s.location_last_updated_at.tzinfo is not None
    assert s.raw_data['fix_age_s'] == 0
    assert s.raw_data['charge_voltage_v'] == 231 and s.raw_data['charge_current_a'] == 31

    clock.t += 600
    assert st.apply_frame(_frame(VIN, interval={'drive': {
        'latitude': 49.9, 'longitude': 12.9, 'coordValid': False}})) == 'state'
    s2 = st.to_status()
    assert (s2.location_lat, s2.location_lon) == (48.1, 11.5)
    assert s2.raw_data['fix_age_s'] == 600
    assert s2.location_last_updated_at == fix_time
    # a valid fix moves the position and resets the age
    st.apply_frame(_frame(VIN, interval={'drive': {
        'latitude': 49.9, 'longitude': 12.9, 'coordValid': True}}))
    s3 = st.to_status()
    assert (s3.location_lat, s3.location_lon) == (49.9, 12.9)
    assert s3.raw_data['fix_age_s'] == 0


# ── 5. merging, replay, kick ──────────────────────────────────────────
def test_partial_frames_merge_section_by_section():
    st = live.LiveState(VIN, clock=Clock())
    st.apply_frame(_frame(VIN, instant={'charge': {'battery_soc': 50}}))
    st.apply_frame(_frame(VIN, instant={'charge': {'charging_state': 1},
                                        'odometer': {'total_mileage': 1000}}))
    snap = st.snapshot()['instant']
    assert snap['charge'] == {'battery_soc': 50, 'charging_state': 1}
    assert snap['odometer'] == {'total_mileage': 1000}


def test_replayed_odometer_minus_one_other_vin_and_kick():
    clock = Clock()
    st = live.LiveState(VIN, clock=clock)
    assert st.apply_frame(_frame(VIN, instant={'odometer': {'total_mileage': 1000}})) == 'state'
    # lower than the highest seen: an old frame, ignored as a whole
    assert st.apply_frame(_frame(VIN, instant={
        'odometer': {'total_mileage': 900}, 'charge': {'battery_soc': 11}})) == 'replay'
    assert st.rejected == 1
    assert 'charge' not in st.snapshot()['instant']
    # -1 means "no value": the frame is merged, the odometer is not
    assert st.apply_frame(_frame(VIN, instant={'odometer': {
        'total_mileage': -1, 'avalible_driving_distance': 200}})) == 'state'
    odo = st.snapshot()['instant']['odometer']
    assert odo['total_mileage'] == 1000 and odo['avalible_driving_distance'] == 200
    # another car's frame
    assert st.apply_frame(_frame('TEST99999999999999', instant={
        'charge': {'battery_soc': 5}})) == 'other'
    assert 'charge' not in st.snapshot()['instant']
    # not a state message at all
    assert st.apply_frame(_frame(VIN, instant={'charge': {'battery_soc': 5}},
                                 msg_type=2)) == 'other'
    assert st.apply_frame(b'not json') == 'bad'
    # "signed in elsewhere"
    kick = {'service_type': 17, 'msg_type': 1, 'msg_content': {'code': 4003007}}
    assert st.apply_frame(kick) == 'kick'
    assert st.kicked_until == pytest.approx(clock.t + 300)


# ── 6. charging detection ─────────────────────────────────────────────
def test_charging_detection_rules():
    cf = live.charging_from
    assert cf({'charging_state': 1}, None) == (True, False)          # plugged, not charging
    assert cf({'charging_state': 2}, None) == (True, True)
    assert cf({'charging_state': 0}, 6.0) == (False, False)          # power without a plug
    assert cf({'charge_gun_status': 1}, 7.0) == (True, True)         # third-party wallbox
    assert cf({'charge_gun_status': 1}, 0.0) == (True, False)
    assert cf({'charging_state': 15, 'charge_connector_status': 0}, None) == (False, False)
    assert cf({'charging_state': 15, 'charge_connector_status': 0}, 5.0) == (False, False)
    assert cf({'slow_charge_port_status': 2}, None) == (True, False)  # no gun/connector info
    assert cf({'charge_connector_status': 3}, 2.0) == (True, True)


# ── 7. cloud-state merge ──────────────────────────────────────────────
def _widget(odo=1000, rng=250, range_type=1):
    return {'charge': {'battery_soc': 61}, 'odometer': {
                'total_mileage': odo, 'avalible_driving_distance': rng, 'range_type': range_type},
            'door': {'frontLeft': 1}, 'window': {'x': 1}, 'ext': {'vehicleMode': 2},
            'trunkPower': {'y': 1}, 'timer': {'z': 1}}


def test_cloud_state_is_merged_only_when_the_feed_is_stale():
    clock = Clock()
    st = live.LiveState(VIN, clock=clock)
    st.apply_frame(_frame(VIN, instant={
        'charge': {'battery_soc': 50}, 'ext': {'vehicleMode': 1},
        'odometer': {'total_mileage': 1000, 'avalible_driving_distance': 400,
                     'range_type': 1}}))
    assert st.apply_widget(_widget()) == 'fresh'
    assert st.snapshot()['instant']['charge']['battery_soc'] == 50

    clock.t += live.ENERGY_STALE_S + 1
    assert st.apply_widget(_widget(odo=900)) == 'behind'
    assert st.apply_widget(_widget(odo=-1)) == 'empty'
    assert st.apply_widget({}) == 'empty'
    assert st.snapshot()['instant']['charge']['battery_soc'] == 50

    # a different range standard keeps the car's own range (and the odometer moves on)
    assert st.apply_widget(_widget(odo=1005, rng=250, range_type=2)) == 'merged'
    inst = st.snapshot()['instant']
    assert inst['charge']['battery_soc'] == 61
    assert inst['odometer']['total_mileage'] == 1005
    assert inst['odometer']['avalible_driving_distance'] == 400
    assert inst['odometer']['range_type'] == 1
    # the feed is the authority for doors, windows, trunk, mode, timer
    assert 'door' not in inst and 'window' not in inst
    assert 'trunkPower' not in inst and 'timer' not in inst
    assert inst['ext'] == {'vehicleMode': 1}
    assert st.widget_at == clock.t

    # same range standard: the cloud's range is taken
    assert st.apply_widget(_widget(odo=1005, rng=260, range_type=1)) == 'merged'
    assert st.snapshot()['instant']['odometer']['avalible_driving_distance'] == 260


# ── 8./9. the connector inside an app ─────────────────────────────────
@pytest.fixture
def env(fresh_app_modules, tmp_path):
    from services.vehicle.connector_xpeng_app import XpengAppConnector
    data = tmp_path / 'data'
    data.mkdir()
    fresh_app_modules(('app', 'config', 'models', 'services.trips_service'),
                      EV_DATA_DIR=str(data),
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'xpeng-live-test')
    from app import create_app
    app = create_app()
    cloud = fake.FakeXpengCloud(fake.make_material(tmp_path))
    saved = (XpengAppConnector.SENDER, XpengAppConnector.EXTRA_CA, XpengAppConnector.MQTT_FACTORY)
    with app.app_context():
        from models.database import AppConfig
        AppConfig.set('vehicle_sync_enabled', 'false')
        profile_mod.save(cloud.profile_doc())
        XpengAppConnector.SENDER = None
        XpengAppConnector.EXTRA_CA = cloud.material['ca_pem']
        XpengAppConnector.MQTT_FACTORY = None
        try:
            yield SimpleNamespace(app=app, cloud=cloud, cls=XpengAppConnector, data=str(data))
        finally:
            live.stop_all()
            XpengAppConnector.SENDER, XpengAppConnector.EXTRA_CA, \
                XpengAppConnector.MQTT_FACTORY = saved
            cloud.stop()


def _car(brand='kia', username='old-user'):
    from models.database import Vehicle, db
    v = Vehicle(name='Probewagen', api_brand=brand, api_username=username)
    db.session.add(v)
    db.session.commit()
    return v


def _wait(cond, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def test_connector_end_to_end_reads_cloud_and_feed_and_never_publishes(env):
    cloud, cls = env.cloud, env.cls
    v = _car()
    acc = accounts.save(v.id, cloud.session_doc(), use_for_car=True)
    assert v.api_brand == 'xpeng_app' and v.api_username.startswith('xpa-')
    assert acc.report_vehicle_key == v.api_username
    # the stored session is sealed: no token in the row
    assert cloud.access_block not in (acc.session_enc or '')

    frame = _frame(cloud.vin,
                   instant={'charge': {'battery_soc': 72, 'charging_state': 2},
                            'odometer': {'total_mileage': 12010, 'avalible_driving_distance': 310}},
                   interval={'charge': {'power': 11.0, 'voltage': 400, 'electricity': 16},
                             'drive': {'latitude': 48.2, 'longitude': 11.6, 'coordValid': True}})
    mq = fake.factory([frame])
    cls.MQTT_FACTORY = mq

    conn = cls({'username': v.api_username})
    first = conn.get_status(force=True)
    assert first.soc_percent in (55, 72)                    # cloud widget or feed, whichever came first
    feed = live.get_feed(v.api_username)
    assert feed is not None and feed.alive()
    assert _wait(lambda: feed.state.frames >= 1), (feed.last_error, mq.clients)

    status = cls({'username': v.api_username}).get_status()
    assert status.soc_percent == 72 and status.is_charging is True
    assert status.charge_power_kw == 11.0 and status.odometer_km == 12010
    assert (status.location_lat, status.location_lon) == (48.2, 11.6)
    assert status.vehicle_name == 'Testcar' or status.vehicle_name is None
    assert status.raw_data['source'] == 'xpeng_app'
    assert status.raw_data['live_connected'] is True

    assert len(mq.clients) == 1
    client = mq.clients[0]
    assert client.published == []
    with pytest.raises(PermissionError):
        client.publish('Xmart/Msg/User/x', b'wake')
    assert client.published == []
    assert client.subscribed == [(f'Xmart/Msg/User/{cloud.uid}', 1)]
    assert client.credentials[1].startswith('pw-')
    assert client.tls_context is not None
    assert cloud.failures() == [], cloud.failures()
    # the connector only reads: no other path was ever called
    assert {r['path'] for r in cloud.requests} <= {fake.PATH_STATE, fake.PATH_MQTT,
                                                   fake.PATH_VEHICLES, fake.PATH_REFRESH}


def test_expired_once_then_silent_and_a_way_back(env):
    from models.database import VendorAccount, Vehicle, db
    cloud, cls = env.cloud, env.cls
    v = _car(brand='kia', username='old-user')
    accounts.save(v.id, cloud.session_doc(), use_for_car=True)
    handle = v.api_username
    cloud.mode = 'ended'
    cloud.expire_access()

    with pytest.raises(Exception) as ei:
        cls({'username': handle}).get_status()
    assert getattr(ei.value, 'kind', None) == 'token_expired'
    db.session.expire_all()                                # the hook wrote in its own context
    acc = VendorAccount.query.filter_by(vehicle_id=v.id, source='xpeng_app').one()
    assert acc.last_session == 'expired'
    since = acc.expired_since
    assert since is not None
    n_requests = len(cloud.requests)
    assert n_requests >= 1

    with pytest.raises(Exception) as ei2:
        cls({'username': handle}).get_status()
    assert getattr(ei2.value, 'kind', None) == 'token_expired'
    assert len(cloud.requests) == n_requests               # no new request
    db.session.expire_all()
    acc = VendorAccount.query.filter_by(vehicle_id=v.id, source='xpeng_app').one()
    assert acc.expired_since == since and acc.last_session == 'expired'

    assert accounts.switch_back(v.id) is True
    db.session.expire_all()
    v = db.session.get(Vehicle, v.id)
    assert (v.api_brand, v.api_username) == ('kia', 'old-user')
    assert accounts.switch_back(v.id) is False             # already back


def test_refreshed_tokens_are_stored_back_sealed(env):
    from models.database import VendorAccount, db
    cloud, cls = env.cloud, env.cls
    v = _car()
    accounts.save(v.id, cloud.session_doc(), use_for_car=True)
    cloud.expire_access()
    cls({'username': v.api_username}).get_status(force=True)
    assert cloud.count(fake.PATH_REFRESH) == 1
    db.session.expire_all()
    acc = VendorAccount.query.filter_by(vehicle_id=v.id, source='xpeng_app').one()
    stored = accounts.load(acc)
    assert stored['access_token'] == cloud.access_block
    assert stored['refresh_token'] == cloud.refresh_block
    assert cloud.access_block not in acc.session_enc


# ── 10. trip and charge through the sync model ────────────────────────
def test_charge_then_drive_then_park_is_filed_as_one_trip(env, monkeypatch):
    import app as A
    from models.database import AppConfig, ParkingEvent, VehicleSync, db
    from sqlalchemy import event
    from services.trips_service import get_trips

    A_POS, B_POS = (48.1000, 11.5000), (48.2000, 11.7000)
    AppConfig.set('home_lat', str(B_POS[0]))
    AppConfig.set('home_lon', str(B_POS[1]))
    AppConfig.set('work_lat', str(A_POS[0]))
    AppConfig.set('work_lon', str(A_POS[1]))
    v = _car(brand='xpeng_app', username='xpa-test')

    base = datetime(2026, 3, 2, 8, 0)                       # naive local, like the sync rows
    now = {'t': base}
    monkeypatch.setattr(A, '_poll_clock', lambda: now['t'])

    def stamp(mapper, conn, target):
        target.timestamp = now['t']

    event.listen(VehicleSync, 'before_insert', stamp)
    try:
        st = live.LiveState(VIN, clock=lambda: now['t'].timestamp())

        def poll(minutes, odo, soc, charge_state, pos, power=0.0, shift='P', speed=0):
            now['t'] = base + timedelta(minutes=minutes)
            st.apply_frame(_frame(
                VIN,
                instant={'charge': {'battery_soc': soc, 'charging_state': charge_state},
                         'odometer': {'total_mileage': odo, 'avalible_driving_distance': soc * 4},
                         'drive': {'shift_state': shift}},
                interval={'charge': {'power': power},
                          'drive': {'latitude': pos[0], 'longitude': pos[1],
                                    'coordValid': True, 'speed': speed}}))
            s = st.to_status()
            return A._save_vehicle_sync(s, 64.0, raw_json=json.dumps(s.raw_data),
                                        vehicle_id=v.id)

        for minutes, soc in ((0, 40), (30, 50), (60, 62), (90, 74)):
            poll(minutes, 5000, soc, 2, A_POS, power=7.2)
        poll(100, 5000, 75, 0, A_POS)                      # unplugged
        poll(110, 5000, 75, 0, A_POS)
        mid = (48.15, 11.6)
        poll(120, 5010, 73, 0, mid, shift='D', speed=60)
        poll(130, 5020, 71, 0, B_POS, shift='D', speed=50)
        poll(140, 5020, 71, 0, B_POS)                      # parked at B
        poll(150, 5020, 71, 0, B_POS)

        rows = (VehicleSync.query.filter_by(vehicle_id=v.id)
                .order_by(VehicleSync.timestamp).all())
        assert any(r.is_charging for r in rows)
        charging = [r for r in rows if r.is_charging]
        assert [r.soc_percent for r in charging] == [40, 50, 62, 74]
        assert all(r.charge_power_kw == 7.2 for r in charging)
        assert not any(r.is_charging for r in rows if r.timestamp >= base + timedelta(minutes=100))
        assert all(r.location_last_updated_at is not None for r in rows)

        trips = get_trips(vehicle_id=v.id)
        assert len(trips) == 1, trips
        t = trips[0]
        assert t['km'] == 20
        assert t['from']['label'] == 'work' and t['to']['label'] == 'home'
        stops = (ParkingEvent.query.filter_by(vehicle_id=v.id)
                 .order_by(ParkingEvent.arrived_at).all())
        assert [s.label for s in stops] == ['work', 'home']
        assert stops[-1].departed_at is None
        # the charge that ended was noticed by the sync model (needs review)
        from models.database import Charge
        auto = Charge.query.all()
        assert len(auto) == 1 and auto[0].needs_review
    finally:
        event.remove(VehicleSync, 'before_insert', stamp)


# ── 11. profile import ────────────────────────────────────────────────
def _xtk_files(material, tmp_path, marker, secret=None):
    secret = secret or secrets.token_hex(16)
    src = (f"MARKER = {str(marker)!r}\n"
           f"APP_SECRET = {secret!r}\n"
           f"PROD_RSA_PUBLIC_KEY_B64 = {material['profile']['app']['password_key']!r}\n"
           "DEFAULT_APP_CONFIG = {\n"
           "    'AppId': 'test_app',\n"
           "    'Client': 've=1.0;br=x;di=placeholder;t=0',\n"
           "    'ExtraHeaders': 'Accept: x\\nUser-Agent: app/1.0 (1; model; Android; 16; maker; store)',\n"
           "    'LoginBaseUrl': 'https://127.0.0.1:1234',\n"
           "}\n"
           "open(MARKER, 'w').write('executed')\n"
           "COMPUTED = open(MARKER, 'a')\n")
    return {'ca_chain': material['ca_pem'], 'client_cert': material['client_cert_pem'],
            'client_key': material['client_key_pem'], 'xpeng_api_py': src}, secret


def test_profile_import_parses_but_never_executes_xpeng_api(tmp_path):
    material = fake.make_material(tmp_path)
    marker = tmp_path / 'executed.marker'
    files, secret = _xtk_files(material, tmp_path, marker)
    doc = profile_mod.from_xpengtoolkit(files)
    assert not marker.exists()
    assert doc['app']['secret'] == secret and doc['app']['app_id'] == 'test_app'
    assert doc['app']['client'] == 've=1.0;br=x;t=0'
    ua = doc['app']['user_agent']
    assert '{device_id}' in ua and ua.index('{device_id}') < ua.index('store)')
    assert doc['hosts']['api'] == 'https://127.0.0.1:1234'
    assert doc['source']['kind'] == 'xpengtoolkit'
    profile_mod.validate(doc)                              # round trip


def test_profile_with_a_foreign_key_is_refused_and_summary_leaks_nothing(tmp_path):
    material = fake.make_material(tmp_path)
    other = fake.make_material(tmp_path)
    files, secret = _xtk_files(material, tmp_path, tmp_path / 'm')
    bad = dict(files, client_key=other['client_key_pem'])
    with pytest.raises(profile_mod.ProfileError) as ei:
        profile_mod.from_xpengtoolkit(bad)
    assert str(ei.value) == 'key_mismatch'

    doc = profile_mod.from_xpengtoolkit(files)
    text = json.dumps(profile_mod.summary(doc))
    assert 'Test Client' in text
    assert secret not in text and 'BEGIN' not in text and 'PRIVATE' not in text
    assert doc['app']['password_key'] not in text
    assert doc['tls']['client_key'].strip().splitlines()[1] not in text


def test_read_tar_ignores_unknown_names_links_and_oversized_files():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as tf:
        def add(name, data=b'', typ=None, link=None):
            ti = tarfile.TarInfo(name)
            if typ is not None:
                ti.type, ti.linkname = typ, link or ''
                tf.addfile(ti)
                return
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        add('ca-chain.crt', b'ca text')
        add('dir/client-cert-0.pem', b'cert text')            # only the base name counts
        add('unknown.txt', b'x')
        add('client-key.pem', typ=tarfile.SYMTYPE, link='/etc/hostname')
        add('xpeng_api.py', b'x' * (profile_mod._MAX_FILE + 1))
    buf.seek(0)
    assert profile_mod.read_tar(buf) == {'ca_chain': 'ca text', 'client_cert': 'cert text'}


# ── 12. session import formats ────────────────────────────────────────
def _tenant_files(dev):
    keys = {str(i): base64.b64encode(os.urandom(16)).decode() for i in range(10)}
    return {'deviceId': dev, 'keys': keys, 'teeId': secrets.token_hex(32), 'version': 2}


def _token_doc():
    return {'accessToken': 'eyJ' + 'test.' + secrets.token_hex(12),
            'refreshToken': 'eyJ' + 'test.' + secrets.token_hex(12), 'uid': '4242'}


def test_session_import_from_xpengtoolkit_files():
    dev = secrets.token_hex(16)
    tokens, tenant = _token_doc(), _tenant_files(dev)
    sess = accounts.from_xpengtoolkit({'tokens': json.dumps({'json': tokens}),
                                       'tenant': json.dumps(tenant), 'device_id': dev + '\n'})
    assert sess['format'] == 'xpeng-app-session/1'
    assert sess['uid'] == '4242' and sess['device_id'] == dev
    assert sess['access_token'] == tokens['accessToken']
    assert sess['refresh_token'] == tokens['refreshToken']
    assert sess['tenant']['teeId'] == tenant['teeId'] and len(sess['tenant']['keys']) == 10
    assert sess['vin'] is None

    other = secrets.token_hex(16)
    with pytest.raises(accounts.BadSession) as ei:
        accounts.from_xpengtoolkit({'tokens': json.dumps({'json': tokens}),
                                    'tenant': json.dumps(tenant), 'device_id': other})
    assert str(ei.value) == 'device_mismatch'


def test_session_import_from_ha_config_entries_takes_only_the_xpeng_entry():
    dev = secrets.token_hex(16)
    tokens, tenant = _token_doc(), _tenant_files(dev)
    entry = {'data': {'login_tokens': json.dumps(tokens), 'tenant_data': json.dumps(tenant)},
             'options': {'configured_device_id': dev}}
    text = json.dumps({'data': {'entries': [dict(entry, domain='xpeng'),
                                            dict(entry, domain='something_else')]}})
    out = accounts.from_ha_config_entries(text)
    assert len(out) == 1
    assert out[0]['device_id'] == dev and out[0]['access_token'] == tokens['accessToken']


# ── 13. static guards ─────────────────────────────────────────────────
def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


def test_the_live_code_never_calls_publish():
    for rel in ('services/xpeng_app_live.py', 'services/vehicle/connector_xpeng_app.py'):
        assert not re.search(r'\.publish\(', _read(rel)), rel


def test_no_certificate_key_or_long_base64_run_in_the_sources():
    import glob
    files = sorted(glob.glob(os.path.join(ROOT, 'services', 'xpeng_app_*.py')))
    assert files
    for path in files:
        text = _read(os.path.relpath(path, ROOT))
        # The profile module names the PEM header in a parsing pattern; what
        # must never appear is a header followed by an actual body.
        assert not re.search(r'-----BEGIN [A-Z ]+-----\s*[A-Za-z0-9+/=]{16,}', text), path
        assert 'PRIVATE KEY' not in text, path
        assert not re.search(r'[A-Za-z0-9+/=_-]{201,}', text), path
