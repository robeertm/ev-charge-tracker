# -*- coding: utf-8 -*-
"""Monthly base fee per provider, with periods (v3.0.234).

Real app, temporary database, invented data.
"""
import json
import os
import sys
import tempfile
from datetime import date, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

OP = 'Testnetz'
OP2 = 'Beispielstrom'


@pytest.fixture
def app(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-fees-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'fee-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


@pytest.fixture
def fees(app):
    from services import operator_fees
    return operator_fees


def _vid():
    from models.database import Vehicle
    return Vehicle.query.order_by(Vehicle.id.asc()).first().id


def _charge(day, kwh=20.0, price=0.50, operator=OP, vehicle_id=None):
    from models.database import db, Charge
    c = Charge(vehicle_id=vehicle_id or _vid(), date=day, kwh_loaded=kwh,
               eur_per_kwh=price, operator=operator, charge_type='AC')
    c.calculate_fields()
    db.session.add(c)
    db.session.commit()
    return c


D = date.fromisoformat


# ── the rule ──────────────────────────────────────────────────────────
def test_full_month_costs_the_full_amount(fees):
    fees.add(OP, '2027-01-01', 5.00, bis='2027-03-31')
    assert fees.total('2027-01-01', '2027-03-31', today=D('2027-06-01')) == 15.00
    assert fees.by_month('2027-01-01', '2027-03-31', today=D('2027-06-01')) == {
        (2027, 1): 5.0, (2027, 2): 5.0, (2027, 3): 5.0}


def test_part_month_is_counted_by_days(fees):
    # 10 of 30 days of April
    fees.add(OP, '2027-04-21', 3.00, bis='2027-04-30')
    assert fees.total('2027-04-01', '2027-04-30', today=D('2027-06-01')) == 1.00
    # asking for a shorter window only counts what is inside it
    assert fees.total('2027-04-21', '2027-04-25', today=D('2027-06-01')) == 0.50


def test_open_period_counts_until_today(fees):
    fees.add(OP, '2027-01-01', 31.00)
    assert fees.total('2027-01-01', '2027-12-31', today=D('2027-01-15')) == 15.00
    assert fees.total('2027-01-01', '2027-12-31', today=D('2027-02-14')) == 46.50


def test_gap_and_resume_two_periods(fees):
    fees.add(OP, '2027-01-01', 5.00, bis='2027-03-31')
    p, err = fees.resume(OP, '2027-07-01')
    assert err is None and p['eur'] == 5.00 and p['bis'] is None
    today = D('2027-08-31')
    m = fees.by_month('2027-01-01', '2027-08-31', today=today)
    assert (2027, 4) not in m and (2027, 6) not in m          # the pause costs nothing
    assert m[(2027, 7)] == 5.0 and m[(2027, 8)] == 5.0
    assert fees.total('2027-01-01', '2027-08-31', today=today) == 25.0


def test_end_sets_the_day_before(fees):
    p, _ = fees.add(OP, '2027-01-01', 5.00)
    r, err = fees.end(OP, p['id'], '2027-04-01')
    assert err is None and r['bis'] == '2027-03-31'
    assert fees.total('2027-01-01', '2027-12-31', today=D('2027-12-31')) == 15.0


def test_end_not_after_start_is_refused(fees):
    p, _ = fees.add(OP, '2027-01-10', 5.00)
    _, err = fees.end(OP, p['id'], '2027-01-10')
    assert err[0] == 'fee.err_end_before_start'


def test_overlap_is_refused_with_the_clashing_days(fees):
    fees.add(OP, '2027-01-01', 5.00, bis='2027-03-31')
    _, err = fees.add(OP, '2027-03-31', 6.00)
    assert err[0] == 'fee.err_overlap' and err[1]['ab'] == '2027-01-01'
    # touching but not overlapping is fine
    p, err = fees.add(OP, '2027-04-01', 6.00)
    assert err is None
    # another provider is independent
    _, err = fees.add(OP2, '2027-02-01', 9.00)
    assert err is None
    # editing a period into its neighbour is refused too
    _, err = fees.edit(OP, p['id'], '2027-03-15', 6.00)
    assert err[0] == 'fee.err_overlap'


def test_bad_input_is_refused(fees):
    assert fees.add(OP, '', 5.0)[1][0] == 'fee.err_ab_required'
    assert fees.add(OP, '2027-01-01', 0)[1][0] == 'fee.err_amount'
    assert fees.add(OP, '2027-01-01', 'abc')[1][0] == 'fee.err_amount'
    assert fees.add(OP, '2027-02-01', 5.0, bis='2027-01-01')[1][0] == 'fee.err_bis_before_ab'
    assert fees.add('', '2027-02-01', 5.0)[1][0] == 'fee.err_operator'


def test_decimal_comma(fees):
    p, err = fees.add(OP, '2027-01-01', '4,99', bis='2027-01-31')
    assert err is None and p['eur'] == 4.99


def test_delete_and_edit(fees):
    p, _ = fees.add(OP, '2027-01-01', 5.00, bis='2027-01-31', note='first')
    r, err = fees.edit(OP, p['id'], '2027-01-01', 6, bis='2027-02-28', note='second')
    assert err is None and r['eur'] == 6.0 and r['note'] == 'second'
    assert fees.delete(OP, p['id']) is True
    assert fees.delete(OP, p['id']) is False
    assert fees.total('2027-01-01', '2027-12-31', today=D('2027-12-31')) == 0


# ── the figures ───────────────────────────────────────────────────────
def _month_start(months_back):
    t = date.today().replace(day=1)
    for _ in range(months_back):
        t = (t - timedelta(days=1)).replace(day=1)
    return t


def _month_end(d):
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def test_summary_monthly_yearly_use_the_fee(app, fees):
    from services import stats_service as S
    first = _month_start(3)
    _charge(first + timedelta(days=2))           # 20 kWh x 0.50 = 10 EUR
    base = S.get_summary_stats()
    assert base['total_cost'] == 10.0 and base['total_fees'] == 0
    months_base = S.get_monthly_stats()

    # fee for the first two months only
    fees.add(OP, first.isoformat(), 4.00, bis=_month_end(_month_start(2)).isoformat())
    s = S.get_summary_stats()
    assert s['total_fees'] == 8.0 and s['charges_cost'] == 10.0
    assert s['total_cost'] == 18.0
    assert s['avg_eur_per_kwh'] == round(18.0 / 20, 2)

    months = S.get_monthly_stats()
    by = {(m['year'], m['month']): m for m in months}
    m0 = by[(first.year, first.month)]
    assert m0['fees'] == 4.0 and m0['cost'] == 14.0
    m1 = _month_start(2)
    assert by[(m1.year, m1.month)]['cost'] == 4.0 and by[(m1.year, m1.month)]['count'] == 0
    assert len(months) == len(months_base) + 1             # a month with only a fee exists
    assert round(sum(m['cost'] for m in months), 2) == s['total_cost']

    years = S.get_yearly_stats()
    assert round(sum(y['cost'] for y in years), 2) == s['total_cost']
    assert round(sum(y['fees'] for y in years), 2) == 8.0

    chart = S.get_chart_data()
    assert chart['cumulative_cost'][-1] == s['total_cost']


def test_discount_and_fee_combine(app, fees):
    from models.database import db
    from services import stats_service as S
    first = _month_start(1)
    c = _charge(first + timedelta(days=1))
    c.discount_eur = 2.0
    c.total_cost = 8.0
    db.session.commit()
    fees.add(OP, first.isoformat(), 5.00, bis=_month_end(first).isoformat())
    s = S.get_summary_stats()
    assert s['total_discount'] == 2.0 and s['total_fees'] == 5.0
    assert s['total_cost'] == 13.0 and s['gross_cost'] == 15.0


def test_report_range_month_with_and_without_fee(app, fees):
    from services.report_range import build_report
    first = _month_start(2)
    last = _month_end(first)
    _charge(first + timedelta(days=3))
    without = build_report(first, last)['summary']
    assert without['total_fees_eur'] == 0 and without['total_cost'] == 10.0
    fees.add(OP, first.isoformat(), 6.00, bis=last.isoformat())
    rep = build_report(first, last)
    with_ = rep['summary']
    assert with_['total_fees_eur'] == 6.0 and with_['total_cost'] == 16.0
    assert with_['avg_eur_per_kwh'] == round(16.0 / 20, 4)
    assert round(sum(rep['series']['fees']), 1) == 6.0
    # the month after the fee ended has none
    nxt = last + timedelta(days=1)
    assert build_report(nxt, _month_end(nxt))['summary']['total_fees_eur'] == 0


def test_single_car_view_shares_by_kwh(app, fees):
    from models.database import db, Vehicle
    v2 = Vehicle(name='Second', battery_kwh=50)
    db.session.add(v2)
    db.session.commit()
    first = _month_start(1)
    _charge(first + timedelta(days=1), kwh=30.0, vehicle_id=_vid())
    _charge(first + timedelta(days=2), kwh=10.0, vehicle_id=v2.id)
    fees.add(OP, first.isoformat(), 8.00, bis=_month_end(first).isoformat())
    a, b = first, _month_end(first)
    assert fees.total(a, b) == 8.0                                  # fleet: all of it
    assert fees.total(a, b, vehicle_id=_vid()) == 6.0               # 30 of 40 kWh
    assert fees.total(a, b, vehicle_id=v2.id) == 2.0
    # a month without a charge at that provider splits between the cars that charge at all
    nxt = _month_start(0)
    fees.add(OP, nxt.isoformat(), 8.00, bis=_month_end(nxt).isoformat())
    if nxt != first:
        assert fees.total(nxt, _month_end(nxt), vehicle_id=_vid(), today=_month_end(nxt)) == 4.0


def test_month_without_a_charge_ignores_a_car_that_came_later(app, fees):
    """A fee of 2023 belongs wholly to the only car of 2023, even though a
    second car joined years later (invoices of an old car, entered late)."""
    from models.database import db, Vehicle
    v2 = Vehicle(name='Later', battery_kwh=50)
    db.session.add(v2)
    db.session.commit()
    _charge(date(2023, 5, 10), kwh=30.0, operator='Anderer', vehicle_id=_vid())
    _charge(date(2026, 5, 10), kwh=30.0, operator='Anderer', vehicle_id=v2.id)
    # no charge at OP in April 2023: before the second car existed
    fees.add(OP, '2023-04-01', 3.49, bis='2023-04-30')
    a, b = date(2023, 4, 1), date(2023, 4, 30)
    assert fees.total(a, b, vehicle_id=_vid(), today=date(2026, 12, 12)) == 3.49
    assert fees.total(a, b, today=date(2026, 12, 12)) == 3.49


# ── carry-over of the old flat fee ────────────────────────────────────
def test_migration_carries_over_marks_for_review_and_counts_nothing(app, fees):
    from models.database import AppConfig, db
    from services import stats_service as S
    first = _month_start(2) + timedelta(days=4)
    _charge(first)
    AppConfig.set('operator_monthly_fees', json.dumps({OP: 4.99, 'Leer': 0}))
    AppConfig.query.filter_by(key=fees.KEY).delete()
    db.session.commit()

    data = fees.load()
    assert list(data) == [OP]
    p = data[OP][0]
    assert (p['ab'], p['bis'], p['eur'], p['check']) == (first.isoformat(), None, 4.99, True)
    assert fees.to_review() == [(OP, p)]
    # nothing counts until confirmed: no silent change of existing sums
    assert S.get_summary_stats()['total_fees'] == 0
    # backup of the old value kept, old key untouched
    assert json.loads(AppConfig.get(fees.BACKUP_KEY)) == {OP: 4.99}
    assert json.loads(AppConfig.get('operator_monthly_fees'))[OP] == 4.99

    # idempotent: running again changes nothing
    before = AppConfig.get(fees.KEY)
    fees.migrate()
    fees.load()
    assert AppConfig.get(fees.KEY) == before

    # confirming with a corrected start day makes it count
    new_ab = (first - timedelta(days=0)).isoformat()
    r, err = fees.confirm(OP, p['id'], ab=new_ab)
    assert err is None and r['check'] is False
    assert fees.to_review() == []
    assert S.get_summary_stats()['total_fees'] > 0


def test_migration_without_old_fees_leaves_an_empty_list(app, fees):
    from models.database import AppConfig
    assert fees.load() == {}
    assert AppConfig.get(fees.KEY) == '{}'
    assert AppConfig.get(fees.BACKUP_KEY) is None


# ── the page ──────────────────────────────────────────────────────────
@pytest.fixture
def client(app):
    return app.test_client()


def _post(client, **data):
    data.setdefault('return_section', 'sec-fees')
    return client.post('/settings', data=data, follow_redirects=True)


@pytest.mark.parametrize('lang', ['de', 'en', 'fr', 'es', 'it', 'nl'])
def test_settings_page_flow(client, fees, lang):
    from models.database import AppConfig
    AppConfig.set('app_language', lang)
    r = _post(client, action='fee_add', operator=OP, eur='4,99', ab='2027-01-01', bis='2027-03-31', note='')
    assert r.status_code == 200
    r = _post(client, action='fee_add', operator=OP, eur='4,99', ab='2027-07-01')
    html = r.get_data(as_text=True)
    assert 'id="sec-fees"' in html
    assert '01.01.2027 – 31.03.2027' in html and '01.07.2027' in html
    card = html.split('id="sec-fees"')[1].split('id="sec-syncaudit"')[0]
    import re
    assert not re.search(r'>\s*fee\.[a-z_]+\s*<', card)      # no bare translation key shown
    assert len(fees.load()[OP]) == 2
    # overlap shows an error, nothing saved
    r = _post(client, action='fee_add', operator=OP, eur='5', ab='2027-02-01')
    assert len(fees.load()[OP]) == 2
    assert '01.01.2027' in r.get_data(as_text=True)
    # end the open one, resume, delete
    pid = [p for p in fees.load()[OP] if p['bis'] is None][0]['id']
    _post(client, action='fee_end', operator=OP, period_id=pid, first_free_day='2027-09-01')
    assert [p for p in fees.load()[OP] if p['id'] == pid][0]['bis'] == '2027-08-31'
    _post(client, action='fee_resume', operator=OP, ab='2027-11-01', eur='5,50')
    assert fees.load()[OP][-1]['eur'] == 5.5
    _post(client, action='fee_edit', operator=OP, period_id=pid, ab='2027-07-01', bis='2027-08-31',
          eur='4.99', note='x', do='delete')
    assert pid not in [p['id'] for p in fees.load()[OP]]


def test_review_banner_and_confirm_in_the_page(client, fees, app):
    from models.database import AppConfig, db
    AppConfig.set('app_language', 'en')
    AppConfig.set('operator_monthly_fees', json.dumps({OP: 4.99}))
    AppConfig.query.filter_by(key=fees.KEY).delete()
    db.session.commit()
    html = client.get('/settings').get_data(as_text=True)
    assert 'id="feeReview"' in html and 'Please check the start date' in html
    pid = fees.load()[OP][0]['id']
    r = _post(client, action='fee_confirm', operator=OP, period_id=pid, ab='2027-01-01')
    assert 'id="feeReview"' not in r.get_data(as_text=True)
    assert fees.load()[OP][0]['ab'] == '2027-01-01'


def test_operator_form_no_longer_has_the_flat_column(client):
    html = client.get('/settings').get_data(as_text=True)
    assert 'op_monthly_fee' not in html


def test_saving_the_operator_list_keeps_the_periods(client, fees):
    fees.add(OP, '2027-01-01', 5.0)
    _post(client, action='save_operators', op_name=[OP], op_price=['0.40'], op_builtin=['0'])
    assert fees.load()[OP][0]['eur'] == 5.0


# ── the fee stays visible (dashboard next to THG, settings figures, report) ──
def _de_money(v):
    return f'{v:.2f}'.replace('.', ',')


def test_period_figures_use_the_one_rule(fees):
    import calendar
    today = D('2027-03-12')
    p, _ = fees.add(OP, '2027-03-12', 11.99)
    f = fees.period_figures(OP, p, today=today)
    assert f == {'month_eur': round(11.99 / 31, 2), 'month_days': 1, 'days_in_month': 31,
                 'since_eur': round(11.99 / 31, 2)}
    # a running period over several months: whole months in full, this month by days
    q, _ = fees.add(OP2, '2027-01-01', 10.00)
    g = fees.period_figures(OP2, q, today=today)
    assert g['since_eur'] == round(10 + 10 + 10 * 12 / 31, 2)
    assert g['month_eur'] == round(10 * 12 / 31, 2) and g['month_days'] == 12
    assert g['since_eur'] == fees.total('2027-01-01', today, today=today) - f['since_eur']
    # ended before this month: no month figure, total stays
    e, _ = fees.add('Altnetz', '2027-01-01', 5.00, bis='2027-01-31')
    h = fees.period_figures('Altnetz', e, today=today)
    assert h['month_days'] == 0 and h['month_eur'] == 0 and h['since_eur'] == 5.0
    # not started yet / waiting for review: nothing counts, nothing shown
    u, _ = fees.add('Spaeter', '2027-05-01', 5.00)
    assert fees.period_figures('Spaeter', u, today=today) is None
    assert fees.period_figures(OP, dict(p, check=True), today=today) is None
    assert calendar.monthrange(2027, 3)[1] == 31


def _open_dashboard(client):
    with client.session_transaction() as sess:
        sess['cw_shown'] = True                  # skip the first-run wizard redirect
    r = client.get('/')
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_dashboard_shows_the_fee_next_to_thg(client, fees, app):
    from calendar import monthrange
    from models.database import AppConfig, ThgQuota, db
    AppConfig.set('app_language', 'de')
    today = date.today()
    _charge(today - timedelta(days=3))
    db.session.add(ThgQuota(vehicle_id=_vid(), year_from=today.year, year_to=today.year, amount_eur=100.0))
    db.session.commit()
    fees.add(OP, today.isoformat(), 11.99)
    html = _open_dashboard(client)
    assert 'id="dashFeeLine"' in html
    dim = monthrange(today.year, today.month)[1]
    line = html.split('id="dashFeeLine"')[1].split('</div>')[0]
    assert _de_money(round(11.99 / dim, 2)) in line and 'Grundgebühren' in line
    assert 'Netto' in html                                   # the THG line is still there


def test_dashboard_without_fee_has_no_fee_line(client, fees):
    today = date.today()
    _charge(today - timedelta(days=3))
    html = _open_dashboard(client)
    assert 'id="dashFeeLine"' not in html


@pytest.mark.parametrize('lang', ['de', 'en', 'fr', 'es', 'it', 'nl'])
def test_settings_shows_what_has_been_counted(client, fees, lang):
    import re
    from calendar import monthrange
    from models.database import AppConfig
    AppConfig.set('app_language', lang)
    today = date.today()
    fees.add(OP, today.isoformat(), 11.99)
    html = client.get('/settings').get_data(as_text=True)
    card = html.split('id="sec-fees"')[1].split('id="sec-syncaudit"')[0]
    dim = monthrange(today.year, today.month)[1]
    month = card.split('fee-fig-month">')[1].split('</span>')[0]
    since = card.split('fee-fig-since">')[1].split('</span>')[0]
    cents = f'{round(11.99 / dim, 2):.2f}'
    assert (cents.replace('.', ',') if lang != 'en' else cents) in month
    assert re.search(rf'\b1\b.*\b{dim}\b', month)
    assert (cents.replace('.', ',') if lang != 'en' else cents) in since
    assert not re.search(r'fee\.fig_', card)
    # the monthly amount goes through the app's money formatter like every other figure
    nb = '\u00a0'
    expect = {'de': '11,99' + nb + '\u20ac/Monat', 'en': '\u20ac11.99/month', 'fr': '11,99' + nb + '\u20ac/mois',
              'es': '11,99' + nb + '\u20ac/mes', 'it': '11,99' + nb + '\u20ac/mese',
              'nl': '\u20ac' + nb + '11,99/maand'}[lang]
    assert expect in card
    assert '11.99 ' not in card or lang == 'en'


def test_report_extras_tile_contains_the_base_fee(client, fees):
    from services.report_range import build_report
    first = date.today().replace(day=1)
    last = _month_end(first)
    _charge(first)
    s0 = build_report(first, last)['summary']
    assert s0['total_extras_eur'] == 0
    fees.add(OP, first.isoformat(), 12.00)
    fees.add(OP2, date.today().isoformat(), 6.00)
    s = build_report(first, last)['summary']
    fee = round(fees.total(first, last), 2)
    assert fee > 0 and s['total_fees_eur'] == fee
    assert s['total_extras_eur'] == fee                     # the tile adds up with its sub-line
    assert s['total_cost'] == round(10.0 + fee, 2)
    assert s['avg_eur_per_kwh'] == round((10.0 + fee) / 20, 4)
