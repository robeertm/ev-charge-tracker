# -*- coding: utf-8 -*-
"""Laden & Preise (/pricing): tabs, tariff cards, "new price from", month sum,
"is the base fee worth it", Settings sections as links.

Real app, temporary database, invented data."""
import os
import re
import sys
import tempfile
from datetime import date, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

TABS = ('month', 'tariffs', 'places', 'discounts', 'invoices')


@pytest.fixture
def app(fresh_app_modules):
    fresh_app_modules(('app', 'config', 'models', 'services'),
                      EV_DATA_DIR=tempfile.mkdtemp(prefix='evct-pricing-'),
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'pricing-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


@pytest.fixture
def client(app):
    return app.test_client()


def _tariff(client, name='Teststrom', issuer='Teststrom'):
    from models.database import Tariff
    r = client.post('/pricing/tariff/new', data={'name': name, 'issuer': issuer, 'currency': 'EUR'})
    assert r.status_code == 302
    return Tariff.query.filter_by(name=name).one()


def _price(client, tid, vf, per_kwh, scope='own', **extra):
    return client.post(f'/pricing/tariff/{tid}/price/new',
                       data=dict(valid_from=vf, per_kwh=per_kwh, scope=scope, **extra))


def _prices(tid, scope='own', kind='any'):
    from models.database import TariffPrice
    return (TariffPrice.query.filter_by(tariff_id=tid, scope=scope, kind=kind)
            .order_by(TariffPrice.valid_from.asc()).all())


def _charge(day, kwh=20.0, price=0.50, operator='Teststrom'):
    from models.database import Charge, Vehicle, db
    vid = Vehicle.query.order_by(Vehicle.id.asc()).first().id
    c = Charge(vehicle_id=vid, date=day, kwh_loaded=kwh, eur_per_kwh=price,
               operator=operator, charge_type='AC')
    c.calculate_fields()
    db.session.add(c)
    db.session.commit()
    return c


@pytest.mark.parametrize('tab', TABS)
@pytest.mark.parametrize('lang', ['de', 'en', 'fr', 'es', 'it', 'nl'])
def test_every_tab_renders_in_every_language(client, lang, tab):
    from models.database import AppConfig
    AppConfig.set('app_language', lang)
    r = client.get(f'/pricing?tab={tab}')
    assert r.status_code == 200
    text = re.sub(r'<[^>]+>', ' ', r.get_data(as_text=True))
    assert not re.search(r'\b(pr|fee|tar|disc|inv|nav)\.[a-z_0-9]+\b', text)   # no bare translation key


def test_unknown_tab_falls_back_to_month(client):
    r = client.get('/pricing?tab=bogus')
    assert r.status_code == 200 and 'aria-current="page"' in r.get_data(as_text=True)


def test_menu_entry_and_old_discounts_route(client):
    html = client.get('/settings').get_data(as_text=True)
    assert 'href="/pricing"' in html and 'href="/discounts"' not in html
    r = client.get('/discounts')
    assert r.status_code == 302 and r.headers['Location'].endswith('/pricing?tab=discounts')


def test_new_price_ends_the_running_one_the_day_before(client):
    t = _tariff(client)
    _price(client, t.id, '2026-01-01', '0.39')
    r = _price(client, t.id, '2026-12-16', '0.37')
    assert r.status_code == 302
    old, new = _prices(t.id)
    assert old.valid_to == date(2026, 12, 15) and old.per_kwh == 0.39
    assert new.valid_from == date(2026, 12, 16) and new.valid_to is None and new.per_kwh == 0.37


def test_new_price_before_a_later_one_is_bounded_by_it(client):
    t = _tariff(client)
    _price(client, t.id, '2026-06-01', '0.45')
    _price(client, t.id, '2026-01-01', '0.40')
    first, second = _prices(t.id)
    assert first.valid_to == date(2026, 5, 31) and second.valid_to is None


def test_same_day_is_refused_and_nothing_changes(client):
    t = _tariff(client)
    _price(client, t.id, '2026-01-01', '0.39')
    _price(client, t.id, '2026-01-01', '0.41')
    rows = _prices(t.id)
    assert len(rows) == 1 and rows[0].per_kwh == 0.39


def test_price_without_any_amount_or_date_is_refused(client):
    t = _tariff(client)
    _price(client, t.id, '2026-01-01', '')
    _price(client, t.id, '', '0.30')
    assert _prices(t.id) == []


def test_other_scope_and_kind_do_not_end_each_other(client):
    t = _tariff(client)
    _price(client, t.id, '2026-01-01', '0.39')
    _price(client, t.id, '2026-02-01', '0.59', scope='roaming')
    _price(client, t.id, '2026-03-01', '0.49', kind='dc')
    assert _prices(t.id)[0].valid_to is None
    assert _prices(t.id, 'roaming')[0].valid_to is None
    assert _prices(t.id, kind='dc')[0].valid_to is None


def test_edit_delete_archive_and_restore(client):
    from models.database import Tariff, TariffPrice, db
    t = _tariff(client)
    _price(client, t.id, '2026-01-01', '0.39')
    p = _prices(t.id)[0]
    client.post(f'/pricing/price/{p.id}/edit', data={'valid_from': '2026-01-01', 'per_kwh': '0.35', 'scope': 'own'})
    db.session.expire_all()
    assert db.session.get(TariffPrice, p.id).per_kwh == 0.35
    client.post(f'/pricing/tariff/{t.id}/edit', data={'name': 'Neuer Name', 'issuer': 'Teststrom', 'currency': 'EUR'})
    db.session.expire_all()
    assert db.session.get(Tariff, t.id).name == 'Neuer Name'
    client.post(f'/pricing/tariff/{t.id}/archive')
    db.session.expire_all()
    assert db.session.get(Tariff, t.id).archived is True
    client.post(f'/pricing/tariff/{t.id}/archive')
    db.session.expire_all()
    assert db.session.get(Tariff, t.id).archived is False
    client.post(f'/pricing/price/{p.id}/delete')
    db.session.expire_all()
    assert db.session.get(TariffPrice, p.id) is None


def test_new_base_fee_ends_the_running_one(client):
    from models.database import TariffFee
    t = _tariff(client)
    client.post(f'/pricing/tariff/{t.id}/fee/new', data={'amount': '9.99', 'interval': 'month', 'valid_from': '2026-01-01'})
    client.post(f'/pricing/tariff/{t.id}/fee/new', data={'amount': '11.99', 'interval': 'month', 'valid_from': '2026-06-01'})
    a, b = TariffFee.query.filter_by(tariff_id=t.id).order_by(TariffFee.valid_from).all()
    assert a.valid_to == date(2026, 5, 31) and b.valid_to is None and b.amount == 11.99


def test_priced_charge_is_not_repriced_by_a_new_price(client):
    from models.database import Charge, db
    t = _tariff(client)
    _price(client, t.id, '2026-01-01', '0.39')
    c = _charge(date(2026, 3, 1), price=0.39)
    cost = c.total_cost
    _price(client, t.id, '2026-02-01', '0.10')
    db.session.expire_all()
    assert db.session.get(Charge, c.id).total_cost == cost


def test_month_sum_is_charge_cost_plus_base_fee(client):
    from services import pricing_web
    today = date.today()
    first = today.replace(day=1)
    t = _tariff(client)
    client.post(f'/pricing/tariff/{t.id}/fee/new', data={'amount': '10', 'interval': 'month', 'valid_from': first.isoformat()})
    _charge(first, kwh=20.0, price=0.50)
    mo = pricing_web.month_overview(today.year, today.month, today=today)
    assert mo['cost'] == 10.0 and mo['fee_total'] > 0
    assert mo['total'] == round(mo['cost'] + mo['fee_total'], 2)
    assert mo['eff'] == pytest.approx(mo['total'] / 20.0)
    html = client.get('/pricing?tab=month').get_data(as_text=True)
    assert 'Teststrom' in html


def test_month_tab_other_months_and_garbage(client):
    _charge(date(2026, 1, 5))
    assert client.get('/pricing?tab=month&m=2026-01').status_code == 200
    assert client.get('/pricing?tab=month&m=nonsense').status_code == 200


def test_worth_it_only_with_both_prices(client):
    from models.database import Tariff
    from services import pricing_web
    t = _tariff(client)
    day = date(2026, 6, 1)
    assert pricing_web.worth_it(t, 11.99, day) is None
    _price(client, t.id, '2026-01-01', '0.34')
    assert pricing_web.worth_it(t, 11.99, day) is None                # roaming price missing
    _price(client, t.id, '2026-01-01', '0.59', scope='roaming')
    w = pricing_web.worth_it(t, 11.99, day)
    assert w and w['kwh'] == pytest.approx(11.99 / (0.59 - 0.34))
    t2 = _tariff(client, 'Billig', 'Billig')
    _price(client, t2.id, '2026-01-01', '0.60')
    _price(client, t2.id, '2026-01-01', '0.50', scope='roaming')       # roaming cheaper: never worth it
    assert pricing_web.worth_it(t2, 5.0, day) is None


def test_settings_sections_are_links_to_the_page(client):
    html = client.get('/settings').get_data(as_text=True)
    for sid, tab in (('operators', 'places'), ('tariffs', 'tariffs'), ('fees', 'tariffs'), ('invoices', 'invoices')):
        card = html.split(f'id="sec-{sid}"')[1].split('</div>\n        </div>')[0]
        assert f'href="/pricing?tab={tab}"' in card
    assert 'name="op_name"' not in html                  # the provider editor moved with its section


def test_settings_post_returns_to_the_pricing_tab(client):
    r = client.post('/settings', data={'action': 'tar_switch', 'tariff_auto': ['0', '1'], 'return_to': 'pricing_tariffs'})
    assert r.status_code == 302 and r.headers['Location'].endswith('/pricing?tab=tariffs')
    r = client.post('/settings', data={'action': 'tar_switch', 'tariff_auto': ['0', '1'], 'return_to': 'pricing_places'})
    assert r.headers['Location'].endswith('/pricing?tab=places')


def test_places_tab_lists_charges_by_place_and_operator(client):
    from models.database import Charge, db
    c = _charge(date(2026, 1, 5), operator='Teststrom')
    c.location_name = 'Teststraße 1'
    db.session.commit()
    html = client.get('/pricing?tab=places').get_data(as_text=True)
    assert 'Teststraße 1' in html and 'Teststrom' in html
