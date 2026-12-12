"""No new English literals in the German interface (#3009).

Templates must not carry a bare English word in user-facing attributes
(aria-label, placeholder, title, alt) or in the common JS fallbacks. Every
visible text goes through ``t('key')`` so all six languages get it. Proper
names and units sit in ALLOWED, each with a reason.
"""
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(__file__))
TEMPLATES = os.path.join(ROOT, 'templates')

# Attribute values that stay as written: brand names, units, protocol
# examples, input masks — never translated.
ALLOWED = {
    'GPS': 'abbreviation, same in every language',
    'kW': 'unit', 'kWh': 'unit', 'kg': 'unit', 'EU': 'region code',
    'RESET': 'confirmation word the user must type literally',
    'Telegram': 'brand', 'ntfy': 'brand',
}
_ATTR = re.compile(r'\b(aria-label|placeholder|title|alt)="([^"{}]*)"')
_WORD = re.compile(r'^[A-Za-z][A-Za-z ]*$')
_JS_FALLBACK = re.compile(r"\|\|\s*'(Error|Delete|Close|Cancel|Save|Loading)'")


def _templates():
    for name in sorted(os.listdir(TEMPLATES)):
        if name.endswith('.html'):
            with open(os.path.join(TEMPLATES, name), encoding='utf-8') as fh:
                yield name, fh.read()


def test_no_bare_english_attributes():
    bad = []
    for name, text in _templates():
        for m in _ATTR.finditer(text):
            val = m.group(2).strip()
            if _WORD.match(val) and val not in ALLOWED:
                bad.append(f'{name}: {m.group(1)}="{val}"')
    assert not bad, 'untranslated literals, use t(): ' + '; '.join(bad[:15])


def test_no_english_js_fallbacks():
    bad = [f'{n}: {m.group(0)}' for n, t in _templates()
           for m in _JS_FALLBACK.finditer(t)]
    assert not bad, 'English JS fallbacks, use t(): ' + '; '.join(bad[:15])


def test_html_lang_follows_the_interface():
    with open(os.path.join(TEMPLATES, 'base.html'), encoding='utf-8') as fh:
        assert '<html lang="{{ current_lang() }}"' in fh.read()


def test_new_keys_exist_in_all_languages():
    for lang in ('de', 'en', 'fr', 'es', 'it', 'nl'):
        with open(os.path.join(ROOT, 'translations', f'{lang}.json'), encoding='utf-8') as fh:
            d = json.load(fh)
        for k in ('common.close', 'common.error', 'common.delete', 'map.zoom_in', 'map.zoom_out'):
            assert d.get(k), (lang, k)
