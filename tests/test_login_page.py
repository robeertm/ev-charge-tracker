# -*- coding: utf-8 -*-
"""The login page: where it leads afterwards, and the brake on guessing.

The route test runs the real app in a subprocess on a throwaway folder
(``config.DATA_DIR`` is fixed at import time)."""
import json
import os
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services import auth_service as A  # noqa: E402


@pytest.mark.parametrize('target', [
    '//other.example', '/\\other.example', '\\\\other.example', 'https://other.example',
    '/\t/other.example', 'javascript:alert(1)', '', None, 'trips'])
def test_after_login_never_leads_away(target):
    assert A.safe_next(target) == '/'


@pytest.mark.parametrize('target', ['/', '/trips', '/history?year=2026&sort=km', '/report#costs'])
def test_own_pages_stay(target):
    assert A.safe_next(target) == target


def test_brake_waits_and_lets_go():
    A._failures.clear()
    for i in range(A.MAX_FAILURES):
        assert A.login_retry_after('a', now=100 + i) == 0
        A.note_login_failure('a', now=100 + i)
    assert A.login_retry_after('a', now=110) > 0
    assert A.login_retry_after('b', now=110) == 0, 'another address is not affected'
    assert A.login_retry_after('a', now=100 + A.WINDOW_S + 1) == 0


def test_brake_does_not_grow_without_end():
    A._failures.clear()
    for i in range(A.MAX_ADDRESSES + 50):
        A.note_login_failure(f'addr{i}', now=1)
    assert len(A._failures) == A.MAX_ADDRESSES
    A._failures.clear()


_SCRIPT = """
import json, sys
sys.path.insert(0, %r)
from app import create_app
from services import auth_service as A
app = create_app()
with app.app_context():
    A.set_credentials('owner', 'right-password')
c = app.test_client()
def post(pw, nxt='/', user='owner'):
    r = c.post('/login', data={'username': user, 'password': pw, 'next': nxt})
    return r.status_code, r.headers.get('Location'), r.headers.get('Retry-After')
out = {'away': post('right-password', '/\\\\\\\\other.example'), 'inside': post('right-password', '/trips')}
c = app.test_client()
out['wrong'] = [post('wrong')[0] for _ in range(A.MAX_FAILURES)]
out['braked'] = post('right-password')
A.clear_login_failures('127.0.0.1')
out['again'] = post('right-password')[0]
out['wrong_name'] = post('right-password', user='someone')[0]
print(json.dumps(out))
"""


def test_the_real_route():
    with tempfile.TemporaryDirectory() as d:
        p = subprocess.run([sys.executable, '-c', _SCRIPT % ROOT], cwd=ROOT,
                           env=dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='t'),
                           capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads([ln for ln in p.stdout.splitlines() if ln.startswith('{')][-1])
    assert out['away'][:2] == [302, '/']
    assert out['inside'][:2] == [302, '/trips']
    assert set(out['wrong']) == {200}
    assert out['braked'][0] == 429 and int(out['braked'][2]) > 0
    assert out['again'] == 302 and out['wrong_name'] == 200
