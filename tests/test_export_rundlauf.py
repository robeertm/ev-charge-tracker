# -*- coding: utf-8 -*-
"""Export, then import into a fresh instance: what arrives, field by field.

The import test bench (``test_import_pruefstand.py``) pins the import paths
against bad files, ``test_sicherung_rund.py`` the backup file itself. This
file closes the loop between the two: every export the app offers is
downloaded from one instance through its route and handed to the matching
import route of an empty second instance.

| Export                                    | Import into a fresh instance      |
|-------------------------------------------|-----------------------------------|
| GET /api/backup/export (all tables)       | POST /api/backup/import           |
| GET /api/charges/export.csv / .xlsx,      | POST /api/charges/import/preview, |
| GET /api/export/csv (same file)           | .../apply                         |
| the same CSV, older import                | POST /settings (import_csv)       |
| GET /api/discounts/export.csv             | POST /api/discounts/import        |
| trips CSV/GPX, energy CSV, PDF reports    | none: export only                 |

Only the backup moves an instance without loss. What the other ways drop is
listed below as ``..._LOST`` and asserted exactly: a column added to a table
without being added to an export, or a fix that closes a gap, turns a test
red until the list is updated.
"""
import csv
import io
import os
import sqlite3
from datetime import date, datetime

import pytest

from test_sicherung_rund import ROWS, _dump, _fill, _table_report

PURGE = ('app', 'config', 'models', 'services', 'import_gsheet')
XHR = {'X-Requested-With': 'XMLHttpRequest', 'X-EV-Request': '1'}

# Charge columns the charge sheet (CSV/XLSX) does not carry. The id of the
# new row is the database's own and is not compared.
SHEET_LOST = {
    # where the price came from (tariff, estimate, invoice)
    'price_source', 'tariff_id', 'tariff_price_id', 'price_snapshot_json',
    'price_quality', 'price_basis_json',
    'invoice_mark', 'invoice_item_id',
    # review state and links
    'needs_review', 'review_reason', 'wallbox_charge_id',
    # operator detection, CO2 bookkeeping, currency, creation time
    'operator_source', 'operator_confidence', 'co2_estimated',
    'co2_attempts', 'currency', 'created_at',
}
# An estimated price is left empty in the sheet on purpose, and with it the
# mark that it was one.
SHEET_LOST_ESTIMATED = {'eur_per_kwh', 'total_cost', 'gross_cost', 'cost_estimated'}

# What the older CSV import (settings page) loses on top of that.
LEGACY_LOST_EXTRA = {
    'vehicle_id', 'charge_end_hour', 'charge_start_min', 'charge_end_min',
    'start_fee_eur', 'blocking_fee_eur', 'discount_eur', 'gross_cost',
    # text cells that begin like a formula keep the export's apostrophe
    'operator', 'location_name', 'notes',
}


# ── instances ─────────────────────────────────────────────────────────
@pytest.fixture
def instance(fresh_app_modules, tmp_path, monkeypatch):
    """``instance(name)`` boots the app on its own data folder. Only the one
    booted last is usable: the modules are imported afresh each time."""
    def boot(name):
        d = tmp_path / name
        d.mkdir(exist_ok=True)
        fresh_app_modules(PURGE, EV_DATA_DIR=str(d),
                          SECRET_KEY=os.environ.get('SECRET_KEY') or 'rundlauf')
        from app import create_app
        from services import co2_backfill, restart_service, setup_service
        # no wizard, no network, no restart of the test process
        monkeypatch.setattr(setup_service, 'is_setup_pending', lambda: False)
        monkeypatch.setattr(co2_backfill, 'start_backfill', lambda *a, **k: False)
        monkeypatch.setattr(restart_service, 'schedule_restart', lambda *a, **k: None)
        app = create_app()
        app.config['TESTING'] = True
        app.data_dir = d
        return app
    return boot


def _get(app, url):
    r = app.test_client().get(url)
    assert r.status_code == 200, (url, r.status_code)
    return r.data


def _upload(app, url, field, payload, filename, **form):
    data = {field: (io.BytesIO(payload), filename), **form}
    return app.test_client().post(url, data=data, headers=XHR,
                                  content_type='multipart/form-data')


def _rows(model, key='id'):
    return {getattr(o, key): {c.name: getattr(o, c.name) for c in model.__table__.columns}
            for o in model.query.all()}


# ── 1. backup file: every table ───────────────────────────────────────
def test_backup_export_then_import_keeps_every_table(instance, tmp_path):
    a = instance('source')
    live = a.data_dir / 'ev_tracker.db'
    with a.app_context():
        from models.database import db
        db.session.remove()
        db.engine.dispose()
    con = sqlite3.connect(live)
    _fill(con)
    con.close()
    source = _dump(live)
    assert source and all(len(r) == ROWS for r in source.values())
    payload = _get(a, '/api/backup/export')
    exported = tmp_path / 'download.db'
    exported.write_bytes(payload)
    assert _dump(exported) == source, 'the download differs from the instance'

    b = instance('fresh')
    r = _upload(b, '/api/backup/import', 'backup', payload, 'b.db')
    assert r.status_code == 200 and r.get_json()['ok'] is True
    arrived = _dump(b.data_dir / 'ev_tracker.db')
    _table_report('backup export -> import', source, arrived)
    assert set(arrived) == set(source)
    for t in source:
        assert arrived[t] == source[t], f'{t}: differs after import'


# ── 2. charge sheet and older CSV import ──────────────────────────────
CARS = ((1, 'Car one', 64.0), (2, 'Car two', 38.5))


def _add_cars(db, Vehicle):
    Vehicle.query.delete()
    for vid, name, kwh in CARS:
        db.session.add(Vehicle(id=vid, name=name, battery_kwh=kwh, is_archived=False))
    db.session.commit()


def _seed_charges(app):
    """Three invented charges with every column set; returns them by date."""
    with app.app_context():
        from models.database import db, Charge, Vehicle
        _add_cars(db, Vehicle)
        extras = dict(
            price_source='tariff', tariff_id=7, tariff_price_id=8,
            price_snapshot_json='{"per_kwh": 0.49}', price_quality='exact',
            price_basis_json='{"n": 3}', invoice_mark='ok', invoice_item_id=5,
            needs_review=True, review_reason='price_unknown', wallbox_charge_id=9,
            operator_source='station', operator_confidence='high',
            co2_estimated=True, co2_attempts=2, currency='CHF',
            created_at=datetime(2025, 1, 2, 3, 4, 5))
        specs = (
            dict(vehicle_id=1, date=date(2026, 3, 1), charge_hour=0,
                 charge_start_min=5, charge_end_hour=2, charge_end_min=45,
                 odometer=12345, charge_type='AC', kwh_loaded=21.537,
                 eur_per_kwh=0.3125, start_fee_eur=0.35, blocking_fee_eur=1.2,
                 discount_eur=0.5, soc_from=12, soc_to=47, co2_g_per_kwh=321,
                 operator='=Example; "Net"', location_name='Mühle & Söhne',
                 location_lat=12.345678, location_lon=-1.000001,
                 notes='first line\nsecond; line, "quoted"'),
            dict(vehicle_id=2, date=date(2026, 3, 2), charge_hour=23,
                 charge_start_min=59, charge_end_hour=23, charge_end_min=59,
                 odometer=0, charge_type='DC', kwh_loaded=30.0, eur_per_kwh=0.59,
                 start_fee_eur=0.0, blocking_fee_eur=0.0, discount_eur=0.0,
                 soc_from=0, soc_to=80, co2_g_per_kwh=0, operator='+plus',
                 location_name='-minus', location_lat=0.0, location_lon=0.0,
                 notes='@at'),
            dict(vehicle_id=1, date=date(2026, 3, 3), charge_hour=8,
                 charge_start_min=30, charge_end_hour=9, charge_end_min=15,
                 odometer=12500, charge_type='PV', kwh_loaded=7.25,
                 eur_per_kwh=0.08, start_fee_eur=0.1, blocking_fee_eur=0.2,
                 discount_eur=0.05, soc_from=40, soc_to=52, co2_g_per_kwh=41,
                 operator='Home', location_name='Home', location_lat=1.5,
                 location_lon=2.5, notes='estimated', cost_estimated=True),
        )
        kwh = {vid: k for vid, _n, k in CARS}
        for spec in specs:
            c = Charge(**{**extras, 'cost_estimated': False, **spec})
            c.calculate_fields(kwh[c.vehicle_id], 0.9)
            db.session.add(c)
        db.session.commit()
        return _rows(Charge, 'date')


def _lost(source, arrived):
    """{date: columns whose value did not arrive} — ``id`` left out."""
    assert set(arrived) == set(source), 'a charge did not arrive'
    out = {}
    for day, want in source.items():
        got = arrived[day]
        out[day] = {
            col for col, v in want.items()
            if col != 'id' and not (
                got[col] == pytest.approx(v, abs=5e-3)
                if isinstance(v, float) and got[col] is not None else got[col] == v)}
    return out


def _without_id(payload, kind):
    """The sheet as a person prepares it for a fresh instance."""
    if kind == 'xlsx':
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(payload))
        ws = wb.worksheets[0]
        assert ws['A1'].value == 'id'
        ws.delete_cols(1)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
    rows = list(csv.reader(io.StringIO(payload.decode('utf-8-sig')), delimiter=';'))
    assert rows[0][0] == 'id'
    out = io.StringIO()
    csv.writer(out, delimiter=';', lineterminator='\r\n').writerows(r[1:] for r in rows)
    return out.getvalue().encode('utf-8-sig')


SHEETS = [('/api/charges/export.csv', 'csv', True),
          ('/api/charges/export.csv', 'csv', False),
          ('/api/export/csv', 'csv', False),
          ('/api/charges/export.xlsx', 'xlsx', False)]


@pytest.mark.parametrize('url,kind,comma', SHEETS)
def test_charge_sheet_into_a_fresh_instance(instance, monkeypatch, url, kind, comma):
    if kind == 'xlsx':
        pytest.importorskip('openpyxl')
    a = instance('source')
    source = _seed_charges(a)
    from services import charge_sheet
    monkeypatch.setattr(charge_sheet, 'decimal_comma_for', lambda lang: comma)
    payload = _get(a, url)

    b = instance('fresh')
    with b.app_context():
        from models.database import db, Charge, Vehicle
        _add_cars(db, Vehicle)          # cars are in no export but the backup
    name = f'charges.{kind}'
    prepared = _without_id(payload, kind)
    plan = _upload(b, '/api/charges/import/preview', 'sheet_file', prepared, name).get_json()
    assert plan['summary']['new'] == 3 and plan['summary']['invalid'] == 0, plan
    r = _upload(b, '/api/charges/import/apply', 'sheet_file', prepared, name,
                fingerprint=plan['fingerprint'])
    assert r.status_code == 200, r.get_json()
    with b.app_context():
        from models.database import Charge
        arrived = _rows(Charge, 'date')
    lost = _lost(source, arrived)
    # currency, created_at … may or may not be refilled by a default; the
    # point is that the source value is gone
    assert lost[date(2026, 3, 1)] == SHEET_LOST
    assert lost[date(2026, 3, 2)] == SHEET_LOST
    assert lost[date(2026, 3, 3)] == SHEET_LOST | SHEET_LOST_ESTIMATED


def test_untouched_sheet_is_refused_by_a_fresh_instance(instance):
    """Finding: rows are matched by ID, and a fresh instance knows none of
    them. The file only goes in after the ``id`` column was removed."""
    a = instance('source')
    _seed_charges(a)
    payload = _get(a, '/api/charges/export.csv')
    b = instance('fresh')
    with b.app_context():
        from models.database import db, Vehicle
        _add_cars(db, Vehicle)
    plan = _upload(b, '/api/charges/import/preview', 'sheet_file', payload,
                   'c.csv').get_json()
    assert plan['summary']['invalid'] == 3 and plan['summary']['new'] == 0
    assert {e['field'] for r in plan['rows'] for e in r['errors']} == {'id'}


def test_sheet_without_the_cars_is_refused(instance):
    """Finding: the sheet names each car, but no import creates one."""
    a = instance('source')
    _seed_charges(a)
    payload = _without_id(_get(a, '/api/charges/export.csv'), 'csv')
    b = instance('fresh')
    with b.app_context():
        from models.database import db, Vehicle
        Vehicle.query.delete()
        db.session.commit()
    plan = _upload(b, '/api/charges/import/preview', 'sheet_file', payload,
                   'c.csv').get_json()
    assert plan['summary']['invalid'] == 3
    assert {e['field'] for r in plan['rows'] for e in r['errors']} == {'vehicle_id'}


def test_older_csv_import_of_the_export(instance):
    """The settings page's CSV import takes the untouched export, but puts
    every charge on one car, drops minutes, end hour and fees and leaves the
    export's formula mask in the texts."""
    a = instance('source')
    source = _seed_charges(a)
    payload = _get(a, '/api/charges/export.csv')
    b = instance('fresh')
    with b.app_context():
        from models.database import db, Vehicle
        _add_cars(db, Vehicle)
    r = _upload(b, '/settings', 'csv_file', payload, 'c.csv',
                action='import_csv', import_mode='skip')
    assert r.status_code in (200, 302)
    with b.app_context():
        from models.database import Charge
        arrived = _rows(Charge, 'date')
    lost = _lost(source, arrived)
    union = set().union(*lost.values())
    # the price is estimated again right after this import, so the mark is back
    assert union == (SHEET_LOST | SHEET_LOST_ESTIMATED | LEGACY_LOST_EXTRA) - {'cost_estimated'}, union
    # Finding: the texts differ only by that apostrophe
    for day, want in source.items():
        for col in ('operator', 'location_name', 'notes'):
            mask = "'" if want[col][0] in '=+-@' else ''
            assert arrived[day][col] == mask + want[col], (day, col)


# ── 3. discounts ──────────────────────────────────────────────────────
def test_discount_export_into_a_fresh_instance(instance):
    a = instance('source')
    with a.app_context():
        from models.database import db, Discount, DiscountEntry
        from services.discounts import KINDS, ENTRY_TYPES
        for i, kind in enumerate(KINDS, start=1):
            db.session.add(Discount(
                id=i, uid=f'd{i}', operator=f'=Net {i}', kind=kind, label='La;bel',
                note='two\nlines', percent=12.5, max_eur=20.0, points_eur=0.01,
                valid_until=date(2027, 5, 6)))
        db.session.flush()
        for i, etype in enumerate(ENTRY_TYPES, start=1):
            db.session.add(DiscountEntry(
                uid=f'e{i}', discount_id=1, entry_type=etype, date=date(2026, 4, i),
                delta=-2.5, eur=1.25, charge_id=11, note='-note'))
        db.session.commit()
        src_d, src_e = _rows(Discount, 'uid'), _rows(DiscountEntry, 'uid')
    payload = _get(a, '/api/discounts/export.csv')

    b = instance('fresh')
    r = _upload(b, '/api/discounts/import', 'discounts_file', payload, 'd.csv')
    assert r.status_code in (200, 302)
    with b.app_context():
        from models.database import Discount, DiscountEntry
        got_d, got_e = _rows(Discount, 'uid'), _rows(DiscountEntry, 'uid')

    def lost(source, arrived):
        assert set(arrived) == set(source)
        return {c for k, row in source.items() for c, v in row.items()
                if arrived[k][c] != v}
    # ids are local (the uid is the identity), the link to the charge is
    # dropped on purpose
    assert lost(src_d, got_d) <= {'id', 'created_at'}
    assert lost(src_e, got_e) - {'id', 'discount_id'} == {'charge_id', 'created_at'}


# ── 4. which table travels which way ──────────────────────────────────
def test_every_table_has_a_way_and_every_charge_column_a_verdict(instance):
    """The backup carries every table; the other exports only these. A new
    charge column must be put in the sheet or in ``SHEET_LOST``."""
    a = instance('source')
    with a.app_context():
        from models.database import db, Charge
        from services import charge_sheet as S
        tables = set(db.metadata.tables)
        columns = {c.name for c in Charge.__table__.columns}
    carried = {S.attr_of(c) for c in S.COLUMN_NAMES} & columns
    # derived on import from what the sheet carries
    carried |= {'gross_cost'}
    assert columns - carried - {'id'} == SHEET_LOST | {'cost_estimated'}
    partly = {'charges': 'charge sheet', 'discounts': 'discount CSV',
              'discount_entries': 'discount CSV'}
    print('\n'.join(['%-24s %-8s %s' % ('table', 'backup', 'other export with import')]
                    + ['%-24s %-8s %s' % (t, 'all', partly.get(t, '-'))
                       for t in sorted(tables)]))
    assert set(partly) <= tables
