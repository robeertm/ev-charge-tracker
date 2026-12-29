# -*- coding: utf-8 -*-
"""Price per kWh per provider, with periods (v3.0.245).

Real app, temporary database, invented data.
"""
import os
import re
import sys
import tempfile
from datetime import date, datetime

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

OP = 'Testnetz'
D = date.fromisoformat


@pytest.fixture
def app(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-tariffs-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'tariff-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


@pytest.fixture
def tar(app):
    from services import operator_tariffs
    return operator_tariffs


def _vid():
    from models.database import Vehicle
    return Vehicle.query.order_by(Vehicle.id.asc()).first().id


def _charge(day, operator=OP, price=None, review=True, kwh=20.0, source=None):
    from models.database import db, Charge
    c = Charge(vehicle_id=_vid(), date=day, kwh_loaded=kwh, eur_per_kwh=price,
               operator=operator, charge_type='AC', needs_review=review,
               review_reason='price_unknown' if price is None else 'ok',
               price_source=source)
    c.calculate_fields()
    db.session.add(c)
    db.session.commit()
    return c


# ── periods ───────────────────────────────────────────────────────────
def test_price_follows_the_day(tar):
    tar.add(OP, '2026-12-12', '0,39')
    assert tar.price_for(OP, D('2026-12-12')) == 0.39
    assert tar.price_for(OP, D('2027-06-01')) == 0.39          # open end
    assert tar.price_for(OP, D('2026-12-11')) is None          # not backwards
    assert tar.price_for('Anderer', D('2026-12-12')) is None
    assert tar.price_for(OP.upper(), datetime(2026, 12, 13, 8, 0)) == 0.39


def test_two_periods_and_overlap(tar):
    tar.add(OP, '2026-01-01', 0.50, bis='2026-12-11')
    p, err = tar.add(OP, '2026-12-12', 0.39)
    assert err is None
    assert tar.price_for(OP, D('2026-12-11')) == 0.50
    assert tar.price_for(OP, D('2026-12-12')) == 0.39
    _, err = tar.add(OP, '2026-06-01', 0.45)
    assert err[0] == 'tar.err_overlap'
    assert len(tar.load()[OP]) == 2


def test_validation(tar):
    assert tar.add('', '2026-12-12', 0.39)[1][0] == 'tar.err_operator'
    assert tar.add(OP, '', 0.39)[1][0] == 'tar.err_ab_required'
    assert tar.add(OP, '2026-12-12', 0)[1][0] == 'tar.err_amount'
    assert tar.add(OP, '2026-12-12', 'abc')[1][0] == 'tar.err_amount'
    assert tar.add(OP, '2026-12-12', 0.39, bis='2026-12-01')[1][0] == 'tar.err_bis_before_ab'


def test_end_edit_delete(tar):
    p, _ = tar.add(OP, '2026-12-12', 0.39)
    assert tar.end(OP, p['id'], '2026-12-12')[1][0] == 'tar.err_end_before_start'
    r, err = tar.end(OP, p['id'], '2027-01-01')
    assert r['bis'] == '2026-12-31'
    assert tar.price_for(OP, D('2027-01-01')) is None
    r, err = tar.edit(OP, p['id'], '2026-12-12', '0,41', bis='')
    assert err is None and tar.price_for(OP, D('2027-01-01')) == 0.41
    assert tar.delete(OP, p['id']) is True
    assert tar.load() == {}
    assert tar.delete(OP, 'nope') is False


def test_switch_default_on_and_off(tar):
    assert tar.enabled() is True
    tar.add(OP, '2026-12-12', 0.39)
    tar.set_enabled(False)
    assert tar.price_for(OP, D('2026-12-13')) is None
    assert tar.fill_open_charges() == 0
    tar.set_enabled(True)
    assert tar.price_for(OP, D('2026-12-13')) == 0.39


# ── charges ───────────────────────────────────────────────────────────
def test_fill_prices_only_open_charges_without_price(tar):
    tar.add(OP, '2026-12-12', 0.39)
    open_new = _charge(D('2026-12-13'))
    open_old = _charge(D('2026-12-11'))                           # before the tariff
    typed = _charge(D('2026-12-13'), price=0.55, review=False)    # hand entry
    open_priced = _charge(D('2026-12-14'), price=0.60)            # has a price already
    other = _charge(D('2026-12-13'), operator='Anderer')
    confirmed_empty = _charge(D('2026-12-13'), review=False)      # confirmed, no price
    assert tar.fill_open_charges() == 1
    from models.database import Charge, db
    g = lambda c: db.session.get(Charge, c.id)
    assert g(open_new).eur_per_kwh == 0.39 and g(open_new).price_source == 'tariff'
    assert g(open_new).total_cost == round(0.39 * 20.0, 2)
    assert g(open_new).review_reason == 'ok'
    assert g(open_old).eur_per_kwh is None and g(open_old).price_source is None
    assert g(typed).eur_per_kwh == 0.55 and g(typed).price_source is None
    assert g(open_priced).eur_per_kwh == 0.60
    assert g(other).eur_per_kwh is None
    assert g(confirmed_empty).eur_per_kwh is None
    assert tar.fill_open_charges() == 0                            # idempotent


def test_charge_place_prefers_the_tariff(app, tar, monkeypatch):
    from types import SimpleNamespace
    from services import charge_kind
    stop = SimpleNamespace(id=7, label='other', lat=51.0, lon=14.0,
                           favorite_name=None, address='Teststrasse 1, Testort')
    monkeypatch.setattr(charge_kind, 'charging_stop', lambda *a, **k: stop)
    # an older confirmed charge at the same spot, with its old price
    _charge(D('2026-11-20'), operator=OP, price=0.507, review=False).location_lat = 51.0
    from models.database import Charge, db
    old = Charge.query.filter_by(operator=OP).first()
    old.location_lat, old.location_lon = 51.0, 14.0
    db.session.commit()
    start, end = datetime(2026, 12, 13, 8, 0), datetime(2026, 12, 13, 9, 0)
    # before a tariff exists: the price of the older charge is suggested
    place = charge_kind.charge_place(_vid(), start, end, 'DC')
    assert place['operator'] == OP and place['eur'] == 0.507 and place['price_src'] == 'place'
    # with a tariff for that day the tariff wins, and says so
    tar.add(OP, '2026-12-12', 0.39)
    place = charge_kind.charge_place(_vid(), start, end, 'DC')
    assert place['eur'] == 0.39 and place['price_src'] == 'tariff'
    assert 'price_unknown' not in place['reasons']
    # a day before the tariff: no re-pricing backwards
    early = charge_kind.charge_place(_vid(), datetime(2026, 12, 11, 8, 0),
                                     datetime(2026, 12, 11, 9, 0), 'DC')
    assert early['eur'] == 0.507 and early['price_src'] == 'place'
    # switch off: back to the old behaviour
    tar.set_enabled(False)
    assert charge_kind.charge_place(_vid(), start, end, 'DC')['eur'] == 0.507


def test_apply_writes_and_clears_the_marker(app, tar):
    from services import charge_kind
    tar.add(OP, '2026-12-12', 0.39)
    c = _charge(D('2026-12-13'))
    place = {'lat': 51.0, 'lon': 14.0, 'name': 'X', 'operator': OP, 'eur': 0.39,
             'price_src': 'tariff', 'reasons': []}
    charge_kind.apply(c, kind='AC', place=place, reasons=[], battery_kwh=None, efficiency=None)
    assert c.price_source == 'tariff' and c.eur_per_kwh == 0.39
    place2 = dict(place, eur=0.45, price_src=None)
    charge_kind.apply(c, kind='AC', place=place2, reasons=[], battery_kwh=None, efficiency=None)
    assert c.price_source is None
    place3 = dict(place, eur=None, price_src='tariff')
    charge_kind.apply(c, kind='AC', place=place3, reasons=[], battery_kwh=None, efficiency=None)
    assert c.price_source is None and c.eur_per_kwh is None


# ── the page ──────────────────────────────────────────────────────────
@pytest.fixture
def client(app):
    return app.test_client()


def _post(client, **data):
    data.setdefault('return_section', 'sec-tariffs')
    return client.post('/settings', data=data, follow_redirects=True)


@pytest.mark.parametrize('lang', ['de', 'en', 'fr', 'es', 'it', 'nl'])
def test_settings_page_flow(client, tar, lang):
    from models.database import AppConfig
    AppConfig.set('app_language', lang)
    _charge(D('2026-12-13'))
    r = _post(client, action='tar_add', operator=OP, eur_kwh='0,39', ab='2026-12-12', bis='', note='')
    html = r.get_data(as_text=True)
    # Settings only link to the page now; the periods live in Laden & Preise
    assert 'id="sec-tariffs"' in html and '/pricing?tab=tariffs' in html
    page = client.get('/pricing?tab=tariffs').get_data(as_text=True)
    from services.i18n import set_language
    from services.units import day
    set_language(lang)
    assert day('2026-12-12') in page
    set_language('de')
    assert not re.search(r'>\s*(tar|pr)\.[a-z_]+\s*<', page)
    assert 'tar.' not in re.sub(r'<[^>]+>', ' ', page)
    from models.database import Charge
    c = Charge.query.filter_by(operator=OP).first()
    assert c.eur_per_kwh == 0.39 and c.price_source == 'tariff'
    # overlap: nothing saved
    _post(client, action='tar_add', operator=OP, eur_kwh='0,50', ab='2027-01-01')
    assert len(tar.load()[OP]) == 1
    # switch off and on
    _post(client, action='tar_switch', tariff_auto='0')
    assert tar.enabled() is False
    html = _post(client, action='tar_switch', tariff_auto='0', **{}).get_data(as_text=True)
    r = client.post('/settings', data={'action': 'tar_switch', 'tariff_auto': ['0', '1'],
                                       'return_section': 'sec-tariffs'}, follow_redirects=True)
    assert tar.enabled() is True
    pid = tar.load()[OP][0]['id']
    _post(client, action='tar_end', operator=OP, period_id=pid, first_free_day='2027-01-01')
    assert tar.load()[OP][0]['bis'] == '2026-12-31'
    _post(client, action='tar_delete', operator=OP, period_id=pid)
    assert tar.load() == {}


def test_history_marks_the_tariff_price_and_edit_clears_it(client, tar):
    tar.add(OP, '2026-12-12', 0.39)
    c = _charge(D('2026-12-13'))
    tar.fill_open_charges()
    html = client.get('/history').get_data(as_text=True)
    assert 'price-tariff' in html
    from models.database import Charge, db
    d = client.get(f'/api/charges/{c.id}').get_json()
    assert d['price_source'] == 'tariff'
    form = {'date': '2026-12-13', 'charge_hour': '8', 'kwh_loaded': '20',
            'eur_per_kwh': '0.3900', 'charge_type': 'AC', 'operator': OP}
    client.post(f'/edit/{c.id}', data=form)
    db.session.expire_all()
    assert db.session.get(Charge, c.id).price_source == 'tariff'    # price untouched
    client.post(f'/edit/{c.id}', data=dict(form, eur_per_kwh='0.4500'))
    db.session.expire_all()
    assert db.session.get(Charge, c.id).price_source == 'manual'
