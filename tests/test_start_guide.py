# -*- coding: utf-8 -*-
"""First impression: the start page with its three steps, pages without data,
and what the figures rest on before anything was entered.

Real app, temporary database, invented data."""
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
LANGS = ('de', 'en', 'fr', 'es', 'it', 'nl')


@pytest.fixture
def app(fresh_app_modules):
    fresh_app_modules(('app', 'config', 'models', 'services'),
                      EV_DATA_DIR=tempfile.mkdtemp(prefix='evct-start-'),
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'start-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


@pytest.fixture
def client(app):
    c = app.test_client()
    c.environ_base['HTTP_ACCEPT_LANGUAGE'] = 'de-DE,de;q=0.9'
    return c


def _html(client, url, **kw):
    r = client.get(url, **kw)
    assert r.status_code == 200, (url, r.status_code, r.headers.get('Location'))
    return r.get_data(as_text=True)


def _car():
    from models.database import Vehicle
    return Vehicle.query.order_by(Vehicle.id.asc()).first()


def _state(html):
    return dict(re.findall(r'class="ev-step is-(\w+)" id="start-(\w+)"', html)[i][::-1] for i in range(3))


def _charge(**kw):
    from models.database import Charge, db
    c = Charge(**{'vehicle_id': _car().id, 'date': date.today(), 'kwh_loaded': 20.0,
                  'charge_type': 'AC', **kw})
    db.session.add(c)
    db.session.commit()
    return c


# ── the start page ────────────────────────────────────────────────────
def test_first_visit_shows_the_steps_and_estimated_figures(client):
    html = _html(client, '/')                   # no redirect into Settings
    assert _state(html) == {'car': 'open', 'price': 'open', 'charge': 'open'}
    tiles = html[html.index('id="startExpect"'):]
    values = re.findall(r'class="ev-tile-v">([^<]+)', tiles)
    assert len(values) == 4 and all(v.startswith('≈ ') and re.search(r'[1-9]', v) for v in values)
    assert 'value="0,36"' in html               # usual price in the browser's country
    assert re.search(r'<option value="DE"[^>]* selected>', html)


@pytest.mark.parametrize('lang', LANGS)
def test_every_page_without_data_in_every_language(client, lang):
    from models.database import AppConfig
    AppConfig.set('app_language', lang)
    for url in ('/', '/input', '/history', '/trips', '/report', '/maintenance', '/pricing',
                '/pricing?tab=tariffs', '/pricing?tab=discounts'):
        html = _html(client, url)
        text = re.sub(r'<script.*?</script>|<style.*?</style>', ' ', html, flags=re.S)
        assert not re.search(r'>\s*(start|empty)\.[a-z_]+', text), url
        main = text[text.index('<main'):text.index('</main>')]
        if url != '/':
            assert main.count('class="ev-empty"') == 1, url
        # no table head over nothing (forms in closed dialogs are not on the page)
        assert '<thead' not in main, url
        if lang != 'de':
            assert 'Mein Auto' not in main and 'Mein Auto' not in html[html.index('id="vehiclePickerBtn"'):][:1500], url
    mine = json.load(open(os.path.join(ROOT, 'translations', lang + '.json')))['start.my_car']
    assert mine in html[html.index('id="vehiclePickerBtn"'):][:1500]
    assert _car().name == 'Mein Auto'           # a page renames nothing


def test_a_name_somebody_gave_is_shown_as_it_is(client):
    from models.database import AppConfig, db
    AppConfig.set('app_language', 'en')
    v = _car()
    v.model = 'Example'
    db.session.commit()
    assert 'Mein Auto' in _html(client, '/')
    v.name, v.model = 'Blue', None
    db.session.commit()
    assert 'My car' not in _html(client, '/')


def test_looking_at_pages_without_data_stores_nothing(client):
    """test_reads_have_no_effect.py asks the demo data; here nothing is there yet."""
    from flask import has_request_context
    from sqlalchemy import event
    from models.database import db
    _html(client, '/')                          # the first browser tells country and currency, once
    wrote = []

    def note(conn, cursor, statement, *a):
        if has_request_context() and not re.match(r'\s*(SELECT|PRAGMA|WITH|BEGIN)\b', statement, re.I):
            wrote.append(statement)
    event.listen(db.engine, 'before_cursor_execute', note)
    try:
        for url in ('/', '/input?new=1', '/history', '/trips', '/report', '/maintenance', '/pricing',
                    '/settings?setup=car&brand=skoda_api', '/start/seen', '/start/skip', '/start/price', '/start/close'):
            r = client.get(url)
            assert r.status_code == (405 if url.startswith('/start/') else 200), url
    finally:
        event.remove(db.engine, 'before_cursor_execute', note)
    assert not wrote, wrote


def test_the_steps_are_only_taken_from_the_apps_own_pages(client):
    from services import start_guide
    foreign = {'Origin': 'https://other.example'}
    for url, data in (('/start/price', {'price': '0,31', 'country': 'AT'}), ('/start/skip', {'step': 'car'}),
                      ('/start/seen', {}), ('/start/close', {})):
        assert client.post(url, data=data, headers=foreign).status_code == 403, url
    assert start_guide.home_price() is None and start_guide.skipped() == []
    html = _html(client, '/')
    assert 'js/own_page.js' in html and 'name="own-page"' in html


def test_price_step_files_the_price_at_home(client):
    from models.database import AppConfig
    from services import geo_region, start_guide, units
    r = client.post('/start/price', data={'price': '0,31', 'country': 'AT'})
    assert r.status_code == 302 and r.headers['Location'].endswith('/')
    assert start_guide.home_price() == 0.31
    assert geo_region.get_home()[0] == 'AT'
    html = _html(client, '/')
    assert _state(html)['price'] == 'done' and '0,31 €' in html.replace('\xa0', ' ')
    # the charge form offers it, whatever language it was typed in
    assert json.loads(AppConfig.get('operator_prices')) == {'Zuhause / privat': 0.31}
    AppConfig.set('app_language', 'fr')
    client.post('/start/price', data={'price': '0.29', 'country': 'AT'})
    assert json.loads(AppConfig.get('operator_prices')) == {'Zuhause / privat': 0.29}
    assert units.get_currency() == 'EUR'


def test_price_step_brings_the_currency_only_while_no_amount_exists(client):
    from models.database import AppConfig
    _html(client, '/')
    client.post('/start/price', data={'price': '1,27', 'country': 'PL'})
    assert AppConfig.get('currency') == 'PLN'
    client.post('/start/price', data={'price': '0,30', 'country': 'DE'})
    assert AppConfig.get('currency') == 'PLN'


@pytest.mark.parametrize('bad', ['', 'abc', '0', '-1', 'nan', 'inf', '1e9'])
def test_a_price_that_is_none_is_refused(client, bad):
    from services import start_guide
    client.post('/start/price', data={'price': bad, 'country': 'DE'})
    assert start_guide.home_price() is None
    assert _state(_html(client, '/'))['price'] == 'open'


def test_each_step_can_be_skipped_and_taken_up_again(client):
    for step in ('car', 'price', 'charge'):
        client.post('/start/skip', data={'step': step})
    client.post('/start/skip', data={'step': 'nonsense'})
    html = _html(client, '/')
    assert set(_state(html).values()) == {'skipped'}
    assert 'id="startExpect"' in html and 'action="/start/price"' in html
    client.post('/start/price', data={'price': '0,3', 'country': 'DE'})
    assert _state(_html(client, '/'))['price'] == 'done'


def test_connected_car_ticks_the_first_step(client):
    from models.database import db
    v = _car()
    v.name, v.api_brand, v.api_password = 'Blue', 'skoda_api', ''
    db.session.commit()
    html = _html(client, '/')
    assert _state(html)['car'] == 'open' and '/settings#sec-fleet' in html      # sign-in missing
    v.api_password, v.api_vin = 'key', 'TESTVIN0000000001'
    db.session.commit()
    assert _state(_html(client, '/'))['car'] == 'done'


# ── the first car ─────────────────────────────────────────────────────
def test_first_real_car_replaces_the_empty_one(client):
    from models.database import Vehicle
    first = _car().id
    r = client.post('/vehicles/save', data={'ajax': '1', 'name': 'Blue', 'model': 'Example', 'battery_kwh': '60'})
    assert r.get_json()['ok']
    assert [(v.id, v.name) for v in Vehicle.query.all()] == [(first, 'Blue')]
    client.post('/vehicles/save', data={'ajax': '1', 'name': 'Red'})
    assert Vehicle.query.count() == 2


def test_a_car_with_a_row_of_its_own_is_never_replaced(client):
    from models.database import Vehicle
    _charge()
    client.post('/vehicles/save', data={'ajax': '1', 'name': 'Blue'})
    assert Vehicle.query.count() == 2


# ── installations with data ───────────────────────────────────────────
def test_an_installation_with_data_sees_none_of_it(client):
    from models.database import AppConfig
    _charge()
    html = _html(client, '/')
    assert 'id="startGuide"' not in html and 'id="startRest"' not in html
    assert not AppConfig.get('start_guide')
    html = _html(client, '/input')
    assert 'class="ev-empty"' not in html and 'id="btnOpenNewCharge"' in html and 'charge-table' in html


def test_what_is_open_stands_in_one_line_until_closed(client):
    assert '/start/seen' in _html(client, '/')
    assert client.post('/start/seen').status_code == 204
    assert '/start/seen' not in _html(client, '/')
    _charge()
    html = _html(client, '/')
    line = html[html.index('id="startRest"'):][:900]
    assert 'setup=car' in line and '/pricing?tab=places' in line and 'new=1' not in line
    client.post('/start/close')
    client.post('/start/seen')                  # from a page left open
    assert 'id="startRest"' not in _html(client, '/')


def test_second_car_without_data_gets_a_sentence_not_a_start_page(client):
    from models.database import Vehicle, db
    _charge()
    v = Vehicle(name='Red', is_archived=False)
    db.session.add(v)
    db.session.commit()
    with client.session_transaction() as s:
        s['vehicle_filter'] = str(v.id)
    html = _html(client, '/')
    assert 'id="startGuide"' not in html and 'class="ev-empty"' in html


def test_a_filter_without_a_match_keeps_the_filter(client):
    _charge()
    html = _html(client, '/history?type=DC')
    assert 'class="ev-empty"' in html and 'name="type"' in html and 'charge-table' not in html


# ── estimates ─────────────────────────────────────────────────────────
def test_own_price_comes_before_the_usual_one_of_the_country(client):
    from models.database import VehicleSync, db
    from services import drive_cost, geo_region, start_guide
    v, now = _car(), datetime.now().replace(hour=12, minute=0) - timedelta(days=3)
    for i, (soc, km) in enumerate(((80, 1000), (60, 1070), (40, 1140))):
        db.session.add(VehicleSync(vehicle_id=v.id, timestamp=now + timedelta(days=i),
                                   soc_percent=soc, odometer_km=km))
    db.session.commit()
    geo_region.set_home('DE')
    before = drive_cost._build(v.id, date.today())
    assert 'country' in before.price_basis
    start_guide.save_price('0.10', 'DE')
    after = drive_cost._build(v.id, date.today())
    assert 'country' not in after.price_basis
    cost = [sum(x.cost for x in led.days.values()) for led in (before, after)]
    assert cost[0] > 0 and cost[1] == pytest.approx(cost[0] * 0.10 / 0.36, rel=0.01)
    assert 'id="startGuide"' not in _html(client, '/')      # kilometres are figures


# ── tabs ──────────────────────────────────────────────────────────────
def test_tab_row_shows_that_it_goes_on(client):
    html = _html(client, '/pricing')
    assert 'ev-tabs-scroll' in html and 'more-right' in html and 'ev-tabs-next' in html


def test_two_browsers_do_not_mix_their_languages():
    """A page being built keeps its language while another request sets its own."""
    import threading
    from services import i18n
    i18n.set_language('de')
    other = threading.Thread(target=lambda: i18n.set_language('en'))
    other.start()
    other.join()
    assert i18n.get_language() == 'de'
    assert i18n.t('start.car_title') == 'Auto verbinden'
    seen = []
    late = threading.Thread(target=lambda: seen.append(i18n.get_language()))   # background work: the last one set
    late.start()
    late.join()
    assert seen == ['en']
    i18n.set_language('de')
