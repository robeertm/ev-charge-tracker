# -*- coding: utf-8 -*-
"""What comes first: dashboard head and its state, sections that fold, report
tabs with their state in the address, order of the menu."""
import json
import os
import re
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services import live_state  # noqa: E402

LANGS = ('de', 'en', 'es', 'fr', 'it', 'nl')
NOW = datetime(2026, 5, 4, 12, 0)


def _read(*p):
    with open(os.path.join(ROOT, *p), encoding='utf-8') as fh:
        return fh.read()


def _row(minutes, km=1000, charging=False):
    return SimpleNamespace(timestamp=NOW - timedelta(minutes=minutes), odometer_km=km, is_charging=charging)


# ── charging, driving, parked ─────────────────────────────────────────
def test_state_of_the_car():
    s = live_state.state_of
    assert s([], NOW) is None
    assert s([_row(5, charging=True)], NOW) == 'charging'
    assert s([_row(60 * 7, charging=True)], NOW) == 'parked'            # a charge of this morning
    assert s([_row(5, 1010), _row(20, 1000)], NOW) == 'driving'
    assert s([_row(5, 1010), _row(20, 1010)], NOW) == 'parked'
    assert s([_row(50, 1010), _row(60, 1000)], NOW) == 'parked'         # drove, but not any more
    assert s([_row(5, 1010), _row(300, 1000)], NOW) == 'parked'         # somewhere in those five hours
    assert s([_row(5, 1010), _row(9, None), _row(20, 1000)], NOW) == 'driving'
    assert s([_row(5, None), _row(20, 1000)], NOW) == 'parked'


# ── sections that fold ────────────────────────────────────────────────
def test_sections_remember_only_what_the_user_did():
    js = _read('static', 'js', 'folds.js')
    dash = _read('templates', 'dashboard.html')
    assert "js/folds.js" in dash
    assert len(re.findall(r'fold_begin\(', dash)) == len(re.findall(r'fold_end\(\)', dash)) >= 4
    ids = re.findall(r"fold_begin\('(\w+)'", dash)
    assert len(ids) == len(set(ids)), ids
    assert "addEventListener('click'" in js and 'localStorage.setItem' in js
    # ?open=all and #id open without being remembered
    assert js.index('if (!head || all) return;') < js.index('localStorage.setItem')


# ── one tile ──────────────────────────────────────────────────────────
def test_dashboard_and_report_share_one_tile():
    for name in ('dashboard.html', 'report.html', 'energy_days.html', 'year_review.html', 'trips.html'):
        src = _read('templates', name)
        assert re.search(r"from '_tiles.html' import [\w, ]*\btile\b", src), name
        for old in ('highlight-card', 'report-kpi', 'kpi-card'):
            assert old not in src, (name, old)


# ── report tabs ───────────────────────────────────────────────────────
def test_report_tabs_are_in_the_address():
    src = _read('templates', 'report.html')
    tabs = re.findall(r'class="tab-pane[^"]*" id="pane-(\w+)"', src)
    assert tabs == ['cost', 'use', 'charge', 'trips']
    assert "history.replaceState" in src and "remember({tab: b.dataset.tab})" in src
    assert "remember({range: preset" in src
    # a free charge says so instead of 0.000
    assert "put('hlCheapestCharge', T.free)" in src
    # the PDF is a page of its own and stays complete
    assert 'href="/report/export.pdf"' in src


# ── menu ──────────────────────────────────────────────────────────────
def test_menu_order_daily_first_tools_last():
    base = _read('templates', 'base.html')
    nav = base[base.index('set _nav'):base.index('macro nav_link')]
    assert re.findall(r"\('(/\w*)', \(", nav) == [
        '/', '/input', '/trips', '/report', '/pricing', '/maintenance', '/obd', '/logs', '/settings']
    assert nav.index("'/maintenance'") < nav.index('set _tools') < nav.index("'/obd'")
    for lang in LANGS:
        tr = json.loads(_read('translations', lang + '.json'))
        for k in re.findall(r"t\('([\w.]+)'", nav):
            assert tr.get(k, '').strip(), (lang, k)


def test_same_place_name_is_said_once():
    src = _read('templates', '_history_section.html')
    from jinja2 import Environment
    part = src[src.index('{% set _place ='):]
    part = part[:part.index('</div>') + 6] + '{% endif %}'
    tpl = Environment().from_string(part)

    def text(op, loc):
        html = tpl.render(c=SimpleNamespace(operator=op, location_name=loc))
        return ' '.join(re.sub(r'<[^>]+>', ' ', html).split())
    assert text('Home', 'home ') == 'Home'
    assert text('Grid One', 'Home') == 'Grid One · Home'
    assert text(None, 'Home') == 'Home'
    assert text(None, None) == ''


def test_weather_card_waits_for_the_chart_helper():
    """A quick answer came before makeExpandableChart was parsed; the error took the card away."""
    src = _read('templates', 'dashboard.html')
    block = src[src.index("if (weatherCol) fetch('/api/weather/correlation')"):]
    block = block[:block.index('.catch(noWeather)')]
    assert 0 < block.index('await pageReady') < block.index("makeExpandableChart('weatherChart'")
