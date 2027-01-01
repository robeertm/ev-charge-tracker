# -*- coding: utf-8 -*-
"""Fuel price per charge (plan S5): the joint between the source adapters
and the cache, the background run (consent, order, demand formed once,
resumable), the hooks, the kWh-weighted comparison in the report and the
live figure of a running charge.

All prices, places and charges are invented; the network is blocked.

Run with:  python3 -m pytest tests/test_fuel_price_backfill.py
"""
import os
import socket
import sys
import threading
from datetime import date, datetime, timedelta

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import (db, AppConfig, Charge, ChargeFuelRef,  # noqa: E402
                             ChargeFuelRefLog, FuelPrice, Vehicle, VehicleSync)
from services import geo_region  # noqa: E402
from services.fuel_price import backfill as B, bridge, compare, core as C, schema as S  # noqa: E402
from services.fuel_price.sources import stations as ST  # noqa: E402

NOW = datetime(2026, 12, 20, 12, 0)
_REAL_THREAD = threading.Thread    # some tests replace it
HERE = (51.10, 13.70)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def _blocked(*a, **k):
        raise AssertionError('network used')
    monkeypatch.setattr(socket.socket, 'connect', _blocked)
    monkeypatch.setattr('urllib.request.urlopen', _blocked)


@pytest.fixture(autouse=True)
def fresh_run_flags():
    """The run's process flags are module globals: every test starts clean
    (also ``_app``: a test that started the loop must not hand its app,
    with threads allowed, to the hooks of the next test)."""
    B._stop.clear()
    B._running = False
    B._again = False
    B._last_kick = 0.0
    B._dirty = False
    B._app = None
    yield
    B._stop.set()
    t = B._thread
    if isinstance(t, _REAL_THREAD) and t.is_alive():
        t.join(10)
    B._thread = None
    B._app = None
    B._stop.clear()
    B._running = False
    B._again = False


@pytest.fixture
def app(monkeypatch, tmp_path):
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    place = {'v': ('DE', 'DE-SN', 'point')}
    monkeypatch.setattr(geo_region, 'region_of', lambda charge, **k: place['v'])
    from services.fuel_price.sources import runner
    monkeypatch.setattr(runner, '_data_dir', lambda: str(tmp_path))
    monkeypatch.setattr(B, 'PAUSE_S', 0)
    with a.app_context():
        db.create_all()
        S.finish(db)
        bridge.register_all()
        a.place = place
        yield a
        db.session.remove()


def _car(name='Car', fuel='petrol', archived=False):
    v = Vehicle(name=name, fossil_co2_per_km=176.4, fossil_ref_fuel=fuel, is_archived=archived)
    db.session.add(v)
    db.session.commit()
    return v


def _charge(v, day, kwh=30.0, lat=HERE[0], lon=HERE[1], odo=None, cost=6.0):
    c = Charge(date=day, kwh_loaded=kwh, total_cost=cost, charge_type='AC', vehicle_id=v.id,
               location_lat=lat, location_lon=lon, odometer=odo)
    db.session.add(c)
    db.session.commit()
    return c


def _price(day, price, level='country', source='eu_oil_bulletin', grade='e5', region=None,
           lat=None, lon=None, span=6):
    db.session.add(FuelPrice(source=source, country='DE', region=region, fuel='petrol',
                             grade=grade, period_start=day, period_end=day + timedelta(days=span),
                             price=price, currency='EUR', unit='l', level=level, lat=lat, lon=lon,
                             station_key=('c%.2f,%.2f' % (lat, lon)) if lat else None))
    db.session.commit()
    C.bump_generation()               # as the joint does after new rows


# ── the joint: adapter rows → cache rows ────────────────────────────────
def _row(**kw):
    r = {'source': 'eu_oil_bulletin', 'country': 'DE', 'region': '', 'station_key': '',
         'fuel': 'petrol', 'grade': 'ron95', 'period_start': '2026-12-07',
         'period_end': '2026-12-13', 'price': 1.70, 'currency': 'EUR', 'unit': 'L',
         'level': 'country'}
    r.update(kw)
    return r


def test_bridge_translates_grades_units_and_levels():
    rows = bridge.to_core_rows([
        _row(),
        _row(fuel='diesel', grade='standard', price=1.60),
        _row(source='us_eia', country='US', unit='gal_us', grade='regular', price=3.1, currency='USD'),
        _row(source='worldbank', country='BR', price=6.0, currency='BRL'),
        _row(source='estimate', country='BR', price=6.1, currency='BRL', estimated=True,
             period_start='2026-12-01', period_end='2026-12-31'),
        _row(source='us_eia', country='US', level='city', station_key='Boston', grade='regular',
             unit='gal_us', currency='USD', region='US-MA'),
        _row(level='area', station_key='c51.10,13.70'),                      # no position
        _row(fuel='petrol', grade='midgrade'),                                # no cascade grade
    ])
    by = {(r['source'], r['country'], r['grade'], r['level']): r for r in rows}
    assert ('eu_oil_bulletin', 'DE', 'e5', 'country') in by
    assert ('eu_oil_bulletin', 'DE', 'diesel', 'country') in by
    assert by[('us_eia', 'US', 'regular', 'country')]['unit'] == 'gal'
    assert ('worldbank', 'BR', 'e5', 'world') in by
    assert ('estimate', 'BR', 'e5', 'estimate') in by
    assert len(rows) == 5                                  # city, area without position, midgrade out
    assert all(C.clean_row(r) is not None for r in rows)    # the cache accepts every one


def test_bridge_prefers_ron98_over_ron97_on_one_key():
    rows = bridge.to_core_rows([_row(grade='ron97', price=1.90), _row(grade='ron98', price=1.95)])
    assert len(rows) == 1 and rows[0]['grade'] == 'premium' and rows[0]['price'] == 1.95


def test_sink_stores_and_bumps_the_generation(app):
    gen = C.generation()
    counts = bridge.sink('eu_oil_bulletin', [_row(), _row(level='city')], {}, {})
    assert counts['new'] == 1 and counts['dropped'] == 1
    assert FuelPrice.query.count() == 1 and C.generation() != gen


def test_region_keys_map_the_iso_suffix(app):
    src = C.get_source('fr_prix_carburants')
    assert src is not None and src.region_keys('FR', 'FR-75') == ['75']
    assert C.get_source('worldbank').covers('BR')
    assert C.source_meta('eu_oil_bulletin').get('attribution')


# ── consent ─────────────────────────────────────────────────────────────
def test_consent_waits_then_starts_by_itself_after_seven_days(app):
    B.mark_pending(NOW)
    assert B.consent(NOW)['state'] == 'pending' and not B.allowed(NOW)
    assert not B.allowed(NOW + timedelta(days=6, hours=23))
    assert B.consent(NOW + timedelta(days=7))['state'] == 'auto'
    assert B.allowed(NOW + timedelta(days=7))
    B.mark_pending(NOW + timedelta(days=3))                 # a later boot does not move it
    assert B.consent(NOW)['pending_since'] == NOW.isoformat(timespec='seconds')


def test_consent_given_in_the_dialog(app):
    B.mark_pending(NOW)
    B.give_consent(NOW)
    assert B.consent(NOW)['state'] == 'given' and B.allowed(NOW)


# ── order ───────────────────────────────────────────────────────────────
def test_order_active_car_first_newest_first_archived_last(app):
    a, b, old = _car('A'), _car('B'), _car('Old', archived=True)
    ca1 = _charge(a, date(2026, 1, 1))
    cb1 = _charge(b, date(2026, 6, 1))
    co = _charge(old, date(2026, 12, 1))
    ca2 = _charge(a, date(2026, 3, 1))
    assert B.ordered_ids(b.id) == [cb1.id, ca2.id, ca1.id, co.id]
    assert B.ordered_ids(None)[:2] == [ca2.id, ca1.id]       # primary car = first non-archived


# ── the run ─────────────────────────────────────────────────────────────
def test_run_gives_every_charge_its_price_and_is_idempotent(app):
    v = _car()
    _price(date(2026, 12, 7), 1.70)
    c1 = _charge(v, date(2026, 12, 9))
    c2 = _charge(v, date(2026, 12, 10))
    c3 = _charge(v, date(2025, 1, 10))                       # no price → fixed
    st = B.run_once(fetch=False, now=NOW)
    assert st['phase'] == 'idle' and st['done'] == 3 and st['updated'] == 3
    refs = {r.charge_id: r for r in ChargeFuelRef.query.all()}
    assert refs[c1.id].level == 'country' and abs(refs[c1.id].price_app - 1.70) < 1e-9
    assert refs[c2.id].level == 'country'
    assert refs[c3.id].level == 'fixed'
    assert B.status()['phase'] == 'idle' and B.status()['percent'] == 100.0
    st = B.run_once(fetch=False, now=NOW)
    assert st['updated'] == 0 and st['done'] == 3            # nothing due any more


def test_a_charge_without_position_takes_the_country_of_the_others(app, monkeypatch):
    v = _car()
    _price(date(2026, 12, 7), 1.70)
    nowhere = _charge(v, date(2026, 12, 9), lat=None, lon=None)
    monkeypatch.setattr(geo_region, 'region_of',
                        lambda c, **k: ('DE', None, 'point') if c.location_lat
                        else (None, None, 'unknown'))
    monkeypatch.setattr(geo_region, 'region_of_point', lambda lat, lon, **k: ('DE', None))
    C._derived_home_cache.clear()
    B.run_once(fetch=False, now=NOW)
    assert db.session.get(ChargeFuelRef, nowhere.id).level == 'fixed'   # nothing says where
    before = B.signature()
    _charge(v, date(2026, 12, 10))                                       # a located one
    assert B.signature() != before
    B.run_once(fetch=False, now=NOW)
    ref = db.session.get(ChargeFuelRef, nowhere.id)
    assert ref.level == 'country' and abs(ref.price_app - 1.70) < 1e-9
    assert geo_region.get_home() == (None, None)                         # never stored


def test_changed_comparison_fuel_makes_rows_due(app):
    v = _car()
    c = _charge(v, date(2026, 12, 9))
    B.run_once(fetch=False, now=NOW)
    assert db.session.get(ChargeFuelRef, c.id).fuel == 'petrol'
    v.fossil_ref_fuel = 'diesel'
    db.session.commit()
    assert not C.is_current(c, v)
    B.run_once(fetch=False, now=NOW)
    assert db.session.get(ChargeFuelRef, c.id).fuel == 'diesel'


def test_stopped_run_goes_on_after_the_cursor_and_wraps(app, monkeypatch):
    v = _car()
    ids = [_charge(v, date(2026, 12, 1) + timedelta(days=i)).id for i in range(60)]
    stop = threading.Event()
    seen = []
    real = C.store_ref

    def store(cid, ref, **kw):
        seen.append(cid)
        if len(seen) == 30:
            stop.set()                                         # stop request mid-run
        return real(cid, ref, **kw)
    monkeypatch.setattr(C, 'store_ref', store)
    st = B.run_once(fetch=False, now=NOW, stop=stop)
    assert st['running'] is False and st['phase'] == 'compute' and st['cursor'] is not None
    first = list(seen)
    assert 25 <= len(first) <= 50                              # stopped after the current batch
    seen.clear()
    st = B.run_once(fetch=False, now=NOW)                      # resume
    assert st['phase'] == 'idle'
    assert set(first) | set(seen) == set(ids)                  # nothing skipped
    assert not set(first) & set(seen)                          # nothing done twice
    order = B.ordered_ids()
    assert seen[0] == order[order.index(first[-1]) + 1]        # went on after the cursor


def test_demand_is_formed_first_and_each_source_asked_once(app, monkeypatch, tmp_path):
    v = _car()
    app.place['v'] = ('FR', 'FR-75', 'point')
    for i in range(4):
        _charge(v, date(2026, 12, 1) + timedelta(days=i), lat=48.85, lon=2.35)
    _charge(v, date(2026, 12, 1), lat=48.85, lon=2.35)           # same day and place: one point
    from services.fuel_price import sources as SRC
    from services.fuel_price.sources import runner
    calls = {'weekly': [], 'fr': []}
    monkeypatch.setattr(runner, 'run', lambda countries, sink, **kw: calls['weekly'].append(
        sorted(countries)) or [{'source': 'eu_oil_bulletin', 'result': 'up_to_date'}])
    fr = SRC.fr_prix_carburants

    def fake_fetch(countries, get, since=None, points=None, report=None, spool_dir=None, **kw):
        calls['fr'].append(len(points))
        report['days_done'] = sorted({p.day for p in points})
        p = points[0]
        return [{'source': fr.SOURCE, 'country': 'FR', 'region': '75', 'station_key': 'c48.85,2.35',
                 'fuel': 'petrol', 'grade': 'ron95', 'period_start': p.day.isoformat(),
                 'period_end': p.day.isoformat(), 'price': 1.81, 'currency': 'EUR', 'unit': 'L',
                 'level': 'area', 'lat': 48.85, 'lon': 2.35}]
    monkeypatch.setattr(fr, 'fetch', fake_fetch)
    for m in SRC.STATION_ADAPTERS:
        if m is not fr:
            monkeypatch.setattr(m, 'fetch', lambda *a, **k: pytest.fail('wrong country asked'))
    st = B.run_once(now=NOW)
    assert calls['weekly'] == [['FR']]
    assert calls['fr'] == [4]                                    # one call, all four points
    assert st['phase'] == 'idle'
    refs = ChargeFuelRef.query.all()
    assert sum(1 for r in refs if r.level in ('station', 'area')) == 2   # the day with the area row
    B.run_once(now=NOW)
    assert calls['fr'] == [4]                                    # points remembered: not loaded again


def test_failed_station_source_waits_a_day(app, monkeypatch):
    v = _car()
    app.place['v'] = ('IT', 'IT-MI', 'point')
    _charge(v, date(2026, 12, 3), lat=45.46, lon=9.19)
    from services.fuel_price import sources as SRC
    from services.fuel_price.sources import runner
    monkeypatch.setattr(runner, 'run', lambda *a, **k: [])
    n = {'calls': 0}

    def boom(*a, **k):
        n['calls'] += 1
        raise RuntimeError('offline')
    monkeypatch.setattr(SRC.it_mimit, 'fetch', boom)
    st = B.run_once(now=NOW)
    assert 'it_mimit' in (st['last_error'] or '') and st['phase'] == 'idle'
    B.run_once(now=NOW + timedelta(hours=2))
    assert n['calls'] == 1
    B.run_once(now=NOW + timedelta(hours=25))
    assert n['calls'] == 2


def test_no_network_before_consent_and_no_thread_under_pytest(app):
    B.mark_pending(NOW)
    assert B.kick(app, force=True) is False
    B.give_consent()
    assert B.kick(app, force=True) is False                       # tests never start a thread


# ── hooks ───────────────────────────────────────────────────────────────
def test_hooks_note_new_and_moved_charges_and_car_changes(app, monkeypatch):
    B.install_hooks()
    kicks = []
    monkeypatch.setattr(B, 'kick', lambda app=None, reason='', force=False: kicks.append((reason, force)))
    v = _car()
    c = _charge(v, date(2026, 12, 9))
    assert kicks[-1] == ('charge', False)
    c.co2_kg = 3.0                                                 # irrelevant field: no kick
    db.session.commit()
    n = len(kicks)
    assert len(kicks) == n
    c.location_lat = 51.2
    db.session.commit()
    assert len(kicks) == n + 1
    v.fossil_ref_fuel = 'diesel'
    db.session.commit()
    assert kicks[-1] == ('car', True)


# ── the comparison: kWh-weighted price of the basis window ──────────────
def test_weighted_price_and_named_gap(app):
    v = _car()
    a = _charge(v, date(2026, 12, 9), kwh=30)
    b = _charge(v, date(2026, 12, 10), kwh=10)
    c = _charge(v, date(2026, 12, 11), kwh=20)
    for ch, p in ((a, 1.80), (b, 1.60)):
        C.store_ref(ch.id, C.FuelRef(fuel='petrol', grade='e5', price_local=p, currency='EUR',
                                     unit='l', price_app=p, app_currency='EUR', fx_day=None,
                                     stage=3, level='country', source='eu_oil_bulletin'))
    model = {'cost_per_100km': 7.0 * 1.65, 'l_per_100km': 7.0, 'price': 1.65, 'fuel': 'petrol',
             'source': 'co2'}
    w = compare.weighted([a, b, c], model)
    real = (30 * 1.80 + 10 * 1.60) / 40
    assert abs(w['price_real'] - real) < 1e-9
    assert abs(w['price_avg'] - (40 / 60 * real + 20 / 60 * 1.65)) < 1e-9
    assert abs(w['cost_per_100km'] - 7.0 * w['price_avg']) < 1e-9
    assert w['fixed_n'] == 1 and w['missing_n'] == 1 and w['n'] == 3
    assert w['levels']['country'] == 2 and w['levels']['fixed'] == 1
    assert w['sources'][0]['name'] == 'eu_oil_bulletin' and w['sources'][0]['charges'] == 2


def test_weighted_ignores_rows_of_another_fuel_and_keeps_a_legacy_cost(app):
    v = _car()
    a = _charge(v, date(2026, 12, 9), kwh=30)
    C.store_ref(a.id, C.FuelRef(fuel='diesel', grade='diesel', price_local=1.5, currency='EUR',
                                unit='l', price_app=1.5, app_currency='EUR', fx_day=None,
                                stage=3, level='country', source='eu_oil_bulletin'))
    legacy = {'cost_per_100km': 14.0, 'l_per_100km': 6.0, 'price': 2.0, 'fuel': 'petrol',
              'source': 'legacy'}
    w = compare.weighted([a], legacy)
    assert w['fixed_n'] == 1 and abs(w['cost_per_100km'] - 14.0) < 1e-9


def test_report_uses_the_prices_of_the_basis_window(app):
    from services.report_range import build_report
    v = _car()                       # 176.4 g/km petrol = 7.4 L/100 km
    AppConfig.set('fuel_price_fallback', '1.50')
    _charge(v, date(2026, 10, 1), kwh=40, odo=10000)                 # before the window: anchor
    a = _charge(v, date(2026, 11, 5), kwh=30, odo=10300)
    b = _charge(v, date(2026, 11, 20), kwh=10, odo=10500)
    C.store_ref(a.id, C.FuelRef(fuel='petrol', grade='e5', price_local=1.90, currency='EUR',
                                unit='l', price_app=1.90, app_currency='EUR', fx_day=None,
                                stage=3, level='country', source='eu_oil_bulletin'))
    s = build_report(date(2026, 11, 1), date(2026, 11, 30), vehicle_id=v.id)['summary']
    km = s['total_km']               # the report's kilometres of the basis window
    assert km > 0
    price = (30 * 1.90 + 10 * 1.50) / 40
    assert abs(s['fuel_price_avg'] - round(price, 3)) < 1e-9
    assert abs(s['ice_cost_eur'] - round(km * 7.4 * price / 100, 2)) < 0.011
    assert s['fuel_charges_n'] == 2 and s['fuel_fixed_n'] == 1
    assert s['fuel_levels']['country'] == 1 and s['fuel_levels']['fixed'] == 1
    assert s['fuel_sources'] and s['fuel_sources'][0]['name'] == 'eu_oil_bulletin'
    assert set(s['fuel_levels']) == {'station', 'area', 'region', 'country', 'world',
                                     'estimate', 'fixed'}


def test_report_without_any_price_is_unchanged(app):
    from services.report_range import build_report
    v = _car()
    _charge(v, date(2026, 10, 1), kwh=40, odo=10000)
    _charge(v, date(2026, 11, 5), kwh=30, odo=10300)
    s = build_report(date(2026, 11, 1), date(2026, 11, 30), vehicle_id=v.id)['summary']
    assert s['total_km'] > 0
    assert abs(s['ice_cost_eur'] - round(s['total_km'] * 7.4 * 1.65 / 100, 2)) < 0.011
    assert s['fuel_price_avg'] == 1.65
    assert s['fuel_fixed_n'] == s['fuel_charges_n'] == 1


# ── live: the running charge ───────────────────────────────────────────
def _sync(v, ts, soc, charging, kw=11.0, odo=12000):
    db.session.add(VehicleSync(vehicle_id=v.id, timestamp=ts, soc_percent=soc,
                               is_charging=charging, charge_power_kw=kw if charging else None,
                               odometer_km=odo, location_lat=HERE[0], location_lon=HERE[1]))
    db.session.commit()


def test_live_figure_grows_with_the_kwh_and_matches_the_stored_charge(app, monkeypatch):
    from services.fuel_price import web as W
    v = _car()
    monkeypatch.setattr(compare, 'ev_kwh_per_100km', lambda vid: 20.0)
    _price(NOW.date() - timedelta(days=2), 1.80)
    _charge(v, date(2026, 12, 1), kwh=10, cost=3.0)                 # electricity price here: 0.30
    _sync(v, NOW - timedelta(hours=3), 40, False)
    _sync(v, NOW - timedelta(hours=2), 45, True)
    _sync(v, NOW - timedelta(minutes=5), 60, True)
    out = W.live(v.id, battery_kwh=50.0, efficiency=1.0, now=NOW)
    assert out['state'] == 'charging' and out['soc_start'] == 40 and out['estimate'] is True
    assert abs(out['kwh'] - 10.0) < 1e-9                              # 20 points of 50 kWh
    assert out['level'] == 'country' and abs(out['price'] - 1.80) < 1e-9
    assert abs(out['km'] - 50.0) < 1e-9
    assert abs(out['ice_cost'] - 50 * 7.4 / 100 * 1.80) < 0.011
    assert abs(out['saved'] - (out['ice_cost'] - 10 * 0.30)) < 0.011
    # the charge is over and stored: same day, same place → same price
    _sync(v, NOW + timedelta(minutes=10), 60, False)
    c = _charge(v, NOW.date(), kwh=10.0, cost=3.0)
    done = W.live(v.id, battery_kwh=50.0, efficiency=1.0, now=NOW + timedelta(minutes=20))
    assert done['state'] == 'done' and done['charge_id'] == c.id
    assert abs(done['price'] - out['price']) < 1e-9 and abs(done['ice_cost'] - out['ice_cost']) < 0.011
    later = W.live(v.id, battery_kwh=50.0, efficiency=1.0, now=NOW + timedelta(hours=8))
    assert later['state'] == 'none'


def test_live_routes(app, monkeypatch):
    from services.fuel_price import web as W
    v = _car()
    W.register(app, active_vehicle_id=lambda: v.id, battery_kwh_fn=lambda vid: 50.0,
               efficiency_fn=lambda vid: 0.9)
    cl = app.test_client()
    assert cl.get('/api/fuel/live').get_json()['state'] == 'none'
    st = cl.get('/api/fuel/backfill').get_json()
    assert st['phase'] == 'idle' and 'consent' in st
    r = cl.post('/api/fuel/backfill/start').get_json()
    assert r['consent']['state'] == 'given' and r['started'] is False   # no thread in tests
    r = cl.post('/api/fuel/backfill/stop').get_json()
    assert r['stopped_by_user'] is True


# ── stop and start (review p9326-r1) ────────────────────────────────────
class _NoThread:
    """Stands in for threading.Thread: records instead of starting."""
    made = []

    def __init__(self, *a, **k):
        _NoThread.made.append(k.get('name'))

    def start(self):
        pass


def test_stop_mid_batch_holds_against_beat_sync_charge_and_restart(app, monkeypatch):
    v = _car()
    for i in range(60):
        _charge(v, date(2026, 12, 1) + timedelta(days=i % 28))
    B.give_consent(NOW)
    app._fuel_backfill_threads = True
    _NoThread.made = []
    monkeypatch.setattr(B.threading, 'Thread', _NoThread)
    seen = []
    real = C.store_ref

    def store(cid, ref, **kw):
        seen.append(cid)
        if len(seen) == 10:
            B.stop()                      # the user's stop, in the middle of a batch
        return real(cid, ref, **kw)
    monkeypatch.setattr(C, 'store_ref', store)
    # no event handed in: the run sees the stop in the database (as a run in
    # another worker would)
    st = B.run_once(fetch=False, now=NOW)
    assert len(seen) == B.BATCH                       # the batch ended, no further one
    assert st['phase'] == 'compute' and not st.get('finished_at')
    assert B.load_state()['stopped_by_user'] is True
    assert B.status()['stopped_by_user'] is True
    cursor = B.load_state()['cursor']
    # nothing starts it again: beat, sync, a saved charge, a changed car
    assert B.tick(app) is None
    assert B.on_vehicle_sync(app) is False
    assert B.kick(app, reason='car', force=True) is False
    B.install_hooks()
    _charge(v, date(2026, 12, 29))
    assert _NoThread.made == []
    # restart of the app: process flags gone, the stop stays
    B._stop.clear()
    B._running = False
    B._dirty = True
    B.mark_pending(NOW)
    B.start_loop(app)
    assert B.tick(app) is None and _NoThread.made == []
    st = B.run_once(fetch=False, now=NOW)            # even a direct call leaves it alone
    assert st['stopped_by_user'] is True and B.load_state()['cursor'] == cursor
    assert len(seen) == B.BATCH
    # only start lifts it, and the run goes on
    r = B.start(app, now=NOW)
    assert r['stopped_by_user'] is False and r['started'] is True
    assert _NoThread.made == ['fuel-backfill']
    # "go on" (what the started thread does): after the cursor, to the end
    monkeypatch.setattr(C, 'store_ref', real)
    st = B.run_once(fetch=False, now=NOW)
    assert st['phase'] == 'idle' and ChargeFuelRef.query.count() == 61


def test_the_run_never_writes_the_users_fields(app):
    B.stop(now=NOW)
    B.save_state({'phase': 'compute', 'cursor': 7, 'stopped_by_user': False,
                  'stop_requested': False})
    assert B.user_stopped() is True
    assert B.load_state()['cursor'] == 7 and B.load_state()['stopped_by_user'] is True


def test_start_right_after_a_stop_while_the_run_is_busy_goes_on(app, monkeypatch):
    B.give_consent(NOW)
    app._fuel_backfill_threads = True
    monkeypatch.setattr(B.threading, 'Thread', _NoThread)
    calls = []

    def run(**kw):
        calls.append(kw.get('reason'))
        if len(calls) == 1:
            B.stop()                      # the user stops ...
            assert B._stop.is_set()
            r = B.start(app)              # ... and starts again before the batch ends
            assert r['started'] is True
        return {}
    monkeypatch.setattr(B, 'run_once', run)
    B._running = True                     # the thread is in its run
    B._thread_main(app, 'tick')
    assert calls == ['tick', 'again']     # the start was not lost
    assert B._running is False and B.user_stopped() is False


def test_a_stop_without_a_start_ends_the_busy_thread(app, monkeypatch):
    B.give_consent(NOW)
    calls = []

    def run(**kw):
        calls.append(1)
        B.kick(app)                       # a sync during the run queues one more pass
        B.stop()
        return {}
    app._fuel_backfill_threads = True
    monkeypatch.setattr(B, 'run_once', run)
    B._running = True
    B._thread_main(app, 'tick')
    assert calls == [1] and B._running is False


def test_a_bad_charge_does_not_throw_away_its_batch(app, monkeypatch):
    monkeypatch.setattr(B, '_now', lambda: NOW)
    v = _car()
    ids = [_charge(v, date(2026, 12, 1) + timedelta(days=i)).id for i in range(10)]
    _price(date(2026, 11, 25), 1.75, span=40)
    bad = ids[4]
    real = C.resolve

    def resolve(charge, vehicle=None, **kw):
        if charge.id == bad:
            raise RuntimeError('broken row')
        return real(charge, vehicle, **kw)
    monkeypatch.setattr(C, 'resolve', resolve)
    st = B.run_once(fetch=False, now=NOW)
    assert st['phase'] == 'idle'
    assert ChargeFuelRef.query.count() == 9            # the other rows of the batch stayed
    assert st['updated'] == 9 and st['failed'] == [bad]
    assert B.status()['failed'] == 1 and st['retry_at']
    B.give_consent(NOW)
    # the beat tries the failed charge again later, not on every look
    kicks = []
    monkeypatch.setattr(B, 'kick', lambda app_, reason='', force=False: kicks.append(force) or True)
    monkeypatch.setattr(B, '_now', lambda: NOW + timedelta(hours=1))
    assert B.tick(app) is None
    monkeypatch.setattr(B, '_now', lambda: NOW + timedelta(hours=B.RETRY_FAILED_H + 1))
    assert B.tick(app) == 'started' and kicks == [True]
    monkeypatch.setattr(C, 'resolve', real)
    st = B.run_once(fetch=False, now=NOW)
    assert ChargeFuelRef.query.count() == 10 and not st['failed'] and st['retry_at'] is None


def test_live_takes_a_confirmed_electricity_price_before_an_estimate(app, monkeypatch):
    from services.fuel_price import web as W
    v = _car()
    c1 = _charge(v, date(2026, 12, 1), kwh=10, cost=3.0)          # paid: 0.30
    est = Charge(date=date(2026, 12, 10), kwh_loaded=10, total_cost=4.0, eur_per_kwh=0.40,
                 charge_type='AC', vehicle_id=v.id, location_lat=HERE[0], location_lon=HERE[1],
                 cost_estimated=True, price_source='estimate')
    db.session.add(est)
    db.session.commit()
    assert W._el_price(v.id, *HERE) == (0.30, False)
    db.session.delete(c1)
    db.session.commit()
    assert W._el_price(v.id, *HERE) == (0.40, True)                # only then, and said
    monkeypatch.setattr(compare, 'ev_kwh_per_100km', lambda vid: 20.0)
    _sync(v, NOW - timedelta(hours=2), 45, True)
    _sync(v, NOW - timedelta(minutes=5), 60, True)
    out = W.live(v.id, battery_kwh=50.0, efficiency=1.0, now=NOW)
    assert out['state'] == 'charging' and out['el_estimated'] is True


def test_weighted_counts_estimated_fuel_prices_apart(app):
    v = _car()
    a = _charge(v, date(2026, 12, 1), kwh=10)
    b = _charge(v, date(2026, 12, 2), kwh=10)
    for c, lv in ((a, 'country'), (b, 'estimate')):
        ref = C.resolve(c, v)
        ref.level, ref.price_app = lv, 1.80
        C.store_ref(c.id, ref)
    model = {'price': 1.65, 'l_per_100km': 7.0, 'fuel': 'petrol', 'source': 'default'}
    w = compare.weighted([a, b], model)
    assert w['estimated_n'] == 1 and w['levels']['estimate'] == 1 and w['levels']['country'] == 1


# ── recalculating changes costs: what it may and may not touch ──────────
CHARGE_COLS = [c.name for c in Charge.__table__.columns]


def _charges_now():
    db.session.expire_all()
    return {c.id: tuple(getattr(c, k) for k in CHARGE_COLS) for c in Charge.query.all()}


def _refs_now():
    db.session.expire_all()
    cols = [c.name for c in ChargeFuelRef.__table__.columns]
    return {r.charge_id: tuple(getattr(r, k) for k in cols) for r in ChargeFuelRef.query.all()}


def _ref(cid):
    db.session.expire_all()
    return db.session.get(ChargeFuelRef, cid)


def test_typed_billed_and_frozen_charges_are_never_written(app):
    v = _car()
    _price(date(2026, 11, 30), 1.72, span=30)
    typed = _charge(v, date(2026, 12, 2), cost=9.87)
    typed.price_source, typed.eur_per_kwh = 'manual', 0.329
    billed = _charge(v, date(2026, 12, 3), cost=12.34)
    billed.invoice_mark, billed.invoice_item_id = 'price', 77
    frozen = _charge(v, date(2026, 12, 4), cost=5.55)
    frozen.price_source, frozen.tariff_id, frozen.tariff_price_id = 'tariff', 3, 9
    frozen.price_snapshot_json = '{"price": 0.185, "frozen": true}'
    est = _charge(v, date(2026, 12, 5), cost=7.0)
    est.cost_estimated, est.price_source = True, 'estimate'
    db.session.commit()
    before = _charges_now()
    st = B.run_once(fetch=False, now=NOW)
    assert st['phase'] == 'idle' and st['updated'] == 4
    assert _charges_now() == before                 # not one charge column moved
    # and again with new price data and a new fixed value
    _price(date(2026, 11, 30), 1.69, source='other_bulletin', span=30)
    AppConfig.set('fuel_price_fallback', '1.99')
    B.run_once(fetch=False, now=NOW)
    assert _charges_now() == before


def test_the_run_refuses_to_save_a_changed_charge(app, monkeypatch):
    v = _car()
    c = _charge(v, date(2026, 12, 2), cost=9.87)
    real = C.resolve

    def resolve(charge, vehicle=None, **kw):
        charge.total_cost = 0.01                     # a bug that would touch money
        return real(charge, vehicle, **kw)
    monkeypatch.setattr(C, 'resolve', resolve)
    st = B.run_once(fetch=False, now=NOW)
    assert 'must not change charges' in (st['last_error'] or '')
    db.session.expire_all()
    assert db.session.get(Charge, c.id).total_cost == 9.87
    assert ChargeFuelRef.query.count() == 0


def test_a_price_typed_by_hand_stays(app):
    v = _car()
    _price(date(2026, 11, 30), 1.72, span=30)
    c = _charge(v, date(2026, 12, 2))
    ref = C.resolve(c, v)
    ref.price_local = ref.price_app = 1.555
    ref.source, ref.inputs_hash = 'manual', 'typed'
    C.store_ref(c.id, ref)
    st = B.run_once(fetch=False, now=NOW)
    row = _ref(c.id)
    assert row.source == 'manual' and row.price_app == 1.555 and st['kept'] == 1
    assert ChargeFuelRefLog.query.count() == 0
    # even an edit of the charge leaves a typed price alone
    B.install_hooks()
    db.session.get(Charge, c.id).date = date(2026, 12, 3)
    db.session.commit()
    B.run_once(fetch=False, now=NOW)
    assert _ref(c.id).price_app == 1.555


def test_a_figure_is_kept_new_data_only_improves_it_and_every_change_is_logged(app):
    v = _car()
    _price(date(2026, 11, 30), 1.72, span=30)
    c = _charge(v, date(2026, 12, 2))
    billed = _charge(v, date(2026, 12, 2), lat=HERE[0] + 0.001)
    billed.invoice_mark = 'price'
    db.session.commit()
    B.run_once(fetch=False, now=NOW)
    assert _ref(c.id).level == 'country' and _ref(c.id).price_app == 1.72
    assert ChargeFuelRefLog.query.count() == 0      # a first fill is no change
    # a second country figure arrives: the stored one stays
    _price(date(2026, 11, 30), 1.80, source='other_bulletin', span=30)
    st = B.run_once(fetch=False, now=NOW)
    assert _ref(c.id).price_app == 1.72 and st['updated'] == 0
    assert ChargeFuelRefLog.query.count() == 0
    # a station price of the charge day is more exact: it replaces, and says so
    _price(date(2026, 12, 2), 1.659, level='station', source='station_test', span=0,
           lat=HERE[0], lon=HERE[1])
    st = B.run_once(fetch=False, now=NOW)
    row = _ref(c.id)
    assert row.level == 'station' and row.price_app == 1.659
    log = ChargeFuelRefLog.query.filter_by(charge_id=c.id).all()
    assert [(x.reason, x.old_price, x.old_level, x.new_price, x.new_level) for x in log] == \
        [('better', 1.72, 'country', 1.659, 'station')]
    # a billed charge keeps its figure even then
    assert _ref(billed.id).level == 'country' and _ref(billed.id).price_app == 1.72
    assert ChargeFuelRefLog.query.filter_by(charge_id=billed.id).count() == 0


def test_an_edited_charge_or_another_fuel_gets_the_new_answer(app):
    B.install_hooks()
    v = _car()
    _price(date(2026, 11, 1), 1.61, span=6)
    _price(date(2026, 12, 1), 1.74, span=6)
    c = _charge(v, date(2026, 11, 3))
    B.run_once(fetch=False, now=NOW)
    assert _ref(c.id).price_app == 1.61
    db.session.get(Charge, c.id).date = date(2026, 12, 3)   # the user corrects the day
    db.session.commit()
    assert _ref(c.id).inputs_hash == B.EDITED
    B.run_once(fetch=False, now=NOW)
    assert _ref(c.id).price_app == 1.74
    assert [x.reason for x in ChargeFuelRefLog.query.all()] == ['inputs']


def test_a_second_run_over_the_same_charges_changes_nothing(app):
    v = _car()
    _price(date(2026, 11, 30), 1.72, span=30)
    for i in range(30):
        _charge(v, date(2026, 12, 1) + timedelta(days=i % 20), cost=5.0 + i)
    _charge(v, date(2025, 1, 1))                     # fixed value
    B.run_once(fetch=False, now=NOW)
    refs, charges, logs = _refs_now(), _charges_now(), ChargeFuelRefLog.query.count()
    st = B.run_once(fetch=False, now=NOW + timedelta(days=1))
    assert st['updated'] == 0 and st['kept'] == 0
    assert _refs_now() == refs and _charges_now() == charges
    assert ChargeFuelRefLog.query.count() == logs
    # also after new price data that changes no answer
    _price(date(2026, 11, 30), 1.91, source='other_bulletin', span=30)
    B.run_once(fetch=False, now=NOW)
    once = _refs_now()
    B.run_once(fetch=False, now=NOW)
    assert _refs_now() == once and ChargeFuelRefLog.query.count() == logs


def test_two_triggers_at_the_same_moment_make_one_run(app, monkeypatch):
    v = _car()
    for i in range(5):
        _charge(v, date(2026, 12, 1) + timedelta(days=i))
    inner = []
    real = C.resolve

    def resolve(charge, vehicle=None, **kw):
        if not inner:
            inner.append(B.run_once(fetch=False, now=NOW))   # a second trigger mid-run
        return real(charge, vehicle, **kw)
    monkeypatch.setattr(C, 'resolve', resolve)
    st = B.run_once(fetch=False, now=NOW)
    assert inner[0].get('busy') is True
    assert st['phase'] == 'idle' and st['updated'] == 5 and ChargeFuelRef.query.count() == 5
    # and two kicks at once start one thread
    B.give_consent(NOW)
    app._fuel_backfill_threads = True
    _NoThread.made = []
    monkeypatch.setattr(B.threading, 'Thread', _NoThread)
    assert B.kick(app, reason='sync', force=True) is True
    assert B.kick(app, reason='charge', force=True) is True
    assert _NoThread.made == ['fuel-backfill'] and B._again is True


def _file_app(tmp_path):
    a = Flask('filedb')
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///%s' % (tmp_path / 'ev_tracker.db')
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    return a


def test_a_copy_of_the_database_before_the_first_run(tmp_path, monkeypatch):
    monkeypatch.setattr(B, 'PAUSE_S', 0)
    a = _file_app(tmp_path)
    with a.app_context():
        db.create_all()
        S.finish(db)
        v = _car()
        c = _charge(v, date(2026, 12, 2), cost=4.56)
        B.run_once(fetch=False, now=NOW)
        copies = sorted((tmp_path / 'backups').iterdir())
        assert [p.name for p in copies] == ['ev_tracker-pre-fuel-price-20261220-120000.db']
        assert oct(os.stat(copies[0]).st_mode & 0o777) == '0o600'
        import sqlite3
        con = sqlite3.connect(copies[0])
        assert con.execute('SELECT total_cost FROM charges WHERE id=?', (c.id,)).fetchall() == [(4.56,)]
        assert con.execute('SELECT COUNT(*) FROM charge_fuel_ref').fetchone() == (0,)
        con.close()
        assert B.status()['backup_at'] == '2026-12-20T12:00:00'
        AppConfig.set('fuel_price_fallback', '1.99')
        B.run_once(fetch=False, now=NOW + timedelta(days=1))
        assert len(list((tmp_path / 'backups').iterdir())) == 1      # once
        db.session.remove()
        db.engine.dispose()


def test_no_recalculation_without_the_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(B, 'PAUSE_S', 0)
    from services import db_guard

    def broken(src, dst):
        raise OSError('disk full')
    monkeypatch.setattr(db_guard, 'copy_live_db', broken)
    a = _file_app(tmp_path)
    with a.app_context():
        db.create_all()
        S.finish(db)
        v = _car()
        _charge(v, date(2026, 12, 2))
        st = B.run_once(fetch=False, now=NOW)
        assert 'disk full' in st['last_error'] and not st.get('finished_at')
        assert ChargeFuelRef.query.count() == 0
        assert not AppConfig.get(B.BACKUP_KEY)
        db.session.remove()
        db.engine.dispose()

