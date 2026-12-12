# -*- coding: utf-8 -*-
"""CSV import (``import_gsheet.py``): the path that writes and deletes charges.

Coverage before this file: 21 %. The import is the one place that can
create hundreds of rows, patch existing ones, or wipe the table, and its
preview must promise exactly what the import then does. Pinned here:

* number / date / hour parsing in every notation the importers meet;
* delimiter and header detection, positional fallback, column override;
* the four modes: skip never touches existing rows, update only fills
  empty fields, append keeps duplicates, replace wipes -- and only after a
  backup exists;
* preview counts == import counts;
* imported rows belong to a vehicle (otherwise the per-vehicle dashboard
  never shows them) and one car's import never deletes or de-duplicates
  against another car's charges.
"""
import io
import os
import sqlite3
import sys
from datetime import date

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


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

        class E:
            pass
        e = E()
        e.G, e.db, e.Charge, e.Vehicle, e.tmp = G, db, Charge, Vehicle, tmp_path
        yield e
        db.session.remove()
        db.drop_all()


def _csv(text):
    return io.StringIO(text)


HEAD = "Datum;Uhrzeit;kWh;EUR/kWh;Kosten;Typ;km\n"


# ── parsing ────────────────────────────────────────────────────────────

def test_number_notations(env):
    f = env.G.parse_german_float
    assert f('1.234,56') == 1234.56
    assert f('0,29') == 0.29
    assert f('1.5') == 1.5
    assert f(' 12 ') == 12.0
    assert f('1,234.56') == 1234.56          # English thousands separator
    assert f('1,234,567.5') == 1234567.5
    assert f('') is None and f(None) is None and f('abc') is None


def test_int_hour_minute_parsing(env):
    G = env.G
    assert G.parse_int_safe('42') == 42 and G.parse_int_safe('42,6') == 43
    assert G.parse_int_safe('x') is None and G.parse_int_safe('') is None
    assert G._parse_hour('7') == 7 and G._parse_hour('23:59') == 23
    assert G._parse_hour('24') is None and G._parse_hour('-1') is None
    assert G._parse_minute('7:05') == 5 and G._parse_minute('7') is None


def test_date_notations(env):
    p = env.G._parse_date
    assert p('2025-03-07') == date(2025, 3, 7)
    assert p('07.03.2025') == date(2025, 3, 7)
    assert p('03/07/2025') == date(2025, 3, 7)      # US order first (sheet export)
    assert p('13/03/2025') == date(2025, 3, 13)     # impossible as US -> EU order
    assert p('2025-13-40') is None and p('gestern') is None and p('') is None


def test_delimiters_are_detected(env):
    for delim in (';', ',', '\t', '|'):
        csv = delim.join(['Datum', 'kWh', 'Kosten']) + '\n' + delim.join(['2025-01-01', '10', '3']) + '\n'
        assert env.G._analyze_csv(csv)['delimiter'] == delim


def test_headers_map_by_name_in_any_order_and_with_typos(env):
    m = env.G._build_column_map(['Kosten', 'kWH', 'Datum', 'Uhrzeit', 'Anbieter', 'Notzien'])
    assert m['total_cost'] == 0 and m['kwh_loaded'] == 1 and m['date'] == 2
    assert m['charge_hour'] == 3 and m['operator'] == 4
    assert m['notes'] == 5                                  # fuzzy: typo


def test_headerless_file_uses_the_legacy_positions(env):
    meta = env.G._analyze_csv("2025-01-01,0.30,10,3.0,AC,20,50,30,1,10,300,3\n")
    assert meta['detected_header'] is False
    assert meta['col_map']['kwh_loaded'] == 2 and meta['col_map']['total_cost'] == 3
    assert len(meta['data_rows']) == 1


def test_column_override_patches_and_unmaps(env):
    meta = env.G._analyze_csv(HEAD + "2025-01-01;8;10;0,3;3;AC;100\n",
                              column_override={'odometer': None, 'notes': 0, 'bogus': 1})
    assert 'odometer' not in meta['col_map'] and meta['col_map']['notes'] == 0
    assert 'bogus' not in meta['col_map']


def test_row_parsing_normalises_type_and_numbers(env):
    cm = env.G._build_column_map(HEAD.strip().split(';'))
    f, err = env.G._parse_one_row(['07.03.2025', '8:30', '12,5', '0,30', '3,75', 'dc 150', '12.345'], cm)
    assert err is None
    assert f['date'] == date(2025, 3, 7) and f['charge_hour'] == 8 and f['charge_start_min'] == 30
    assert (f['kwh_loaded'], f['eur_per_kwh'], f['total_cost']) == (12.5, 0.30, 3.75)
    assert f['charge_type'] == 'DC'
    f2, _ = env.G._parse_one_row(['07.03.2025', '', '1', '', '', 'Wallbox', ''], cm)
    assert f2['charge_type'] is None and f2['charge_hour'] is None
    f3, _ = env.G._parse_one_row(['nodate', '', '1', '', '', '', ''], cm)
    assert f3['date'] is None


# ── modes ──────────────────────────────────────────────────────────────

BASE = HEAD + "01.03.2025;8;10,0;0,30;3,00;AC;1000\n02.03.2025;9;20,0;0,30;6,00;AC;1100\n"


def test_import_inserts_and_totals(env):
    r = env.G.import_csv_data(_csv(BASE))
    assert (r['imported'], r['updated'], r['skipped'], r['errors']) == (2, 0, 0, [])
    assert r['total_db'] == 2 and r['total_kwh'] == 30.0 and r['total_cost'] == 9.0
    assert r['header_detected'] is True and r['delimiter'] == ';'


def test_soc_charged_is_derived_when_missing(env):
    env.G.import_csv_data(_csv("Datum;kWh;von%;bis%\n01.03.2025;10;20;75\n"))
    assert env.Charge.query.one().soc_charged == 55


def test_skip_mode_never_touches_existing_rows(env):
    env.G.import_csv_data(_csv(BASE))
    c = env.Charge.query.filter_by(date=date(2025, 3, 1)).one()
    c.notes = 'manual'; c.total_cost = 99.0; env.db.session.commit()
    r = env.G.import_csv_data(_csv(BASE + "03.03.2025;7;5,0;0,3;1,5;AC;1200\n"), mode='skip')
    assert (r['imported'], r['skipped_dup']) == (1, 2)
    c = env.Charge.query.filter_by(date=date(2025, 3, 1)).one()
    assert c.notes == 'manual' and c.total_cost == 99.0
    assert env.Charge.query.count() == 3


def test_duplicate_inside_the_file_counts_once_except_in_append(env):
    twice = HEAD + "01.03.2025;8;10,0;0,30;3,00;AC;1000\n" * 2
    r = env.G.import_csv_data(_csv(twice))
    assert (r['imported'], r['skipped_dup']) == (1, 1)
    env.Charge.query.delete(); env.db.session.commit()
    r = env.G.import_csv_data(_csv(twice), mode='append')
    assert r['imported'] == 2 and env.Charge.query.count() == 2


def test_append_keeps_duplicates_of_existing_rows(env):
    env.G.import_csv_data(_csv(BASE))
    r = env.G.import_csv_data(_csv(BASE), mode='append')
    assert r['imported'] == 2 and env.Charge.query.count() == 4


def test_update_mode_fills_only_empty_fields(env):
    env.G.import_csv_data(_csv("Datum;Uhrzeit;kWh;Kosten\n01.03.2025;8;10,0;3,00\n"))
    r = env.G.import_csv_data(
        _csv("Datum;Uhrzeit;kWh;Kosten;Notizen;km\n01.03.2025;8;10,0;777,00;from csv;1234\n"),
        mode='update')
    assert (r['updated'], r['imported']) == (1, 0)
    c = env.Charge.query.one()
    assert c.total_cost == 3.0                 # existing value kept
    assert c.notes == 'from csv' and c.odometer == 1234
    again = env.G.import_csv_data(
        _csv("Datum;Uhrzeit;kWh;Kosten;Notizen;km\n01.03.2025;8;10,0;777,00;other;9\n"),
        mode='update')
    assert again['updated'] == 0 and again['skipped_dup'] == 1
    assert env.Charge.query.one().notes == 'from csv'


def test_kwh_rounding_still_counts_as_the_same_charge(env):
    env.G.import_csv_data(_csv("Datum;Uhrzeit;kWh\n01.03.2025;8;10,04\n"))
    r = env.G.import_csv_data(_csv("Datum;Uhrzeit;kWh\n01.03.2025;8;10,0\n"))
    assert r['skipped_dup'] == 1 and env.Charge.query.count() == 1


def test_rows_without_a_date_are_skipped_not_inserted(env):
    r = env.G.import_csv_data(_csv(HEAD + "kein Datum;8;10;0,3;3;AC;1\n01.03.2025;8;10;0,3;3;AC;1\n"))
    assert r['imported'] == 1 and r['skipped'] == 1


def test_empty_file_imports_nothing(env):
    r = env.G.import_csv_data(_csv(""))
    assert r['imported'] == 0 and r['backup'] is None


def test_unknown_mode_falls_back_to_skip(env):
    env.G.import_csv_data(_csv(BASE))
    r = env.G.import_csv_data(_csv(BASE), mode='nuke')
    assert r['mode'] == 'skip' and r['skipped_dup'] == 2 and env.Charge.query.count() == 2


# ── replace + backup ───────────────────────────────────────────────────

def _live_db(env, rows=3):
    path = env.tmp / 'ev_tracker.db'
    con = sqlite3.connect(path)
    con.execute('create table marker (n integer)')
    con.executemany('insert into marker values (?)', [(i,) for i in range(rows)])
    con.commit(); con.close()
    return path


def test_replace_writes_a_readable_backup_before_it_deletes(env):
    _live_db(env, rows=3)
    env.G.import_csv_data(_csv(BASE))
    r = env.G.import_csv_data(_csv(HEAD + "05.05.2025;8;5,0;0,3;1,5;AC;5\n"), replace=True)
    assert r['mode'] == 'replace' and r['imported'] == 1 and r['backup']
    assert env.Charge.query.count() == 1
    con = sqlite3.connect(r['backup'])
    assert con.execute('select count(*) from marker').fetchone()[0] == 3
    con.close()


def test_replace_refuses_to_delete_when_the_backup_cannot_be_made(env, monkeypatch):
    _live_db(env)
    env.G.import_csv_data(_csv(BASE))
    import services.db_guard as DG
    monkeypatch.setattr(DG, 'copy_live_db',
                        lambda *a, **k: (_ for _ in ()).throw(OSError('disk full')))
    with pytest.raises(RuntimeError):
        env.G.import_csv_data(_csv(HEAD + "05.05.2025;8;5,0;0,3;1,5;AC;5\n"), mode='replace')
    assert env.Charge.query.count() == 2                   # nothing was deleted


def test_replace_on_an_empty_table_makes_no_backup(env):
    _live_db(env)
    r = env.G.import_csv_data(_csv(BASE), mode='replace')
    assert r['backup'] is None and r['imported'] == 2


def test_only_the_five_newest_backups_are_kept(env):
    _live_db(env)
    bdir = env.tmp / 'backups'; bdir.mkdir()
    for i in range(8):
        (bdir / f'pre_import_20200101_00000{i}.db').write_bytes(b'x')
    new = env.G._backup_db_before_replace()
    names = sorted(os.listdir(bdir))
    assert len(names) == 5 and os.path.basename(new) in names
    assert 'pre_import_20200101_000000.db' not in names


# ── preview == import ──────────────────────────────────────────────────

@pytest.mark.parametrize('mode', ['skip', 'update', 'append', 'replace'])
def test_preview_promises_what_the_import_does(env, mode):
    env.G.import_csv_data(_csv(BASE))
    body = (HEAD + "01.03.2025;8;10,0;0,30;3,00;AC;1000\n"
                   "05.05.2025;8;5,0;0,3;1,5;AC;5\n"
                   "05.05.2025;8;5,0;0,3;1,5;AC;5\n"
                   "kein Datum;8;1;1;1;AC;1\n")
    before = env.Charge.query.count()
    pv = env.G.preview_csv_data(_csv(body), mode=mode)
    assert env.Charge.query.count() == before                # preview wrote nothing
    s = pv['summary']
    if mode == 'replace':
        _live_db(env)
    r = env.G.import_csv_data(_csv(body), mode=mode)
    assert s['total_rows'] == 4 and s['will_skip_empty'] == 1
    assert s['will_insert'] == r['imported']
    assert s['will_skip_dup'] == r['skipped_dup']
    assert s['will_update'] == r['updated']
    assert pv['existing_in_db'] == before


def test_preview_describes_columns_and_samples(env):
    pv = env.G.preview_csv_data(_csv(BASE), max_rows=1)
    assert pv['header_detected'] and pv['delimiter'] == ';'
    assert len(pv['samples']) == 1 and pv['summary']['total_rows'] == 2
    assert pv['samples'][0]['parsed']['date'] == '2025-03-01'
    assert {c['mapped_to'] for c in pv['columns']} >= {'date', 'kwh_loaded', 'odometer'}
    assert 'notes' in pv['unmapped_logical_fields']


# ── vehicles ───────────────────────────────────────────────────────────

def _two_cars(env):
    a = env.Vehicle(name='A', api_brand='kia'); b = env.Vehicle(name='B', api_brand='kia')
    env.db.session.add_all([a, b]); env.db.session.commit()
    return a, b


def test_imported_rows_belong_to_a_vehicle(env):
    """The dashboard asks for ``vehicle_id == <car>``; a NULL id is invisible
    there until the next restart's backfill."""
    a, b = _two_cars(env)
    env.G.import_csv_data(_csv(BASE))
    assert env.Charge.query.filter(env.Charge.vehicle_id.is_(None)).count() == 0
    assert env.Charge.query.filter_by(vehicle_id=a.id).count() == 2   # first car by default


def test_import_for_a_chosen_vehicle(env):
    a, b = _two_cars(env)
    env.G.import_csv_data(_csv(BASE), vehicle_id=b.id)
    assert env.Charge.query.filter_by(vehicle_id=b.id).count() == 2
    assert env.Charge.query.filter_by(vehicle_id=a.id).count() == 0


def test_same_charge_of_two_cars_is_not_a_duplicate(env):
    a, b = _two_cars(env)
    env.G.import_csv_data(_csv(BASE), vehicle_id=a.id)
    pv = env.G.preview_csv_data(_csv(BASE), vehicle_id=b.id)
    assert pv['summary']['will_insert'] == 2 and pv['existing_in_db'] == 0
    r = env.G.import_csv_data(_csv(BASE), vehicle_id=b.id)
    assert r['imported'] == 2 and env.Charge.query.count() == 4


def test_replace_only_wipes_the_chosen_cars_charges(env):
    a, b = _two_cars(env)
    env.G.import_csv_data(_csv(BASE), vehicle_id=a.id)
    env.G.import_csv_data(_csv(BASE), vehicle_id=b.id)
    _live_db(env)
    env.G.import_csv_data(_csv(HEAD + "05.05.2025;8;5,0;0,3;1,5;AC;5\n"),
                          mode='replace', vehicle_id=a.id)
    assert env.Charge.query.filter_by(vehicle_id=a.id).count() == 1
    assert env.Charge.query.filter_by(vehicle_id=b.id).count() == 2      # untouched


def test_without_any_vehicle_the_import_still_works(env):
    r = env.G.import_csv_data(_csv(BASE))
    assert r['imported'] == 2 and env.Charge.query.first().vehicle_id is None
