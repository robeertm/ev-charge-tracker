# -*- coding: utf-8 -*-
"""Charging invoices in: schema, token, duplicates, matching, dry run.

Real app, temporary database, invented providers and sessions.
"""
import hashlib
import json
import os
import sys
import tempfile
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PATH = '/api/import/charging-invoice'
PROVIDER = 'Example Charge'
XHR = {'X-Requested-With': 'XMLHttpRequest'}


@pytest.fixture
def app(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-invoice-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'invoice-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    from services import readonly_api as ro
    ro.reset_brake()
    with a.app_context():
        yield a
    ro.reset_brake()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def token(client):
    r = client.post('/api/invoice-import/token', headers=XHR)
    assert r.status_code == 200
    return r.get_json()['token']


def _vid():
    from models.database import Vehicle
    return Vehicle.query.order_by(Vehicle.id.asc()).first().id


def _charge(day, h, m, eh, em, kwh, price=None, vehicle_id=None, **kw):
    from models.database import Charge, db
    c = Charge(vehicle_id=vehicle_id or _vid(), date=day, charge_hour=h,
               charge_start_min=m, charge_end_hour=eh, charge_end_min=em,
               kwh_loaded=kwh, eur_per_kwh=price, charge_type=kw.pop('charge_type', 'AC'),
               **kw)
    c.calculate_fields()
    db.session.add(c)
    db.session.commit()
    return c


def _num(n):
    return hashlib.sha256(n.encode()).hexdigest()


def _item(start, end, kwh, price, **kw):
    return dict(start=start, end=end, kwh=kwh, price=price, **kw)


def _doc(items, number='INV-1', provider=PROVIDER, **kw):
    d = {'schema_version': 1, 'provider': provider,
         'invoice': {'number_sha256': _num(number),
                     'period': {'from': '2026-10-01', 'to': '2026-10-31'},
                     'currency': 'EUR'},
         'items': items}
    d.update(kw)
    return d


def _send(client, token, doc, query=''):
    return client.post(PATH + query, data=json.dumps(_clean(doc)),
                       headers={'Authorization': 'Bearer ' + token,
                                'Content-Type': 'application/json'})


# ── schema ────────────────────────────────────────────────────────────
def _schema():
    with open(os.path.join(ROOT, 'docs', 'charging-invoice.schema.json'), encoding='utf-8') as f:
        return json.load(f)


GOOD = [
    _doc([_item('2026-10-12T15:22:00+02:00', '2026-10-12T15:45:00+02:00', 36.0, 20.16)]),
    _doc([], base_fee={'amount': 4.99, 'from': '2026-10-01', 'to': '2026-10-31'}),
    _doc([_item('2026-10-12T15:22:00', None, 1, 0, ref='S1', session_fee=0.5,
                charge_type='DC', evse_id='DE*EXA*E1*1', location='Somewhere')]),
    _doc([_item('2026-10-12T15:22:00Z', '2026-10-12T16:00:00Z', 10, 3)],
         tolerance={'minutes': 10, 'kwh_percent': 5, 'kwh_min': 0}, dry_run=True,
         vehicle_id=1),
]
BAD = [
    ('items[0].kwh', 'required', _doc([{'start': '2026-10-12T15:22:00', 'price': 1}])),
    ('items[0].kwh', 'range', _doc([_item('2026-10-12T15:22:00', None, 0, 1)])),
    ('items[0].start', 'format', _doc([_item('2026-10-12', None, 5, 1)])),
    ('invoice.number_sha256', 'format', dict(_doc([]), invoice={
        'number_sha256': 'INV-1', 'period': {'from': '2026-10-01', 'to': '2026-10-31'}})),
    ('invoice.period', 'required', dict(_doc([]), invoice={'number_sha256': _num('x')})),
    ('provider', 'required', _doc([], provider='')),
    ('colour', 'unknown_field', _doc([], colour='red')),
    ('items[0].charge_type', 'format', _doc([_item('2026-10-12T15:22:00', None, 5, 1,
                                                    charge_type='HPC')])),
    ('tolerance.minutes', 'range', _doc([], tolerance={'minutes': 999})),
    ('items[0].price', 'type', _doc([_item('2026-10-12T15:22:00', None, 5, '1,50')])),
]


def _clean(doc):
    """Drop the None values the helpers leave for an absent end."""
    out = json.loads(json.dumps(doc))
    for it in out.get('items') or []:
        if isinstance(it, dict) and it.get('end') is None:
            it.pop('end', None)
    return out


def _jsonschema():
    try:
        import jsonschema
        return jsonschema
    except ImportError:          # not in every image; the checks below do not depend on it
        return None


def test_schema_and_validator_name_the_same_fields(app):
    """The schema file and the endpoint's validator must not drift apart:
    same fields, same required ones, at every level."""
    from services import invoice_import as II
    sc = _schema()
    assert sc['properties']['schema_version']['const'] == II.SCHEMA_VERSION
    assert set(sc['properties']) == II._TOP
    assert set(sc['required']) == {'schema_version', 'provider', 'invoice', 'items'}
    inv = sc['properties']['invoice']
    assert set(inv['properties']) == II._INVOICE
    assert set(inv['required']) == {'number_sha256', 'period'}
    item = sc['$defs']['item']
    assert set(item['properties']) == II._ITEM
    assert set(item['required']) == {'start', 'kwh', 'price'}
    assert set(sc['properties']['tolerance']['properties']) == II._TOL
    assert sc['properties']['items']['maxItems'] == II.MAX_ITEMS
    tol = sc['properties']['tolerance']['properties']
    assert {k: tol[k]['default'] for k in tol} == II.DEFAULT_TOLERANCE
    for ex in sc['examples']:
        assert II.validate(ex) == []
    js = _jsonschema()
    if js is not None:
        js.Draft202012Validator.check_schema(sc)
        for ex in sc['examples']:
            js.Draft202012Validator(sc).validate(ex)


@pytest.mark.parametrize('doc', GOOD)
def test_validator_and_schema_accept_the_same(app, doc):
    from services import invoice_import as II
    doc = _clean(doc)
    assert II.validate(doc) == []
    js = _jsonschema()
    if js is not None:
        js.Draft202012Validator(_schema()).validate(doc)


@pytest.mark.parametrize('path,error,doc', BAD)
def test_validator_and_schema_refuse_the_same(app, path, error, doc):
    from services import invoice_import as II
    doc = _clean(doc)
    details = II.validate(doc)
    assert {'path': path, 'error': error} in details
    js = _jsonschema()
    if js is not None:
        v = js.Draft202012Validator(_schema(), format_checker=js.FormatChecker())
        assert list(v.iter_errors(doc)), 'schema accepts what the endpoint refuses'


def test_example_in_the_guide_is_the_schema_example():
    with open(os.path.join(ROOT, 'docs', 'charging-invoice-import.md'), encoding='utf-8') as f:
        guide = f.read()
    assert _schema()['examples'][0]['invoice']['number_sha256'] in guide
    assert _num('INV-2026-0001') == _schema()['examples'][0]['invoice']['number_sha256']


# ── token ─────────────────────────────────────────────────────────────
def test_off_without_token(client):
    r = client.post(PATH, json=_doc([]))
    assert r.status_code == 404 and r.get_json()['error'] == 'not_found'


def test_token_stored_only_as_hash_and_renew_replaces_it(client, token):
    from models.database import AppConfig
    from services import invoice_import as II
    stored = AppConfig.get(II.TOKEN_HASH_KEY)
    assert stored == hashlib.sha256(token.encode()).hexdigest()
    assert token not in json.dumps({r.key: r.value for r in AppConfig.query.all()})
    assert _send(client, token, _doc([]), '?dry_run=1').status_code == 200
    new = client.post('/api/invoice-import/token', headers=XHR).get_json()['token']
    assert new != token
    assert _send(client, token, _doc([]), '?dry_run=1').status_code == 401
    assert _send(client, new, _doc([]), '?dry_run=1').status_code == 200
    assert client.post('/api/invoice-import/token/delete', headers=XHR).status_code == 200
    assert _send(client, new, _doc([])).status_code == 404


def test_wrong_token_is_401_and_brake_engages(client, token):
    for _ in range(10):
        r = _send(client, 'nope', _doc([]))
        assert r.status_code == 401
        assert r.headers['WWW-Authenticate'] == 'Bearer'
    r = _send(client, token, _doc([]))
    assert r.status_code == 429 and int(r.headers['Retry-After']) > 0


def test_token_routes_need_the_page_header(client):
    assert client.post('/api/invoice-import/token').status_code == 403
    assert client.post('/api/invoice-import/token/delete').status_code == 403
    assert client.post('/api/invoice-import/items/1/resolve', json={}).status_code == 403


def test_import_works_behind_the_web_login(app, client, token):
    from services.auth_service import set_credentials
    set_credentials('owner', 'secret-pass-1')
    from models.database import AppConfig
    AppConfig.set('auth_enabled', 'true')
    assert _send(client, token, _doc([]), '?dry_run=1').status_code == 200
    # the token routes are not exempt
    assert client.post('/api/invoice-import/token', headers=XHR).status_code == 401


# ── errors ────────────────────────────────────────────────────────────
def test_error_codes(client, token):
    auth = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}
    r = client.post(PATH, data='{not json', headers=auth)
    assert r.status_code == 400 and r.get_json()['error'] == 'invalid_json'
    r = client.post(PATH, data='[1]', headers=auth)
    assert r.get_json()['error'] == 'invalid_json'
    r = _send(client, token, dict(_doc([]), schema_version=2))
    assert r.status_code == 400 and r.get_json()['error'] == 'unsupported_schema_version'
    r = _send(client, token, _doc([{'start': 'x', 'price': 1}]))
    body = r.get_json()
    assert r.status_code == 400 and body['error'] == 'invalid_payload'
    assert {'path': 'items[0].kwh', 'error': 'required'} in body['details']
    assert {'path': 'items[0].start', 'error': 'format'} in body['details']
    bad_cur = _doc([])
    bad_cur['invoice']['currency'] = 'USD'
    r = _send(client, token, bad_cur)
    assert r.status_code == 422 and r.get_json()['error'] == 'currency_mismatch'
    r = _send(client, token, _doc([], vehicle_id=999))
    assert r.status_code == 422 and r.get_json()['error'] == 'vehicle_unknown'
    r = client.post(PATH, data='x' * 1_000_001, headers=auth)
    assert r.status_code == 413 and r.get_json()['error'] == 'too_large'


# ── matching ──────────────────────────────────────────────────────────
def test_matching_charge_takes_the_billed_price(client, token):
    from models.database import Charge, db
    c = _charge(date(2026, 10, 12), 15, 24, 15, 44, 36.0, charge_type='DC',
                needs_review=True, review_reason='dc_power:106,price_unknown')
    doc = _doc([_item('2026-10-12T15:22:00', '2026-10-12T15:45:00', 41.5, 23.74,
                      session_fee=0.49, ref='S-1', location='Example Street 1')])
    body = _send(client, token, doc).get_json()
    assert body['result'] == 'imported'
    assert body['counts'] == {'accepted': 0, 'changed': 1, 'duplicate': 0, 'unmatched': 0}
    assert body['items'][0] == {'index': 0, 'ref': 'S-1', 'status': 'changed', 'charge_id': c.id}
    db.session.expire_all()
    c = db.session.get(Charge, c.id)
    assert c.total_cost == 23.74
    assert c.kwh_loaded == 41.5
    assert c.start_fee_eur == 0.49
    assert abs(c.eur_per_kwh - round((23.74 - 0.49) / 41.5, 4)) < 1e-9
    assert c.operator == PROVIDER and c.location_name == 'Example Street 1'
    assert c.invoice_mark == 'price' and c.invoice_item_id
    assert 'price_unknown' not in (c.review_reason or '')


def test_missing_charge_is_created_and_marked(client, token):
    from models.database import Charge, db
    before = Charge.query.count()
    doc = _doc([_item('2026-10-20T08:00:00+02:00', '2026-10-20T08:30:00+02:00', 30.0, 16.8)])
    body = _send(client, token, doc).get_json()
    assert body['counts']['accepted'] == 1
    assert Charge.query.count() == before + 1
    c = db.session.get(Charge, body['items'][0]['charge_id'])
    assert c.invoice_mark == 'new' and c.total_cost == 16.8 and c.kwh_loaded == 30.0
    assert c.charge_type == 'DC'          # 60 kW average
    assert c.operator == PROVIDER and not c.needs_review
    assert c.date == date(2026, 10, 20)
    assert (c.charge_hour, c.charge_start_min, c.charge_end_hour, c.charge_end_min) != (None,) * 4


def test_same_invoice_twice_changes_nothing(client, token):
    from models.database import Charge, InvoiceImport, InvoiceItem
    doc = _doc([_item('2026-10-20T08:00:00', '2026-10-20T08:30:00', 30.0, 16.8),
                _item('2026-10-21T18:00:00', '2026-10-21T19:00:00', 9.0, 4.5)])
    first = _send(client, token, doc).get_json()
    assert first['counts']['accepted'] == 2
    state = (Charge.query.count(), InvoiceImport.query.count(), InvoiceItem.query.count(),
             sorted((c.id, c.total_cost) for c in Charge.query.all()))
    again = _send(client, token, doc).get_json()
    assert again['result'] == 'duplicate'
    assert again['counts'] == {'accepted': 0, 'changed': 0, 'duplicate': 2, 'unmatched': 0}
    assert state == (Charge.query.count(), InvoiceImport.query.count(),
                     InvoiceItem.query.count(),
                     sorted((c.id, c.total_cost) for c in Charge.query.all()))


def test_same_session_on_another_invoice_is_a_duplicate_line(client, token):
    from models.database import Charge
    line = _item('2026-10-20T08:00:00', '2026-10-20T08:30:00', 30.0, 16.8)
    _send(client, token, _doc([line], number='INV-1'))
    n = Charge.query.count()
    body = _send(client, token, _doc([line, _item('2026-10-22T08:00:00', None, 5.0, 2.0)],
                                     number='INV-2')).get_json()
    assert body['result'] == 'imported'
    assert [i['status'] for i in body['items']] == ['duplicate', 'accepted']
    assert Charge.query.count() == n + 1


def test_provider_spelling_does_not_make_a_new_invoice(client, token):
    line = _item('2026-10-20T08:00:00', '2026-10-20T08:30:00', 30.0, 16.8)
    _send(client, token, _doc([line], provider='Example Charge'))
    body = _send(client, token, _doc([line], provider='  example   CHARGE ')).get_json()
    assert body['result'] == 'duplicate' and body['provider'] == 'Example Charge'


def test_two_fitting_charges_are_not_guessed(client, token):
    a = _charge(date(2026, 10, 12), 15, 20, 15, 50, 20.0)
    b = _charge(date(2026, 10, 12), 15, 30, 16, 10, 21.0)
    body = _send(client, token, _doc([_item('2026-10-12T15:25:00', '2026-10-12T16:00:00',
                                            20.5, 10.0)])).get_json()
    it = body['items'][0]
    assert it['status'] == 'unmatched' and it['reason'] == 'several_candidates'
    assert sorted(it['candidates']) == sorted([a.id, b.id])


def test_time_fits_but_energy_differs(client, token):
    c = _charge(date(2026, 10, 12), 15, 20, 15, 50, 10.0)
    body = _send(client, token, _doc([_item('2026-10-12T15:22:00', '2026-10-12T15:48:00',
                                            30.0, 15.0)])).get_json()
    it = body['items'][0]
    assert it['status'] == 'unmatched' and it['reason'] == 'energy_differs'
    assert it['candidates'] == [c.id]


def test_tolerance_from_the_document(client, token):
    _charge(date(2026, 10, 12), 15, 20, 15, 50, 10.0)
    doc = _doc([_item('2026-10-12T15:22:00', '2026-10-12T15:48:00', 12.0, 6.0)],
               tolerance={'kwh_percent': 25, 'kwh_min': 0})
    assert _send(client, token, doc, '?dry_run=1').get_json()['items'][0]['status'] == 'changed'
    doc['tolerance'] = {'kwh_percent': 5, 'kwh_min': 0}
    assert _send(client, token, doc, '?dry_run=1').get_json()['items'][0]['status'] == 'unmatched'


def test_charge_with_day_only_needs_a_look(client, token):
    from models.database import Charge, db
    c = Charge(vehicle_id=_vid(), date=date(2026, 10, 12), kwh_loaded=20.0, charge_type='AC')
    db.session.add(c)
    db.session.commit()
    it = _send(client, token, _doc([_item('2026-10-12T09:00:00', '2026-10-12T11:00:00',
                                          20.5, 8.0)])).get_json()['items'][0]
    assert it['status'] == 'unmatched' and it['reason'] == 'day_only'


def test_invoiced_charge_is_never_matched_again(client, token):
    _charge(date(2026, 10, 12), 15, 20, 15, 50, 20.0)
    first = _send(client, token, _doc([_item('2026-10-12T15:20:00', '2026-10-12T15:50:00',
                                             20.0, 9.0)], number='A')).get_json()
    assert first['items'][0]['status'] == 'changed'
    second = _send(client, token, _doc([_item('2026-10-12T15:21:00', '2026-10-12T15:50:00',
                                              20.2, 9.1)], number='B')).get_json()
    assert second['items'][0]['status'] == 'unmatched'
    assert second['items'][0]['reason'] == 'already_invoiced'


def test_several_cars_without_vehicle_id(client, token):
    from models.database import Vehicle, db
    db.session.add(Vehicle(name='Second car'))
    db.session.commit()
    doc = _doc([_item('2026-10-20T08:00:00', '2026-10-20T08:30:00', 30.0, 16.8)])
    it = _send(client, token, doc, '?dry_run=1').get_json()['items'][0]
    assert it['status'] == 'unmatched' and it['reason'] == 'vehicle_unknown'
    doc['vehicle_id'] = _vid()
    assert _send(client, token, doc, '?dry_run=1').get_json()['items'][0]['status'] == 'accepted'


def test_offset_is_converted_not_dropped(app):
    from services import invoice_import as II
    import time
    t = II.parse_time('2026-10-12T13:22:00Z')
    want = time.localtime(1791811320)          # 2026-10-12 13:22:00 UTC
    assert (t.hour, t.minute) == (want.tm_hour, want.tm_min)


# ── dry run ──────────────────────────────────────────────────────────
@pytest.mark.parametrize('how', ['query', 'body'])
def test_dry_run_writes_nothing(client, token, how):
    from models.database import Charge, InvoiceImport, InvoiceItem, db
    c = _charge(date(2026, 10, 12), 15, 24, 15, 44, 36.0, price=0.3)
    cost = c.total_cost
    doc = _doc([_item('2026-10-12T15:22:00', '2026-10-12T15:45:00', 36.0, 20.16),
                _item('2026-10-20T08:00:00', '2026-10-20T08:30:00', 30.0, 16.8)],
               base_fee={'amount': 4.99, 'from': '2026-10-01', 'to': '2026-10-31'})
    if how == 'body':
        doc['dry_run'] = True
    n = Charge.query.count()
    body = _send(client, token, doc, '?dry_run=1' if how == 'query' else '').get_json()
    assert body['result'] == 'dry_run' and body['dry_run'] is True
    assert [i['status'] for i in body['items']] == ['changed', 'accepted']
    assert body['items'][0]['charge_id'] == c.id and body['items'][1]['charge_id'] is None
    assert body['base_fee']['status'] == 'added'
    db.session.expire_all()
    assert Charge.query.count() == n
    assert db.session.get(Charge, c.id).total_cost == cost
    assert InvoiceImport.query.count() == 0 and InvoiceItem.query.count() == 0
    from services import operator_fees as F
    assert F.load().get(PROVIDER) in (None, [])
    # and the real run afterwards does what the dry run said
    real = _send(client, token, dict(doc, dry_run=False)).get_json()
    assert [i['status'] for i in real['items']] == ['changed', 'accepted']


# ── base fee ─────────────────────────────────────────────────────────
def test_base_fee_is_offered_for_review_and_known_the_next_time(client, token):
    from services import operator_fees as F
    fee = {'amount': 4.99, 'from': '2026-10-01', 'to': '2026-10-31'}
    body = _send(client, token, _doc([], number='A', base_fee=fee)).get_json()
    assert body['base_fee'] == {'status': 'added', 'monthly': 4.99}
    rows = F.load()[PROVIDER]
    assert len(rows) == 1 and rows[0]['check'] is True and rows[0]['eur'] == 4.99
    assert F.status(rows[0]) == 'review'
    again = _send(client, token, _doc([], number='B', base_fee=fee)).get_json()
    assert again['base_fee']['status'] == 'known'
    other = _send(client, token, _doc([], number='C', base_fee=dict(fee, amount=7.99))).get_json()
    assert other['base_fee']['status'] == 'differs'
    assert len(F.load()[PROVIDER]) == 1


def test_monthly_amount_of_a_partial_range(app):
    from services import invoice_import as II
    assert II.monthly_amount(4.99, date(2026, 10, 1), date(2026, 10, 31)) == 4.99
    assert II.monthly_amount(9.98, date(2026, 10, 1), date(2026, 11, 30)) == 4.99
    assert II.monthly_amount(2.0, date(2026, 11, 1), date(2026, 11, 15)) == 4.0


# ── the list to confirm ──────────────────────────────────────────────
def _unclear(client, token):
    a = _charge(date(2026, 10, 12), 15, 20, 15, 50, 20.0)
    b = _charge(date(2026, 10, 12), 15, 30, 16, 10, 21.0)
    _send(client, token, _doc([_item('2026-10-12T15:25:00', '2026-10-12T16:00:00', 20.5, 10.0)]))
    from services import invoice_import as II
    items = II.open_items()['items']
    assert len(items) == 1
    return items[0], a, b


def test_resolve_assign(client, token):
    from models.database import Charge, db
    item, a, b = _unclear(client, token)
    r = client.post('/api/invoice-import/items/%d/resolve' % item['id'], headers=XHR,
                    json={'action': 'assign', 'charge_id': b.id})
    assert r.status_code == 200 and r.get_json()['charge_id'] == b.id
    db.session.expire_all()
    c = db.session.get(Charge, b.id)
    assert c.total_cost == 10.0 and c.invoice_mark == 'price'
    from services import invoice_import as II
    assert II.open_items()['items'] == []
    r = client.post('/api/invoice-import/items/%d/resolve' % item['id'], headers=XHR,
                    json={'action': 'dismiss'})
    assert r.status_code == 404


def test_resolve_create_and_dismiss(client, token):
    from models.database import Charge, InvoiceItem, db
    item, a, b = _unclear(client, token)
    n = Charge.query.count()
    r = client.post('/api/invoice-import/items/%d/resolve' % item['id'], headers=XHR,
                    json={'action': 'create'})
    assert r.status_code == 200
    assert Charge.query.count() == n + 1
    assert db.session.get(Charge, r.get_json()['charge_id']).invoice_mark == 'new'
    _send(client, token, _doc([_item('2026-10-12T15:26:00', '2026-10-12T16:00:00',
                                     20.6, 10.0)], number='X2'))
    from services import invoice_import as II
    second = II.open_items()['items'][0]
    r = client.post('/api/invoice-import/items/%d/resolve' % second['id'], headers=XHR,
                    json={'action': 'dismiss'})
    assert r.status_code == 200
    assert db.session.get(InvoiceItem, second['id']).status == 'dismissed'
    assert II.open_items()['items'] == []


def test_deleting_a_charge_releases_its_line(client, token):
    from models.database import Charge, InvoiceItem, db
    body = _send(client, token, _doc([_item('2026-10-20T08:00:00', '2026-10-20T08:30:00',
                                            30.0, 16.8)])).get_json()
    cid = body['items'][0]['charge_id']
    from services import invoice_import as II
    II.on_charge_deleted(db.session.get(Charge, cid))
    db.session.commit()
    row = InvoiceItem.query.filter_by(item_key=InvoiceItem.query.first().item_key).first()
    assert row.charge_id is None and row.status == 'dismissed'


# ── the settings card ────────────────────────────────────────────────
@pytest.mark.parametrize('lang', ['de', 'en', 'fr', 'es', 'it', 'nl'])
def test_settings_card(client, token, lang):
    from models.database import AppConfig
    AppConfig.set('app_language', lang)
    _charge(date(2026, 10, 12), 15, 20, 15, 50, 20.0)
    _charge(date(2026, 10, 12), 15, 30, 16, 10, 21.0)
    _send(client, token, _doc([_item('2026-10-12T15:25:00', '2026-10-12T16:00:00', 20.5, 10.0)]))
    sett = client.get('/settings').get_data(as_text=True)          # Settings link to the page
    assert 'id="sec-invoices"' in sett and 'href="#sec-invoices"' in sett and '/pricing?tab=invoices' in sett
    html = client.get('/pricing?tab=invoices').get_data(as_text=True)
    assert 'id="sec-invoices"' in html
    card = html.split('id="sec-invoices"')[1]
    assert 'https://github.com/robeertm/Postwache' in card
    assert '/api/import/charging-invoice' in card
    assert 'data-act="assign"' in card and 'data-act="create"' in card
    assert 'inv.' not in card.replace('inv.title', '')   # no raw keys
    assert token not in html                              # never shown again
    assert PROVIDER in card


def test_translations_complete():
    keys = None
    for lang in ('de', 'en', 'fr', 'es', 'it', 'nl'):
        with open(os.path.join(ROOT, 'translations', lang + '.json'), encoding='utf-8') as f:
            d = json.load(f)
        mine = {k for k in d if k.startswith('inv.')}
        assert all(d[k].strip() for k in mine)
        keys = mine if keys is None else keys
        assert mine == keys, lang
    assert len(keys) >= 40


# ── settling by itself (LA5) ─────────────────────────────────────────
def _line(day, kwh, price, provider=PROVIDER, number=None, hour=12, created=None):
    """An open line as an import leaves it (without the import's own plan)."""
    from datetime import datetime
    from models.database import InvoiceImport, InvoiceItem, db
    number = number or 'N-%s-%s-%s' % (day, kwh, price)
    imp = InvoiceImport(invoice_key=_num(number + provider), provider=provider,
                        number_sha256=_num(number), period_from=day, period_to=day,
                        currency='EUR', counts_json='{"unmatched": 1}',
                        created_at=created or datetime.now())
    db.session.add(imp)
    db.session.flush()
    start = datetime(day.year, day.month, day.day, hour, 0)
    it = InvoiceItem(import_id=imp.id, idx=0, item_key=_num('k' + number + str(kwh)),
                     start_at=start, kwh=kwh, price=price, status='unmatched',
                     reason='day_only')
    db.session.add(it)
    db.session.commit()
    return it


def _hand(day, kwh, cost, **kw):
    """A hand-entered charge: date, energy and cost, no clock time."""
    from models.database import Charge, db
    c = Charge(vehicle_id=kw.pop('vehicle_id', None) or _vid(), date=day,
               kwh_loaded=kwh, total_cost=cost, charge_type='AC', **kw)
    db.session.add(c)
    db.session.commit()
    return c


def _settle(**kw):
    from services import invoice_import as II
    return II.auto_settle(**kw)


def test_one_charge_that_day_takes_the_invoice_price(client):
    from models.database import Charge, InvoiceItem, db
    c = _hand(date(2025, 3, 3), 18.5, 12.0)
    it = _line(date(2025, 3, 3), 18.514, 9.07)
    dry = _settle(dry_run=True)
    assert dry['auto'] == 1 and dry['open'] == 0
    assert dry['years'] == {'2025': {'n': 1, 'before': 12.0, 'after': 9.07}}
    db.session.expire_all()
    assert db.session.get(InvoiceItem, it.id).status == 'unmatched'   # nothing written
    out = _settle()
    assert out['auto'] == 1
    db.session.expire_all()
    c = db.session.get(Charge, c.id)
    assert c.total_cost == 9.07 and c.invoice_mark == 'price' and c.invoice_item_id == it.id
    assert c.price_source is None
    assert db.session.get(InvoiceItem, it.id).status == 'auto'
    assert _settle()['auto'] == 0                                     # idempotent


def test_two_lines_two_charges_the_same_day_each_find_theirs(client):
    from models.database import Charge, db
    a = _hand(date(2023, 2, 14), 13.8, 1.0)
    b = _hand(date(2023, 2, 14), 24.2, 1.0)
    _line(date(2023, 2, 14), 13.8, 6.07, hour=8)
    _line(date(2023, 2, 14), 24.2, 10.65, hour=10)
    assert _settle()['auto'] == 2
    db.session.expire_all()
    assert db.session.get(Charge, a.id).total_cost == 6.07
    assert db.session.get(Charge, b.id).total_cost == 10.65


def test_two_fitting_charges_stay_open_with_their_reason(client):
    from models.database import InvoiceItem, db
    _hand(date(2024, 4, 6), 14.5, 8.0)
    _hand(date(2024, 4, 6), 14.4, 8.0)
    it = _line(date(2024, 4, 6), 14.5, 8.26)
    out = _settle()
    assert out['auto'] == 0 and out['reasons'] == {'several_candidates': 1}
    row = db.session.get(InvoiceItem, it.id)
    assert row.status == 'unmatched' and row.reason == 'several_candidates'
    assert len(row.candidates.split(',')) == 2


def test_energy_beyond_three_percent_is_not_clear(client):
    from models.database import InvoiceItem, db
    c = _hand(date(2024, 4, 6), 30.0, 8.0)
    it = _line(date(2024, 4, 6), 31.2, 8.26)       # 4 % off
    assert _settle()['auto'] == 0
    assert db.session.get(InvoiceItem, it.id).reason == 'energy_differs'
    it2 = _line(date(2024, 4, 7), 1.0, 0.5)         # 0.4 kWh off a tiny charge: fits
    _hand(date(2024, 4, 7), 1.4, 0.5)
    assert _settle()['auto'] == 1


def test_one_day_off_only_with_the_same_price(client):
    from models.database import Charge, InvoiceItem, db
    c1 = _hand(date(2025, 7, 26), 35.0, 17.03)
    i1 = _line(date(2025, 7, 25), 35.0, 17.03)      # same price: clear
    c2 = _hand(date(2024, 7, 6), 12.3, 15.72)
    i2 = _line(date(2024, 7, 7), 12.3, 9.73)        # price differs: asks
    out = _settle()
    assert out['auto'] == 1 and out['reasons'] == {'next_day_price': 1}
    db.session.expire_all()
    assert db.session.get(InvoiceItem, i1.id).status == 'auto'
    row = db.session.get(InvoiceItem, i2.id)
    assert row.status == 'unmatched' and row.reason == 'next_day_price'
    assert row.candidates == str(c2.id)
    assert db.session.get(Charge, c2.id).invoice_item_id is None


def test_a_fitting_charge_that_day_beats_the_neighbour_day(client):
    from models.database import Charge, db
    near = _hand(date(2025, 5, 1), 20.0, 10.0)
    same = _hand(date(2025, 5, 2), 20.0, 11.0)
    _line(date(2025, 5, 2), 20.0, 10.0)
    assert _settle()['auto'] == 1
    db.session.expire_all()
    assert db.session.get(Charge, same.id).invoice_mark == 'price'
    assert db.session.get(Charge, near.id).invoice_mark is None


def test_operator_must_be_the_provider_or_empty(client):
    from models.database import InvoiceItem, db
    _hand(date(2025, 5, 2), 20.0, 11.0, operator='Somebody Else')
    it = _line(date(2025, 5, 2), 20.0, 10.0)
    assert _settle()['auto'] == 0
    assert db.session.get(InvoiceItem, it.id).reason == 'operator_differs'
    _hand(date(2025, 6, 2), 20.0, 11.0, operator='example charge')
    _line(date(2025, 6, 2), 20.0, 10.0)
    assert _settle()['auto'] == 1


def test_two_lines_for_one_charge_ask(client):
    _hand(date(2025, 5, 2), 20.0, 11.0)
    _line(date(2025, 5, 2), 20.0, 10.0, number='A')
    _line(date(2025, 5, 2), 20.1, 10.1, number='B')
    out = _settle()
    assert out['auto'] == 0 and out['reasons'] == {'shared_charge': 2}


def test_no_charge_near_says_so(client):
    from models.database import InvoiceItem, db
    it = _line(date(2025, 5, 2), 20.0, 10.0)
    assert _settle()['reasons'] == {'no_charge': 1}
    assert db.session.get(InvoiceItem, it.id).reason == 'no_charge'


def test_undo_restores_the_charge_and_is_not_settled_again(client):
    from models.database import Charge, InvoiceItem, db
    c = _hand(date(2025, 3, 3), 18.5, 12.0, price_source='tariff')
    it = _line(date(2025, 3, 3), 18.5, 9.07)
    _settle()
    r = client.post('/api/invoice-import/items/%d/undo' % it.id, headers=XHR)
    assert r.status_code == 200 and r.get_json()['charge_id'] == c.id
    db.session.expire_all()
    c = db.session.get(Charge, c.id)
    assert c.total_cost == 12.0 and c.invoice_mark is None and c.invoice_item_id is None
    assert c.price_source == 'tariff'
    row = db.session.get(InvoiceItem, it.id)
    assert row.status == 'unmatched' and row.reason == 'undone'
    assert _settle()['auto'] == 0
    assert db.session.get(InvoiceItem, it.id).reason == 'undone'
    assert client.post('/api/invoice-import/items/%d/undo' % it.id,
                       headers=XHR).status_code == 404
    assert client.post('/api/invoice-import/items/%d/undo' % it.id).status_code in (400, 403)


def test_an_import_settles_the_clear_lines_by_itself(client, token):
    from models.database import Charge, db
    c = _hand(date(2026, 10, 12), 20.0, 14.0)         # no clock time → "day_only"
    body = _send(client, token, _doc([_item('2026-10-12T09:00:00', '2026-10-12T11:00:00',
                                            20.2, 8.0)])).get_json()
    assert body['items'][0]['status'] == 'unmatched'  # the answer is the plan's
    db.session.expire_all()
    assert db.session.get(Charge, c.id).total_cost == 8.0
    from services import invoice_import as II
    assert II.open_items()['total'] == 0 and II.auto_items()['total'] == 1


def test_open_list_shows_everything_with_pages(client):
    from services import invoice_import as II
    for i in range(45):
        _line(date(2024, 1, 1), 10.0 + i, 5.0, number='P%d' % i)
    first = II.open_items()
    assert first['total'] == 45 and first['pages'] == 3 and len(first['items']) == 20
    assert len(II.open_items(page=3)['items']) == 5
    assert II.open_items(page=99)['page'] == 3
    ids = {x['id'] for p in (1, 2, 3) for x in II.open_items(page=p)['items']}
    assert len(ids) == 45


def test_last_run_adds_up_all_invoices_of_one_pull(client):
    from datetime import datetime, timedelta
    from models.database import InvoiceItem, db
    from services import invoice_import as II
    old = _line(date(2022, 1, 1), 5.0, 1.0, number='old', created=datetime(2026, 1, 1, 9, 0))
    base = datetime(2026, 12, 12, 17, 19, 0)
    for i in range(4):
        _line(date(2022, 9, 1 + i), 5.0 + i, 1.0, number='run%d' % i,
              created=base + timedelta(seconds=i))
    rows = InvoiceItem.query.filter(InvoiceItem.id != old.id).order_by(InvoiceItem.id).all()
    rows[0].status = 'auto'
    rows[1].status = 'changed'
    rows[2].status = 'dismissed'
    db.session.commit()
    last = II.last_import()
    assert last['invoices'] == 4 and last['taken'] == 2 and last['auto'] == 1
    assert last['open'] == 1 and last['dismissed'] == 1
    assert last['period_from'] == date(2022, 9, 1) and last['period_to'] == date(2022, 9, 4)


@pytest.mark.parametrize('lang', ['de', 'en', 'fr', 'es', 'it', 'nl'])
def test_card_shows_run_pages_reasons_and_undo(client, lang):
    from models.database import AppConfig
    AppConfig.set('app_language', lang)
    for i in range(25):
        _line(date(2024, 1, 1), 10.0 + i, 5.0, number='C%d' % i)
    _hand(date(2025, 3, 3), 18.5, 12.0)
    _line(date(2025, 3, 3), 18.5, 9.07)
    _settle()
    html = client.get('/pricing?tab=invoices').get_data(as_text=True)
    card = html.split('id="sec-invoices"')[1]
    assert 'inv_page=2' in card and 'data-act="undo"' in card
    assert 'id="invAuto"' in card and 'inv.' not in card.replace('inv.title', '')
    page2 = client.get('/pricing?tab=invoices&inv_page=2').get_data(as_text=True)
    assert 'inv_page=1' in page2.split('id="sec-invoices"')[1]


@pytest.mark.parametrize('lang,sep', [('de', ','), ('fr', ','), ('es', ','), ('it', ','),
                                      ('nl', ','), ('en', '.')])
def test_card_numbers_follow_the_language(client, lang, sep):
    """kWh next to the money: decimal comma except English, in the open
    line, its candidates and the self-settled list alike."""
    import re
    from models.database import AppConfig
    AppConfig.set('app_language', lang)
    # one line with two fitting charges that day -> open, with candidates
    _hand(date(2024, 5, 9), 53.0, 26.5)
    _hand(date(2024, 5, 9), 53.4, 26.0)
    _line(date(2024, 5, 9), 54.3, 26.46)
    # one clear match -> settles by itself
    _hand(date(2024, 5, 15), 55.3, 30.0)
    _line(date(2024, 5, 15), 55.3, 26.95)
    _settle()
    html = client.get('/pricing?tab=invoices').get_data(as_text=True)
    card = html.split('id="sec-invoices"')[1]
    kwh = re.findall(r'(\d+)([.,])(\d) kWh', card)
    assert len(kwh) >= 4, card
    assert {m[1] for m in kwh} == {sep}
    if sep == ',':
        assert not re.search(r'\d\.\d kWh', card)
