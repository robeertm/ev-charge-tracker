# -*- coding: utf-8 -*-
"""The price calculator services/tariff_pricing.price_charge.

Real app, temporary database, invented tariffs and providers.
"""
import json
import os
import sys
import tempfile
from datetime import date, datetime

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

D = date.fromisoformat
OWN = 'Heimnetz'
OTHER = 'Fremdnetz'


@pytest.fixture
def app(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-pricing-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'pricing-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


@pytest.fixture
def tp(app):
    from services import tariff_pricing
    return tariff_pricing


def _vid():
    from models.database import Vehicle
    return Vehicle.query.order_by(Vehicle.id.asc()).first().id


def _tariff(issuer=OWN, currency='EUR'):
    from models.database import Tariff, db
    t = Tariff(name=issuer + ' Karte', issuer=issuer, currency=currency, archived=False)
    db.session.add(t)
    db.session.commit()
    return t


def _price(t, ab, bis=None, scope='own', kind='any', **kw):
    from models.database import TariffPrice, db
    p = TariffPrice(tariff_id=t.id, scope=scope, kind=kind,
                    valid_from=D(ab) if ab else None, valid_to=D(bis) if bis else None, **kw)
    db.session.add(p)
    db.session.commit()
    return p


def _charge(day, operator=OWN, kwh=20.0, kind='AC', price=None, review=True,
            source=None, hours=None, **kw):
    from models.database import Charge, db
    c = Charge(vehicle_id=_vid(), date=D(day), kwh_loaded=kwh, eur_per_kwh=price,
               operator=operator, charge_type=kind, needs_review=review,
               review_reason='price_unknown' if price is None else 'ok',
               price_source=source, **kw)
    if hours:
        (c.charge_hour, c.charge_start_min), (c.charge_end_hour, c.charge_end_min) = hours
    c.calculate_fields()
    db.session.add(c)
    db.session.commit()
    return c


# ── the cases of the plan ─────────────────────────────────────────────
def test_energy_price(tp):
    t = _tariff()
    _price(t, '2026-12-16', per_kwh=0.37)
    c = _charge('2026-12-19', kwh=55.13)
    r = tp.price_charge(c)
    assert r['status'] == 'priced' and r['total'] == 20.40 and r['currency'] == 'EUR'
    assert [p['part'] for p in r['parts']] == ['energy'] and r['source'] == 'tariff'


def test_minute_price_and_session_in_dollars(tp):
    t = _tariff('Ladenetz US', currency='USD')
    rule = _price(t, '2026-01-01', kind='dc', per_min=0.32, per_session=1.00)
    c = _charge('2026-12-19', operator='Ladenetz US', kind='DC', kwh=30.0,
                hours=((10, 5), (10, 47)))
    r = tp.price_charge(c)
    assert r['status'] == 'priced' and r['total'] == 14.44 and r['currency'] == 'USD'
    assert r['rule_id'] == rule.id
    assert {p['part']: p['amount'] for p in r['parts']} == {'time': 13.44, 'session': 1.0}
    # written onto the charge: cost in the tariff's currency, no conversion
    assert tp.apply_price(c, r)
    assert c.currency == 'USD' and c.total_cost == 14.44 and c.eur_per_kwh == 0.0
    assert c.start_fee_eur == 14.44 and c.price_source == 'tariff'
    snap = json.loads(c.price_snapshot_json)
    assert snap['currency'] == 'USD' and snap['total'] == 14.44 and snap['per_min'] == 0.32


def test_over_midnight(tp):
    t = _tariff()
    _price(t, '2026-01-01', per_min=0.10)
    c = _charge('2026-12-19', hours=((23, 50), (0, 20)))
    assert tp.price_charge(c)['total'] == 3.00


def test_blocking_fee_after_grace_and_cap(tp):
    t = _tariff()
    _price(t, '2026-01-01', per_kwh=0.50, idle_per_min=0.40, idle_after_min=10, idle_cap=12.0)
    c = _charge('2026-12-19', kwh=10.0)
    r = tp.price_charge(c, idle_min=25)
    assert {p['part']: p['amount'] for p in r['parts']} == {'energy': 5.0, 'idle': 6.0}
    assert r['total'] == 11.0
    assert tp.price_charge(c, idle_min=8)['total'] == 5.0                # within grace
    capped = tp.price_charge(c, idle_min=100)
    assert capped['total'] == 17.0 and 'idle_capped' in capped['notes']
    unknown = tp.price_charge(c)
    assert unknown['total'] == 5.0 and 'idle_unknown' in unknown['notes']


def test_roaming_rule_at_a_foreign_provider(tp):
    t = _tariff()
    own = _price(t, '2026-01-01', scope='own', per_kwh=0.39)
    roam = _price(t, '2026-01-01', scope='roaming', per_kwh=0.59)
    special = _price(t, '2026-01-01', scope='operator:Partnernetz', per_kwh=0.45)
    c = _charge('2026-12-19', operator=OTHER, kwh=10.0, tariff_id=t.id)
    r = tp.price_charge(c)
    assert r['rule_id'] == roam.id and r['total'] == 5.90
    assert tp.price_charge(c, operator=OWN)['rule_id'] == own.id
    # a provider named in the tariff is its network: its own price wins
    assert tp.price_charge(c, operator='Partnernetz')['rule_id'] == special.id
    assert tp.is_own_network(t, 'partnernetz') and not tp.is_own_network(t, OTHER)


def test_ac_dc_rule_and_any(tp):
    t = _tariff()
    any_ = _price(t, '2026-01-01', per_kwh=0.39)
    dc = _price(t, '2026-01-01', kind='dc', per_kwh=0.59)
    assert tp.price_charge(_charge('2026-12-19', kind='DC'))['rule_id'] == dc.id
    assert tp.price_charge(_charge('2026-12-19', kind='AC'))['rule_id'] == any_.id


def test_rule_changes_on_the_day(tp):
    t = _tariff()
    _price(t, '2026-01-01', '2026-12-15', per_kwh=0.39)
    _price(t, '2026-12-16', per_kwh=0.37)
    assert tp.price_charge(_charge('2026-12-15', kwh=10.0))['total'] == 3.90
    assert tp.price_charge(_charge('2026-12-16', kwh=10.0))['total'] == 3.70
    assert tp.price_charge(_charge('2025-12-31', kwh=10.0))['status'] == 'none'


def test_undated_price_only_as_fallback(tp):
    t = _tariff()
    _price(t, None, per_kwh=0.45, note='legacy_flat')
    r = tp.price_charge(_charge('2026-12-19', kwh=10.0))
    assert r['source'] == 'flat' and r['total'] == 4.50
    _price(t, '2026-12-01', per_kwh=0.37)
    assert tp.price_charge(_charge('2026-12-19', kwh=10.0))['source'] == 'tariff'


def test_minute_price_without_duration_stays_open(tp):
    t = _tariff()
    _price(t, '2026-01-01', per_kwh=0.30, per_min=0.05)
    c = _charge('2026-12-19', hours=None)
    r = tp.price_charge(c)
    assert r['status'] == 'open' and r['total'] is None
    assert r['review_reason'] == 'duration_unknown'
    # a start minute that is only "read as :00" is not enough either
    c.charge_hour, c.charge_end_hour = 10, 11
    assert tp.price_charge(c)['status'] == 'open'
    # the fill marks it, gives no price
    assert tp.fill_open_charges() == 0
    from models.database import Charge, db
    c2 = db.session.get(Charge, c.id)
    assert c2.eur_per_kwh is None and 'duration_unknown' in c2.review_reason


def test_manual_and_invoice_prices_untouched(tp):
    t = _tariff()
    _price(t, '2026-01-01', per_kwh=0.37)
    manual = _charge('2026-12-19', price=0.55, source='manual')
    invoice = _charge('2026-12-19', price=0.61, source='invoice')
    inv_mark = _charge('2026-12-19', price=0.62, invoice_mark='price')
    for c in (manual, invoice, inv_mark):
        assert tp.price_charge(c)['status'] == 'skip'
        assert not tp.apply_price(c, tp.price_charge(c))
    assert (manual.eur_per_kwh, invoice.eur_per_kwh, inv_mark.eur_per_kwh) == (0.55, 0.61, 0.62)


def test_fill_open_charges_through_the_calculator(tp):
    from services import operator_tariffs as tar
    tar.add(OWN, '2026-12-12', '0,39')
    c = _charge('2026-12-13')
    assert tar.fill_open_charges() == 1
    assert c.eur_per_kwh == 0.39 and c.total_cost == 7.80 and c.price_source == 'tariff'
    assert c.review_reason == 'ok' and c.currency == 'EUR'
    assert tar.fill_open_charges() == 0


def test_charge_place_prices_minutes_from_the_stop(app, tp, monkeypatch):
    from types import SimpleNamespace
    from services import charge_kind
    t = _tariff()
    _price(t, '2026-01-01', kind='dc', per_kwh=0.40, per_session=2.0)
    stop = SimpleNamespace(id=7, label='other', lat=51.0, lon=14.0,
                           favorite_name=None, address='Teststrasse 1, Testort')
    monkeypatch.setattr(charge_kind, 'charging_stop', lambda *a, **k: stop)
    from services import operator_detect
    monkeypatch.setattr(operator_detect, 'detect', lambda *a, **k: {
        'operator': OWN, 'source': 'own_charges', 'distance_m': 0.0,
        'confidence': 'sure', 'power_kw': None, 'price': 0.50})
    start, end = datetime(2026, 12, 19, 10, 0), datetime(2026, 12, 19, 10, 30)
    place = charge_kind.charge_place(_vid(), start, end, 'DC')
    assert place['eur'] == 0.40 and place['price_src'] == 'tariff'
    c = _charge('2026-12-19', kind='DC', kwh=30.0)
    charge_kind.apply(c, kind='DC', place=place, reasons=[], battery_kwh=None,
                      efficiency=None, measured=True)
    assert c.eur_per_kwh == 0.40 and c.start_fee_eur == 2.0 and c.total_cost == 14.0
    assert c.tariff_id == t.id and c.price_source == 'tariff'


def test_sums_keep_currencies_apart(tp):
    from services import stats_service
    eur = _charge('2026-12-18', price=0.40, kwh=10.0, review=False)
    usd = _charge('2026-12-19', price=0.50, kwh=10.0, review=False)
    usd.currency = 'USD'
    from models.database import db
    db.session.commit()
    assert tp.cost_by_currency([eur, usd]) == {'EUR': 4.0, 'USD': 5.0}
    s = stats_service.get_summary_stats()
    assert s['charges_cost'] == 4.0 and s['cost_other_currencies'] == {'USD': 5.0}
    assert s['avg_eur_per_kwh'] == 0.40


# ── network list and blocking minutes from the stop ───────────────────
def test_network_list_counts_as_own(tp):
    from models.database import db
    t = _tariff()
    own = _price(t, '2026-01-01', scope='own', per_kwh=0.39)
    roam = _price(t, '2026-01-01', scope='roaming', per_kwh=0.59)
    c = _charge('2026-12-19', operator=OTHER, kwh=10.0, tariff_id=t.id)
    assert tp.price_charge(c)['rule_id'] == roam.id
    t.network = 'Nachbarnetz\n' + OTHER.lower()
    db.session.commit()
    assert tp.price_charge(c)['rule_id'] == own.id
    assert tp.is_own_network(t, 'nachbarnetz')
    t.network = json.dumps(['Listennetz'])
    db.session.commit()
    assert tp.network_of(t) == [OWN, 'Listennetz']
    assert tp.network_list('a, b; c') == ['a', 'b', 'c']


def test_blocking_minutes_from_the_departure(tp):
    from models.database import ParkingEvent, db
    t = _tariff()
    _price(t, '2026-01-01', per_kwh=0.50, idle_per_min=0.40, idle_after_min=10)
    c = _charge('2026-12-20', kwh=10.0, hours=((10, 0), (11, 5)))
    db.session.add(ParkingEvent(vehicle_id=c.vehicle_id, lat=51.0, lon=14.0,
                                arrived_at=datetime(2026, 12, 20, 9, 55),
                                departed_at=datetime(2026, 12, 20, 11, 30)))
    db.session.commit()
    assert tp.idle_minutes(c) == 25.0
    r = tp.price_charge(c)
    assert {p['part']: p['amount'] for p in r['parts']} == {'energy': 5.0, 'idle': 6.0}
    assert r['total'] == 11.0 and 'idle_unknown' not in r['notes']


def test_open_reasons_are_translated():
    for lang in ('de', 'en', 'fr', 'es', 'it', 'nl'):
        with open(os.path.join(ROOT, 'translations', lang + '.json'), encoding='utf-8') as f:
            data = json.load(f)
        for code in ('duration_unknown', 'kwh_unknown'):
            assert data.get('chg.why_' + code), (lang, code)
