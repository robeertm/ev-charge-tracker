# -*- coding: utf-8 -*-
"""Every charge gets a price: from the tariff, else an estimate that says so.
All places, operators and figures in here are invented."""
import os
import sys
import tempfile
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DAY = date.today() - timedelta(days=20)
HERE, THERE, ELSEWHERE = (40.0, -30.0), (40.1, -30.0), (40.2, -30.0)    # open sea


@pytest.fixture
def app(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-pest-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'estimate-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        from models.database import AppConfig
        AppConfig.set('currency', 'EUR')
        AppConfig.set('home_country', 'DE')
        yield a


def add(kind='AC', at=None, eur=None, kwh=10.0, op=None, day=None, **kw):
    from models.database import Charge, Vehicle, db
    v = Vehicle.query.order_by(Vehicle.id.asc()).first()
    c = Charge(vehicle_id=v.id, date=day or DAY, charge_type=kind, kwh_loaded=kwh, eur_per_kwh=eur,
               operator=op, location_lat=at and at[0], location_lon=at and at[1], **kw)
    c.calculate_fields(60.0, 0.9)
    db.session.add(c)
    db.session.commit()
    return c


def tariff(name='Alpha', price=0.40, kind='any', scope='own', **kw):
    from models.database import Tariff, TariffPrice, db
    t = Tariff.query.filter_by(name=name).first()
    if t is None:
        t = Tariff(name=name, issuer=name, currency='EUR')
        db.session.add(t)
        db.session.flush()
    db.session.add(TariffPrice(tariff_id=t.id, scope=scope, kind=kind, per_kwh=price,
                               valid_from=date(2020, 1, 1), **kw))
    db.session.commit()
    return t


def run(**kw):
    from services import price_estimate
    return price_estimate.refresh(lambda v: 60.0, lambda v: 0.9, **kw)


def basis(c):
    from services import price_estimate
    return price_estimate.basis_of(c)


def usual(use, cur='EUR', cc='DE', day=None):
    from services import charge_prices
    return charge_prices.usual_in(cur, cc, use, day or DAY)[0]


@pytest.fixture
def station(monkeypatch):
    """The local station data, as a list of (place, station)."""
    from services import station_data
    book = {}

    def lookup(lat, lon, kind=None, **kw):
        return book.get((round(lat, 2), round(lon, 2)))
    monkeypatch.setattr(station_data, 'lookup', lookup)
    monkeypatch.setattr(station_data, 'none_nearby',
                        lambda lat, lon, metres=120.0: (round(lat, 2), round(lon, 2)) not in book)

    def put(at, operator, **kw):
        book[at] = dict({'operator': operator, 'name': None, 'distance_m': 5.0, 'power_kw': None,
                         'station_kind': None, 'price': None, 'confidence': 'sure',
                         'candidates': []}, **kw)
    return put


# ── nothing entered at all ────────────────────────────────────────────
def test_empty_install_knows_a_price_for_ac_and_dc(app):
    ac, dc = add('AC'), add('DC')
    assert run() == 2
    assert ac.eur_per_kwh == usual('home') and ac.total_cost == round(10 * usual('home'), 2)
    assert dc.eur_per_kwh == usual('dc') > ac.eur_per_kwh > 0.2
    for c in (ac, dc):
        assert c.cost_estimated and c.price_source == 'estimate' and c.price_quality == 'rough'
        assert basis(c)['country'] == 'DE'
    assert run() == 0                       # a second pass changes nothing


@pytest.mark.parametrize('cur,lo,hi', [('EUR', 0.2, 1), ('CHF', 0.2, 1), ('NOK', 0.8, 8),
                                       ('GBP', 0.2, 1), ('USD', 0.1, 0.8), ('JPY', 15, 90),
                                       ('PLN', 0.8, 4), ('HUF', 30, 300)])
def test_without_a_country_the_currency_says_where(app, cur, lo, hi):
    from models.database import AppConfig
    AppConfig.set('home_country', '')
    AppConfig.set('currency', cur)
    c = add('DC')
    run()
    assert lo <= c.eur_per_kwh <= hi and c.total_cost == pytest.approx(10 * c.eur_per_kwh, abs=.01)


def test_the_browser_country_decides_inside_the_euro(app):
    from services import charge_prices as p
    assert p.country_hint('EUR', 'auto', 'AT') == 'AT'
    assert p.country_hint('EUR', 'auto', 'US') == 'EU'       # an English browser is not America
    assert p.country_hint('EUR', 'fr') == 'FR' and p.country_hint('CHF') == 'CH'


def test_state_of_charge_alone_gives_the_cost(app):
    c = add('DC', kwh=None, soc_from=20, soc_to=80, odometer=1000)
    run()
    assert c.kwh_loaded is None and basis(c)['kwh'] == 36.0
    assert c.total_cost == round(36.0 * usual('dc'), 2)
    ac = add('AC', kwh=None, soc_from=20, soc_to=80)
    run()
    assert basis(ac)['kwh'] == 40.0          # the wall delivers more than arrives


def test_every_country_has_all_four_prices(app):
    from services import charge_prices as p
    for cc in p.countries() + ['XX', None]:
        for use in p.USES:
            for y in (2019, 2026):
                eur, _ = p.usual_in('EUR', cc, use, date(y, 7, 1))
                assert eur and 0.02 < eur < 1.5, (cc, use, y, eur)


# ── the order of the sources ──────────────────────────────────────────
def test_named_place_with_a_price(app, station):
    from services import charge_places
    c, other = add(at=HERE), add(at=THERE)
    charge_places.save('work', *HERE, name='Office', eur=0.32, estimated=True)
    run()
    assert c.eur_per_kwh == 0.32 and c.total_cost == 3.2 and c.price_quality == 'likely'
    assert basis(c) == {'code': 'place_assumed', 'place': 'Office'}
    assert other.eur_per_kwh != 0.32
    charge_places.save('work', None, None, eur=0.25)
    run()
    assert c.eur_per_kwh == 0.25 and c.price_quality == 'sure' and c.cost_estimated


def test_home_and_work_without_a_price(app, station):
    from services import charge_places
    charge_places.save('home', *HERE)
    charge_places.save('work', *THERE)
    h, w = add(at=HERE), add(at=THERE)
    run()
    assert (h.eur_per_kwh, w.eur_per_kwh) == (usual('home'), usual('work'))
    assert h.price_quality == w.price_quality == 'likely'


def test_last_price_at_the_same_spot(app, station):
    add(at=HERE, eur=0.31, day=DAY - timedelta(days=9))
    add(at=HERE, eur=0.99, day=DAY - timedelta(days=90))
    add(at=HERE, eur=0.77, day=DAY + timedelta(days=1))      # paid later: another tariff, maybe
    c = add(at=HERE)
    dc = add('DC', at=HERE)
    run()
    assert c.eur_per_kwh == 0.31 and basis(c)['code'] == 'same_place'
    assert dc.eur_per_kwh == usual('dc')         # an AC price says nothing about DC


def test_public_station_tariff_operator_country(app, station):
    station(HERE, 'Alpha GmbH & Co. KG')
    station(THERE, 'Beta')
    station(ELSEWHERE, 'Gamma')
    tariff('Alpha', 0.44, 'dc')
    add('DC', at=(41.0, -30.0), eur=0.61, op='Beta', day=DAY - timedelta(days=5))
    a, b, g = add('DC', at=HERE), add('DC', at=THERE), add('DC', at=ELSEWHERE)
    run()
    assert (a.eur_per_kwh, a.price_quality) == (0.44, 'sure') and basis(a)['code'] == 'tariff'
    assert (b.eur_per_kwh, b.price_quality) == (0.61, 'likely') and basis(b)['code'] == 'operator'
    assert (g.eur_per_kwh, g.price_quality) == (usual('dc'), 'rough')
    assert basis(g)['operator'] == 'Gamma'


def test_roaming_card_only_when_it_is_the_only_one(app, station):
    station(HERE, 'Gamma')
    tariff('Alpha', 0.66, scope='roaming')
    c = add('DC', at=HERE)
    run()
    assert c.eur_per_kwh == 0.66 and basis(c)['card'] == 'Alpha'
    tariff('Beta', 0.55, scope='roaming')
    run()
    assert c.eur_per_kwh == usual('dc')


def test_published_price_of_the_station(app, station):
    station(HERE, 'Gamma', price={'per_kwh': 0.47, 'currency': 'EUR'})
    c = add('AC', at=HERE)
    run()
    assert c.eur_per_kwh == 0.47 and basis(c)['code'] == 'station'


def test_unknown_place_uses_own_usual_price(app):
    for i, eur in enumerate((0.50, 0.55, 0.90)):
        add('DC', at=(45.0 + i, -30.0), eur=eur)
    c = add('DC')
    run()
    assert c.eur_per_kwh == 0.55 and c.price_quality == 'likely'


def test_solar_power_uses_the_setting(app):
    from models.database import AppConfig
    AppConfig.set('pv_price_eur_per_kwh', '0.08')
    c = add('PV')
    run()
    assert c.eur_per_kwh == 0.08 and c.price_quality == 'sure'


def test_solar_power_without_a_setting_says_so(app):
    c = add('PV')
    run()
    assert (c.eur_per_kwh, c.price_quality, basis(c)['code']) == (0.0, 'rough', 'pv_free')


def test_the_first_browser_corrects_what_was_estimated_before_it(app):
    from models.database import AppConfig, Charge, db
    AppConfig.set('home_country', '')
    cid = add('DC').id
    run()
    assert basis(db.session.get(Charge, cid))['country'] != 'AT'
    app.test_client().get('/history', headers={'Accept-Language': 'de-AT,de'})
    db.session.expire_all()
    c = db.session.get(Charge, cid)
    assert basis(c)['country'] == 'AT' and c.eur_per_kwh == usual('dc', cc='AT')


# ── never over something known ────────────────────────────────────────
def test_known_prices_stay(app):
    from services import price_estimate as pe
    typed = add(eur=0.20)
    free = add(eur=0.0)
    total = add()
    total.total_cost = 7.77
    from models.database import db
    db.session.commit()
    guess = add()
    run()
    assert (typed.total_cost, free.total_cost, total.total_cost) == (2.0, 0.0, 7.77)
    assert not (typed.cost_estimated or free.cost_estimated or total.cost_estimated)
    assert pe.estimated_sum([typed, free, total, guess]) == guess.total_cost


def test_whoever_sets_a_price_ends_the_estimate(app):
    from models.database import db
    c = add()
    run()
    c.eur_per_kwh = 0.29
    c.calculate_fields(60.0, 0.9)
    db.session.commit()
    assert (c.cost_estimated, c.price_source, c.price_basis_json) == (False, None, None)
    assert run() == 0 and c.total_cost == 2.9


def test_an_estimate_is_never_the_basis_of_another(app, station):
    from services import operator_detect
    c = add('AC', at=HERE, op='Gamma')
    run()
    assert c.cost_estimated
    r = operator_detect.from_own_charges(*HERE, None, 'AC')
    assert r['operator'] == 'Gamma' and r['price'] is None


def test_switch_off_removes_every_estimate(app):
    from models.database import AppConfig
    c = add()
    run()
    AppConfig.set('price_estimates', '0')
    run()
    assert c.eur_per_kwh is None and c.total_cost is None and not c.cost_estimated
    AppConfig.set('price_estimates', '1')
    run()
    assert c.cost_estimated and c.total_cost


def test_estimate_follows_the_tariff(app, station):
    station(HERE, 'Alpha')
    c = add('DC', at=HERE)
    run()
    assert c.price_quality == 'rough'
    tariff('Alpha', 0.41)
    run()
    assert c.eur_per_kwh == 0.41 and c.price_quality == 'sure'


# ── confirming, for one and for all ───────────────────────────────────
def test_confirm_for_the_place_and_take_it_back(app, station):
    cl = app.test_client()
    rows = [add(at=HERE, needs_review=(i == 0), review_reason='price_unknown') for i in range(4)]
    far = add(at=THERE)
    kept = add(at=HERE, eur=0.10)
    run()
    before = [(c.eur_per_kwh, c.total_cost) for c in rows]
    info = cl.get(f'/api/charges/{rows[0].id}/price').get_json()
    assert info['others'] == 3 and info['others_kwh'] == 30.0 and info['estimated']
    r = cl.post(f'/api/charges/{rows[0].id}/price',
                json={'eur': '0,28', 'place': 'home', 'all': True}).get_json()
    assert r['set'] == 4
    assert [c.total_cost for c in rows] == [2.8] * 4 and not any(c.cost_estimated for c in rows)
    assert rows[0].needs_review is False and kept.eur_per_kwh == 0.10
    assert far.eur_per_kwh != 0.28 and far.cost_estimated
    from services import charge_places
    assert charge_places.price_at(*HERE)['eur'] == 0.28
    # a fifth one there: filled as confirmed for the place, still marked until seen
    late = add(at=HERE)
    run()
    assert late.eur_per_kwh == 0.28 and late.price_quality == 'sure'
    assert cl.post('/api/price-estimates/undo').get_json()['restored'] == 4
    from services import price_estimate
    charge_places.forget_price('home')
    run()
    assert all(c.cost_estimated for c in rows) and rows[0].needs_review
    assert [c.eur_per_kwh for c in rows] == [before[0][0]] * 4
    assert price_estimate.last_step() is None


def test_naming_a_place_never_moves_home(app, station):
    from services import charge_places
    charge_places.save('home', *HERE)
    c = add(at=THERE)
    cl = app.test_client()
    assert cl.get(f'/api/charges/{c.id}/price').get_json()['kinds'] == ['work', 'favorite']
    assert cl.post(f'/api/charges/{c.id}/price',
                   json={'eur': 0.3, 'place': 'home'}).status_code == 409
    assert charge_places.place_at(None, None, 'home')['lat'] == HERE[0]


def test_bad_price_is_refused(app):
    c = add()
    cl = app.test_client()
    for bad in ('', 'x', -1, 'nan', None):
        assert cl.post(f'/api/charges/{c.id}/price', json={'eur': bad}).status_code == 400


def test_edit_without_touching_the_price_keeps_the_estimate(app):
    c = add()
    run()
    cl = app.test_client()
    form = {'date': c.date.isoformat(), 'charge_type': 'AC', 'kwh_loaded': '20', 'eur_per_kwh': ''}
    cl.post(f'/edit/{c.id}', data=form)
    assert c.cost_estimated and c.total_cost == round(20 * usual('home'), 2)
    cl.post(f'/edit/{c.id}', data=dict(form, eur_per_kwh='0.21'))
    assert not c.cost_estimated and c.price_source == 'manual' and c.total_cost == 4.2


def test_a_new_entry_is_priced_at_once(app):
    from models.database import Charge
    app.test_client().post('/input', data={'date': DAY.isoformat(), 'charge_type': 'DC',
                                           'kwh_loaded': '30'})
    c = Charge.query.one()
    assert c.cost_estimated and c.total_cost == round(30 * usual('dc'), 2)


# ── time of day, several stations ─────────────────────────────────────
def test_price_by_time_of_day(app):
    from services import tariff_pricing as tp
    tariff('Alpha', 0.50)
    tariff('Alpha', 0.20, time_from=22 * 60, time_to=6 * 60)
    for hour, want in ((23, .20), (3, .20), (6, .50), (12, .50), (None, .50)):
        c = add('AC', op='Alpha', charge_hour=hour, needs_review=True)
        assert tp.price_charge(c)['per_kwh'] == want, hour


def _st(op, metres, kind=None, kw=None):
    return {'lat': 40.0 + metres / 111195.0, 'lon': -30.0, 'operator': op, 'name': None,
            'power_kw': kw, 'kind': kind, 'capacity': None}


def test_which_station_it_was(app):
    from services.station_data.base import best_match
    pts = [_st('Alpha', 10, 'AC', 22), _st('Beta', 25, 'DC', 150), _st('Gamma', 30, 'DC', 300)]
    r = best_match(pts, 40.0, -30.0, 'DC')
    assert r['operator'] == 'Beta' and r['confidence'] == 'guess'
    assert [c['operator'] for c in r['candidates']] == ['Beta', 'Gamma']
    assert best_match(pts, 40.0, -30.0, 'DC', power_kw=220)['operator'] == 'Gamma'
    r = best_match(pts, 40.0, -30.0, 'DC', used=lambda op: op == 'Gamma')
    assert r['operator'] == 'Gamma' and r['confidence'] == 'sure'
    r = best_match([_st('Beta', 120, 'DC', 150)], 40.0, -30.0, 'DC')
    assert r['confidence'] == 'guess'
    assert best_match([_st('Beta', 120, 'DC', 150)], 40.0, -30.0, 'AC') is None


@pytest.mark.parametrize('text,want', [
    ('0.49 EUR/kWh', (0.49, 'EUR')), ('0,45€ / kWh', (0.45, 'EUR')), ('0.35 GBP/kWh', (0.35, 'GBP')),
    ('0,25 €/kWh AC; 0,45 €/kWh DC', None), ('gratuit', None), ('5 EUR', None), ('', None)])
def test_published_price_text(app, text, want):
    from services.station_data.base import parse_price
    r = parse_price(text)
    assert (r and (r['per_kwh'], r['currency'])) == want


def test_operator_names(app):
    from services import operator_match as om
    assert om.same('Alpha mobility+', 'Alpha mobility+ AG und Co.KG')
    assert not om.same('Alpha mobility+', 'Alphabet')
    assert om.match('Stadtwerke', 'Stadtwerke Musterstadt') != 'same'


def test_suggested_place(app, station):
    from services import charge_places
    monday = DAY - timedelta(days=DAY.weekday())
    for i in range(5):
        add(at=HERE, day=monday - timedelta(days=7 * i), charge_hour=8, charge_start_min=0,
            charge_end_hour=15, charge_end_min=0)
    station(THERE, 'Beta')
    for i in range(6):
        add(at=THERE, charge_hour=20, charge_end_hour=23)
    s = charge_places.suggestions()
    assert [(x['kind'], x['n']) for x in s] == [('work', 5)]
    charge_places.save('work', *HERE)
    assert charge_places.suggestions() == []


def test_export_leaves_an_estimate_out(app):
    from services import charge_sheet
    c, k = add(), add(eur=0.5)
    run()
    rows = charge_sheet.export_rows([c, k])
    i = rows[0].index('eur_per_kwh')
    assert rows[1][i] is None and rows[2][i] == 0.5


# ── an installation that is told to wait ──────────────────────────────
def snapshot():
    """Every column of every charge, as stored."""
    from models.database import db
    from sqlalchemy import text
    return [tuple(r) for r in db.session.execute(text('SELECT * FROM charges ORDER BY id'))]


def test_waiting_shows_the_prices_and_writes_nothing(app, station, monkeypatch):
    from models.database import AppConfig
    from services import price_estimate as P
    station(HERE, 'Alpha')
    monkeypatch.setenv('EV_PRICE_ESTIMATES', 'wait')
    rows = [add('AC'), add('DC', at=HERE), add('AC', eur=0.25)]
    before = snapshot()
    assert P.mode() == 'wait' and not P.enabled()
    assert run() == 0 and P.daily(lambda v: 60.0, lambda v: 0.9) == 0
    shown = P.summary(P.preview(lambda v: 60.0, lambda v: 0.9))
    with app.test_client() as web:
        page = web.get('/pricing?tab=places').get_data(as_text=True)
        from services.i18n import t
        assert t('pest.fill_in') in page and t('pest.waits').split('.')[0] in page
        assert snapshot() == before                     # neither the start nor the page wrote
        assert web.post('/api/price-estimates', json={'on': True}).status_code == 200
    from models.database import Charge, db
    db.session.expire_all()
    rows = [db.session.get(Charge, i) for i in range(before[0][0], before[0][0] + 3)]
    assert [c.cost_estimated for c in rows] == [True, True, False] and rows[2].eur_per_kwh == 0.25
    # exactly what was shown is what is filled in, and the choice outlives the environment
    assert P.summary()['groups'] == shown['groups'] and P.summary()['eur'] == shown['eur'] > 0
    assert AppConfig.get(P.SWITCH) == '1' and P.mode() == 'on'


def test_the_environment_can_switch_the_estimates_off(app, monkeypatch):
    from services import price_estimate as P
    assert P.mode() == 'on'
    monkeypatch.setenv('EV_PRICE_ESTIMATES', 'off')
    c = add()
    assert P.mode() == 'off' and run() == 0 and c.total_cost is None


# ── the books of the battery are kept until something they rest on changes ──
def test_no_table_an_estimate_reads_counts_as_unrelated(app, monkeypatch):
    import re
    from sqlalchemy import event
    from models.database import AppConfig, db
    from services import kept, price_estimate, station_data, typical_values
    AppConfig.set('currency', 'NOK')            # another currency than the country: needs a rate
    AppConfig.set('home_country', '')
    AppConfig.set('home_lat', '40.0')
    AppConfig.set('home_lon', '-30.0')
    tariff()
    add('DC', at=HERE), add('AC', at=THERE), add('AC', eur=0.3, at=ELSEWHERE, op='Alpha'), add('DC', op='Beta')
    seen = set()

    def note(conn, cursor, sql, *_a):
        seen.update(x.lower() for x in re.findall(r'\b(?:FROM|JOIN)\s+"?(\w+)', sql, re.I))
    event.listen(db.engine, 'before_cursor_execute', note)
    try:
        run()
        typical_values.electricity('DC', 'DE', 'NOK')
        typical_values.country()
        station_data.none_nearby(*HERE)
    finally:
        event.remove(db.engine, 'before_cursor_execute', note)
    assert {'charges', 'app_config', 'tariffs', 'station_cache', 'fx_rates', 'geocode_cache'} <= seen
    assert not seen & kept.UNRELATED


def test_the_kept_cost_of_driving_follows_a_confirmed_price(app):
    """The estimate sits in the kept books; the real price replaces it on the next page."""
    from datetime import datetime
    from models.database import Vehicle, VehicleSync, db
    from services import drive_cost, kept, price_estimate
    kept._state()                               # the engine of this app is watched from here on
    vid = Vehicle.query.first().id
    start = datetime.combine(DAY, datetime.min.time())
    for h, soc, odo in ((1, 40, 1000), (9, 60, 1000), (30, 30, 1100)):
        db.session.add(VehicleSync(vehicle_id=vid, timestamp=start + timedelta(hours=h), soc_percent=soc,
                                   odometer_km=odo))
    c = add(day=DAY, kwh=13.5, charge_hour=4, soc_from=40, soc_to=60)
    run()

    def page():
        from flask import g
        with app.test_request_context('/'):
            g.__dict__.clear()                  # the test's app context outlives the page
            kept.begin()
            w = drive_cost.window(DAY, date.today(), vid)
            return w['paid'], w['valued'], drive_cost.check_sum(w)
    one = page()
    assert one == page() and one[0] == 0 and one[1] == pytest.approx(c.total_cost)
    price_estimate.confirm(c, 0.90)
    two = page()
    assert two[0] == pytest.approx(13.5 * 0.90) and two[1] == 0
    assert abs(one[2]) < 1e-6 and abs(two[2]) < 1e-6


def test_a_charge_without_kwh_does_not_spoil_the_average_price(app):
    """Its cost comes from the state of charge, so the average divides by that energy too."""
    from services import highlights_service, pricing_web, stats_service
    from services.report_range import build_report
    day = date.today().replace(day=1)
    add('DC', kwh=30.0, day=day, at=HERE)
    add('DC', kwh=None, soc_from=20, soc_to=80, day=day, at=HERE)
    run()
    dc = usual('dc', day=day)
    vid = 1
    assert stats_service.get_summary_stats(vid)['avg_eur_per_kwh'] == pytest.approx(dc, abs=0.006)
    month = next(m for m in stats_service.get_monthly_stats(vid) if m['count'])
    assert month['cost_per_kwh'] == pytest.approx(dc, abs=0.006) and month['priced_kwh'] == 66.0
    assert month['kwh'] == 30.0                 # the entry itself keeps its empty field
    assert stats_service.get_ac_dc_stats(vid)['DC']['avg_eur_per_kwh'] == pytest.approx(dc, abs=0.006)
    assert build_report(day, day, vehicle_id=vid)['summary']['avg_eur_per_kwh'] == pytest.approx(dc, abs=0.006)
    over = pricing_web.month_overview(day.year, day.month, vid, day)
    assert over['eff'] == pytest.approx(dc, abs=0.006) and over['rows'][0]['eff'] == pytest.approx(dc, abs=0.006)
    assert highlights_service.get_charging_stations(vehicle_id=vid)[0]['avg_eur_per_kwh'] == pytest.approx(dc, abs=0.006)


def test_trips_standing_and_sums_follow_an_estimate_and_its_confirmation(app):
    """One price in all books: driving log, standing, report, month and year.
    Estimated it is marked everywhere, confirmed the mark is gone."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures'))
    from trip_cost_seed import seed
    from flask import g
    from models.database import Charge, db
    from services import drive_cost, kept, price_estimate, standing, stats_service, trip_cost
    from services.report_range import build_report
    from services.trips_service import get_trips
    kept._state()
    vid = seed()[0]
    c = Charge.query.filter_by(vehicle_id=vid).one()
    c.eur_per_kwh = c.total_cost = None
    db.session.commit()
    run()
    assert c.cost_estimated and c.total_cost > 0

    def books():
        with app.test_request_context('/'):
            g.__dict__.clear()
            kept.begin()
            trips = get_trips(vehicle_id=vid)
            days = trip_cost.for_trips(trips, vid)
            for iso, x in days.items():
                d = date.fromisoformat(iso)
                assert x['eur'] == build_report(d, d, vehicle_id=vid)['summary']['drive']['total_eur'] > 0
                assert round(sum(p['eur'] for p in x['parts']), 2) == x['eur']
            led = drive_cost.ledger(vid)
            home = build_report(c.date, c.date, vehicle_id=vid)['highlights']['biggest_charge']
            return {'trips': sum(t['use']['eur'] for t in trips), 'stand': standing.card(vid),
                    'guess': sum(x.cost_est for x in led.days.values()),
                    'month': next(m for m in stats_service.get_monthly_stats(vid) if m['count']),
                    'kind': stats_service.get_ac_dc_stats(vid)['AC'],
                    'year': next(y for y in stats_service.get_yearly_stats(vid) if y['count']), 'big': home}
    one = books()
    assert one['trips'] > 0 and one['guess'] > 0 and one['stand']['money_est'] is True
    assert one['month']['estimated'] and one['year']['estimated'] and one['big']['estimated'] and one['kind']['estimated']
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['vehicle_filter'], sess['cw_shown'] = vid, True
    assert 'id="dashEstimated"' in client.get('/').get_data(as_text=True)
    last = client.get('/history').get_data(as_text=True).split('id="ovLast"')[1].split('</a>')[0]
    assert '· ≈ ' in last

    was = c.total_cost
    price_estimate.confirm(c, round(2 * c.eur_per_kwh, 4))
    two = books()
    f = c.total_cost / was
    assert f == pytest.approx(2, abs=0.01)
    assert two['trips'] == pytest.approx(f * one['trips'], abs=0.1)
    assert two['stand']['all']['eur'] == pytest.approx(f * one['stand']['all']['eur'], abs=0.03)
    assert two['guess'] == 0 and two['stand']['money_est'] is False
    assert not (two['month']['estimated'] or two['year']['estimated'] or two['big']['estimated'] or two['kind']['estimated'])
    assert 'id="dashEstimated"' not in client.get('/').get_data(as_text=True)
