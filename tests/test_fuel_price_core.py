# -*- coding: utf-8 -*-
"""Fuel-price cascade: tables, cache, resolve() stage 1-5, ECB rates.

All prices, places and rates are invented; the network is blocked for the
whole module (resolve must answer offline, from the cache only).

Run with:  python3 -m pytest tests/test_fuel_price_core.py
"""
import io
import os
import socket
import sqlite3
import sys
import zipfile
from datetime import date, datetime, timedelta

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import (db, AppConfig, Charge, ChargeFuelRef, FuelPrice,  # noqa: E402
                             FxRate, Vehicle)
from services import geo_region  # noqa: E402
from services.fuel_price import core as C, fx as FX, schema as S  # noqa: E402

DAY = date(2026, 12, 9)          # a Wednesday
HERE = (51.10, 13.70)            # invented spot


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def _blocked(*a, **k):
        raise AssertionError('network used')
    monkeypatch.setattr(socket.socket, 'connect', _blocked)
    monkeypatch.setattr('urllib.request.urlopen', _blocked)


@pytest.fixture
def app(monkeypatch):
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    place = {'v': ('DE', 'DE-SN', 'point')}
    monkeypatch.setattr(geo_region, 'region_of', lambda charge, **k: place['v'])
    with a.app_context():
        db.create_all()
        S.finish(db)
        a.place = place
        yield a
        db.session.remove()


def _car(fuel='petrol'):
    v = Vehicle(name='Car', fossil_co2_per_km=180, fossil_ref_fuel=fuel)
    db.session.add(v)
    db.session.commit()
    return v


def _charge(v, day=DAY, lat=HERE[0], lon=HERE[1]):
    c = Charge(vehicle_id=v.id, date=day, location_lat=lat, location_lon=lon, kwh_loaded=20)
    db.session.add(c)
    db.session.commit()
    return c


def _row(**kw):
    r = {'source': 'test_src', 'country': 'DE', 'region': None, 'station_key': None,
         'fuel': 'petrol', 'grade': 'e5', 'period_start': DAY, 'period_end': DAY,
         'price': 1.80, 'currency': 'EUR', 'unit': 'l', 'level': 'country'}
    r.update(kw)
    return r


def _week(day):
    mon = day - timedelta(days=day.weekday())
    return mon, mon + timedelta(days=6)


# ── tables ──────────────────────────────────────────────────────────────
def test_safety_copy_before_tables_on_an_existing_install(tmp_path):
    path = tmp_path / 'ev_tracker.db'
    con = sqlite3.connect(path)
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('CREATE TABLE charges (id INTEGER PRIMARY KEY, kwh REAL)')
    con.execute('INSERT INTO charges (kwh) VALUES (12.5)')
    con.commit()   # still open: the row may sit in the WAL only
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///%s' % path
    db.init_app(a)
    with a.app_context():
        bak = S.backup_before_create(db, now=datetime(2026, 12, 25, 9, 0, 0))
        assert bak and bak.endswith('.vor-spritpreise-20261225-090000.bak')
        assert oct(os.stat(bak).st_mode & 0o777) == '0o600'
        copy = sqlite3.connect(bak)
        assert copy.execute('SELECT kwh FROM charges').fetchall() == [(12.5,)]
        copy.close()
        db.create_all()
        assert set(S.finish(db)) == set()          # create_all made them
        assert S.backup_before_create(db) is None  # nothing to add any more
        assert AppConfig.get(S.MARKER_KEY) == S.MARKER_VALUE
        names = {r[0] for r in db.session.execute(db.text(
            "SELECT name FROM sqlite_master WHERE type='index'"))}
        assert 'uq_fuel_prices_key' in names
        db.session.remove()
        db.engine.dispose()
    con.close()


def test_no_copy_for_a_fresh_install(tmp_path):
    path = tmp_path / 'new.db'
    sqlite3.connect(path).close()
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///%s' % path
    db.init_app(a)
    with a.app_context():
        assert S.backup_before_create(db) is None
        db.engine.dispose()
    assert not [p for p in os.listdir(tmp_path) if p.endswith('.bak')]


def test_key_holds_with_empty_region_and_station(app):
    db.session.add(FuelPrice(**C.clean_row(_row())))
    db.session.commit()
    db.session.add(FuelPrice(**C.clean_row(_row(price=1.9))))
    with pytest.raises(Exception):
        db.session.commit()
    db.session.rollback()


def test_store_rows_counts_and_generation(app):
    g0 = C.generation()
    n = C.store_rows([_row(), _row(grade='e10', price=1.75), _row(price=-1), _row(country='Germany')])
    assert n == {'new': 2, 'changed': 0, 'same': 0, 'bad': 2}
    g1 = C.generation()
    assert g1 != g0
    assert C.store_rows([_row()])['same'] == 1 and C.generation() == g1
    assert C.store_rows([_row(price=1.81)])['changed'] == 1 and C.generation() != g1
    assert FuelPrice.query.count() == 2


def test_clean_row_rules():
    assert C.clean_row(_row(level='station', lat=1.0, lon=2.0)) is None      # no station key
    assert C.clean_row(_row(level='area')) is None                            # no centre
    assert C.clean_row(_row(level='region')) is None                          # no region
    assert C.clean_row(_row(fuel='cng', grade='cng', unit='l')) is None       # CNG per kg
    assert C.clean_row(_row(grade='diesel')) is None                          # grade of another fuel
    assert C.clean_row(_row(period_end=DAY - timedelta(days=1))) is None      # ends before start
    ok = C.clean_row(_row(region='de-sn', level='region', period_end=None))
    assert ok['region'] == 'DE-SN' and ok['period_end'] == DAY


# ── the cascade ─────────────────────────────────────────────────────────
def test_stage5_fixed_value_without_any_data(app):
    v = _car()
    ref = C.resolve(_charge(v), v)
    assert (ref.stage, ref.level, ref.source, ref.price_app) == (5, 'fixed', 'default', 1.65)
    AppConfig.set('fuel_price_fallback', '1.72')
    ref = C.resolve(_charge(v), v)
    assert (ref.stage, ref.source, ref.price_app, ref.accuracy) == (5, 'setting', 1.72, 'assumed')
    assert 'country:none' in ref.skipped


def test_stage3_country_week_contains_the_day(app):
    v = _car()
    ws, we = _week(DAY)
    C.store_rows([_row(period_start=ws, period_end=we, price=1.70),
                  _row(period_start=ws - timedelta(days=7), period_end=ws - timedelta(days=1),
                       price=1.60)])
    ref = C.resolve(_charge(v), v)
    assert (ref.stage, ref.level, ref.price_app, ref.match) == (3, 'country', 1.70, 'period')
    assert (ref.period_start, ref.period_end, ref.future) == (ws, we, False)


def test_last_published_before_at_most_21_days(app):
    v = _car()
    C.store_rows([_row(period_start=DAY - timedelta(days=27), period_end=DAY - timedelta(days=21),
                       price=1.66)])
    ref = C.resolve(_charge(v), v)
    assert (ref.stage, ref.price_app, ref.match) == (3, 1.66, 'before')
    ref = C.resolve(_charge(v, day=DAY + timedelta(days=1)), v)
    assert ref.stage == 5                      # 22 days old: next stage


def test_never_a_value_from_after_the_charge_below_stage4(app):
    v = _car()
    C.store_rows([_row(period_start=DAY + timedelta(days=1), period_end=DAY + timedelta(days=7)),
                  _row(level='region', region='DE-SN', period_start=DAY + timedelta(days=1),
                       period_end=DAY + timedelta(days=1))])
    ref = C.resolve(_charge(v), v)
    assert ref.stage == 5 and not ref.future


def test_stage2_region_day_before_country_week(app):
    v = _car()
    ws, we = _week(DAY)
    C.store_rows([_row(period_start=ws, period_end=we, price=1.70),
                  _row(level='region', region='DE-SN', price=1.74),
                  _row(level='region', region='DE-BY', price=1.99)])
    ref = C.resolve(_charge(v), v)
    assert (ref.stage, ref.level, ref.region, ref.price_app, ref.match) == \
        (2, 'region', 'DE-SN', 1.74, 'day')
    assert ref.accuracy == 'good'


def test_region_codes_of_a_source(app):
    class Padd(C.FuelSource):
        name = 'padd_test'
        countries = ('US',)
        levels = ('region',)

        def region_keys(self, country, region, lat=None, lon=None):
            return ['PADD1A'] if region == 'US-CT' else []

    C.register(Padd())
    try:
        app.place['v'] = ('US', 'US-CT', 'point')
        AppConfig.set('currency', 'USD')
        v = _car()
        C.store_rows([_row(source='padd_test', country='US', level='region', region='PADD1A',
                           grade='regular', price=3.20, currency='USD', unit='gal',
                           period_start=_week(DAY)[0], period_end=_week(DAY)[1])])
        ref = C.resolve(_charge(v), v)
        assert (ref.stage, ref.region, ref.grade, ref.unit) == (2, 'PADD1A', 'regular', 'l')
        assert ref.price_local == pytest.approx(3.20 / 3.785411784, abs=1e-6)
        assert ref.fx_day is None                    # USD app, USD price
    finally:
        C.unregister('padd_test')


def test_stage1_stations_around_the_charge_day_mean(app):
    v = _car()
    C.store_rows([
        _row(level='station', station_key='a', lat=51.11, lon=13.70, price=1.70),
        _row(level='station', station_key='b', lat=51.12, lon=13.71, price=1.80),
        _row(level='station', station_key='far', lat=51.50, lon=13.70, price=1.10),   # ~44 km
        _row(level='station', station_key='a', lat=51.11, lon=13.70, price=1.20,
             period_start=DAY - timedelta(days=1), period_end=DAY - timedelta(days=1)),
    ])
    ref = C.resolve(_charge(v), v)
    assert (ref.stage, ref.level, ref.match) == (1, 'area', 'day')
    assert ref.price_app == pytest.approx(1.75)
    assert ref.distance_km == pytest.approx(1.11, abs=0.05)
    assert ref.accuracy == 'high'


def test_stage1_needs_a_coordinate(app):
    v = _car()
    C.store_rows([_row(level='station', station_key='a', lat=51.11, lon=13.70, price=1.70),
                  _row(price=1.77, period_start=_week(DAY)[0], period_end=_week(DAY)[1])])
    ref = C.resolve(_charge(v, lat=None, lon=None), v)
    assert ref.stage == 3 and 'station:no-coordinate' in ref.skipped


def test_stage4_world_month_then_estimate_and_future_flag(app):
    v = _car()
    C.store_rows([_row(source='world_t', level='world', period_start=date(2026, 12, 1),
                       period_end=date(2026, 12, 31), price=1.61),
                  _row(source='est_t', level='estimate', period_start=date(2026, 12, 1),
                       period_end=date(2026, 12, 31), price=1.50)])
    ref = C.resolve(_charge(v), v)
    assert (ref.stage, ref.level, ref.price_app, ref.future) == (4, 'world', 1.61, False)
    old = C.resolve(_charge(v, day=date(2026, 6, 3)), v)          # only later data exists
    assert (old.stage, old.level, old.future, old.match) == (4, 'world', True, 'after')


def test_grade_order_and_diesel_car(app):
    ws, we = _week(DAY)
    C.store_rows([_row(grade='e10', price=1.69, period_start=ws, period_end=we),
                  _row(grade='e5', price=1.75, period_start=ws, period_end=we),
                  _row(fuel='diesel', grade='diesel', price=1.62, period_start=ws, period_end=we)])
    v = _car()
    assert C.resolve(_charge(v), v).grade == 'e5'
    AppConfig.set(C.GRADE_KEY, 'e10')
    assert C.resolve(_charge(v), v).price_app == 1.69
    d = _car('diesel')
    ref = C.resolve(_charge(d), d)
    assert (ref.fuel, ref.grade, ref.price_app) == ('diesel', 'diesel', 1.62)


def test_foreign_currency_converted_with_ecb_rate_of_the_day(app):
    app.place['v'] = ('CH', None, 'point')
    v = _car()
    FX.store_rates([(DAY - timedelta(days=2), 'CHF', 0.95), (DAY, 'CHF', 0.94)])
    C.store_rows([_row(country='CH', price=1.88, currency='CHF',
                       period_start=_week(DAY)[0], period_end=_week(DAY)[1])])
    ref = C.resolve(_charge(v), v)
    assert (ref.currency, ref.app_currency, ref.fx_day) == ('CHF', 'EUR', DAY)
    assert ref.price_app == pytest.approx(1.88 / 0.94, abs=1e-6)


def test_rate_fallback_seven_days_then_skip(app):
    app.place['v'] = ('CH', None, 'point')
    v = _car()
    FX.store_rates([(DAY - timedelta(days=7), 'CHF', 0.95)])
    C.store_rows([_row(country='CH', price=1.88, currency='CHF',
                       period_start=_week(DAY)[0], period_end=_week(DAY)[1] + timedelta(days=7))])
    ref = C.resolve(_charge(v), v)
    assert ref.stage == 3 and ref.fx_day == DAY - timedelta(days=7)
    ref = C.resolve(_charge(v, day=DAY + timedelta(days=1)), v)
    assert ref.stage == 5 and any('no-rate-CHF' in s for s in ref.skipped)


def test_convert(app):
    FX.store_rates([(DAY, 'USD', 1.05), (DAY, 'GBP', 0.83)])
    assert FX.convert(10.0, 'EUR', 'EUR', DAY) == (10.0, None)
    val, d = FX.convert(1.05, 'USD', 'EUR', DAY)
    assert val == pytest.approx(1.0) and d == DAY
    val, d = FX.convert(1.05, 'USD', 'GBP', DAY)
    assert val == pytest.approx(0.83)
    assert FX.convert(1.0, 'JPY', 'EUR', DAY) is None
    assert FX.rate('USD', DAY + timedelta(days=8)) is None


# ── stored result ───────────────────────────────────────────────────────
def test_store_ref_and_is_current_follow_new_data(app):
    v = _car()
    c = _charge(v)
    ref = C.resolve_and_store(c, v)
    row = db.session.get(ChargeFuelRef, c.id)
    assert (row.stage, row.level, row.price_app, row.inputs_hash) == (5, 'fixed', 1.65, ref.inputs_hash)
    assert C.is_current(c, v)
    C.store_rows([_row(period_start=_week(DAY)[0], period_end=_week(DAY)[1])])
    assert not C.is_current(c, v)               # new price data: due again
    C.resolve_and_store(c, v)
    assert C.is_current(c, v) and db.session.get(ChargeFuelRef, c.id).stage == 3
    AppConfig.set('fuel_price_fallback', '1.9')
    assert not C.is_current(c, v)               # the fixed value is an input too


def test_ref_goes_with_its_charge(app):
    v = _car()
    c = _charge(v)
    C.resolve_and_store(c, v)
    db.session.execute(db.text('PRAGMA foreign_keys=ON'))
    db.session.delete(c)
    db.session.commit()
    assert ChargeFuelRef.query.count() == 0


def test_to_dict_names_the_source(app):
    v = _car()
    d = C.resolve(_charge(v), v).to_dict()
    assert d['level'] == 'fixed' and d['source_meta']['name'] == 'default'
    assert d['period_start'] is None


def test_fetch_and_store_closes_the_transaction_first(app):
    seen = {}

    class Src(C.FuelSource):
        name = 'src_t'
        countries = ('DE',)
        levels = ('country',)

        def fetch(self, country, period):
            seen['dirty'] = bool(db.session.dirty or db.session.new)
            seen['in_tx'] = db.session().in_transaction()
            return [_row(source='src_t', period_start=period[0], period_end=period[1])]

    AppConfig.query.all()
    db.session.add(AppConfig(key='x', value='1'))          # pending work of the caller
    n = C.fetch_and_store(Src(), 'DE', _week(DAY))
    assert n['new'] == 1 and seen == {'dirty': False, 'in_tx': False}
    assert AppConfig.get('x') == '1'


# ── ECB rates ───────────────────────────────────────────────────────────
XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
 xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
 <gesmes:subject>Reference rates</gesmes:subject>
 <Cube><Cube time="2026-12-09"><Cube currency="USD" rate="1.0500"/>
 <Cube currency="JPY" rate="161.20"/><Cube currency="XX" rate="1"/></Cube>
 <Cube time="2026-12-08"><Cube currency="USD" rate="1.0480"/></Cube></Cube>
</gesmes:Envelope>"""


def test_parse_ecb_xml_and_history():
    rows = FX.parse_xml(XML)
    assert (date(2026, 12, 9), 'USD', 1.05) in rows and len(rows) == 3
    csv = 'Date,USD,JPY,CYP,\n2026-12-09,1.05,161.2,N/A,\n2020-01-02,1.12,121.0,N/A,\n'
    rows = FX.parse_hist_csv(csv, since=date(2026, 1, 1))
    assert rows == [(date(2026, 12, 9), 'USD', 1.05), (date(2026, 12, 9), 'JPY', 161.2)]
    with pytest.raises(FX.FxError):
        FX.parse_xml(b'<html>maintenance</html')


def test_plan_picks_the_file():
    today = date(2026, 12, 25)
    assert FX.plan(today, None, date(2024, 6, 1))[0] == FX.URL_HIST
    assert FX.plan(today, None, date(2024, 6, 1))[1] == date(2024, 5, 18)
    assert FX.plan(today, None, None)[0] == FX.URL_90D
    assert FX.plan(today, today - timedelta(days=1), None, today - timedelta(days=30))[0] == FX.URL_DAILY
    assert FX.plan(today, today - timedelta(days=10), None)[0] == FX.URL_90D
    assert FX.plan(today, today - timedelta(days=200), None)[0] == FX.URL_HIST
    # an import brought charges older than the table
    assert FX.plan(today, today, date(2023, 1, 10), date(2025, 1, 1)) == (FX.URL_HIST, date(2022, 12, 27))


def test_update_fetches_outside_a_transaction_and_keeps_table_on_failure(app):
    calls = []

    def fake(url):
        calls.append((url, db.session().in_transaction()))
        return XML

    _charge(_car(), day=date(2026, 12, 5))
    r = FX.update(fetch=fake, now=datetime(2026, 12, 9, 17, 0), force=True)
    assert r['result'] == 'ok' and r['new'] == 3
    assert calls == [(FX.URL_90D, False)]
    assert FX.rate('USD', date(2026, 12, 13)) == (1.05, date(2026, 12, 9))

    def broken(url):
        raise OSError('offline')
    r = FX.update(fetch=broken, now=datetime(2026, 12, 10, 17, 0), force=True)
    assert r['result'] == 'failed' and FxRate.query.count() == 3
    assert FX.status()['last_error'] == 'offline'


def test_update_reads_the_history_zip(app):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('eurofxref-hist.csv', 'Date,USD,\n2026-12-09,1.05,\n2023-01-02,1.07,\n')
    _charge(_car(), day=date(2024, 3, 1))
    r = FX.update(fetch=lambda url: buf.getvalue(), now=datetime(2026, 12, 9, 17), force=True)
    assert r['result'] == 'ok' and r['new'] == 1        # 2023 is before the first charge
