# -*- coding: utf-8 -*-
"""Import test bench: every import path x its failure cases.

Paths (code -> where it is pinned):

| Path                               | Entry                          | Pinned in                     |
|------------------------------------|--------------------------------|-------------------------------|
| own backup (SQLite file)           | POST /api/backup/import        | here (section 3)              |
| legacy CSV, header/positional      | import_gsheet.import_csv_data  | test_import_csv.py + here (1) |
| charge sheet (CSV/XLSX round trip) | services.charge_sheet          | test_charge_sheet.py + here(2)|
| charging invoice (JSON API)        | /api/import/charging-invoice   | test_invoice_import.py        |
| XPENG Data Act export              | services.data_act              | test_data_act.py              |
| XPENG app / live import            | services.xpeng_app_import      | test_xpeng_live_import.py     |
| Leapmotor Mate CSV exports         | services.leapmotor_mate_import | test_leapmotor_mate.py        |
| Renault / Dacia charging log       | services.renault_charge_import | test_renault_charges.py       |

Synthetic sample files live in tests/daten/import/ (no real data).
All-or-nothing is pinned where the path promises it (backup, charge sheet).
Known gaps are marked xfail (see ``Finding`` tests) and reported, not fixed
here: the files involved belong to other open orders.
"""
import io
import json
import os
import sqlite3
import sys
from datetime import date

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'daten', 'import')
LANGS = ('de', 'en', 'es', 'fr', 'it', 'nl')


def _raw(name):
    with open(os.path.join(DATA, name), 'rb') as fh:
        return fh.read()


def _text(name):
    return io.StringIO(_raw(name).decode('utf-8-sig'))


@pytest.fixture
def env(tmp_path, monkeypatch):
    import config
    import import_gsheet as G
    from models.database import db, Charge, Vehicle
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
        car = Vehicle()
        car.name, car.is_archived = 'Bench car', False
        db.session.add(car)
        db.session.commit()

        class E:
            pass
        e = E()
        e.G, e.db, e.Charge, e.tmp = G, db, Charge, tmp_path
        e.car_id = car.id
        yield e
        db.session.remove()
        db.drop_all()


# ── 1. legacy CSV ─────────────────────────────────────────────────────
@pytest.mark.parametrize('name,n,kwh', [
    ('csv_de_semikolon.csv', 2, 51.5),        # ; and decimal comma
    ('csv_en_komma_punkt.csv', 2, 1052.0),    # , and decimal point, "1,030.5"
])
def test_sample_formats_import_alike(env, name, n, kwh):
    r = env.G.import_csv_data(_text(name))
    assert r['imported'] == n and r['errors'] == []
    assert round(r['total_kwh'], 1) == kwh


def test_wrong_columns_import_nothing_and_say_nothing_wrong(env):
    r = env.G.import_csv_data(_text('csv_falsche_spalten.csv'))
    assert r['imported'] == 0 and env.Charge.query.count() == 0


def test_bad_rows_are_skipped_the_good_one_stays(env):
    """No date / ISO datetime with zone offset are refused, never guessed
    into another day; a non-numeric kWh row does not poison the file."""
    r = env.G.import_csv_data(_text('csv_kaputte_zeilen.csv'))
    days = sorted(c.date for c in env.Charge.query.all())
    assert date(2026, 10, 1) in days
    assert date(2026, 10, 3) not in days          # zone-offset ISO: not guessed
    assert r['imported'] == len(days) <= 2
    assert env.Charge.query.filter(env.Charge.kwh_loaded > 1000).count() == 0


def test_duplicates_in_file_count_once(env):
    r = env.G.import_csv_data(_text('csv_doppelt.csv'))
    assert r['imported'] == 1 and r['skipped_dup'] == 1


def test_empty_and_binary_file_do_not_crash_or_write(env):
    for name in ('leer.csv', 'binaer.bin'):
        data = _raw(name).decode('utf-8', errors='replace')
        r = env.G.import_csv_data(io.StringIO(data))
        assert r['imported'] == 0
    assert env.Charge.query.count() == 0


def test_second_import_of_same_file_changes_nothing(env):
    env.G.import_csv_data(_text('csv_de_semikolon.csv'))
    r = env.G.import_csv_data(_text('csv_de_semikolon.csv'))
    assert r['imported'] == 0 and env.Charge.query.count() == 2


# ── 2. charge sheet ───────────────────────────────────────────────────
@pytest.fixture
def sheet(env):
    from services import charge_sheet as S
    return S


def _plan(S, raw, vid=None):
    return S.build_plan(raw, default_vehicle_id=vid, battery_kwh_fn=lambda v: 64.0,
                        efficiency_fn=lambda v: 0.9, today=date(2026, 12, 1))


@pytest.mark.parametrize('name,code', [
    ('leer.csv', 'empty'),
    ('binaer.bin', 'unreadable'),
    ('csv_falsche_spalten.csv', 'no_header'),
])
def test_sheet_refuses_unusable_files_with_a_code(sheet, name, code):
    with pytest.raises(sheet.SheetError) as e:
        _plan(sheet, _raw(name))
    assert e.value.code == code


def test_sheet_bom_and_decimal_comma_read_as_the_number(env, sheet):
    plan = _plan(sheet, _raw('sheet_bom_dezimalkomma.csv'), env.car_id)
    assert plan['summary']['new'] == 1
    row = [r for r in plan['rows'] if r['status'] == 'new'][0]
    assert 21.5 in [v for v in row['values'].values() if isinstance(v, float)]


def test_sheet_apply_is_all_or_nothing(env, sheet, monkeypatch):
    """A failure in the middle of the write rolls everything back and
    leaves no half-finished journal file."""
    C = env.Charge
    base = C()
    base.date, base.kwh_loaded, base.charge_hour = date(2026, 9, 1), 10.0, 8
    base.vehicle_id = env.car_id
    env.db.session.add(base)
    env.db.session.commit()
    plan = _plan(sheet, _raw('sheet_bom_dezimalkomma.csv'), env.car_id)
    assert plan['summary']['new'] == 1
    boom = {'n': 0}
    real_flush = env.db.session.flush

    def bad_flush(*a, **k):
        real_flush(*a, **k)
        boom['n'] += 1
        raise RuntimeError('disk full')
    monkeypatch.setattr(env.db.session, 'flush', bad_flush)
    with pytest.raises(RuntimeError):
        sheet.apply_plan(plan, str(env.tmp / 'backups'))
    monkeypatch.undo()
    assert C.query.count() == 1
    assert not [f for f in os.listdir(env.tmp / 'backups')
                if f.startswith('charges-import-')]


# ── 3. own backup (route) ─────────────────────────────────────────────
@pytest.fixture
def app(fresh_app_modules, tmp_path):
    d = str(tmp_path / 'data')
    os.makedirs(d)
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'import-bench')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    a.config['DATA_DIR_FOR_TEST'] = d
    with a.app_context():
        yield a


def _sqlite_bytes(tmp_path, tables):
    p = tmp_path / 'up.db'
    c = sqlite3.connect(p)
    for t in tables:
        c.execute(f'CREATE TABLE {t} (id INTEGER PRIMARY KEY)')
    c.commit()
    c.close()
    return p.read_bytes()


def _post(app, payload, filename='b.db'):
    c = app.test_client()
    data = {}
    if payload is not None:
        data['backup'] = (io.BytesIO(payload), filename)
    return c.post('/api/backup/import', data=data,
                  content_type='multipart/form-data')


def _live(app):
    return os.path.join(app.config['DATA_DIR_FOR_TEST'], 'ev_tracker.db')


def _sig(path):
    with open(path, 'rb') as fh:
        return fh.read()


def test_backup_without_file_is_400(app):
    r = _post(app, None)
    assert r.status_code == 400 and r.get_json()['error']


def test_backup_not_sqlite_is_400_and_live_untouched(app, tmp_path):
    before = _sig(_live(app)) if os.path.isfile(_live(app)) else None
    r = _post(app, b'this is not a database' * 50)
    assert r.status_code == 400
    after = _sig(_live(app)) if os.path.isfile(_live(app)) else None
    assert before == after


def test_backup_without_core_tables_is_400_and_live_untouched(app, tmp_path):
    before = _sig(_live(app))
    r = _post(app, _sqlite_bytes(tmp_path, ['charges']))
    assert r.status_code == 400
    assert 'vehicle_syncs' in r.get_json()['error']
    assert _sig(_live(app)) == before
    assert not os.path.isdir(os.path.join(os.path.dirname(_live(app)), 'backups')) \
        or not os.listdir(os.path.join(os.path.dirname(_live(app)), 'backups'))


def test_backup_roundtrip_replaces_live_and_keeps_a_safety_copy(app, tmp_path, monkeypatch):
    from services import restart_service
    calls = []
    monkeypatch.setattr(restart_service, 'schedule_restart',
                        lambda *a, **k: calls.append(a))
    up = _sqlite_bytes(tmp_path, ['charges', 'app_config', 'vehicle_syncs'])
    r = _post(app, up)
    assert r.status_code == 200 and r.get_json()['ok'] is True
    assert calls, 'restart must be scheduled'
    con = sqlite3.connect(_live(app))
    names = {x[0] for x in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert names == {'charges', 'app_config', 'vehicle_syncs'}
    bdir = os.path.join(app.config['DATA_DIR_FOR_TEST'], 'backups')
    assert [f for f in os.listdir(bdir) if 'pre-import' in f]


# ── 4. messages in every language ─────────────────────────────────────
def _catalog(lang):
    with open(os.path.join(ROOT, 'translations', f'{lang}.json'), encoding='utf-8') as fh:
        return json.load(fh)


SHEET_CODES = ('empty', 'xlsx_unsupported', 'unreadable', 'too_many_rows',
               'no_header', 'too_large', 'forbidden', 'outdated', 'apply_failed')
ROUTE_KEYS = ('err.not_valid_sqlite', 'err.no_file_uploaded',
              'err.import_failed', 'err.db_file_not_found',
              'sheet.nothing_to_do', 'sheet.undo_none')


@pytest.mark.parametrize('lang', LANGS)
def test_import_error_messages_exist_in_every_language(lang):
    cat = _catalog(lang)
    keys = [f'sheet.err_file_{c}' for c in SHEET_CODES] + list(ROUTE_KEYS)
    missing = [k for k in keys if not (cat.get(k) or '').strip()]
    assert not missing, missing
    assert '{max}' in cat['sheet.err_file_too_many_rows']
    assert '{mb}' in cat['sheet.err_file_too_large']
    assert '{error}' in cat['err.import_failed']


def test_every_sheet_error_code_in_code_has_a_message():
    import re
    src = open(os.path.join(ROOT, 'services', 'charge_sheet.py'), encoding='utf-8').read()
    used = set(re.findall(r"SheetError\('([a-z_]+)'", src))
    assert used <= set(SHEET_CODES), used - set(SHEET_CODES)


# ── Findings (known gaps, reported not fixed) ─────────────────────────
@pytest.mark.xfail(strict=False, reason=(
    'Finding: api_backup_import returns hard-coded German for missing '
    'tables and for the success message (app.py); needs i18n keys.'))
def test_finding_backup_import_texts_are_not_hard_coded_german(app, tmp_path):
    src = open(os.path.join(ROOT, 'app.py'), encoding='utf-8').read()
    start = src.index('def api_backup_import')
    body = src[start:start + 6000]
    assert 'Datenbank-Struktur passt nicht' not in body
    assert 'Backup erfolgreich importiert' not in body


@pytest.mark.xfail(strict=False, reason=(
    'Finding: import_csv_data error rows read "Zeile N: ..." in German '
    'only (import_gsheet.py).'))
def test_finding_csv_row_errors_not_hard_coded_german():
    src = open(os.path.join(ROOT, 'import_gsheet.py'), encoding='utf-8').read()
    assert "f'Zeile {row_idx}" not in src
