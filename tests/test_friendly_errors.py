"""Failures reach the user as plain sentences with a "what now?" (no codes,
tracebacks or JSON), in all six languages."""
import json
import os
import re

import pytest

from services import friendly_error as fe
from services.i18n import set_language

DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'translations')
LANGS = ['en', 'de', 'fr', 'es', 'nl', 'it']
KEYS = ['errx.connector_network', 'errx.connector_auth', 'errx.connector_rate',
        'errx.connector_other', 'errx.import_file', 'errx.network', 'errx.rate',
        'errx.generic', 'errx.js_network', 'errx.js_reply', 'errx.js_server',
        'errx.js_auth', 'errx.js_rate', 'errx.js_other']


@pytest.mark.parametrize('lang', LANGS)
def test_keys_complete_and_clean(lang):
    d = json.load(open(os.path.join(DIR, lang + '.json'), encoding='utf-8'))
    for k in KEYS:
        assert d.get(k, '').strip(), (lang, k)
        assert not re.search(r'\b(40\d|50\d|Traceback|HTTP|JSON)\b', d[k]), (lang, k)


@pytest.mark.parametrize('exc,kind', [
    (ConnectionError('Max retries exceeded'), 'network'),
    (TimeoutError('timed out'), 'network'),
    (Exception('401 Unauthorized'), 'auth'),
    (Exception('429 Too Many Requests'), 'rate'),
    (UnicodeDecodeError('utf-8', b'x', 0, 1, 'bad'), 'file'),
])
def test_kind(exc, kind):
    assert fe.kind_of(exc) == kind


@pytest.mark.parametrize('lang', LANGS)
def test_describe_hides_raw_text(lang):
    set_language(lang)
    try:
        for exc, ctx in [(Exception('Traceback 500 {"error": "x"}'), 'connector'),
                         (ValueError('bad csv'), 'import'),
                         (ConnectionError('refused'), 'generic')]:
            msg = fe.describe(exc, name='Car', context=ctx, log=False)
            assert msg and not msg.startswith('errx.')
            assert 'Traceback' not in msg and '{' not in msg and '500' not in msg
    finally:
        set_language('de')
