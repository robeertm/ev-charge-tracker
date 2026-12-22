# -*- coding: utf-8 -*-
"""Version history behind the version number: the data (every CHANGELOG version, every app language, plain sentences),
the merge tool (fragments -> one entry) and the page markup. The window itself is tested in test_whats_new_browser.py."""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'static' / 'whatsnew'
sys.path.insert(0, str(ROOT / 'tools'))
import whats_new_check as W  # noqa: E402

LANGS = W.languages()


def test_every_version_in_every_language():
    assert LANGS == ['de', 'en', 'es', 'fr', 'it', 'nl']
    assert W.check() == []


def test_entries_cover_every_changelog_version_once():
    cl = [v for v, _ in W.changelog_versions()]
    idx = json.loads((DATA / 'versions.json').read_text())['versions']
    seen = [v for e in idx for v in W.covered(e)]
    assert sorted(seen) == sorted(cl) and len(seen) == len(set(seen))
    # newest first, and an entry's smaller versions are older than its own and from the same day
    assert [e['v'] for e in idx] == [v for v in cl if v in {e['v'] for e in idx}]
    dates = dict(W.changelog_versions())
    for e in idx:
        assert all(dates[v] == e['date'] for v in W.covered(e)), e


LEAKS = re.compile(r"#\d{3,}|`|\*\*|<[a-z/]|\.py\b|\.js\b|\.html\b|https?://|\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b|/api/")


def test_sentences_are_plain_user_text():
    bad = []
    for lang in LANGS:
        d = json.loads((DATA / ('%s.json' % lang)).read_text(encoding='utf-8'))
        for v, items in d.items():
            for s in items:
                if LEAKS.search(s) or len(s) > 400 or s != s.strip():
                    bad.append((lang, v, s[:60]))
    assert not bad, bad[:5]


def test_other_languages_are_translated_not_copied():
    en = json.loads((DATA / 'en.json').read_text(encoding='utf-8'))
    for lang in LANGS:
        if lang == 'en':
            continue
        d = json.loads((DATA / ('%s.json' % lang)).read_text(encoding='utf-8'))
        same = sum(1 for v in en for a, b in zip(en[v], d[v]) if a == b)
        assert same < 8, (lang, same)


def test_check_finds_a_missing_entry(tmp_path, monkeypatch):
    for f in DATA.glob('*.json'):
        (tmp_path / f.name).write_text(f.read_text(encoding='utf-8'), encoding='utf-8')
    d = json.loads((tmp_path / 'fr.json').read_text(encoding='utf-8'))
    d.pop('3.0.286')
    (tmp_path / 'fr.json').write_text(json.dumps(d), encoding='utf-8')
    monkeypatch.setattr(W, 'DATA', tmp_path)
    assert any('fr.json' in p and '3.0.286' in p for p in W.check())


def _sandbox(tmp_path, monkeypatch, new_version='3.0.999'):
    """A copy of the data, a CHANGELOG with one more (unreleased -> stamped) version, and a fragment folder."""
    data = tmp_path / 'whatsnew'
    data.mkdir()
    for f in DATA.glob('*.json'):
        (data / f.name).write_text(f.read_text(encoding='utf-8'), encoding='utf-8')
    cl = tmp_path / 'CHANGELOG.md'
    cl.write_text('# Changelog\n\n## [Unreleased]\n\n## v%s (2030-01-02)\n\n### Added\n- x\n\n' % new_version
                  + (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8').split('## [Unreleased]', 1)[1].lstrip(), encoding='utf-8')
    monkeypatch.setattr(W, 'DATA', data)
    monkeypatch.setattr(W, 'CHANGELOG', cl)
    return data


def _fragment(data, name, **sentences):
    (data / 'unreleased').mkdir(exist_ok=True)
    body = {'date': '2030-01-02'}
    for lang in LANGS:
        body[lang] = sentences.get(lang) or ['%s sentence in %s.' % (name, lang)]
    (data / 'unreleased' / ('%s.json' % name)).write_text(json.dumps(body), encoding='utf-8')


def test_close_collects_fragments_under_the_new_version(tmp_path, monkeypatch, capsys):
    data = _sandbox(tmp_path, monkeypatch)
    _fragment(data, 'b-second')
    _fragment(data, 'a-first')
    W.close()
    idx = json.loads((data / 'versions.json').read_text())['versions']
    assert idx[0] == {'v': '3.0.999', 'date': '2030-01-02'}
    for lang in LANGS:
        d = json.loads((data / ('%s.json' % lang)).read_text(encoding='utf-8'))
        assert d['3.0.999'] == ['a-first sentence in %s.' % lang, 'b-second sentence in %s.' % lang]
        assert next(iter(d)) == '3.0.999'
    assert not list((data / 'unreleased').glob('*.json'))
    assert W.check() == []


def test_close_without_fragment_writes_the_behind_the_scenes_sentence(tmp_path, monkeypatch):
    data = _sandbox(tmp_path, monkeypatch)
    W.close()
    for lang in LANGS:
        d = json.loads((data / ('%s.json' % lang)).read_text(encoding='utf-8'))
        assert d['3.0.999'] == [W.BEHIND[lang]]
    assert W.check() == []


def test_close_is_idempotent_and_refuses_leftover_fragments(tmp_path, monkeypatch, capsys):
    data = _sandbox(tmp_path, monkeypatch)
    W.close()
    W.close()                                  # nothing to do the second time
    _fragment(data, 'late')
    with pytest.raises(SystemExit):
        W.close()


def test_a_fragment_must_have_every_language_and_a_date(tmp_path, monkeypatch):
    data = _sandbox(tmp_path, monkeypatch)
    _fragment(data, 'ok')
    f = data / 'unreleased' / 'bad.json'
    f.write_text(json.dumps({'en': ['only english']}), encoding='utf-8')
    problems = W.check()
    assert any('bad.json' in p and '"date"' in p for p in problems)
    assert any('bad.json' in p and '"de"' in p for p in problems)
    with pytest.raises(SystemExit):
        W.close()                              # a bad fragment stops the merge instead of writing half an entry


def test_branch_check_wants_a_fragment_for_visible_changes(monkeypatch):
    seen = {'files': {'templates/base.html': 'M', 'tests/test_x.py': 'A'}}
    monkeypatch.setattr(W, 'branch_files', lambda base='origin/main': seen['files'])
    assert W.check_branch() and 'templates/base.html' in W.check_branch()[0]
    seen['files'] = {'tests/test_x.py': 'A', 'docs/x.md': 'M', 'tools/y.py': 'M', 'CHANGELOG.md': 'M'}
    assert W.check_branch() == []
    seen['files'] = {'app.py': 'M', 'static/whatsnew/unreleased/x.json': 'A'}
    assert W.check_branch() == []
    seen['files'] = {'static/whatsnew/de.json': 'M'}
    assert W.check_branch() == []              # data files themselves are not "visible"


def test_merge_rule_declared_for_the_werkstatt():
    decl = json.loads((ROOT / 'werkstatt-merge.json').read_text())
    assert ['python3', 'tools/whats_new_check.py', '--close'] in decl['nach_stempeln']
    assert ['python3', 'tools/whats_new_check.py'] in decl['nach_stempeln']


def test_every_place_with_the_version_is_a_button():
    base = (ROOT / 'templates' / 'base.html').read_text(encoding='utf-8')
    assert base.count('data-whatsnew="{{ app_version }}"') == 2          # navbar and footer
    assert "_whatsnew.html" in base
    assert 'data-whatsnew="{{ app_version }}"' in (ROOT / 'templates' / 'settings.html').read_text(encoding='utf-8')
    assert 'data-whatsnew="{{ app_version }}"' in (ROOT / 'templates' / 'setup.html').read_text(encoding='utf-8')
    for lang in LANGS:
        d = json.loads((ROOT / 'translations' / ('%s.json' % lang)).read_text(encoding='utf-8'))
        for key in ('wn.title', 'wn.open', 'wn.close', 'wn.current', 'wn.older', 'wn.group', 'wn.loading', 'wn.error'):
            assert d.get(key), (lang, key)
        assert '{n}' in d['wn.older'] and '{n}' in d['wn.group']


def test_waiting_fragment_is_fine_and_the_next_close_takes_every_open_version(tmp_path, monkeypatch):
    """A release stamped before the merge rule counted from main leaves its fragment and its version without a line;
    the check stays green for it and the next close puts both versions into one entry."""
    data = _sandbox(tmp_path, monkeypatch)
    _fragment(data, 'feature')
    assert W.check() == []                      # newest version waits for its close
    cl = W.CHANGELOG
    cl.write_text(cl.read_text(encoding='utf-8').replace('## [Unreleased]\n', '## [Unreleased]\n\n## v3.0.1000 (2030-01-03)\n\n- y\n', 1), encoding='utf-8')
    _fragment(data, 'next')
    W.close()
    idx = json.loads((data / 'versions.json').read_text())['versions']
    assert idx[0] == {'v': '3.0.1000', 'date': '2030-01-03', 'also': ['3.0.999']}
    d = json.loads((data / 'en.json').read_text(encoding='utf-8'))
    assert d['3.0.1000'] == ['feature sentence in en.', 'next sentence in en.'] and '3.0.999' not in d
    assert W.check() == []
