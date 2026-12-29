# -*- coding: utf-8 -*-
"""Design system (v3.0.283): one set of tokens, the phone tab bar and the
overview tiles.

  * custom.css defines the tokens once (light and dark) and the shared
    pieces (card, tile, table head, tab bar);
  * base.html has the phone tab bar with the four main tabs and "More",
    its labels exist in every language;
  * the overview tiles (dashboard and charge pages) read this month and the
    month before correctly, base fees included like the monthly cost chart.
"""
import json
import os
import re
import sys
from datetime import date

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import db, Charge  # noqa: E402
from services import stats_service as S  # noqa: E402

LANGS = ('de', 'en', 'es', 'fr', 'it', 'nl')


def _read(*p):
    with open(os.path.join(ROOT, *p), encoding='utf-8') as f:
        return f.read()


def test_tokens_defined_for_both_themes():
    css = _read('static', 'css', 'custom.css')
    light = re.search(r':root, \[data-bs-theme="light"\] \{([^}]*--ev-radius:[^}]*)\}', css)
    dark = re.search(r'\[data-bs-theme="dark"\] \{([^}]*--ev-surface:[^}]*)\}', css)
    assert light, 'light token block missing'
    assert dark, 'dark token block missing'
    for tok in ('--ev-bg', '--ev-surface', '--ev-border', '--ev-shadow', '--ev-title'):
        assert tok + ':' in light.group(1), f'light lacks {tok}'
        assert tok + ':' in dark.group(1), f'dark lacks {tok}'
    for sel in ('.ev-page-title', '.ev-tiles', '.ev-tile', '.ev-tabbar', '.kpi-card'):
        assert sel in css, f'{sel} missing in custom.css'
    # no web font from the network: the system font stack only
    assert '@import' not in css and 'fonts.googleapis' not in css



def _blurs(shadow):
    """True if any layer of a box-shadow value has a blur radius > 0."""
    for layer in re.split(r',(?![^(]*\))', shadow):
        lengths = re.findall(r'(-?\d*\.?\d+)(?:px)?(?=\s|$)', re.sub(r'rgba?\([^)]*\)|#[0-9a-fA-F]+', '', layer).strip())
        if len(lengths) >= 3 and float(lengths[2]) > 0:
            return True
    return False


def test_cards_and_bars_never_carry_a_blurred_shadow():
    # A soft shadow around every chart card and the fixed bars made WebKit at
    # phone pixel density paint 2-4x slower (cold dashboard, chart photos).
    css = _read('static', 'css', 'custom.css')
    for m in re.finditer(r'--ev-shadow:\s*([^;]+);', css):
        assert not _blurs(m.group(1)), m.group(0)
    for sel in ('.ev-topbar', '.ev-tabbar', '.card', '.ev-tile', '.kpi-card'):
        for m in re.finditer(re.escape(sel) + r'[^{,]*\{([^}]*)\}', css):
            for sh in re.findall(r'box-shadow:\s*([^;]+);', m.group(1)):
                assert sh.strip().startswith('var(') or sh.strip() == 'none' or not _blurs(sh), (sel, sh)
    assert not _blurs('0 1px 0 rgba(0, 0, 0, .4)') and _blurs('0 2px 8px rgba(0, 0, 0, .1)')

def test_phone_tab_bar_in_base():
    base = _read('templates', 'base.html')
    m = re.search(r'<nav class="ev-tabbar".*?</nav>', base, flags=re.S)
    assert m, 'tab bar missing in base.html'
    bar = m.group(0)
    for href in ('href="/"', 'href="/input"', 'href="/trips"', 'href="/report"'):
        assert href in bar
    assert 'data-bs-target="#navbarNav"' in bar, '"More" must open the full menu'
    keys = set(re.findall(r"t\('(nav\.tab_[a-z]+)'\)", bar))
    assert keys == {'nav.tab_home', 'nav.tab_charge', 'nav.tab_trips', 'nav.tab_report', 'nav.tab_more'}
    for lang in LANGS:
        tr = json.loads(_read('translations', f'{lang}.json'))
        for k in keys:
            assert tr.get(k, '').strip(), f'{lang}: {k} missing'
            # one short word or two: the tab bar has 1/5 of a phone's width
            assert len(tr[k]) <= 10, f'{lang}: {k} too long for the tab bar ({tr[k]!r})'


def test_every_page_title_uses_the_same_style():
    for name in ('input', 'trips', 'maintenance', 'pricing', 'obd', 'logs', 'settings',
                 'report', 'year_review', 'energy_days', 'data_act', 'xpeng_connect', 'vehicle_raw', 'edit', 'vehicle_code'):
        src = _read('templates', f'{name}.html')
        assert 'ev-page-title' in src, f'{name}.html: page title without .ev-page-title'


@pytest.fixture
def app():
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
        yield a
        db.session.remove()
        db.drop_all()


def _charge(d, kwh, cost, typ='AC', hour=None, vid=None):
    db.session.add(Charge(date=d, kwh_loaded=kwh, total_cost=cost, charge_type=typ,
                          charge_hour=hour, vehicle_id=vid))


def test_overview_this_month_and_month_before(app):
    _charge(date(2026, 11, 3), 40.0, 12.0)
    _charge(date(2026, 11, 20), 20.0, 8.0, typ='DC')
    _charge(date(2026, 12, 2), 30.0, 9.0, hour=8)
    _charge(date(2026, 12, 2), 10.0, 6.0, typ='DC', hour=18)
    db.session.commit()
    o = S.get_overview_tiles(today=date(2026, 12, 21))
    assert o['month']['kwh'] == pytest.approx(40.0)
    assert o['month']['cost'] == pytest.approx(15.0)
    assert o['month']['count'] == 2
    assert o['month']['price'] == pytest.approx(0.375)
    assert o['prev']['kwh'] == pytest.approx(60.0)
    assert o['prev']['price'] == pytest.approx(20.0 / 60.0, abs=1e-3)
    # the last charge is the later one of the same day
    assert o['last']['kwh'] == pytest.approx(10.0) and o['last']['type'] == 'DC'


def test_overview_january_compares_with_december(app):
    _charge(date(2025, 12, 30), 25.0, 7.5)
    db.session.commit()
    o = S.get_overview_tiles(today=date(2026, 1, 5))
    assert o['month'] == {'kwh': 0.0, 'cost': 0.0, 'count': 0, 'price': None, 'estimated': False, 'drive': None, 'km': 0.0}
    assert o['prev']['kwh'] == pytest.approx(25.0)


def test_overview_follows_the_picked_car(app):
    _charge(date(2026, 12, 1), 30.0, 9.0, vid=1)
    _charge(date(2026, 12, 5), 50.0, 20.0, vid=2)
    db.session.commit()
    o1 = S.get_overview_tiles(vehicle_id=1, today=date(2026, 12, 21))
    assert o1['month']['kwh'] == pytest.approx(30.0) and o1['last']['kwh'] == pytest.approx(30.0)
    fleet = S.get_overview_tiles(today=date(2026, 12, 21))
    assert fleet['month']['kwh'] == pytest.approx(80.0)


def test_obd_cards_keep_natural_height_and_preview_is_bounded():
    html = _read('templates', 'obd.html')
    css = _read('static', 'css', 'custom.css')
    # the short read result does not stretch to the tall connect card
    assert html.count('class="card ev-card-natural"') == 2
    assert re.search(r'\.card\.ev-card-natural\s*\{\s*height:\s*auto', css)
    # the certificate preview: bounded height, no 130 % sheet, fallback inside the card
    assert '--bs-aspect-ratio: 130%' not in html and '--bs-aspect-ratio:130%' not in html
    assert re.search(r'\.ev-pdf-frame\s*\{[^}]*height:\s*clamp\(', css)
    assert 'id="obdCertNoPreview"' in html and 'id="obdCertTpl"' in html
    assert "navigator.pdfViewerEnabled === false" in html
    assert "getClientRects().length > 0" in html          # the object shows its fallback = no viewer
    assert '<iframe' not in html                           # an iframe cannot show what the object could not
