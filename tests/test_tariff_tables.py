# -*- coding: utf-8 -*-
"""Tariff tables: tariffs / tariff_prices / tariff_fees and the one-time
carry-over from the three old app_config keys.

Real app, temporary database, invented data (the figures mirror a real case:
0.39 from the 12th to the 15th, 0.37 from the 16th, a monthly fee of 11.99
from the 12th).
"""
import json
import os
import sqlite3
import sys
import tempfile
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

OP = 'Testnetz'
OP2 = 'Beispielstrom'
FLAT_ONLY = 'Nurpauschal'
D = date.fromisoformat

OLD_TARIFFS = {OP: [{'id': 'a1', 'ab': '2026-12-12', 'bis': '2026-12-15', 'eur_kwh': 0.39, 'note': 'alt'},
                    {'id': 'a2', 'ab': '2026-12-16', 'bis': None, 'eur_kwh': 0.37, 'note': ''},
                    {'id': 'kaputt', 'ab': '', 'eur_kwh': 0.5}]}
OLD_FEES = {OP: [{'id': 'f1', 'ab': '2026-12-12', 'bis': None, 'eur': 11.99, 'note': '', 'check': False}],
            OP2: [{'id': 'f2', 'ab': '2025-01-01', 'bis': '2025-06-30', 'eur': 4.99, 'note': 'x', 'check': False},
                  {'id': 'f3', 'ab': '2026-01-01', 'bis': None, 'eur': 2.0, 'note': '', 'check': True}]}
OLD_FLAT = {OP: 0.39, OP2: 0.59, FLAT_ONLY: '0,45', 'Leer': 0}


@pytest.fixture
def data_dir():
    return tempfile.mkdtemp(prefix='evct-tariff-tables-')


@pytest.fixture
def app(fresh_app_modules, data_dir):
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=data_dir,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'tariff-tables-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


def _get(model, pk):
    from models.database import db
    return db.session.get(model, pk)


def _vid():
    from models.database import Vehicle
    return Vehicle.query.order_by(Vehicle.id.asc()).first().id


def _charge(day, op=OP, price=None, source=None, review=False, kwh=20.0):
    from models.database import Charge, db
    c = Charge(vehicle_id=_vid(), date=day, kwh_loaded=kwh, eur_per_kwh=price,
               operator=op, charge_type='AC', price_source=source, needs_review=review)
    c.calculate_fields()
    db.session.add(c)
    db.session.commit()
    return c


def _as_before_the_tables(fresh_charges=()):
    """Put the install back to "old version": the three JSON keys, empty
    tables, no marker."""
    from models.database import AppConfig, Tariff, TariffFee, TariffPrice, db
    from services import tariff_store
    TariffFee.query.delete()
    TariffPrice.query.delete()
    Tariff.query.delete()
    AppConfig.query.filter_by(key=tariff_store.MARKER_KEY).delete()
    db.session.commit()
    AppConfig.set('operator_tariffs', json.dumps(OLD_TARIFFS))
    AppConfig.set('operator_fee_periods', json.dumps(OLD_FEES))
    AppConfig.set('operator_prices', json.dumps(OLD_FLAT))


# ── the carry-over ────────────────────────────────────────────────────
def test_fresh_install_is_marked_and_empty(app):
    from models.database import AppConfig, Tariff
    from services import tariff_store
    assert tariff_store.is_migrated()
    assert json.loads(AppConfig.get(tariff_store.MARKER_KEY))['tariffs'] == 0
    assert Tariff.query.count() == 0


def test_migration_one_tariff_per_provider(app, data_dir):
    from models.database import AppConfig, Tariff, TariffFee, TariffPrice
    from services import tariff_store
    _as_before_the_tables()
    before = {k: AppConfig.get(k) for k in ('operator_tariffs', 'operator_fee_periods',
                                             'operator_prices')}
    s = tariff_store.migrate()
    assert s['tariffs'] == 3 and s['prices'] == 2 and s['fees'] == 3

    t = {x.issuer: x for x in Tariff.query.all()}
    assert set(t) == {OP, OP2, FLAT_ONLY}
    assert all(x.name == x.issuer and x.currency == 'EUR' and not x.archived for x in t.values())

    p = TariffPrice.query.filter_by(tariff_id=t[OP].id).order_by(TariffPrice.valid_from).all()
    assert [(r.valid_from, r.valid_to, r.per_kwh, r.scope, r.kind) for r in p] == [
        (D('2026-12-12'), D('2026-12-15'), 0.39, 'own', 'any'),
        (D('2026-12-16'), None, 0.37, 'own', 'any')]
    # the flat price only where the provider has no period
    flat = TariffPrice.query.filter(TariffPrice.valid_from.is_(None)).all()
    assert sorted((_get(Tariff, r.tariff_id).issuer, r.per_kwh, r.note) for r in flat) == [
        (OP2, 0.59, tariff_store.LEGACY_FLAT_NOTE), (FLAT_ONLY, 0.45, tariff_store.LEGACY_FLAT_NOTE)]

    f = {(_get(Tariff, r.tariff_id).issuer, r.valid_from): r for r in TariffFee.query.all()}
    assert f[(OP, D('2026-12-12'))].amount == 11.99 and f[(OP, D('2026-12-12'))].interval == 'month'
    assert f[(OP2, D('2026-01-01'))].check is True
    assert f[(OP2, D('2025-01-01'))].valid_to == D('2025-06-30')

    # old keys untouched (the way back), marker written, second run does nothing
    assert {k: AppConfig.get(k) for k in before} == before
    assert tariff_store.migrate() is None
    assert TariffPrice.query.count() == 4 and TariffFee.query.count() == 3

    # safety copy through the backup API: a complete, standalone database
    assert s['backup'] and os.path.isfile(s['backup'])
    assert os.path.dirname(s['backup']) == os.path.join(data_dir, 'backups')
    with sqlite3.connect(s['backup']) as con:
        old = con.execute("SELECT value FROM app_config WHERE key='operator_tariffs'").fetchone()[0]
        assert json.loads(old) == OLD_TARIFFS
        assert con.execute("SELECT COUNT(*) FROM tariffs").fetchone()[0] == 0


def test_figures_are_the_same_after_the_carry_over(app):
    from services import operator_fees as fees, operator_tariffs as tar
    _as_before_the_tables()
    from services import tariff_store
    tariff_store.migrate()
    assert tar.price_for(OP, D('2026-12-12')) == 0.39
    assert tar.price_for(OP.upper(), D('2026-12-15')) == 0.39
    assert tar.price_for(OP, D('2026-12-16')) == 0.37
    assert tar.price_for(OP, D('2026-12-11')) is None
    assert tar.price_for(OP2, D('2026-12-16')) is None        # a flat price is no tariff
    # 8 of 31 days of 11.99 = 3.09; the period waiting for review counts nothing
    assert fees.total('2026-12-01', '2026-12-31', today=D('2026-12-19')) == 3.09
    assert fees.by_month('2025-01-01', '2025-12-31', today=D('2026-12-19')) == {
        (2025, m): 4.99 for m in range(1, 7)}
    assert [op for op, _ in fees.to_review()] == [OP2]
    loaded = tar.load()
    assert list(loaded) == [OP] and [r['eur_kwh'] for r in loaded[OP]] == [0.39, 0.37]


def test_charge_priced_from_a_tariff_keeps_its_rule(app):
    from models.database import Charge, db
    from services import operator_tariffs as tar, tariff_store
    _as_before_the_tables()
    c = _charge(D('2026-12-13'), price=0.39, source='tariff')
    typed = _charge(D('2026-12-13'), price=0.55)
    tariff_store.migrate()
    c, typed = db.session.get(Charge, c.id), db.session.get(Charge, typed.id)
    snap = json.loads(c.price_snapshot_json)
    assert c.tariff_id and c.tariff_price_id == snap['tariff_price_id']
    assert (snap['per_kwh'], snap['valid_from'], snap['valid_to'], snap['currency']) == (
        0.39, '2026-12-12', '2026-12-15', 'EUR')
    assert typed.tariff_id is None and typed.price_snapshot_json is None

    # the tariff changes later: the charge keeps price and snapshot
    pid = str(c.tariff_price_id)
    r, err = tar.edit(OP, pid, '2026-12-12', '0,45', bis='2026-12-15')
    assert err is None
    c = db.session.get(Charge, c.id)
    assert c.eur_per_kwh == 0.39 and json.loads(c.price_snapshot_json)['per_kwh'] == 0.39


def test_open_charge_gets_tariff_and_snapshot(app):
    from models.database import Charge, db
    from services import operator_tariffs as tar
    tar.add(OP, '2026-12-16', '0,37')
    c = _charge(D('2026-12-19'), review=True)
    assert tar.fill_open_charges() == 1
    c = db.session.get(Charge, c.id)
    snap = json.loads(c.price_snapshot_json)
    assert c.eur_per_kwh == 0.37 and c.price_source == 'tariff'
    assert snap['per_kwh'] == 0.37 and snap['issuer'] == OP and c.tariff_price_id


def test_a_person_changing_the_price_drops_the_rule(app):
    from models.database import Charge, db
    from services import operator_tariffs as tar, tariff_store
    tar.add(OP, '2026-12-16', '0,37')
    c = _charge(D('2026-12-19'), review=True)
    tar.fill_open_charges()
    c = db.session.get(Charge, c.id)
    c.price_source = None
    tariff_store.stamp_charge(c, None, None)
    db.session.commit()
    c = db.session.get(Charge, c.id)
    assert c.tariff_price_id is None and c.price_snapshot_json is None and c.tariff_id


def test_editing_writes_the_tables_and_ids_round_trip(app):
    from models.database import TariffFee, TariffPrice
    from services import operator_fees as fees, operator_tariffs as tar
    p, err = tar.add(OP, '2026-12-16', '0,37')
    assert err is None and _get(TariffPrice, int(p['id'])).per_kwh == 0.37
    f, err = fees.add(OP, '2026-12-12', '11,99')
    assert err is None and _get(TariffFee, int(f['id'])).amount == 11.99
    # both live in the same tariff of the provider
    assert _get(TariffPrice, int(p['id'])).tariff_id == _get(TariffFee, int(f['id'])).tariff_id
    # the whole-list save of the invoice import still works (new id → new row)
    data = fees.load()
    data[OP].append({'id': 'neu12345', 'ab': '2027-02-01', 'bis': '2027-02-28', 'eur': 3.0,
                     'note': 'invoice', 'check': True})
    fees.save(data)
    rows = fees.load()[OP]
    assert len(rows) == 2 and rows[1]['check'] is True and rows[1]['id'].isdigit()
    assert fees.delete(OP, rows[1]['id']) is True and len(fees.load()[OP]) == 1


def test_yearly_fee_counts_a_twelfth_per_month(app):
    from models.database import TariffFee, db
    from services import operator_fees as fees, tariff_store
    t = tariff_store.tariff_for(OP, create=True)
    db.session.add(TariffFee(tariff_id=t.id, amount=120.0, interval='year',
                             valid_from=D('2027-01-01'), valid_to=D('2027-12-31')))
    db.session.commit()
    assert fees.total('2027-01-01', '2027-12-31', today=D('2028-01-01')) == 120.0
    assert fees.by_month('2027-03-01', '2027-03-31', today=D('2028-01-01')) == {(2027, 3): 10.0}


def test_flat_list_is_mirrored(app):
    from models.database import TariffPrice
    from services import operator_tariffs as tar, tariff_store
    tar.add(OP, '2026-12-16', '0,37')
    tariff_store.sync_flat_prices({OP: 0.39, OP2: '0,59'})
    assert tariff_store.flat_price_map() == {OP2: 0.59}          # OP has a dated price
    tariff_store.sync_flat_prices({OP2: 0.61})
    assert tariff_store.flat_price_map() == {OP2: 0.61}
    tariff_store.sync_flat_prices({})
    assert tariff_store.flat_price_map() == {}
    assert TariffPrice.query.filter(TariffPrice.valid_from.isnot(None)).count() == 1


def test_settings_save_mirrors_the_flat_list(app):
    from services import tariff_store
    c = app.test_client()
    r = c.post('/settings', data={'action': 'save_operators', 'op_name': [OP2],
                                  'op_price': ['0,59'], 'op_builtin': ['0'],
                                  'return_section': 'sec-operators'})
    assert r.status_code in (200, 302)
    assert tariff_store.flat_price_map().get(OP2) == 0.59


# ── an existing database from before the tables ──────────────────────
def test_upgrade_of_an_old_database(fresh_app_modules, data_dir):
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=data_dir,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'tariff-tables-test')
    from app import create_app
    a = create_app()
    with a.app_context():
        from models.database import AppConfig, Charge, Vehicle, db
        from sqlalchemy import text
        vid = Vehicle.query.order_by(Vehicle.id.asc()).first().id
        db.session.add(Charge(vehicle_id=vid, date=D('2026-12-17'), kwh_loaded=10.0,
                              eur_per_kwh=0.37, operator=OP, price_source='tariff'))
        db.session.commit()
        AppConfig.set('operator_tariffs', json.dumps(OLD_TARIFFS))
        AppConfig.set('operator_fee_periods', json.dumps(OLD_FEES))
        AppConfig.set('operator_prices', json.dumps(OLD_FLAT))
        AppConfig.query.filter_by(key='tariff_tables_v1').delete()
        db.session.commit()
        db.session.execute(text('DROP INDEX IF EXISTS ix_charges_tariff_id'))
        for col in ('tariff_id', 'tariff_price_id', 'price_snapshot_json',
                    'operator_source', 'operator_confidence'):
            db.session.execute(text(f'ALTER TABLE charges DROP COLUMN {col}'))
        for tbl in ('tariff_fees', 'tariff_prices', 'tariffs'):
            db.session.execute(text(f'DROP TABLE {tbl}'))
        db.session.commit()
        db.session.remove()
        db.engine.dispose()

    b = create_app()            # the new version starts on the old database
    with b.app_context():
        from models.database import Charge, db
        from services import operator_fees as fees, operator_tariffs as tar, tariff_store
        assert tariff_store.is_migrated()
        assert tar.price_for(OP, D('2026-12-17')) == 0.37
        assert fees.total('2026-12-01', '2026-12-31', today=D('2026-12-19')) == 3.09
        c = Charge.query.filter_by(operator=OP).first()
        assert c.tariff_price_id and json.loads(c.price_snapshot_json)['per_kwh'] == 0.37
        assert c.operator_source is None and c.operator_confidence is None
        db.session.remove()
