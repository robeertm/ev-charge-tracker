# -*- coding: utf-8 -*-
"""Discounts: vouchers, credit, free kWh, percentage coupons and points (v3.0.232).

These tests run the real app against a real (temporary) database. All data is
invented.
"""
import io
import os
import re
import sys
import tempfile
from datetime import date, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

LANGS = ('de', 'en', 'fr', 'es', 'it', 'nl')
OP = 'Testnetz'


def _boot(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-discounts-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'discount-test')
    from app import create_app
    return create_app()


@pytest.fixture
def app(fresh_app_modules):
    a = _boot(fresh_app_modules)
    a.config['TESTING'] = True
    with a.app_context():
        yield a


def _vid():
    from models.database import Vehicle
    return Vehicle.query.order_by(Vehicle.id.asc()).first().id


def _charge(kwh=20.0, price=0.50, day=None, operator=OP, **kw):
    """A saved charge whose gross price is kwh × price."""
    from models.database import db, Charge
    c = Charge(vehicle_id=_vid(), date=day or date.today(), kwh_loaded=kwh,
               eur_per_kwh=price, operator=operator, charge_type='AC', **kw)
    c.calculate_fields()
    db.session.add(c)
    db.session.commit()
    return c


def _new(kind, **kw):
    from services import discounts as D
    from models.database import db
    kw.setdefault('operator', OP)
    d = D.create(kind=kind, **kw)
    db.session.commit()
    return d


# ── the arithmetic on the charge ─────────────────────────────────────
def test_no_discount_net_equals_gross(app):
    c = _charge()
    assert c.total_cost == 10.0
    assert c.gross_cost is None and c.gross_total == 10.0
    assert not c.discount_eur


def test_discount_comes_off_total_and_never_below_zero(app):
    from models.database import Charge
    c = Charge(kwh_loaded=10, eur_per_kwh=0.5, discount_eur=2.0)
    c.calculate_fields()
    assert (c.gross_cost, c.discount_eur, c.total_cost) == (5.0, 2.0, 3.0)
    c.discount_eur = 9.0
    c.calculate_fields()
    assert c.total_cost == 0.0
    c.discount_eur = None
    c.calculate_fields()
    assert c.total_cost == 5.0 and c.gross_cost is None


def test_start_fee_is_part_of_the_gross(app):
    from models.database import Charge
    c = Charge(kwh_loaded=10, eur_per_kwh=0.5, start_fee_eur=1.0,
               discount_eur=2.5)
    c.calculate_fields()
    assert (c.gross_cost, c.total_cost) == (6.0, 3.5)


# ── redeeming ────────────────────────────────────────────────────────
def test_voucher_partly_then_fully_redeemed(app):
    from services import discounts as D
    from models.database import db
    d = _new('voucher', value=15)
    c1 = _charge(kwh=20, price=0.5)             # gross 10
    r = D.redeem(c1, d.id)
    db.session.commit()
    assert r['eur'] == 10.0 and c1.total_cost == 0.0 and c1.discount_eur == 10.0
    assert D.balance(d) == 5.0 and D.status(d) == 'open'     # the rest stays
    c2 = _charge(kwh=20, price=0.5)
    r = D.redeem(c2, d.id)
    db.session.commit()
    assert r['eur'] == 5.0 and c2.total_cost == 5.0
    assert D.balance(d) == 0.0 and D.status(d) == 'used'
    c3 = _charge()
    with pytest.raises(D.DiscountError) as e:
        D.redeem(c3, d.id)
    assert e.value.code == 'used_up'


def test_redeeming_again_on_the_same_charge_gives_back_first(app):
    from services import discounts as D
    from models.database import db
    d = _new('voucher', value=30)
    c = _charge(kwh=20, price=0.5)
    D.redeem(c, d.id)
    D.redeem(c, d.id)                      # saved a second time
    db.session.commit()
    assert D.balance(d) == 20.0            # 30 − 10, not 30 − 20
    assert c.discount_eur == 10.0


def test_release_gives_the_balance_back(app):
    from services import discounts as D
    from models.database import db
    d = _new('voucher', value=30)
    c = _charge(kwh=20, price=0.5)
    D.redeem(c, d.id)
    db.session.commit()
    D.release(c)
    c.calculate_fields()
    db.session.commit()
    assert D.balance(d) == 30.0
    assert c.total_cost == 10.0 and not c.discount_eur


def test_deleting_a_charge_gives_its_redemption_back_and_keeps_credits(app):
    from services import discounts as D
    from models.database import db
    pts = _new('points', value=100, points_eur=0.01)
    c = _charge(kwh=20, price=0.5)
    D.redeem(c, pts.id)                    # 100 points = 1 €
    D.credit(pts.id, 50, c.date, c)
    db.session.commit()
    assert D.balance(pts) == 50.0
    D.on_charge_deleted(c)
    db.session.delete(c)
    db.session.commit()
    assert D.balance(pts) == 150.0         # 100 back, the 50 earned stay


def test_percent_discount_with_cap(app):
    from services import discounts as D
    from models.database import db
    d = _new('percent', percent=20, value=1)
    c = _charge(kwh=50, price=0.5)         # gross 25
    r = D.redeem(c, d.id)
    db.session.commit()
    assert r['eur'] == 5.0 and c.total_cost == 20.0
    assert D.status(d) == 'used'           # one use
    capped = _new('percent', percent=50, max_eur=3, value=1)
    c2 = _charge(kwh=50, price=0.5)
    assert D.redeem(c2, capped.id)['eur'] == 3.0


def test_free_kwh_values_the_kwh_at_the_charge_price(app):
    from services import discounts as D
    from models.database import db
    d = _new('kwh', value=8)
    c = _charge(kwh=20, price=0.4)
    r = D.redeem(c, d.id)
    db.session.commit()
    assert r['eur'] == 3.2 and c.total_cost == 4.8
    assert D.balance(d) == 0.0
    d2 = _new('kwh', value=100)            # more than the charge
    c2 = _charge(kwh=10, price=0.4)
    D.redeem(c2, d2.id)
    db.session.commit()
    assert c2.total_cost == 0.0 and D.balance(d2) == 90.0


def test_points_are_converted_and_a_remainder_stays(app):
    from services import discounts as D
    from models.database import db
    d = _new('points', value=2000, points_eur=0.01)      # worth 20 €
    c = _charge(kwh=20, price=0.5)                       # gross 10 €
    r = D.redeem(c, d.id)                                # all it can use: 1000
    db.session.commit()
    assert r['eur'] == 10.0 and r['units'] == 1000.0
    assert D.balance(d) == 1000.0
    c2 = _charge(kwh=20, price=0.5)
    r2 = D.redeem(c2, d.id, points=300)                  # chosen amount
    db.session.commit()
    assert r2['eur'] == 3.0 and D.balance(d) == 700.0


def test_points_credit_by_hand_and_payout(app):
    from services import discounts as D
    from models.database import db
    d = _new('points', value=0, points_eur=0.01)
    assert D.balance(d) == 0.0
    D.credit(d.id, 500, date.today(), None, 'bonus')
    db.session.commit()
    assert D.balance(d) == 500.0
    D.redeem_by_hand(d.id, 200)
    db.session.commit()
    assert D.balance(d) == 300.0
    with pytest.raises(D.DiscountError) as e:
        D.redeem_by_hand(d.id, 301)
    assert e.value.code == 'more_than_left'
    with pytest.raises(D.DiscountError):
        D.credit(d.id, 0)


def test_expired_discount_is_not_offered_and_not_accepted(app):
    from services import discounts as D
    yesterday = date.today() - timedelta(days=1)
    d = _new('voucher', value=10, valid_until=yesterday)
    assert D.status(d) == 'expired'
    c = _charge()
    assert D.open_for(OP, c.date, c) == []
    with pytest.raises(D.DiscountError) as e:
        D.redeem(c, d.id)
    assert e.value.code == 'expired'
    # what counts is the day of the charge, not today
    old = _charge(day=yesterday - timedelta(days=3))
    assert [o['id'] for o in D.open_for(OP, old.date, old)] == [d.id]
    on_time = _charge(day=yesterday)
    D.redeem(on_time, d.id)                              # valid until that day


def test_wrong_operator_is_refused_and_matching_ignores_case(app):
    from services import discounts as D
    d = _new('voucher', value=10, operator='Alpha Net')
    c = _charge(operator='ALPHA net')
    assert [o['id'] for o in D.open_for(c.operator, c.date, c)] == [d.id]
    other = _charge(operator='Beta')
    assert D.open_for('Beta', other.date) == []
    with pytest.raises(D.DiscountError) as e:
        D.redeem(other, d.id)
    assert e.value.code == 'operator_mismatch'


def test_preselect_only_when_unambiguous(app):
    from services import discounts as D
    a = _new('voucher', value=10)
    c = _charge()
    assert D.preselect(D.open_for(OP, c.date, c)) == a.id
    _new('kwh', value=5)
    assert D.preselect(D.open_for(OP, c.date, c)) is None
    assert D.preselect([]) is None


def test_nothing_is_booked_without_a_choice(app):
    """Opening the options and saving a charge never takes from an account."""
    from services import discounts as D
    d = _new('voucher', value=10)
    c = _charge()
    D.open_for(OP, c.date, c)
    assert D.balance(d) == 10.0 and not c.discount_eur


# ── figures ──────────────────────────────────────────────────────────
def test_savings_month_year_total_and_per_operator(app):
    from services import discounts as D
    from models.database import db
    d = _new('voucher', value=100)
    other = _new('voucher', value=100, operator='Beta')
    today = date.today()
    this_month = _charge(day=today)
    last_year = _charge(day=date(today.year - 1, 6, 1))
    b = _charge(day=today, operator='Beta')
    D.redeem(this_month, d.id)
    D.redeem(last_year, d.id)
    D.redeem(b, other.id)
    db.session.commit()
    s = D.savings()
    assert s['total'] == 30.0 and s['count'] == 3
    assert s['month'] == 20.0 and s['year'] == 20.0
    assert {o['operator']: o['eur'] for o in s['by_operator']} == {OP: 20.0, 'Beta': 10.0}
    assert s['by_month'][-1] == {'month': today.strftime('%Y-%m'), 'eur': 20.0}


def test_summary_stats_are_net_and_report_the_saving(app):
    from services import discounts as D
    from services.stats_service import get_summary_stats
    from models.database import db
    d = _new('voucher', value=4)
    _charge(kwh=20, price=0.5)
    c = _charge(kwh=20, price=0.5)
    D.redeem(c, d.id)
    db.session.commit()
    s = get_summary_stats()
    assert s['total_cost'] == 16.0 and s['total_discount'] == 4.0
    assert s['gross_cost'] == 20.0
    assert s['avg_eur_per_kwh'] == 0.4                 # net per kWh


def test_charge_without_discount_unchanged_in_stats(app):
    from services.stats_service import get_summary_stats
    _charge(kwh=20, price=0.5)
    s = get_summary_stats()
    assert s['total_cost'] == 10.0 and s['total_discount'] == 0.0


def test_expiring_list_for_the_dashboard(app):
    from services import discounts as D
    soon = _new('voucher', value=10, valid_until=date.today() + timedelta(days=5))
    _new('voucher', value=10, valid_until=date.today() + timedelta(days=200))
    _new('voucher', value=10)
    assert [r['d'].id for r in D.expiring()] == [soon.id]


# ── CSV round trip ───────────────────────────────────────────────────
def test_export_import_roundtrip_and_twice_is_a_noop(app):
    from services import discounts as D
    from models.database import db, Discount, DiscountEntry
    d = _new('points', value=500, points_eur=0.02, label='L', note='n;x',
             valid_until=date.today() + timedelta(days=30))
    D.credit(d.id, 40, date.today(), None, 'c')
    db.session.commit()
    rows = D.export_rows()
    assert rows[0][0] == 'record'
    DiscountEntry.query.delete()
    Discount.query.delete()
    db.session.commit()
    res = D.import_rows(rows)
    db.session.commit()
    assert res == {'discounts': 1, 'entries': 2}
    d2 = Discount.query.one()
    assert (d2.operator, d2.kind, d2.points_eur, d2.note) == (OP, 'points', 0.02, 'n;x')
    assert D.balance(d2) == 540.0
    again = D.import_rows(rows)
    assert again == {'discounts': 0, 'entries': 0}
    assert D.balance(d2) == 540.0


def test_import_refuses_a_foreign_file_before_writing(app):
    from services import discounts as D
    from models.database import Discount
    with pytest.raises(D.DiscountError) as e:
        D.import_rows([['a', 'b'], ['1', '2']])
    assert e.value.code == 'bad_file'
    bad = D.export_rows()
    bad.append(['entry', 'x1', 'missing', '', '', '', '', '', '', '', '',
                'credit', '2026-01-01', '5', '', ''])
    with pytest.raises(D.DiscountError) as e:
        D.import_rows(bad)
    assert e.value.code == 'bad_row'
    assert Discount.query.count() == 0


def test_create_validates(app):
    from services import discounts as D
    for kw, code in (
            (dict(operator='', kind='voucher', value=5), 'operator_required'),
            (dict(operator='x', kind='nope', value=5), 'bad_kind'),
            (dict(operator='x', kind='voucher'), 'value_required'),
            (dict(operator='x', kind='percent', percent=150), 'out_of_range'),
            (dict(operator='x', kind='percent'), 'percent_required'),
            (dict(operator='x', kind='points', value=3), 'rate_required'),
            (dict(operator='x', kind='voucher', value='abc'), 'bad_number')):
        with pytest.raises(D.DiscountError) as e:
            D.create(**kw)
        assert e.value.code == code, kw


# ── the pages and the form ───────────────────────────────────────────
def _form(**over):
    f = {'date': date.today().isoformat(), 'charge_hour': '10',
         'charge_type': 'AC', 'kwh_loaded': '20', 'eur_per_kwh': '0.50',
         'operator': OP, 'soc_from': '20', 'soc_to': '50'}
    f.update(over)
    return f


def test_charge_form_books_only_with_a_choice_and_edit_can_release(app):
    from services import discounts as D
    from models.database import Charge
    d = _new('voucher', value=30)
    cl = app.test_client()
    # no discount section in the form: nothing happens
    cl.post('/input', data=_form(), follow_redirects=True)
    c = Charge.query.order_by(Charge.id.desc()).first()
    assert c.total_cost == 10.0 and D.balance(d) == 30.0
    # section present, blank choice: nothing booked
    cl.post('/input', data=_form(discount_form='1', discount_id='', kwh_loaded='21'),
            follow_redirects=True)
    assert D.balance(d) == 30.0
    # section present with a choice: booked at save
    cl.post('/input', data=_form(discount_form='1', discount_id=str(d.id),
                                 kwh_loaded='22'), follow_redirects=True)
    c = Charge.query.order_by(Charge.id.desc()).first()
    assert c.kwh_loaded == 22.0 and c.discount_eur == 11.0 and c.total_cost == 0.0
    assert c.gross_cost == 11.0
    assert D.balance(d) == 19.0
    # edit: kWh changes, same choice → re-booked on the new price
    cl.post(f'/edit/{c.id}', data=_form(discount_form='1', discount_id=str(d.id),
                                        kwh_loaded='30'), follow_redirects=True)
    from models.database import db
    db.session.expire_all()
    c = db.session.get(Charge, c.id)
    assert c.discount_eur == 15.0 and D.balance(d) == 15.0
    # edit with the section but no choice: released
    cl.post(f'/edit/{c.id}', data=_form(discount_form='1', discount_id='',
                                        kwh_loaded='30'), follow_redirects=True)
    db.session.expire_all()
    c = db.session.get(Charge, c.id)
    assert not c.discount_eur and c.total_cost == 15.0 and D.balance(d) == 30.0
    # an edit without the section leaves it alone
    cl.post(f'/edit/{c.id}', data=_form(discount_form='1', discount_id=str(d.id),
                                        kwh_loaded='30'), follow_redirects=True)
    cl.post(f'/edit/{c.id}', data=_form(kwh_loaded='30'), follow_redirects=True)
    db.session.expire_all()
    c = db.session.get(Charge, c.id)
    assert c.discount_eur == 15.0
    # deleting gives it back
    cl.post(f'/delete/{c.id}')
    assert D.balance(d) == 30.0


def test_expired_discount_cannot_be_posted_through_the_form(app):
    from services import discounts as D
    from models.database import Charge
    d = _new('voucher', value=30, valid_until=date.today() - timedelta(days=2))
    cl = app.test_client()
    cl.post('/input', data=_form(discount_form='1', discount_id=str(d.id)),
            follow_redirects=True)
    c = Charge.query.order_by(Charge.id.desc()).first()
    assert c.total_cost == 10.0 and not c.discount_eur
    assert D.balance(d) == 30.0


def test_pages_render_and_options_api(app):
    from services import discounts as D
    d = _new('voucher', value=10, label='Welcome')
    _new('points', value=100, points_eur=0.01, operator='Beta')
    cl = app.test_client()
    r = cl.get('/discounts')
    assert r.status_code == 302 and '/pricing?tab=discounts' in r.headers['Location']
    r = cl.get('/pricing?tab=discounts')
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert 'Welcome' in html and 'discSavings' in html
    r = cl.get('/api/discounts/options', query_string={'operator': OP})
    j = r.get_json()
    assert [o['id'] for o in j['options']] == [d.id] and j['selected'] == d.id
    r = cl.get('/api/discounts/preview', query_string={
        'discount_id': d.id, 'kwh': '20', 'eur_per_kwh': '0.5'})
    assert r.get_json()['eur'] == 10.0 and r.get_json()['net'] == 0.0
    with cl.session_transaction() as sess:
        sess['cw_shown'] = True          # skip the first-run car wizard
    for path in ('/input', '/history', '/', '/report'):
        assert cl.get(path).status_code == 200, path
    # a discount ending soon is a line on the dashboard (shown with data)
    _charge()
    _new('voucher', value=5, label='Soon', valid_until=date.today() + timedelta(days=3))
    assert 'dashDiscountExpiring' in cl.get('/').get_data(as_text=True)
    assert 'data-disc-block' in cl.get('/input').get_data(as_text=True)


def test_charge_form_hides_the_section_without_any_discount(app):
    cl = app.test_client()
    assert 'data-disc-block' not in cl.get('/input').get_data(as_text=True)


def test_page_actions_create_credit_delete_export_import(app):
    from services import discounts as D
    from models.database import Discount
    cl = app.test_client()
    cl.post('/discounts/new', data={'operator': OP, 'kind': 'voucher',
                                    'value': '12,50', 'label': 'x'})
    d = Discount.query.one()
    assert D.balance(d) == 12.5
    cl.post(f'/discounts/{d.id}/credit', data={'amount': '2,5', 'date': '2026-01-02'})
    assert D.balance(d) == 15.0
    csv_text = cl.get('/api/discounts/export.csv').get_data(as_text=True)
    assert 'record;uid' in csv_text
    cl.post(f'/discounts/{d.id}/delete')
    assert Discount.query.count() == 0
    r = cl.post('/api/discounts/import', data={
        'discounts_file': (io.BytesIO(csv_text.encode('utf-8')), 'd.csv')},
        content_type='multipart/form-data', follow_redirects=True)
    assert r.status_code == 200
    assert D.balance(Discount.query.one()) == 15.0


def test_charge_sheet_carries_the_discount_column(app):
    from services import charge_sheet as S
    assert 'discount_eur' in S.COLUMN_NAMES
    assert S.COLUMN_NAMES.index('discount_eur') < S.COLUMN_NAMES.index('total_cost')


# ── languages ────────────────────────────────────────────────────────
def test_every_text_exists_in_all_six_languages_with_same_placeholders():
    import json
    ph = re.compile(r'\{[^{}]*\}')
    data = {}
    for lang in LANGS:
        with open(os.path.join(ROOT, 'translations', lang + '.json'),
                  encoding='utf-8') as fh:
            data[lang] = json.load(fh)
    keys = [k for k in data['en'] if k.startswith('disc.') or k == 'nav.discounts']
    assert len(keys) > 60
    for k in keys:
        for lang in LANGS:
            assert data[lang].get(k, '').strip(), (lang, k)
            assert sorted(ph.findall(data[lang][k])) == sorted(ph.findall(data['en'][k])), (lang, k)


def test_templates_only_use_existing_keys():
    import json
    with open(os.path.join(ROOT, 'translations', 'en.json'), encoding='utf-8') as fh:
        en = json.load(fh)
    used = set()
    for name in ('_discounts_body.html', '_discount_block.html'):
        src = open(os.path.join(ROOT, 'templates', name), encoding='utf-8').read()
        used |= set(re.findall(r"t\('(disc\.[a-z_.]*[a-z])'", src))
        # keys built from a kind or status
        for stem, opts in (('disc.kind_', ('voucher', 'kwh', 'percent', 'points')),
                           ('disc.status_', ('open', 'used', 'expired')),
                           ('disc.entry_', ('grant', 'credit', 'redeem', 'adjust')),
                           ('disc.credit_amount_', ('voucher', 'kwh', 'percent', 'points'))):
            if stem in src:
                used |= {stem + o for o in opts}
    missing = sorted(k for k in used if k not in en)
    assert not missing, missing
    src = open(os.path.join(ROOT, 'services', 'discounts_web.py'), encoding='utf-8').read()
    src += open(os.path.join(ROOT, 'app.py'), encoding='utf-8').read()
    for code in re.findall(r"DiscountError\('([a-z_]+)'", open(
            os.path.join(ROOT, 'services', 'discounts.py'), encoding='utf-8').read()):
        assert 'disc.err.' + code in en, code
