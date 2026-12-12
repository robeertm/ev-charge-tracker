# -*- coding: utf-8 -*-
"""The live SQLite file: a safe copy, and healing after its sidecars vanished.

What happened: right after an update the app copied its own live database
with ``shutil.copy2`` (a safety copy before settling invoice lines). Closing
that plain file handle dropped every SQLite lock the process held. The next
process that opened the database read-write and closed it again thought it
was the last user and deleted ``-wal``/``-shm``; from then on every new
connection of the app failed with "disk I/O error" — HTTP 500 on every page
until a restart.

These tests rebuild that sequence for real (a second process, real files):

* the control shows the mechanism with ``shutil.copy2`` — so the test
  measures something and is not green by accident;
* ``copy_live_db`` leaves the locks alone;
* the running app heals itself once the pool is dropped and answers 503,
  not 200, while it cannot read its database;
* "malformed" is only reported, a POST is never repeated.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import db_guard  # noqa: E402


def _visitor(path):
    """Another process opens the database read-write, reads, closes."""
    code = ("import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); "
            "c.execute('select count(*) from t').fetchone(); c.close()")
    subprocess.run([sys.executable, '-c', code, str(path)], check=True, timeout=60)


def _live(tmp_path):
    path = tmp_path / 'ev_tracker.db'
    a = sqlite3.connect(path, check_same_thread=False)
    a.execute('pragma journal_mode=wal')
    a.execute('create table t (x)')
    a.executemany('insert into t values (?)', [(i,) for i in range(5000)])
    a.commit()
    b = sqlite3.connect(path)
    b.execute('select count(*) from t').fetchone()
    return path, a, b


def _new_connection_works(path):
    c = sqlite3.connect(path)
    try:
        c.execute('select count(*) from t').fetchone()
        return True
    except sqlite3.OperationalError as e:
        assert 'disk i/o error' in str(e).lower(), e
        return False
    finally:
        c.close()


@pytest.mark.parametrize('copier, survives', [
    (lambda src, dst: shutil.copy2(src, dst), False),   # what 3.0.256 did
    (db_guard.copy_live_db, True),                      # what it does now
])
def test_a_copy_of_the_live_db_must_not_drop_the_apps_locks(tmp_path, copier, survives):
    path, a, b = _live(tmp_path)
    try:
        copier(path, tmp_path / 'backup.db')
        a.execute('insert into t values (-1)')           # the app keeps writing
        a.commit()
        _visitor(path)
        sidecars = [os.path.exists(str(path) + s) for s in ('-wal', '-shm')]
        a.execute('insert into t values (-2)')
        a.commit()
        if survives:
            assert sidecars == [True, True]
            assert _new_connection_works(path)
        else:
            # the control: the file copy let the visitor delete the sidecars,
            # and a new connection of the app now fails like on 12.12.
            # (SQLite 3.46 in the image shows it; some newer builds keep
            # their locks — then there is nothing to show here.)
            if sidecars == [True, True]:
                pytest.skip('SQLite %s keeps its locks across a file copy'
                            % sqlite3.sqlite_version)
            assert sidecars == [False, False]
            assert not _new_connection_works(path)
    finally:
        b.close()
        a.close()
    # once every connection is closed, nothing written meanwhile is lost
    c = sqlite3.connect(path)
    assert c.execute('select count(*) from t where x < 0').fetchone()[0] == 2
    assert c.execute('pragma quick_check').fetchone()[0] == 'ok'
    c.close()


def test_the_copy_holds_what_is_still_in_the_wal_and_stands_alone(tmp_path):
    path, a, b = _live(tmp_path)
    try:
        a.execute('pragma wal_autocheckpoint=0')
        a.execute('insert into t values (-7)')
        a.commit()
        assert os.path.getsize(str(path) + '-wal') > 0       # not checkpointed
        dst = db_guard.copy_live_db(path, tmp_path / 'copy.db')
    finally:
        b.close()
        a.close()
    c = sqlite3.connect(dst)
    assert c.execute('select count(*) from t where x = -7').fetchone()[0] == 1
    assert c.execute('pragma journal_mode').fetchone()[0] == 'delete'
    c.close()
    assert not [n for n in os.listdir(tmp_path) if n.endswith('.part')]


def test_classify_sees_through_sqlalchemy_wrapping():
    from sqlalchemy.exc import OperationalError, DatabaseError
    io = OperationalError('SELECT 1', {}, sqlite3.OperationalError('disk I/O error'))
    bad = DatabaseError('SELECT 1', {}, sqlite3.DatabaseError('database disk image is malformed'))
    other = OperationalError('SELECT 1', {}, sqlite3.OperationalError('database is locked'))
    assert db_guard.classify(io) == db_guard.IO_ERROR
    assert db_guard.classify(bad) == db_guard.MALFORMED
    assert db_guard.classify(other) is None
    assert db_guard.classify(ValueError('x')) is None


class _FakeSession:
    def __init__(self, error):
        self.error, self.calls = error, 0

    def execute(self, *a, **k):
        self.calls += 1
        raise self.error

    def rollback(self):
        pass

    def remove(self):
        pass


class _FakeEngine:
    def __init__(self):
        self.disposed = 0

    def dispose(self):
        self.disposed += 1


class _FakeDB:
    def __init__(self, error):
        self.session = _FakeSession(error)
        self.engine = _FakeEngine()


def test_malformed_is_reported_not_healed():
    db_guard._reset_stats_for_tests()
    fake = _FakeDB(sqlite3.DatabaseError('database disk image is malformed'))
    assert db_guard.probe(fake) == (False, db_guard.MALFORMED)
    assert fake.engine.disposed == 0 and fake.session.calls == 1


def test_io_error_is_healed_once_then_reported():
    db_guard._reset_stats_for_tests()
    fake = _FakeDB(sqlite3.OperationalError('disk I/O error'))
    assert db_guard.probe(fake) == (False, db_guard.IO_ERROR)
    assert fake.engine.disposed == 1 and fake.session.calls == 2
    assert db_guard.stats()['heals'] == 1


def test_get_is_repeated_once_post_never(tmp_path):
    flask = pytest.importorskip('flask')
    fsa = pytest.importorskip('flask_sqlalchemy')
    from sqlalchemy.exc import OperationalError

    app = flask.Flask('guardtest')
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + str(tmp_path / 'g.db')
    sdb = fsa.SQLAlchemy()
    sdb.init_app(app)
    db_guard._reset_stats_for_tests()
    db_guard.install(app, sdb)
    calls = {'get': 0, 'post': 0}

    def boom():
        raise OperationalError('SELECT 1', {}, sqlite3.OperationalError('disk I/O error'))

    @app.route('/flaky', methods=['GET'])
    def flaky():
        calls['get'] += 1
        if calls['get'] == 1:
            boom()
        return 'fine'

    @app.route('/always', methods=['GET'])
    def always():
        boom()

    @app.route('/write', methods=['POST'])
    def write():
        calls['post'] += 1
        boom()

    @app.route('/locked', methods=['GET'])
    def locked():
        raise OperationalError('SELECT 1', {}, sqlite3.OperationalError('database is locked'))

    c = app.test_client()
    r = c.get('/flaky')
    assert (r.status_code, r.data, calls['get']) == (200, b'fine', 2)
    r = c.get('/always')
    assert r.status_code == 503 and r.get_json()['db'] == 'io_error'
    r = c.post('/write')
    assert r.status_code == 503 and calls['post'] == 1
    assert c.get('/locked').status_code == 500          # other errors: unchanged
    st = db_guard.stats()
    assert st['retried'] == 2 and st['heals'] == 4


_APP_SCRIPT = r"""
import json, os, shutil, subprocess, sys
sys.path.insert(0, %(root)r)
from app import create_app
app = create_app()
app.config['TESTING'] = False
from sqlalchemy import text
from models.database import db
from services import db_guard
from config import DATA_DIR
c = app.test_client()
out = {'before': c.get('/api/health').get_json()}
dbf = os.path.join(DATA_DIR, 'ev_tracker.db')
with app.app_context():
    held = db.engine.connect()              # a background thread mid-work
    held.execute(text('select count(*) from app_config')).scalar()
    db.engine.dispose()                     # the next request needs a new one
# What the read-write visitor did after 3.0.256's file copy had dropped the
# app's locks: the sidecars disappear under the running app. Removed
# directly here, so the test does not depend on the SQLite build's locking.
for s in ('-wal', '-shm'):
    os.unlink(dbf + s)
out['sidecars'] = [os.path.exists(dbf + s) for s in ('-wal', '-shm')]
held.execute(text("insert or replace into app_config(key, value) "
                  "values ('guard_probe', 'kept')"))
held.commit()                               # the thread keeps writing
r = c.get('/api/health')
out['during'] = [r.status_code, r.get_json()]
held.close()                                # the thread is done
out['after'] = [c.get(p).status_code for p in ('/api/health', '/api/health')]
out['health'] = c.get('/api/health').get_json()
out['stats'] = db_guard.stats()
p = subprocess.run([sys.executable, '-c',
                    "import sqlite3, sys; print(sqlite3.connect('file:' + sys.argv[1] + "
                    "'?mode=ro', uri=True).execute(\"select value from app_config "
                    "where key = 'guard_probe'\").fetchone()[0])", dbf],
                   capture_output=True, text=True)
out['kept'] = p.stdout.strip()
print('JSON>' + json.dumps(out))
sys.stdout.flush()
os._exit(0)
""" % {'root': ROOT}


def test_the_running_app_answers_503_then_heals_without_a_restart():
    pytest.importorskip('flask_sqlalchemy')
    d = tempfile.mkdtemp(prefix='ev-dbguard-')
    try:
        env = dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='dbguard-test',
                   EV_NO_INVOICE_AUTO='1')
        p = subprocess.run([sys.executable, '-c', _APP_SCRIPT], env=env, cwd=ROOT,
                           capture_output=True, text=True, timeout=180)
        line = [ln for ln in p.stdout.splitlines() if ln.startswith('JSON>')]
        assert line, p.stdout[-1500:] + p.stderr[-1500:]
        out = json.loads(line[-1][5:])
    finally:
        shutil.rmtree(d, ignore_errors=True)
    assert out['before']['ok'] is True and out['before']['db'] == 'ok'
    assert out['sidecars'] == [False, False]               # the 12.12. situation
    # while another thread still holds an orphaned connection: honest 503
    assert out['during'][0] == 503 and out['during'][1]['db'] == 'io_error'
    # once it lets go, the next request heals — no restart
    assert out['after'] == [200, 200]
    assert out['health']['ok'] is True and out['health']['db_heals'] >= 1
    assert out['stats']['io_errors'] >= 1
    assert out['kept'] == 'kept'                           # nothing written was lost


_EXPORT_SCRIPT = r"""
import json, os, sqlite3, sys, tempfile
sys.path.insert(0, %(root)r)
from app import create_app
app = create_app()
app.config['TESTING'] = False
c = app.test_client()
c.get('/api/health')
r = c.get('/api/backup/export')
out = {'code': r.status_code, 'head': r.data[:16].decode('latin-1')}
snap = os.path.join(os.environ['EV_TEST_OUT'], 'download.db')
open(snap, 'wb').write(r.data)
r.close()
con = sqlite3.connect(snap)
out['app_config'] = con.execute(
    "select count(*) from sqlite_master where name = 'app_config'").fetchone()[0]
con.close()
out['left'] = [n for n in os.listdir(tempfile.gettempdir()) if n.startswith('ev-tracker-export-')]
print('JSON>' + json.dumps(out))
sys.stdout.flush()
os._exit(0)
""" % {'root': ROOT}


def test_the_database_download_is_a_snapshot_and_leaves_nothing_behind(tmp_path):
    pytest.importorskip('flask_sqlalchemy')
    d = tempfile.mkdtemp(prefix='ev-dbexport-')
    tmp = tmp_path / 'tmp'
    tmp.mkdir()
    try:
        env = dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='dbexport-test',
                   EV_NO_INVOICE_AUTO='1', TMPDIR=str(tmp), EV_TEST_OUT=str(tmp_path))
        p = subprocess.run([sys.executable, '-c', _EXPORT_SCRIPT], env=env, cwd=ROOT,
                           capture_output=True, text=True, timeout=180)
        line = [ln for ln in p.stdout.splitlines() if ln.startswith('JSON>')]
        assert line, p.stdout[-1500:] + p.stderr[-1500:]
        out = json.loads(line[-1][5:])
    finally:
        shutil.rmtree(d, ignore_errors=True)
    assert out['code'] == 200
    assert out['head'].startswith('SQLite format 3')
    assert out['app_config'] == 1
    assert out['left'] == []                    # the temporary snapshot is gone
