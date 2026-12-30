# -*- coding: utf-8 -*-
"""The user's own price at home and the estimated price of a charge there:
which day, which place, what stays as it is, and one sum in every book.
All places, contracts and figures in here are invented."""
import json
import os
import sqlite3
import sys
import tempfile
from datetime import date, datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

HERE, SECOND, THIRD = (40.0, -30.0), (40.1, -30.0), (40.2, -30.0)      # open sea
JUNE, JULY, BEFORE = date(2025, 6, 30), date(2025, 7, 1), date(2024, 12, 31)
HOME = 'Zuhause / privat'
UNKNOWN = {'de': 'Ort unbekannt, dein Preis zu Hause', 'en': 'place unknown, your price at home',
           'fr': 'lieu inconnu, ton prix à la maison', 'es': 'lugar desconocido, tu precio en casa',
           'it': 'luogo sconosciuto, il tuo prezzo a casa', 'nl': 'plek onbekend, jouw prijs thuis'}
REASON = {'de': 'dein Preis zu Hause', 'en': 'your price at home', 'fr': 'ton prix à la maison',
          'es': 'tu precio en casa', 'it': 'il tuo prezzo a casa', 'nl': 'jouw prijs thuis'}


@pytest.fixture
def app(fresh_app_modules, monkeypatch):
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=tempfile.mkdtemp(prefix='evct-home-'),
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'home-price-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        from models.database import AppConfig
        from services import charge_places, i18n, station_data
        monkeypatch.setattr(station_data, 'lookup', lambda *a, **k: None)
        monkeypatch.setattr(station_data, 'none_nearby', lambda *a, **k: True)
        AppConfig.set('currency', 'EUR')
        AppConfig.set('home_country', 'DE')
        i18n.set_language('de')
        charge_places.save('home', *HERE)
        yield a


def add(day=JULY, kind='AC', at=HERE, eur=None, kwh=10.0, op=None, **kw):
    from models.database import Charge, Vehicle, db
    c = Charge(vehicle_id=Vehicle.query.order_by(Vehicle.id.asc()).first().id, date=day, charge_type=kind,
               kwh_loaded=kwh, eur_per_kwh=eur, operator=op, location_lat=at and at[0], location_lon=at and at[1], **kw)
    c.calculate_fields(60.0, 0.9)
    db.session.add(c)
    db.session.commit()
    return c


def contract(name=HOME, *periods, scope='own', archived=False, currency='EUR', **kw):
    """periods: (price, from, to)"""
    from models.database import Tariff, TariffPrice, db
    t = Tariff(name=name, issuer=name, currency=currency, archived=archived)
    db.session.add(t)
    db.session.flush()
    for eur, a, b in periods:
        db.session.add(TariffPrice(tariff_id=t.id, scope=scope, kind='any', per_kwh=eur, valid_from=a, valid_to=b, **kw))
    db.session.commit()
    return t


def two_periods():
    return contract(HOME, (0.30, date(2025, 1, 1), JUNE), (0.36, JULY, None))


def flat(eur):
    """The provider list of the settings: a price without a date (None: taken off the list)."""
    from models.database import AppConfig
    from services import tariff_store
    prices = {HOME: eur} if eur else {}
    AppConfig.set('operator_prices', json.dumps(prices))
    tariff_store.sync_flat_prices(prices)


def run():
    from services import price_estimate
    return price_estimate.refresh(lambda v: 60.0, lambda v: 0.9)


def basis(c):
    from services import price_estimate
    return price_estimate.basis_of(c)


def usual(day=JULY, use='home'):
    from services import charge_prices
    return charge_prices.usual_in('EUR', 'DE', use, day)[0]


def no_home():
    from models.database import AppConfig
    from services import charge_places
    AppConfig.set('home_lat', '')
    AppConfig.set('home_lon', '')
    assert charge_places.places() == []


def is_usual(c):
    return basis(c)['code'] == 'home' and basis(c)['country'] == 'DE' and c.eur_per_kwh == usual(c.date)


# ── which day ─────────────────────────────────────────────────────────
def test_a_change_in_the_middle_of_the_year(app):
    last, first, early = add(JUNE), add(JULY), add(BEFORE)
    two_periods()
    assert run() == 3
    assert (last.eur_per_kwh, last.total_cost) == (0.30, 3.00) and (first.eur_per_kwh, first.total_cost) == (0.36, 3.60)
    assert basis(last)['since'] == '2025-01-01' and basis(first)['since'] == '2025-07-01'
    for c in (last, first):
        assert basis(c)['code'] == 'home_own' and c.price_quality == 'sure'
        assert c.cost_estimated and c.price_source == 'estimate'        # still an estimate
    assert is_usual(early)                      # before the first period nobody said anything
    assert run() == 0


def test_a_price_without_a_date_counts_for_every_day(app):
    flat(0.31)
    a, b = add(BEFORE), add(JULY)
    run()
    assert [(c.eur_per_kwh, c.price_quality, basis(c)['code']) for c in (a, b)] == [(0.31, 'likely', 'home_own')] * 2


def test_the_reason_in_every_language(app):
    from services import i18n, price_estimate
    flat(0.31)
    c = add()
    run()
    for lang, text in REASON.items():
        i18n.set_language(lang)
        assert price_estimate.reason(c) == text
    i18n.set_language('de')


def test_entered_on_the_start_page_it_reaches_the_charge_at_once(app):
    from models.database import Charge, db
    cid = add().id
    run()
    assert is_usual(db.session.get(Charge, cid))
    app.test_client().post('/start/price', data={'price': '0,31', 'country': 'DE'}, headers={'Accept-Language': 'de-DE'})
    db.session.expire_all()
    c = db.session.get(Charge, cid)
    assert (c.eur_per_kwh, c.total_cost, basis(c)['code']) == (0.31, 3.1, 'home_own')


def test_with_the_periods_switched_off_the_plain_price_counts(app):
    from models.database import AppConfig
    from services import operator_tariffs
    two_periods()
    c = add()
    AppConfig.set('operator_prices', json.dumps({HOME: 0.31}))
    run()
    assert c.eur_per_kwh == 0.36
    operator_tariffs.set_enabled(False)
    run()
    assert c.eur_per_kwh == 0.31


def test_a_night_price_needs_the_time_of_the_charge(app):
    contract(HOME, (0.22, date(2025, 1, 1), None), time_from=22 * 60, time_to=6 * 60)
    night, day, unknown = add(charge_hour=23), add(charge_hour=12), add()
    run()
    assert night.eur_per_kwh == 0.22 and is_usual(day) and is_usual(unknown)


# ── which place ───────────────────────────────────────────────────────
def test_home_without_a_price_keeps_the_usual_one(app):
    c = add()
    run()
    assert is_usual(c) and c.price_quality == 'likely'


def test_two_homes_have_two_prices(app):
    from services import charge_places
    flat(0.31)
    charge_places.save('favorite', *SECOND, name='Lake', eur=0.27)
    charge_places.save('favorite', *THIRD, name='Hut')
    one, two, three = add(), add(at=SECOND), add(at=THIRD)
    said_two, said_three = add(at=SECOND, op=HOME), add(at=THIRD, op=HOME)     # called "home" in the entry
    nowhere = add(at=None, op=HOME)
    run()
    assert one.eur_per_kwh == nowhere.eur_per_kwh == 0.31
    assert two.eur_per_kwh == said_two.eur_per_kwh == 0.27 and basis(said_two) == {'code': 'place', 'place': 'Lake'}
    assert three.eur_per_kwh == said_three.eur_per_kwh == usual()              # another meter: not 0.31
    assert basis(three)['code'] == 'house' and basis(said_three)['code'] == 'home'


def test_an_unknown_place_or_work_is_not_home(app):
    from services import charge_places
    flat(0.31)
    charge_places.save('work', *SECOND)
    away, work, nowhere = add(at=THIRD), add(at=SECOND), add(at=None)
    run()
    assert basis(away)['code'] == basis(nowhere)['code'] == 'house' and basis(work)['code'] == 'work'
    assert away.eur_per_kwh == nowhere.eur_per_kwh == usual() and work.eur_per_kwh == usual(use='work')


def test_an_unknown_place_counts_as_home_until_a_home_is_set(app):
    from models.database import AppConfig
    from services import charge_places, i18n, price_estimate
    no_home()
    june, july, spot, dc = add(JUNE, at=None), add(at=None), add(at=HERE), add(at=None, kind='DC')
    pv = add(at=None, kind='PV')
    run()
    country = [(c.eur_per_kwh, c.price_quality, c.price_basis_json) for c in (june, july, spot, dc, pv)]
    assert [basis(c)['code'] for c in (june, july, spot, dc, pv)] == ['house', 'house', 'house', 'public', 'pv_free']
    two_periods()
    run()
    assert [(c.eur_per_kwh, c.total_cost) for c in (june, july, spot)] == [(0.30, 3.0), (0.36, 3.6), (0.36, 3.6)]
    for c in (june, july, spot):
        assert basis(c)['code'] == 'home_guess' and c.price_quality == 'rough' and c.cost_estimated
    assert [(c.eur_per_kwh, c.price_quality, c.price_basis_json) for c in (dc, pv)] == country[3:]
    assert [r['id'] for r in json.loads(AppConfig.get(price_estimate.SWITCHED))['rows']] == [june.id, july.id, spot.id]
    for lang, text in UNKNOWN.items():
        i18n.set_language(lang)
        assert price_estimate.reason(july) == text
    i18n.set_language('de')
    charge_places.save('home', *HERE)           # from here on only what happened there is at home
    run()
    assert [(c.eur_per_kwh, c.price_quality, c.price_basis_json) for c in (june, july)] == country[:2]
    assert (spot.eur_per_kwh, basis(spot)['code'], spot.price_quality) == (0.36, 'home_own', 'sure')
    assert run() == 0


def test_a_known_place_or_a_charger_nearby_is_not_home(app, monkeypatch):
    from services import charge_places, station_data
    no_home()
    flat(0.31)
    charge_places.save('favorite', *SECOND, name='Hut')
    named = add(at=SECOND)
    run()
    assert basis(named)['code'] == 'house' and named.eur_per_kwh == usual()
    monkeypatch.setattr(station_data, 'none_nearby', lambda *a, **k: False)      # chargers there, unclear which
    near = add(at=THIRD)
    run()
    assert basis(near)['code'] == 'house' and near.eur_per_kwh == usual()


def test_an_estimate_from_the_own_usual_price_stays(app):
    no_home()
    for i, eur in enumerate((0.40, 0.42, 0.44)):
        add(at=(45.0 + i, -30.0), eur=eur)
    old = add(at=None)
    run()
    flat(0.31)
    new = add(at=None)
    run()
    assert (old.eur_per_kwh, basis(old)['code']) == (0.42, 'own_usual')
    assert (new.eur_per_kwh, basis(new)['code']) == (0.31, 'home_guess')


def test_a_contract_with_a_price_for_home(app):
    old = contract('Old Power', (0.29, date(2025, 1, 1), JUNE), scope='home', archived=True)
    contract('New Power', (0.34, JULY, None), scope='home')
    contract('Card', (0.55, date(2025, 1, 1), None))                # a price for its own network says nothing here
    a, b = add(JUNE), add(JULY)
    run()
    assert (a.eur_per_kwh, b.eur_per_kwh) == (0.29, 0.34) and old.archived
    contract('Third Power', (0.40, JULY, None), scope='home')       # two that fit: nobody knows which
    run()
    assert a.eur_per_kwh == 0.29 and is_usual(b)


def test_a_price_in_another_currency_is_converted(app):
    from services import charge_prices
    contract(HOME, (0.30, date(2025, 1, 1), None), currency='CHF')
    c = add()
    run()
    assert c.eur_per_kwh == round(charge_prices.convert(0.30, 'CHF', 'EUR', JULY), 4) != 0.30


# ── what stays as it is ───────────────────────────────────────────────
def test_solar_and_fast_charging_are_left_alone(app):
    from models.database import AppConfig
    pv, dc = add(kind='PV'), add(kind='DC')
    run()
    free, fast = (pv.eur_per_kwh, pv.price_basis_json), (dc.eur_per_kwh, dc.price_basis_json)
    two_periods()
    run()
    assert (pv.eur_per_kwh, pv.price_basis_json) == free == (0.0, '{"code": "pv_free"}')
    assert (dc.eur_per_kwh, dc.price_basis_json) == fast
    AppConfig.set('pv_price_eur_per_kwh', '0.08')
    run()
    assert (pv.eur_per_kwh, basis(pv)['code']) == (0.08, 'pv')


def test_confirmed_typed_tariff_and_invoice_prices_never_change(app):
    from models.database import db
    from services import price_estimate
    typed, confirmed = add(day=BEFORE, eur=0.41, price_source='manual'), add()
    by_tariff, invoice = add(eur=0.44, price_source='tariff', op='Alpha'), add(kwh=12.0)
    invoice.invoice_mark, invoice.total_cost = 'INV-1', 5.0
    db.session.commit()
    run()
    price_estimate.confirm(confirmed, 0.33)
    rows = (typed, confirmed, by_tariff, invoice)
    state = [(c.eur_per_kwh, c.total_cost, c.price_source, c.cost_estimated, c.price_basis_json) for c in rows]
    two_periods()
    run()
    assert state == [(c.eur_per_kwh, c.total_cost, c.price_source, c.cost_estimated, c.price_basis_json) for c in rows]
    assert confirmed.eur_per_kwh == 0.33 and not confirmed.cost_estimated


def test_only_estimates_from_the_country_change(app):
    """The last price paid at the spot stays the basis of an estimate that has
    it; a new charge takes the price of its day."""
    old = add(day=JULY + timedelta(days=9))
    paid = add(day=JULY, eur=0.28)
    run()
    assert (old.eur_per_kwh, basis(old)['code']) == (0.28, 'same_place')
    two_periods()
    new = add(day=JULY + timedelta(days=10))
    run()
    assert (old.eur_per_kwh, basis(old)['code']) == (0.28, 'same_place') and paid.eur_per_kwh == 0.28
    assert (new.eur_per_kwh, basis(new)['code']) == (0.36, 'home_own')


def test_the_confirmed_price_of_the_place_and_the_price_with_a_date(app):
    from services import charge_places
    charge_places.save('home', None, None, eur=0.25)
    there = add()
    run()
    flat(0.31)
    a = add()
    run()
    assert a.eur_per_kwh == 0.25                # no date on either: the one confirmed for the place
    flat(None)
    two_periods()
    b = add()
    run()
    assert b.eur_per_kwh == 0.36                # the price with a date knows more
    assert there.eur_per_kwh == a.eur_per_kwh == 0.25 and basis(there)['code'] == 'place'
    charge_places.forget_price('home')
    run()
    assert there.eur_per_kwh == a.eur_per_kwh == 0.36


# ── and back ──────────────────────────────────────────────────────────
def test_without_the_own_price_the_usual_one_returns(app):
    from models.database import TariffPrice, db
    c = add()
    run()
    before = (c.eur_per_kwh, c.total_cost, c.price_quality, c.price_basis_json)
    flat(0.31)
    run()
    assert c.eur_per_kwh == 0.31
    flat(None)
    run()
    assert (c.eur_per_kwh, c.total_cost, c.price_quality, c.price_basis_json) == before
    two_periods()
    run()
    assert c.eur_per_kwh == 0.36
    TariffPrice.query.delete()
    db.session.commit()
    run()
    assert (c.eur_per_kwh, c.total_cost, c.price_quality, c.price_basis_json) == before


def test_a_copy_is_made_before_the_first_change_and_it_is_written_down(app):
    from models.database import AppConfig
    from services import price_estimate
    a, b, new = add(JUNE), add(JULY), None
    run()
    assert not AppConfig.get(price_estimate.SWITCHED)
    old = usual(JUNE), usual(JULY)
    two_periods()
    new = add(JULY)
    run()
    log = json.loads(AppConfig.get(price_estimate.SWITCHED))
    assert log['rows'] == [{'id': a.id, 'old': [old[0], round(10 * old[0], 2)], 'new': [0.30, 3.0]},
                           {'id': b.id, 'old': [old[1], round(10 * old[1], 2)], 'new': [0.36, 3.6]}]
    assert log['after'] == 6.6 and log['before'] == round(10 * old[0] + 10 * old[1], 2)
    assert new.eur_per_kwh == 0.36
    con = sqlite3.connect(log['backup'])
    try:
        assert dict(con.execute('SELECT id, eur_per_kwh FROM charges'))[a.id] == old[0]
    finally:
        con.close()
    first = AppConfig.get(price_estimate.SWITCHED)
    contract('Home', (0.10, date(2020, 1, 1), None))
    run()
    assert AppConfig.get(price_estimate.SWITCHED) == first


# ── one sum in every book ─────────────────────────────────────────────
def test_dashboard_report_and_driving_cost_agree(app):
    from models.database import Vehicle, VehicleSync, db
    from services import drive_cost, stats_service
    from services.report_range import build_report
    vid = Vehicle.query.first().id
    start = datetime(2025, 6, 29)
    for h, soc, odo in ((1, 40, 1000), (30, 40, 1000), (34, 57, 1000), (40, 40, 1100), (54, 40, 1100),
                        (58, 57, 1100), (70, 30, 1260)):
        db.session.add(VehicleSync(vehicle_id=vid, timestamp=start + timedelta(hours=h), soc_percent=soc, odometer_km=odo))
    db.session.commit()
    a = add(JUNE, charge_hour=6, charge_end_hour=10, soc_from=40, soc_to=57)
    b = add(JULY, charge_hour=6, charge_end_hour=10, soc_from=40, soc_to=57)

    def books():
        rep = build_report(JUNE, JULY, vehicle_id=vid)['summary']
        dash = stats_service.get_summary_stats(vid)
        w = drive_cost.window(JUNE, JULY, vid)
        months = {m['month']: m['cost'] for m in stats_service.get_monthly_stats(vid) if m['count']}
        assert dash['total_cost'] == rep['total_cost'] == pytest.approx(w['valued'] + w['paid']) \
            == pytest.approx(sum(months.values())) == pytest.approx(a.total_cost + b.total_cost)
        assert dash['estimated_cost'] == pytest.approx(dash['total_cost']) and w['paid'] == 0
        assert abs(drive_cost.check_sum(w)) < 1e-6
        assert rep['drive']['total_eur'] == pytest.approx(w['cost'], abs=0.006)
        return dash['total_cost'], w['cost'], sorted(months.values())
    run()
    country = books()
    two_periods()
    run()
    own = books()
    assert own[0] == 6.6 and own[2] == [3.0, 3.6] and country[0] == round(10 * usual(JUNE) + 10 * usual(JULY), 2)
    assert 0 < own[1] < country[1]


def test_driving_without_any_charge_uses_the_price_of_the_day(app):
    from models.database import Vehicle, VehicleSync, db
    from services import drive_cost
    vid = Vehicle.query.first().id
    for day, soc, odo in ((JUNE - timedelta(days=1), 90, 1000), (JUNE, 60, 1150), (JUNE + timedelta(days=2), 80, 1150)):
        db.session.add(VehicleSync(vehicle_id=vid, timestamp=datetime(day.year, day.month, day.day, 12), soc_percent=soc,
                                   odometer_km=odo))
    db.session.commit()
    two_periods()
    led = drive_cost._build(vid, date(2025, 7, 10))
    assert 'country' not in led.price_basis
    got = {d: x.valued / x.valued_kwh for d, x in led.days.items() if x.valued_kwh}
    assert got and all(d >= JULY and v == pytest.approx(0.36 / drive_cost.EFFICIENCY['AC']) for d, v in got.items())
