# -*- coding: utf-8 -*-
"""Writing requests only from the app's own pages (services/origin_guard.py).

Three layers:

* the decision alone, on the header sets browsers and proxies send in the
  ways the app is reached (address with port, HTTPS proxy, home screen,
  old browser, script);
* every writing route of the real app, taken from its URL map, so a new
  route is covered without touching this file. The views are replaced by a
  stub: the question is whether the request gets through, and the list
  contains "restart" and "factory reset";
* the token paths with the real views and real tokens, the refusal page and
  its text in every language.

tests/test_origin_guard_browser.py asks the same of real browsers,
tests/test_reads_have_no_effect.py why reading requests need no check.
"""
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import pytest
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services import origin_guard as OG  # noqa: E402

LAN = {'Host': '192.0.2.10:7654'}
PEER = '192.168.1.20'
#: An address of the shared range a tailnet uses.
TAILNET_PEER = str(ipaddress.ip_network('100.64.0.0/10')[7])
#: What a tailnet HTTPS front (and most proxies) adds.
FRONT = {'Host': 'ev.example.ts.net', 'X-Forwarded-Host': 'ev.example.ts.net',
         'X-Forwarded-Proto': 'https', 'X-Forwarded-For': TAILNET_PEER}


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv(OG.ENV_ALLOWED, raising=False)
    monkeypatch.delenv(OG.ENV_PROXIES, raising=False)


def req(headers, path='/settings', method='POST', peer=PEER, query=''):
    env = EnvironBuilder(path=path, method=method, query_string=query,
                         environ_base={'REMOTE_ADDR': peer}).get_environ()
    env.pop('HTTP_HOST', None)
    for k, v in headers.items():
        env['HTTP_' + k.upper().replace('-', '_')] = v
    return Request(env)


OWN = {
    'home network, address with port':
        {**LAN, 'Origin': 'http://192.0.2.10:7654', 'Referer': 'http://192.0.2.10:7654/settings'},
    'home network, name with another published port':
        {'Host': 'nas.local:8080', 'Origin': 'http://nas.local:8080'},
    'home network, IPv6': {'Host': '[fd00::5]:7654', 'Origin': 'http://[fd00::5]:7654'},
    'own certificate': {'Host': '192.0.2.10:7654', 'Origin': 'https://192.0.2.10:7654'},
    'default port left out': {'Host': 'ev.local', 'Origin': 'http://ev.local'},
    'default port written out': {'Host': 'ev.local:443', 'Origin': 'https://ev.local'},
    'upper case and trailing dot': {'Host': 'EV.local.:7654', 'Origin': 'http://ev.local:7654'},
    'tailnet HTTPS, current browser':
        {**FRONT, 'Origin': 'https://ev.example.ts.net', 'Sec-Fetch-Site': 'same-origin'},
    'tailnet HTTPS, browser without Sec-Fetch-Site':
        {**FRONT, 'Origin': 'https://ev.example.ts.net'},
    'tailnet HTTPS on another port, old browser':
        {**FRONT, 'Host': 'ev.example.ts.net:8443', 'X-Forwarded-Host': 'ev.example.ts.net:8443',
         'Origin': 'https://ev.example.ts.net:8443'},
    'home screen app, reload by the person':
        {**FRONT, 'Origin': 'https://ev.example.ts.net', 'Sec-Fetch-Site': 'none'},
    'proxy replaces the host, current browser on HTTPS':
        {'Host': '127.0.0.1:7654', 'Origin': 'https://ev.example.org', 'Sec-Fetch-Site': 'same-origin'},
    'proxy replaces the host and forwards the original':
        {'Host': '127.0.0.1:7654', 'X-Forwarded-Host': 'ev.local:8080', 'Origin': 'http://ev.local:8080'},
    'proxy passes the name on but drops the port':
        {'Host': 'ev.local', 'X-Real-IP': '192.0.2.77', 'Origin': 'http://ev.local:8080'},
    'chain of proxies':
        {'Host': 'app:7654', 'X-Forwarded-Host': 'ev.example.org, inner:80', 'Origin': 'https://ev.example.org'},
    'old browser, only a referer': {**LAN, 'Referer': 'http://192.0.2.10:7654/input'},
    'old browser, nothing at all': dict(LAN),
    'script': {**LAN, 'User-Agent': 'curl/8.5.0'},
    'origin hidden, own referer':
        {**LAN, 'Origin': 'null', 'Referer': 'http://192.0.2.10:7654/settings'},
}

FOREIGN = {
    'other site, home network': {**LAN, 'Origin': 'https://other.example'},
    'other site, current browser':
        {**FRONT, 'Origin': 'https://other.example', 'Sec-Fetch-Site': 'cross-site'},
    'neighbour in the same domain':
        {**FRONT, 'Origin': 'https://nas.example.ts.net', 'Sec-Fetch-Site': 'same-site'},
    'other service on the same machine': {**LAN, 'Origin': 'http://192.0.2.10:5000'},
    'name that only starts the same': {**LAN, 'Origin': 'http://192.0.2.10:7654.other.example'},
    'name hidden in the user part': {**LAN, 'Origin': 'http://192.0.2.10:7654@other.example'},
    'origin hidden': {**LAN, 'Origin': 'null'},
    'origin hidden, foreign referer': {**LAN, 'Origin': 'null', 'Referer': 'https://other.example/'},
    'old browser, foreign referer': {**LAN, 'Referer': 'https://other.example/x'},
    'own address only in the path': {**LAN, 'Referer': 'https://other.example/http://192.0.2.10:7654'},
    'not a web address': {**LAN, 'Origin': 'file://'},
    'malformed': {**LAN, 'Origin': 'http://[::1'},
    'other site, origin missing, browser sure': {**FRONT, 'Sec-Fetch-Site': 'cross-site'},
}


@pytest.mark.parametrize('case', sorted(OWN))
def test_the_browser_says_own_page_or_nothing(case):
    assert OG.is_foreign(req(OWN[case])) is False


@pytest.mark.parametrize('case', sorted(FOREIGN))
def test_other_pages_do_not(case):
    assert OG.is_foreign(req(FOREIGN[case])) is True


def test_forwarded_host_counts_only_from_a_trusted_proxy(monkeypatch):
    h = {'Host': '10.0.0.5:7654', 'X-Forwarded-Host': 'ev.example.org', 'Origin': 'https://ev.example.org'}
    for peer in ('127.0.0.1', '::1', '172.18.0.3', '::ffff:172.18.0.3', TAILNET_PEER):
        assert OG.is_foreign(req(h, peer=peer)) is False, peer
    for peer in ('203.0.113.9', '2001:db8::9', '', 'x'):
        assert OG.is_foreign(req(h, peer=peer)) is True, peer
    # A list of one's own replaces the default.
    monkeypatch.setenv(OG.ENV_PROXIES, '203.0.113.0/24, nonsense')
    assert OG.is_foreign(req(h, peer='203.0.113.9')) is False
    assert OG.is_foreign(req(h, peer='172.18.0.3')) is True


def test_a_missing_port_is_only_forgiven_behind_a_proxy():
    h = {'Host': 'ev.local', 'Origin': 'http://ev.local:8080'}
    assert OG.is_foreign(req(h)) is True
    assert OG.is_foreign(req({**h, 'X-Forwarded-For': '192.0.2.7'})) is False
    assert OG.is_foreign(req({**h, 'X-Forwarded-For': '192.0.2.7'}, peer='203.0.113.9')) is True


def test_own_addresses_can_be_named(monkeypatch):
    h = {'Host': 'app:7654', 'Origin': 'http://ev.local:8080'}
    assert OG.is_foreign(req(h)) is True
    for value in ('http://ev.local:8080', 'http://ev.local:8080/', 'https://a.example, ev.local:8080', 'EV.local:8080'):
        monkeypatch.setenv(OG.ENV_ALLOWED, value)
        assert OG.is_foreign(req(h)) is False, value
        assert OG.is_foreign(req({**h, 'Origin': 'null'})) is True
        assert OG.is_foreign(req({**h, 'Origin': 'https://other.example'})) is True
    monkeypatch.setenv(OG.ENV_ALLOWED, '*')
    assert OG.is_foreign(req(h)) is True


def test_what_is_checked():
    assert OG.applies_to(req(LAN)) and OG.applies_to(req(LAN, method='DELETE'))
    assert not OG.applies_to(req(LAN, method='GET'))
    # equality, not a prefix
    assert not OG.applies_to(req(LAN, '/api/import/charging-invoice'))
    assert OG.applies_to(req(LAN, '/api/import/charging-invoice/x'))
    assert OG.applies_to(req(LAN, '/api/invoice-import/token'))


# ── the real app ──────────────────────────────────────────────────────
_SCRIPT = r"""
import json, re, sys
sys.path.insert(0, %r)
from app import create_app
from models.database import AppConfig
from services import origin_guard as OG
from services import energy_days, invoice_import, readonly_api
from services.readonly_api import hash_token
app = create_app()
client = app.test_client()                      # marked like a page of the app
bare = app.test_client()                        # says only what the test says
del bare.environ_base['HTTP_X_EV_REQUEST']
out = {}
OWN, FOREIGN = json.loads(%r), json.loads(%r)

def ask(method, path, headers, who=client, **kw):
    r = who.open(path, method=method, headers=headers,
                    environ_base={'REMOTE_ADDR': '192.168.1.20'}, **kw)
    return r

# 1. the refusal, before anything is stubbed
with app.app_context():
    AppConfig.set('app_language', 'en'); AppConfig.set('currency', 'EUR')
form = {'action': 'save_units', 'currency': 'CHF', 'distance_unit': 'km'}
def currency():
    with app.app_context():
        return AppConfig.get('currency')
r = ask('POST', '/settings', {**FOREIGN, 'Accept': 'text/html,*/*;q=0.8'}, data=form)
out['page'] = [r.status_code, r.headers.get(OG.REFUSED_HEADER), r.mimetype, r.get_data(as_text=True), currency()]
r = ask('POST', '/settings', FOREIGN, data=form)
out['json'] = [r.status_code, r.get_json(), currency()]
r = ask('POST', '/settings', OWN, data=form)
out['own'] = [r.status_code, currency()]
out['lang'] = {}
for lang in ('de', 'en', 'es', 'fr', 'it', 'nl'):
    with app.app_context():
        AppConfig.set('app_language', lang)
    out['lang'][lang] = ask('POST', '/settings', FOREIGN).get_json()['error']
with app.app_context():
    AppConfig.set('app_language', 'auto')
out['auto'] = ask('POST', '/settings', {**FOREIGN, 'Accept-Language': 'nl'}).get_json()['error']

# 1b. the mark
def token_of(path, who=bare):
    return re.search(r'(?:name="own-page" content|name="_own_page" value)="([0-9a-f]{64})"',
                     who.get(path).get_data(as_text=True)).group(1)
mark = token_of('/settings')
with app.app_context():
    AppConfig.set('currency', 'EUR')
def try_form(headers, value=None, who=bare, **extra):
    data = {**form, **extra}
    if value is not None:
        data['_own_page'] = value
    r = ask('POST', '/settings', headers, who=who, data=data)
    got = [r.status_code, currency()]
    with app.app_context():
        AppConfig.set('currency', 'EUR')
    return got
import io
out['mark'] = {
    'form of the app': try_form(OWN, mark),
    'form of the app, browser says nothing': try_form({}, mark),
    'with a file': try_form(OWN, mark, upload=(io.BytesIO(b'x'), 'x.txt')),
    'header': try_form({'X-EV-Request': '1'}),
    'no mark': try_form(OWN),
    'no mark, browser says nothing': try_form({}),
    'no mark, browser sure': try_form({**OWN, 'Sec-Fetch-Site': 'same-origin'}),
    'wrong mark': try_form(OWN, 'x' * 64),
    'odd mark': try_form(OWN, '\u00e4'),
    'mark from another site': try_form(FOREIGN, mark)}
out['mark_lang'] = {}
for lang in ('de', 'en', 'es', 'fr', 'it', 'nl'):
    with app.app_context():
        AppConfig.set('app_language', lang)
    out['mark_lang'][lang] = ask('POST', '/settings', OWN, who=bare).get_json()
r = ask('POST', '/settings', {**OWN, 'Accept': 'text/html'}, who=bare)
out['mark_page'] = [r.status_code, r.headers.get(OG.REFUSED_HEADER), r.get_data(as_text=True)]

# 2. token paths, real views
TOK = 'token-for-this-test'
paths = {'/api/energy-days/import': ('POST', energy_days.TOKEN_HASH_KEY),
         '/api/import/charging-invoice': ('POST', invoice_import.TOKEN_HASH_KEY),
         '/api/readonly/vehicle': ('GET', readonly_api.TOKEN_HASH_KEY)}
out['token_paths'] = sorted(OG.TOKEN_PATHS) == sorted(paths)
out['token'] = {}
def token_round():
    for path, (method, key) in paths.items():
        res = {}
        with app.app_context():
            AppConfig.set(key, '')
        res['off'] = ask(method, path, FOREIGN, who=bare, **({'json': {}} if method == 'POST' else {})).status_code
        with app.app_context():
            AppConfig.set(key, hash_token(TOK))
        kw = {'json': {}} if method == 'POST' else {}
        for name, h in (('own', OWN), ('foreign', FOREIGN), ('script', {})):
            res[name + '_none'] = ask(method, path, h, who=bare, **kw).status_code
            readonly_api._failures.clear() if hasattr(readonly_api, '_failures') else None
            res[name + '_valid'] = ask(method, path, {**h, 'Authorization': 'Bearer ' + TOK}, who=bare, **kw).status_code
        out['token'][path] = res
token_round()
out['health'] = [ask('GET', '/api/health', h, who=bare).status_code for h in (OWN, FOREIGN, {})]

# 3. every writing route, views stubbed
out['routes'] = {}
for name in list(app.view_functions):
    app.view_functions[name] = lambda **kw: ('', 204)
for rule in app.url_map.iter_rules():
    path = re.sub(r'<int:[^>]+>', '1', rule.rule)
    path = re.sub(r'<[^>]+>', 'x', path)
    for method in sorted((rule.methods or set()) - OG.SAFE_METHODS):
        out['routes'][method + ' ' + path] = {
            'foreign': ask(method, path, FOREIGN).status_code,
            'foreign_sure': ask(method, path, {'Sec-Fetch-Site': 'cross-site'}).status_code,
            'own': ask(method, path, OWN).status_code,
            'own_sure': ask(method, path, {**OWN, 'Sec-Fetch-Site': 'same-origin'}).status_code,
            'old_browser_form': ask(method, path, {}, who=bare, data={'_own_page': mark}).status_code,
            'script_with_header': ask(method, path, {'X-EV-Request': 'cron'}, who=bare).status_code,
            'own_without_mark': ask(method, path, OWN, who=bare).status_code,
            'nothing_said': ask(method, path, {}, who=bare).status_code}

# 4. with the web login on: a foreign page is told so before the login answers
from services.auth_service import set_credentials
with app.app_context():
    set_credentials('owner', 'a-long-password-1')
out['login_on'] = {
    'foreign': ask('POST', '/settings', FOREIGN).status_code,
    'foreign_login': ask('POST', '/login', FOREIGN).status_code,
    'own': ask('POST', '/settings', OWN).status_code,
    'own_login': ask('POST', '/login', OWN).status_code,
    'login_form': ask('POST', '/login', OWN, who=bare, data={'_own_page': mark}).status_code,
    'token': ask('POST', '/api/energy-days/import', FOREIGN, who=bare).status_code,
    'health': ask('GET', '/api/health', FOREIGN).status_code}
# behind the web login the mark is another one than on the sign-in page
with bare.session_transaction() as s:
    s['authed_user'] = 'owner'
with app.test_request_context('/'):
    from flask import session
    session['authed_user'] = 'owner'
    inside = OG.page_token()
out['signed_in'] = {
    'marks_differ': inside != mark,
    'inside': ask('POST', '/settings', OWN, who=bare, data={'_own_page': inside}).status_code,
    'from_outside': ask('POST', '/settings', OWN, who=bare, data={'_own_page': mark}).status_code,
    'login_page_of_another_tab': ask('POST', '/login', OWN, who=bare, data={'_own_page': mark}).status_code}
print('JSON>' + json.dumps(out))
sys.stdout.flush()
import os
os._exit(0)
"""


@pytest.fixture(scope='module')
def app_says():
    d = tempfile.mkdtemp(prefix='evct-origin-')
    script = _SCRIPT % (ROOT, json.dumps({'Origin': 'http://localhost'}),
                        json.dumps({'Origin': 'https://other.example'}))
    try:
        env = dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='origin-test')
        env.pop(OG.ENV_ALLOWED, None)
        env.pop(OG.ENV_PROXIES, None)
        p = subprocess.run([sys.executable, '-c', script], env=env,
                           capture_output=True, text=True, timeout=300, cwd=ROOT)
        line = [ln for ln in p.stdout.splitlines() if ln.startswith('JSON>')]
        assert line, p.stdout[-800:] + p.stderr[-3000:]
        return json.loads(line[-1][5:])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_every_writing_route(app_says):
    routes = dict(app_says['routes'])
    exempt = {k: routes.pop(k) for k in list(routes) if k.split(' ', 1)[1] in OG.TOKEN_PATHS}
    assert len(routes) > 80, len(routes)
    want = {'foreign': 403, 'foreign_sure': 403, 'own': 204, 'own_sure': 204, 'old_browser_form': 204,
            'script_with_header': 204, 'own_without_mark': 403, 'nothing_said': 403}
    bad = {k: v for k, v in routes.items() if v != want}
    assert not bad, bad
    # The exempt ones reach their view, which asks for the token itself.
    assert len(exempt) == 2 and all(set(v.values()) == {204} for v in exempt.values())


def test_only_a_current_page_of_the_app_carries_the_mark(app_says):
    done, not_done = [302, 'CHF'], [403, 'EUR']
    assert app_says['mark'] == {
        'form of the app': done, 'form of the app, browser says nothing': done,
        'with a file': done, 'header': done,
        'no mark': not_done, 'no mark, browser says nothing': not_done, 'no mark, browser sure': not_done,
        'wrong mark': not_done, 'odd mark': not_done, 'mark from another site': not_done}
    assert app_says['signed_in'] == {'marks_differ': True, 'inside': 204, 'from_outside': 403,
                                     'login_page_of_another_tab': 204}


def test_an_outdated_page_is_told_to_reload(app_says):
    said = app_says['mark_lang']
    assert len({b['error'] for b in said.values()}) == 6
    for lang, body in said.items():
        assert body['code'] == 'no_mark' and body['header'] == OG.OWN_HEADER and body['ok'] is False, lang
        assert not body['error'].startswith('guard.'), lang
    code, header, html = app_says['mark_page']
    assert (code, header) == (403, 'no_mark')
    assert 'EV_ALLOWED_ORIGINS' not in html and 'guard.' not in html


def test_the_server_does_not_know_the_test_client():
    """``app.test_client()`` adds the header itself; that must stay a
    matter of the client."""
    with open(os.path.join(ROOT, 'services', 'origin_guard.py'), encoding='utf-8') as fh:
        src = fh.read()
    assert src.count('_ENVIRON_KEY') == 2 and 'app.testing' not in src and 'TESTING' not in src


def test_nothing_is_changed_and_the_sender_is_told(app_says):
    code, header, mime, html, currency = app_says['page']
    assert (code, header, mime, currency) == (403, 'cross_origin', 'text/html', 'EUR')
    assert 'https://other.example' in html and 'EV_ALLOWED_ORIGINS' in html and 'guard.' not in html
    code, body, currency = app_says['json']
    assert code == 403 and currency == 'EUR'
    assert body['ok'] is False and body['code'] == 'cross_origin' and 'https://other.example' in body['error']
    assert app_says['own'] == [302, 'CHF']


def test_the_message_speaks_the_language_of_the_app(app_says):
    said = app_says['lang']
    assert len(set(said.values())) == 6
    for lang, text in said.items():
        assert 'https://other.example' in text and 'localhost' in text and '{' not in text, lang
    assert app_says['auto'] == said['nl']


def test_token_paths_depend_on_the_token_alone(app_says):
    assert app_says['token_paths'] is True
    for path, res in app_says['token'].items():
        assert res['off'] == 404, (path, res)
        for who in ('own', 'foreign', 'script'):
            assert res[who + '_none'] == 401, (path, who, res)
            # accepted: 200, or 400 because the test sends an empty document
            assert res[who + '_valid'] in (200, 400, 422), (path, who, res)
    assert app_says['health'] == [200, 200, 200]


def test_with_the_web_login_on(app_says):
    assert app_says['login_on'] == {'foreign': 403, 'foreign_login': 403, 'own': 401,
                                    'own_login': 204, 'login_form': 204, 'token': 204, 'health': 204}


def test_no_second_check_beside_the_central_one():
    """A route with its own idea of "same origin" would drift apart again."""
    for folder, _dirs, files in os.walk(os.path.join(ROOT, 'services')):
        for name in files:
            if name.endswith('.py') and name != 'origin_guard.py':
                with open(os.path.join(folder, name), encoding='utf-8') as fh:
                    assert not re.search(r"headers\.get\('(Origin|Sec-Fetch-Site)'\)", fh.read()), name


def test_every_page_marks_what_it_sends():
    folder = os.path.join(ROOT, 'templates')
    for tpl in ('base.html', 'setup.html'):
        with open(os.path.join(folder, tpl), encoding='utf-8') as fh:
            html = fh.read()
        assert 0 < html.index('name="own-page"') < html.index('js/own_page.js'), tpl
        assert 'fetch(' not in html[:html.index('js/own_page.js')], tpl
    for tpl in sorted(os.listdir(folder)):
        with open(os.path.join(folder, tpl), encoding='utf-8') as fh:
            html = fh.read()
        if '<html' in html and re.search(r'<form[^>]*method="?post|fetch\(', html, re.I):
            assert 'js/own_page.js' in html or 'own_page_token()' in html, tpl
        # a link signs nobody out
        for link in re.findall(r'<a[^>]*href="/logout"[^>]*>', html):
            assert 'data-post' in link, tpl
