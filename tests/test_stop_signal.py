# -*- coding: utf-8 -*-
"""A stop signal ends the app quickly, with exit code 0 and nothing lost.

Every test starts the real ``app.py`` as a process of its own on an empty data
folder. ``_DRIVER`` only adds routes and threads that write slowly or hang.
"""
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pytestmark = pytest.mark.skipif(os.name == 'nt', reason='POSIX signals')

_DRIVER = r'''
import os, runpy, signal, socket, sys, threading, time
ROOT, MODE, LOG = sys.argv[1:4]
sys.path.insert(0, ROOT)
from services import shutdown
real_guard, real_install = shutdown.guard, shutdown.install

def confirmed(key):                       # only called after a commit returned
    fd = os.open(LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
    os.write(fd, (key + '\n').encode()); os.close(fd)

def guard(app, db):
    from models.database import AppConfig
    def put(key, pause=0.0):
        db.session.add(AppConfig(key=key, value='x'))
        db.session.flush()                # the write transaction is open now
        time.sleep(pause)
        db.session.commit()
        confirmed(key)
    def hang():
        a, b = socket.socketpair()
        a.recv(1)                         # a download that never answers
    @app.route('/api/health/slow-write', methods=['POST'])
    def slow_write():
        put('request', 2.0)
        return 'saved'
    @app.route('/api/health/hang', methods=['POST'])
    def hang_route():
        hang()
        return 'never'
    @app.route('/api/health/reexec', methods=['POST'])
    def reexec():
        from services.restart_service import schedule_restart
        schedule_restart(0.2)
        return 'ok'
    def stream():
        with app.app_context():
            n = 0
            while True:
                put('stream-%d' % n); n += 1
    def slow_tx():
        with app.app_context():
            while not shutdown.stopping():
                time.sleep(0.005)
                if os.path.exists(LOG + '.go'):
                    put('background', 1.5)
                    return
    def hanging_sync():
        with app.app_context():
            db.session.add(AppConfig(key='unfinished', value='x'))
            db.session.flush()
            hang()
    if MODE == 'write':
        for f in (stream, slow_tx):
            threading.Thread(target=f, daemon=True).start()
    if MODE == 'hang':
        with app.app_context():
            put('before')
        threading.Thread(target=hanging_sync, daemon=True).start()
    real_guard(app, db)

def install():
    real_install()
    if MODE == 'import':
        os.kill(os.getpid(), signal.SIGTERM)

shutdown.guard, shutdown.install = guard, install
runpy.run_path(os.path.join(ROOT, 'app.py'), run_name='__main__')
'''


class App:
    def __init__(self, tmp, mode):
        self.data = tmp / 'data'
        self.data.mkdir()
        self.log = tmp / 'confirmed.log'
        self.out = tmp / 'out.log'
        driver = tmp / 'driver.py'
        driver.write_text(_DRIVER, encoding='utf-8')
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            self.port = s.getsockname()[1]
        env = dict(os.environ, EV_DATA_DIR=str(self.data), APP_PORT=str(self.port),
                   APP_HOST='127.0.0.1', EV_GEO_BORDERS='off', EV_FX_RATES='off',
                   EV_ICE_CATALOG='off', PYTHONUNBUFFERED='1')
        with open(self.out, 'wb') as fh:
            self.proc = subprocess.Popen(
                [sys.executable, str(driver), ROOT, mode, str(self.log)],
                cwd=ROOT, env=env, stdout=fh, stderr=subprocess.STDOUT)

    def text(self):
        return self.out.read_text(encoding='utf-8', errors='replace')

    def call(self, path, method='GET', timeout=30):
        req = urllib.request.Request('http://127.0.0.1:%d%s' % (self.port, path), method=method,
                                     headers={'X-EV-Request': '1'})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except OSError as e:
            return 0, str(e).encode()

    def ready(self, limit=120):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if self.call('/api/health', timeout=5)[0] == 200:
                return self
            assert self.proc.poll() is None, self.text()[-3000:]
            time.sleep(0.1)
        raise AssertionError('not ready: ' + self.text()[-3000:])

    def stop(self, sig=signal.SIGTERM):
        """(exit code, seconds)"""
        t0 = time.monotonic()
        os.kill(self.proc.pid, sig)
        code = self.proc.wait(timeout=30)
        return code, time.monotonic() - t0

    def keys(self):
        con = sqlite3.connect(str(self.data / 'ev_tracker.db'))
        try:
            assert con.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
            return {k for (k,) in con.execute('SELECT key FROM app_config')}
        finally:
            con.close()

    def confirmed(self):
        return set(self.log.read_text().split()) if self.log.exists() else set()


@pytest.fixture
def start(tmp_path):
    apps = []

    def _start(mode='idle'):
        apps.append(App(tmp_path, mode))
        return apps[-1]
    yield _start
    for a in apps:
        if a.proc.poll() is None:
            a.proc.kill()
            a.proc.wait()


@pytest.mark.parametrize('sig', [signal.SIGTERM, signal.SIGINT])
def test_idle_app_ends_at_once(start, sig):
    app = start().ready()
    code, took = app.stop(sig)
    assert code == 0, app.text()[-2000:]
    assert took < 4
    wal = app.data / 'ev_tracker.db-wal'
    assert not wal.exists() or wal.stat().st_size == 0
    app.keys()


def test_running_writes_are_finished(start):
    app = start('write').ready()
    answer = []
    t = threading.Thread(target=lambda: answer.append(
        app.call('/api/health/slow-write', 'POST')))
    # the background transaction first, it holds SQLite's one write lock
    open(str(app.log) + '.go', 'w').close()
    time.sleep(0.3)
    t.start()
    time.sleep(0.3)
    late = []
    threading.Timer(0.4, lambda: late.append(app.call('/api/health'))).start()
    code, took = app.stop()
    t.join(10)
    assert code == 0, app.text()[-2000:]
    assert took < 8
    assert answer == [(200, b'saved')]
    assert late and late[0][0] == 503
    done = app.confirmed()
    assert {'request', 'background'} <= done
    assert any(k.startswith('stream-') for k in done)
    assert done <= app.keys()


def test_hanging_download_does_not_hold_the_app(start):
    app = start('hang').ready()
    threading.Thread(target=app.call, args=('/api/health/hang', 'POST'), daemon=True).start()
    time.sleep(0.5)
    code, took = app.stop()
    assert code == 0, app.text()[-2000:]
    assert took < 8
    keys = app.keys()
    assert 'before' in app.confirmed() and 'before' in keys
    assert 'unfinished' not in keys


def test_signal_during_the_imports(start):
    app = start('import')
    assert app.proc.wait(timeout=60) == 0, app.text()[-2000:]
    assert not (app.data / 'ev_tracker.db').exists()


def test_restart_from_the_app_still_works_and_stops(start):
    app = start().ready()
    assert app.call('/api/health/reexec', 'POST')[0] == 200
    end = time.monotonic() + 30
    while 'Re-executing' not in app.text() and time.monotonic() < end:
        time.sleep(0.1)
    time.sleep(0.3)
    app.ready()
    assert app.text().count('Serving Flask app') == 2
    code, took = app.stop()
    assert code == 0 and took < 4


def test_signals_have_a_handler_of_their_own(start):
    """The case of the container: the kernel drops a signal for PID 1 exactly
    when the process has no handler for it, so the handler is what counts."""
    app = start().ready()
    status = '/proc/%d/status' % app.proc.pid
    if os.path.exists(status):               # Linux; elsewhere there is no PID 1 case
        line = [x for x in open(status) if x.startswith('SigCgt')][0]
        caught = int(line.split()[1], 16)
        for sig in (signal.SIGTERM, signal.SIGINT):
            assert caught >> (sig - 1) & 1, sig
    assert app.stop()[0] == 0


def test_compose_gives_the_app_enough_time():
    text = open(os.path.join(ROOT, 'docker-compose.yml'), encoding='utf-8').read()
    block = text.split('\n  ev-charge-tracker:', 1)[1].split('\n  ev-updater:', 1)[0]
    assert 'stop_grace_period: 15s' in block
    # services/readonly_token.py finds the app's database through /proc/1
    assert '\n    init:' not in block
