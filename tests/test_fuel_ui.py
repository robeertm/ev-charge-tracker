# -*- coding: utf-8 -*-
"""What the pages show and save about fuel prices (plan S7): the one-time
window after the update, the line in the report, the section "Fuel prices" in
Settings and the optional real-world surcharge.

All cars and charges are invented; the network is blocked.

Run with:  python3 -m pytest tests/test_fuel_ui.py
"""
import json
import os
import socket
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LANGS = ('de', 'en', 'es', 'fr', 'it', 'nl')


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def _blocked(*a, **k):
        raise OSError('network blocked')
    monkeypatch.setattr(socket.socket, 'connect', _blocked)
    monkeypatch.setattr('urllib.request.urlopen', _blocked)


@pytest.fixture
def app(fresh_app_modules, tmp_path, monkeypatch):
    d = str(tmp_path / 'appdata')
    os.makedirs(d)
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'fuel-ui-test')
    monkeypatch.setenv('EV_GEO_BORDERS', 'off')
    monkeypatch.delenv('EV_FUEL_BACKFILL', raising=False)
    monkeypatch.delenv('EV_TANKERKOENIG', raising=False)
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


def _car_and_charge(lat=None, lon=None):
    from models.database import Charge, Vehicle, db
    v = Vehicle.query.first()
    if v is None:
        v = Vehicle(name='Testcar', brand='Test', model='Car')
        db.session.add(v)
        db.session.commit()
    db.session.add(Charge(vehicle_id=v.id, date=date(2026, 3, 1), kwh_loaded=30.0,
                          total_cost=12.0, eur_per_kwh=0.40, charge_type='AC',
                          location_lat=lat, location_lon=lon))
    db.session.commit()
    return v


def _updated(lat=None, lon=None):
    """An installation with charges that starts this version the first time."""
    from models.database import AppConfig
    from services.fuel_price import backfill, ui
    v = _car_and_charge(lat, lon)
    for key in (ui.MARK, backfill.CONSENT_KEY, backfill.CONSENT_AT_KEY, backfill.PENDING_KEY):
        AppConfig.set(key, '')
    ui.at_boot()
    backfill.mark_pending()
    return v


def _page(app, url):
    return app.test_client().get(url).get_data(as_text=True)


def test_a_new_installation_gets_no_window(app):
    from models.database import AppConfig
    from services.fuel_price import backfill, ui
    assert AppConfig.get(ui.MARK) == 'fresh'
    assert backfill.consent()['state'] == 'given'       # nothing to confirm
    _car_and_charge()
    ui.at_boot()                                        # decided once, stays
    assert AppConfig.get(ui.MARK) == 'fresh'
    assert 'fuelIntroBoot' not in _page(app, '/')


def test_the_window_opens_once(app):
    from models.database import AppConfig
    from services.fuel_price import ui
    _updated()
    assert AppConfig.get(ui.MARK) == 'due'
    html = _page(app, '/')
    assert 'data-due="1"' in html and 'fuelIntroTpl' in html
    assert AppConfig.get(ui.MARK) == 'due'              # a page view changes nothing
    c = app.test_client()
    assert c.post('/api/fuel/intro/claim').get_json() == {'show': True}
    assert c.post('/api/fuel/intro/claim').get_json() == {'show': False}
    assert 'fuelIntroBoot' not in _page(app, '/')


def test_window_asks_for_the_country_only_without_positions(app):
    _updated()
    assert 'id="fuelCountry"' in _page(app, '/')
    _car_and_charge(51.05, 13.74)
    assert 'id="fuelCountry"' not in _page(app, '/')


def test_report_line_until_the_prices_are_worked_out(app):
    _updated()
    html = _page(app, '/report')
    assert 'id="fuelLine"' in html and 'data-ask="1"' in html
    c = app.test_client()
    assert c.post('/api/fuel/intro/start', json={'vehicles': {}}).get_json()['ok']
    assert 'id="fuelLine"' not in _page(app, '/report')   # confirmed: the run has it
    assert c.post('/api/fuel/backfill/stop').status_code == 200
    html = _page(app, '/report')
    assert 'id="fuelLine"' in html and 'data-ask="0"' in html


def test_start_of_the_window_saves_what_was_confirmed(app):
    from models.database import AppConfig, Vehicle, db
    from services import geo_region
    from services.fuel_price import backfill
    v = _updated()
    c = app.test_client()
    key = '-'.join(['abcdef12', '3456', '7890'])
    for body, code in (({'vehicles': {str(v.id): 'coal'}}, 'fuel'),
                       ({'vehicles': {}, 'country': 'DEU'}, 'country'),
                       ({'vehicles': {}, 'key': 'no key!'}, 'key')):
        r = c.post('/api/fuel/intro/start', json=body)
        assert r.status_code == 400 and r.get_json()['error'] == code
    assert backfill.consent()['state'] == 'pending'       # nothing started
    r = c.post('/api/fuel/intro/start', json={'vehicles': {str(v.id): 'diesel'},
                                              'country': 'de', 'key': key})
    assert r.status_code == 200 and r.get_json()['ok']
    assert db.session.get(Vehicle, v.id).fossil_ref_fuel == 'diesel'
    assert geo_region.get_home()[0] == 'DE'
    assert AppConfig.get('tankerkoenig_key') == key
    assert AppConfig.get('tankerkoenig_enabled') == 'true'
    assert backfill.consent()['state'] == 'given'
    for url in ('/settings', '/', '/report'):
        assert key not in _page(app, url)                 # written only


def _save(app, **form):
    data = {'action': 'save_fuel', 'return_section': 'sec-fuel'}
    data.update(form)
    r = app.test_client().post('/settings', data=data)
    assert r.status_code in (302, 303)


def test_settings_section_saves(app):
    from models.database import AppConfig, Vehicle, db
    from services.fuel_price import core
    v = _car_and_charge()
    html = _page(app, '/settings')
    assert 'id="sec-fuel"' in html and 'name="fuel_%d"' % v.id in html
    assert 'name="source_on"' in html and 'CC BY 4.0' in html
    gen = core.generation()
    _save(app, **{'fuel_%d' % v.id: 'diesel', 'l100_%d' % v.id: '6,5', 'fixed_price': '1.79',
                  'source_listed': ['eu_oil_bulletin', 'worldbank'], 'source_on': ['worldbank'],
                  'weekly': '1', 'home_country': 'fr', 'home_region': ''})
    car = db.session.get(Vehicle, v.id)
    assert (car.fossil_ref_fuel, car.fossil_l_per_100km) == ('diesel', 6.5)
    assert AppConfig.get('fuel_price_fallback') == '1.79'
    assert AppConfig.get('home_country') == 'FR'
    assert core.disabled_sources() == {'eu_oil_bulletin'}
    assert core.generation() != gen                       # stored figures are looked at again


def test_settings_refuse_a_wrong_value_as_a_whole(app):
    from models.database import AppConfig, Vehicle, db
    v = _car_and_charge()
    _save(app, **{'fuel_%d' % v.id: 'diesel', 'l100_%d' % v.id: '900', 'fixed_price': '1.79'})
    assert db.session.get(Vehicle, v.id).fossil_ref_fuel != 'diesel'
    assert not AppConfig.get('fuel_price_fallback')


def test_the_key_can_be_removed(app):
    from models.database import AppConfig
    AppConfig.set('tankerkoenig_key', '-'.join(['abcdef12', '3456', '7890']))
    AppConfig.set('tankerkoenig_enabled', 'true')
    _save(app, tk_listed='1', tk_on='1', tk_remove='1')
    assert not AppConfig.get('tankerkoenig_key')
    assert AppConfig.get('tankerkoenig_enabled') == 'false'


def test_a_switched_off_source_is_not_used(app):
    from models.database import AppConfig, FuelPrice, db
    from services.fuel_price import core
    db.session.add(FuelPrice(source='worldbank', country='DE', region='', station_key='',
                             fuel='petrol', grade='ron95', period_start=date(2026, 3, 1),
                             period_end=date(2026, 3, 31), price=1.7, currency='EUR',
                             unit='L', level='country'))
    db.session.commit()
    assert core._rows(FuelPrice.country == 'DE').count() == 1
    AppConfig.set(core.OFF_KEY, 'worldbank')
    assert core._rows(FuelPrice.country == 'DE').count() == 0


def test_real_world_surcharge_is_off_by_default_and_spares_typed_values(app):
    from models.database import AppConfig
    from services import vehicle_figures as VF
    v = _car_and_charge()
    plain = VF.fossil_l_per_100km(v)
    assert VF.real_surcharge() == {'on': False, 'pct': VF.REAL_PCT_DEFAULT}
    AppConfig.set(VF.REAL_USE_KEY, 'true')
    AppConfig.set(VF.REAL_PCT_KEY, '')                     # empty field: the default
    more = VF.fossil_l_per_100km(v)
    assert more['l'] == pytest.approx(plain['l'] * 1.2, abs=0.06) and more['real_pct'] == 20.0
    assert VF.fossil_g_per_km(v) == pytest.approx(164)     # CO2 stays
    v.fossil_l_per_100km = 6.0
    assert VF.fossil_l_per_100km(v)['l'] == 6.0


def test_every_text_exists_in_every_language():
    words = {}
    for lang in LANGS:
        with open(os.path.join(ROOT, 'translations', lang + '.json'), encoding='utf-8') as fh:
            words[lang] = json.load(fh)
    keys = [k for k in words['de'] if k.startswith(('fuelui.', 'fuelset.', 'flash.fuel_'))]
    assert len(keys) > 50
    for lang in LANGS:
        for k in keys:
            assert words[lang].get(k), (lang, k)
