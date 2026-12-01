# -*- coding: utf-8 -*-
"""A broken update package must end on the old version, and the charging
data must survive the whole round trip.

Everything runs against a throw-away install directory (a stand-in for the
app folder with a real SQLite file holding charges, trips and tariffs).
Nothing here touches a live container or the real data directory.

Pinned:
  * pre-flight: a package without app.py is refused, nothing is swapped,
    no marker is written, the database is untouched;
  * backup: before the swap every overwritten file is snapshotted, the
    database directory is never part of it;
  * rollback: a package whose code never comes up (boot marker survives
    MAX_ATTEMPTS boots) is replaced by the old files again, the rollback
    is recorded, the marker is gone;
  * data: charges, trips and tariffs are identical before and after.
"""
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import updater
from services import update_service as us


def _make_db(path: Path) -> list:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE charge (id INTEGER PRIMARY KEY, kwh REAL, cost REAL);
        CREATE TABLE vehicle_trips (id INTEGER PRIMARY KEY, km REAL);
        CREATE TABLE tariff (id INTEGER PRIMARY KEY, name TEXT, ct_kwh REAL);
        INSERT INTO charge VALUES (1, 41.5, 12.3), (2, 18.0, 5.1);
        INSERT INTO vehicle_trips VALUES (1, 120.4), (2, 8.2);
        INSERT INTO tariff VALUES (1, 'home', 29.5);
    """)
    con.commit()
    con.close()
    return _dump(path)


def _dump(path: Path) -> list:
    con = sqlite3.connect(path)
    try:
        return [con.execute(f'SELECT * FROM {t} ORDER BY id').fetchall()
                for t in ('charge', 'vehicle_trips', 'tariff')]
    finally:
        con.close()


@pytest.fixture
def install(tmp_path, monkeypatch):
    app = tmp_path / 'app'
    (app / 'services').mkdir(parents=True)
    (app / 'app.py').write_text('VERSION = "old"\n')
    (app / 'services' / 'x.py').write_text('X = "old"\n')
    db = app / 'data' / 'ev.db'
    before = _make_db(db)
    monkeypatch.setattr(us, '_app_dir', lambda: app)
    monkeypatch.setattr(updater, '_app_dir', lambda: app)
    monkeypatch.setattr(updater.Config, 'APP_VERSION', '1.0.0', raising=False)
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: None)
    return app, db, before


def _package(tmp_path, files: dict) -> Path:
    z = tmp_path / 'pkg.zip'
    with zipfile.ZipFile(z, 'w') as zf:
        for name, body in files.items():
            zf.writestr(f'repo-abc/{name}', body)
    return z


def test_package_without_app_py_is_refused(install, tmp_path):
    app, db, before = install
    z = _package(tmp_path, {'README.md': 'nothing runnable'})
    root = updater._extract_and_unwrap(z, app / 'updates' / 'staging')
    assert not (root / 'app.py').exists()  # the pre-flight check apply_update uses
    assert not (app / 'updates' / us.MARKER_FILE).exists()
    assert (app / 'app.py').read_text() == 'VERSION = "old"\n'
    assert _dump(db) == before


def test_corrupt_zip_changes_nothing(install, tmp_path):
    app, db, before = install
    bad = tmp_path / 'bad.zip'
    bad.write_bytes(b'not a zip at all')
    with pytest.raises(zipfile.BadZipFile):
        updater._extract_and_unwrap(bad, app / 'updates' / 'staging')
    assert (app / 'app.py').read_text() == 'VERSION = "old"\n'
    assert _dump(db) == before


def test_broken_package_rolls_back_and_keeps_data(install, tmp_path, monkeypatch):
    app, db, before = install
    z = _package(tmp_path, {
        'app.py': 'this is not python (\n',          # never boots
        'services/x.py': 'X = "new"\n',
        'brand_new.py': 'Y = 1\n',                    # added by the release
        'data/ev.db': 'RELEASE MUST NOT SHIP A DATABASE',
    })
    root = updater._extract_and_unwrap(z, app / 'updates' / 'staging')
    assert updater._inline_swap(root, new_version='1.0.1') is True

    # swapped, backup + marker in place, data directory not touched
    assert 'not python' in (app / 'app.py').read_text()
    backup = app / 'updates' / f'{us.BACKUP_PREFIX}1.0.0'
    assert (backup / 'app.py').read_text() == 'VERSION = "old"\n'
    assert (backup / 'services' / 'x.py').read_text() == 'X = "old"\n'
    assert not (backup / 'data').exists()
    assert (app / 'updates' / us.MARKER_FILE).exists()
    assert _dump(db) == before

    # the new code dies on every boot: the verification timer never fires
    monkeypatch.setattr(us, '_spawn_verification_timer', lambda *a, **k: None)
    exits = []

    def fake_exit(code):  # os._exit never returns; neither may the stand-in
        exits.append(code)
        raise SystemExit(code)
    monkeypatch.setattr(us.os, '_exit', fake_exit)
    for _ in range(us.MAX_ATTEMPTS):
        us.pre_boot_rollback_check()
        assert not exits
    with pytest.raises(SystemExit):
        us.pre_boot_rollback_check()
    assert exits == [0]

    # old files are back, the release-only file may stay, marker gone, rollback recorded
    assert (app / 'app.py').read_text() == 'VERSION = "old"\n'
    assert (app / 'services' / 'x.py').read_text() == 'X = "old"\n'
    assert not (app / 'updates' / us.MARKER_FILE).exists()
    last = us.read_last_rollback()
    assert last and last['restored_to'] == '1.0.0' and last['rolled_back_from'] == '1.0.1'
    assert last['restored_items'] >= 2

    # the charging data is bit-for-bit the same
    assert _dump(db) == before


def test_healthy_boot_clears_marker_without_rollback(install, tmp_path, monkeypatch):
    app, db, before = install
    z = _package(tmp_path, {'app.py': 'VERSION = "new"\n'})
    root = updater._extract_and_unwrap(z, app / 'updates' / 'staging')
    assert updater._inline_swap(root, new_version='1.0.1')
    monkeypatch.setattr(us, '_spawn_verification_timer', lambda *a, **k: None)
    us.pre_boot_rollback_check()
    us._clear_marker()  # what the timer does after a stable minute
    us.pre_boot_rollback_check()
    assert (app / 'app.py').read_text() == 'VERSION = "new"\n'
    assert us.read_last_rollback() is None
    assert _dump(db) == before
