# -*- coding: utf-8 -*-
"""Migration rehearsal: databases of older releases are lifted to today's.

tests/fixtures/old_db/ev_<tag>.sql are dumps of installs of v3.0.190, v3.0.196
and v3.0.199 (schema built by that tag's own models, invented rows; see
tests/fixtures/make_old_db_fixtures.py). Each one is booted through the real
create_app() migrations. Checked: row counts, kWh/cost per month, the minute
columns (NULL = :00, filled only from an exact marker), the car assignment,
that a second boot changes nothing, and that an older app still runs on a
database that a newer one has already migrated (rollback of an update).
"""
import glob
import os
import sqlite3
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
FIXTURES = sorted(glob.glob(os.path.join(ROOT, 'tests', 'fixtures', 'old_db', 'ev_v*.sql')))
IDS = [os.path.basename(p)[3:-4] for p in FIXTURES]

# Expected, written down by hand from the fixture rows (not computed by the code under test).
MONTHS = {  # month: (charges, kWh, cost EUR)
    '2026-09': (3, 38.5, 3.0 + 5.0 + 3.4),
    '2026-10': (2, 41.4, 0.0 + 15.0),
    '2026-11': (1, 25.0, 5.5),
}


def _db(path_dir):
    return os.path.join(path_dir, 'ev_tracker.db')


def _load(fixture, data_dir):
    con = sqlite3.connect(_db(data_dir))
    with open(fixture, encoding='utf-8') as fh:
        con.executescript(fh.read())
    # The marker holds epoch seconds; make them match the row's day and hour in
    # whatever timezone the test runs in.
    from datetime import datetime
    s = int(datetime(2026, 10, 5, 13, 5).timestamp())
    e = int(datetime(2026, 10, 5, 13, 52).timestamp())
    con.execute("UPDATE charges SET notes = ? WHERE notes LIKE 'leapmotor-mate:%'",
                ('leapmotor-mate:17@%d-%d · 13:05–13:52' % (s, e),))
    con.commit()
    con.close()


def _boot(fresh_app_modules, data_dir):
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=data_dir,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'migration-rehearsal')
    from app import create_app
    return create_app()


def _snapshot(data_dir):
    con = sqlite3.connect(_db(data_dir))
    try:
        return {
            'charges': con.execute('SELECT * FROM charges ORDER BY id').fetchall(),
            'trips': con.execute('SELECT id, vehicle_id, distance_km FROM vehicle_trips ORDER BY id').fetchall(),
            'vehicles': con.execute('SELECT id, name, battery_kwh FROM vehicles ORDER BY id').fetchall(),
        }
    finally:
        con.close()


@pytest.mark.parametrize('fixture', FIXTURES, ids=IDS)
def test_old_database_is_lifted_without_losing_or_changing_data(fixture, fresh_app_modules):
    assert FIXTURES, 'no old-release fixtures found'
    d = tempfile.mkdtemp(prefix='evct-mig-')
    _load(fixture, d)
    before = sqlite3.connect(_db(d))
    old_cols = {r[1] for r in before.execute('PRAGMA table_info(charges)')}
    assert 'charge_start_min' not in old_cols            # really an old install
    old_rows = before.execute(
        'SELECT id, date, kwh_loaded, total_cost, eur_per_kwh, vehicle_id FROM charges ORDER BY id').fetchall()
    before.close()

    app = _boot(fresh_app_modules, d)
    with app.app_context():
        from sqlalchemy import inspect
        from models.database import db, Charge, Vehicle, VehicleTrip
        cols = {c['name'] for c in inspect(db.engine).get_columns('charges')}
        assert {'charge_start_min', 'charge_end_min'} <= cols

        # number of records
        assert Charge.query.count() == len(old_rows) == 6
        assert VehicleTrip.query.count() == 3

        # kWh / cost per month, against the hand-written expectation
        per_month = {}
        for c in Charge.query.all():
            n, k, e = per_month.get(c.date.strftime('%Y-%m'), (0, 0.0, 0.0))
            per_month[c.date.strftime('%Y-%m')] = (n + 1, k + c.kwh_loaded, e + c.total_cost)
        assert set(per_month) == set(MONTHS)
        for month, (n, kwh, eur) in MONTHS.items():
            got = per_month[month]
            assert got[0] == n
            assert got[1] == pytest.approx(kwh)
            assert got[2] == pytest.approx(eur)

        # unchanged values, row for row
        now = {c.id: c for c in Charge.query.all()}
        for rid, day, kwh, cost, eur, veh in old_rows:
            c = now[rid]
            assert str(c.date) == day and c.kwh_loaded == kwh and c.total_cost == cost
            assert c.eur_per_kwh == eur

        # minutes: NULL (= :00) everywhere except the exact marker row
        mate = next(c for c in now.values() if (c.notes or '').startswith('leapmotor-mate:'))
        for c in now.values():
            if c is mate:
                continue
            assert c.charge_start_min is None and c.charge_end_min is None, c.id
            if c.charge_hour is not None:
                assert c.to_dict()['start_clock'] == '%02d:00' % c.charge_hour
        assert (mate.charge_start_min, mate.charge_end_min) == (5, 52)
        assert mate.to_dict()['start_clock'] == '13:05'

        # car assignment: both cars kept, legacy row without a car goes to the first one
        assert [(v.id, v.name) for v in Vehicle.query.order_by(Vehicle.id)] == [(1, 'Car A'), (2, 'Car B')]
        assert {c.date.isoformat(): c.vehicle_id for c in now.values()} == {
            '2026-09-03': 1, '2026-09-17': 1, '2026-09-28': 1,
            '2026-10-05': 2, '2026-10-21': 2, '2026-11-02': 1}
        assert sorted((t.vehicle_id, t.distance_km) for t in VehicleTrip.query.all()) == [
            (1, 42.5), (1, 80.0), (2, 12.0)]

    # a second boot is a no-op for the data
    first = _snapshot(d)
    _boot(fresh_app_modules, d)
    assert _snapshot(d) == first


def _tag_available(tag):
    try:
        return subprocess.run(['git', '-C', ROOT, 'rev-parse', '--verify', '-q', tag + '^{commit}'],
                              capture_output=True).returncode == 0
    except OSError:                                          # no git (e.g. inside the image)
        return False


@pytest.mark.parametrize('tag', ['v3.0.199'])
def test_older_app_still_runs_on_a_newer_database(tag, fresh_app_modules):
    """Rolling an update back leaves the newer database in place. The older code
    must still start on it, read every charge and be able to add one; the new
    app must then take that row without complaint."""
    if not _tag_available(tag):
        pytest.skip('git tag %s not available in this checkout' % tag)
    d = tempfile.mkdtemp(prefix='evct-down-')
    _load(os.path.join(ROOT, 'tests', 'fixtures', 'old_db', 'ev_%s.sql' % tag), d)
    _boot(fresh_app_modules, d)                              # now a "3.0.213" database
    with tempfile.TemporaryDirectory() as src:
        tar = subprocess.run(['git', '-C', ROOT, 'archive', tag], check=True,
                             stdout=subprocess.PIPE).stdout
        subprocess.run(['tar', '-x', '-C', src], input=tar, check=True)
        code = (
            "import sys; sys.path.insert(0, %r)\n"
            "from app import create_app\n"
            "a = create_app()\n"
            "with a.app_context():\n"
            "    from models.database import db, Charge\n"
            "    from datetime import date\n"
            "    assert Charge.query.count() == 6\n"
            "    db.session.add(Charge(date=date(2026, 11, 20), charge_hour=9, kwh_loaded=5.0,\n"
            "                          eur_per_kwh=0.3, total_cost=1.5, vehicle_id=1))\n"
            "    db.session.commit()\n"
            "    assert Charge.query.count() == 7\n"
            "print('OLD-APP-OK')\n") % src
        env = dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='down')
        r = subprocess.run([sys.executable, '-c', code], cwd=src, env=env,
                           capture_output=True, text=True, timeout=180)
        assert 'OLD-APP-OK' in r.stdout, (r.stdout + r.stderr)[-1500:]
    app = _boot(fresh_app_modules, d)                       # forward again
    with app.app_context():
        from models.database import Charge
        row = Charge.query.filter_by(notes=None, charge_hour=9).one()
        assert row.charge_start_min is None
        assert Charge.query.count() == 7
