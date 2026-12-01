# -*- coding: utf-8 -*-
"""Regenerate tests/fixtures/old_db/ev_<tag>.sql (invented data only).

Usage:  python tests/fixtures/make_old_db_fixtures.py v3.0.190 v3.0.196 v3.0.199

Builds the schema with the models of the given git tag (create_all in a
throw-away folder), loads the same invented rows, and dumps the file as SQL.
Rows are written against the columns that exist in that release, so the
fixture looks like a real install of that release.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, 'tests', 'fixtures', 'old_db')

# date, hour, end_hour, kwh, eur/kwh, vehicle (1|2|None = legacy row), note
CHARGES = [
    ('2026-09-03', 18, 20, 10.0, 0.30, 1, 'typed by hand'),
    ('2026-09-17', 7, 7, 20.0, 0.25, 1, None),
    ('2026-09-28', 22, 23, 8.5, 0.40, None, 'legacy row without car'),
    ('2026-10-05', 13, 13, 11.4, 0.00, 2, 'leapmotor-mate:17@1-2 · 13:05–13:52'),
    ('2026-10-21', 19, 21, 30.0, 0.50, 2, 'public DC'),
    ('2026-11-02', 6, 8, 25.0, 0.22, 1, None),
]


def build(tag, dest):
    with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as data:
        tar = subprocess.run(['git', '-C', ROOT, 'archive', tag], check=True,
                             stdout=subprocess.PIPE).stdout
        subprocess.run(['tar', '-x', '-C', src], input=tar, check=True)
        env = dict(os.environ, EV_DATA_DIR=data, SECRET_KEY='fixture')
        subprocess.run([sys.executable, '-c',
                        'import sys; sys.path.insert(0, %r); from app import create_app; create_app()' % src],
                       check=True, env=env, cwd=src)
        con = sqlite3.connect(os.path.join(data, 'ev_tracker.db'))
        cols = {r[1] for r in con.execute('PRAGMA table_info(charges)')}
        for vid, name, kwh in ((1, 'Car A', 64.0), (2, 'Car B', 42.0)):
            if con.execute('SELECT 1 FROM vehicles WHERE id=?', (vid,)).fetchone():
                con.execute('UPDATE vehicles SET name=?, battery_kwh=? WHERE id=?', (name, kwh, vid))
            else:
                con.execute('INSERT INTO vehicles (id, name, battery_kwh, is_archived) VALUES (?,?,?,0)', (vid, name, kwh))
        con.execute("DELETE FROM app_config WHERE key LIKE '%secret%'")  # nothing secret in a fixture
        con.execute('DELETE FROM charges')
        for d, h, eh, kwh, eur, veh, note in CHARGES:
            row = {'date': d, 'charge_hour': h, 'charge_end_hour': eh, 'kwh_loaded': kwh,
                   'eur_per_kwh': eur, 'total_cost': round(kwh * eur, 2), 'charge_type': 'AC',
                   'vehicle_id': veh, 'notes': note}
            row = {k: v for k, v in row.items() if k in cols}
            con.execute('INSERT INTO charges (%s) VALUES (%s)' % (
                ','.join(row), ','.join('?' * len(row))), list(row.values()))
        con.execute('DELETE FROM vehicle_trips')
        for i, (veh, day, km) in enumerate(((1, '2026-10-01', 42.5), (2, '2026-10-05', 12.0),
                                            (1, '2026-11-02', 80.0))):
            con.execute('INSERT INTO vehicle_trips (vehicle_id, trip_date, start_time, distance_km) '
                        'VALUES (?,?,?,?)', (veh, day, day + ' 0%d:00:00' % (i + 6), km))
        con.commit()
        with open(dest, 'w', encoding='utf-8') as fh:
            for line in con.iterdump():
                fh.write(line + '\n')
        con.close()


if __name__ == '__main__':
    for t in sys.argv[1:]:
        build(t, os.path.join(OUT, 'ev_%s.sql' % t))
        print('wrote', t)
