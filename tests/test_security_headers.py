# -*- coding: utf-8 -*-
"""Standard security headers on every response, session cookie flags.

Runs the app in a subprocess on a throwaway data folder, because
``config.DATA_DIR`` is fixed at import time (same pattern as
test_readonly_api.py).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_SCRIPT = """
import json, sys
sys.path.insert(0, %r)
from app import create_app
app = create_app()
app.config['TESTING'] = False
client = app.test_client()
out = {}
for path in ('/', '/input', '/settings', '/api/health', '/static/css/custom.css'):
    r = client.get(path)
    out[path] = {'code': r.status_code, 'h': dict(r.headers)}
out['cookie'] = {'httponly': app.config['SESSION_COOKIE_HTTPONLY'],
                 'samesite': app.config['SESSION_COOKIE_SAMESITE'],
                 'secure': app.config.get('SESSION_COOKIE_SECURE')}
print('JSON>' + json.dumps(out))
""" % ROOT


def _run():
    d = tempfile.mkdtemp(prefix='ev-sechead-')
    try:
        env = dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='sechead-test')
        p = subprocess.run([sys.executable, '-c', _SCRIPT], env=env,
                           capture_output=True, text=True, timeout=120, cwd=ROOT)
        line = [ln for ln in p.stdout.splitlines() if ln.startswith('JSON>')]
        assert line, p.stdout[-800:] + p.stderr[-800:]
        return json.loads(line[-1][5:])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_every_response_carries_the_base_headers():
    out = _run()
    for path in ('/', '/input', '/settings', '/api/health', '/static/css/custom.css'):
        h = {k.lower(): v for k, v in out[path]['h'].items()}
        assert h.get('x-content-type-options') == 'nosniff', path
        assert h.get('x-frame-options') == 'SAMEORIGIN', path
        assert h.get('referrer-policy') == 'same-origin', path
        csp = h.get('content-security-policy', '')
        for part in ("frame-ancestors 'self'", "base-uri 'self'",
                     "object-src 'self'", "form-action 'self'"):
            assert part in csp, (path, csp)
        # base set only: no script-src, pages use inline scripts
        assert 'script-src' not in csp, path


def test_session_cookie_flags():
    c = _run()['cookie']
    assert c['httponly'] is True
    assert c['samesite'] == 'Lax'
    assert not c['secure']   # plain HTTP inside the private network
