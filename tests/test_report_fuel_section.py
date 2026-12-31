# -*- coding: utf-8 -*-
"""The report section "comparison with the fuel car" (plan S6), on the demo
data with several countries: the figures agree with the summary of the report,
a month's bar is what the report says for that month, every language renders
without a raw key, the PDF has its page, and miles with US dollars read in
gallons. No network.

Run with:  python3 -m pytest tests/test_report_fuel_section.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from calendar import monthrange
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

LANGS = ('de', 'en', 'es', 'fr', 'it', 'nl')
RAW_KEY = re.compile(r'\b(report|fuel|rpdf|ice)\.(fcmp|grade|level|fuel)_?\w*')
OFF = {'EV_FUEL_PRICES': 'off', 'EV_FUEL_BACKFILL': 'off', 'EV_GEO_BORDERS': 'off'}


def test_granularity_follows_the_calendar_months():
    from services.fuel_price import section as F
    assert F.granularity(date(2026, 12, 1), date(2026, 12, 31)) == 'week'
    assert F.granularity(date(2026, 11, 30), date(2026, 12, 6)) == 'month'
    assert F.granularity(date(2026, 1, 1), date(2026, 12, 31)) == 'month'


def test_shares_add_up_to_one_hundred():
    from services.fuel_price import section as F
    for counts in ({'country': 1, 'area': 1, 'fixed': 1}, {'country': 62, 'area': 38},
                   {'station': 1, 'country': 6, 'estimate': 1, 'fixed': 3}):
        out = F.shares(counts)
        assert sum(out.values()) == 100, out
    assert F.shares({'country': 0}) == {}


@pytest.fixture(scope='module')
def demo_dir():
    data = tempfile.mkdtemp(prefix='evct-fcmp-')
    env = dict(os.environ, EV_DATA_DIR=data, SECRET_KEY='fcmp-test-only', **OFF)
    seed = subprocess.run([sys.executable, 'tools/seed_demo.py'], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=300)
    assert seed.returncode == 0, seed.stderr[-2000:]
    return data


@pytest.fixture
def app(demo_dir, fresh_app_modules):
    fresh_app_modules(('app', 'config', 'models', 'services'),
                      EV_DATA_DIR=demo_dir, SECRET_KEY='fcmp-test-only', **OFF)
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    return a


def _setting(app, key, value):
    from models.database import AppConfig
    with app.app_context():
        AppConfig.set(key, value)


def _report(app, query='preset=all'):
    r = app.test_client().get('/api/report?' + query, headers={'Accept-Language': 'de-DE'})
    assert r.status_code == 200
    return r.get_json()


def _strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from _strings(v)


def test_the_section_agrees_with_the_summary(app):
    _setting(app, 'app_language', 'de')
    data = _report(app)
    s, f = data['summary'], data['fuel_compare']
    assert f['available'] and f['by'] == 'month'
    n = len(f['labels'])
    assert n > 12 and all(len(f[k]) == n for k in ('price', 'price_kind', 'ev_per100', 'ice_per100', 'saved'))
    # accuracy, areas and sources are counted over the charges of the totals
    assert sum(r['n'] for r in f['accuracy']['rows']) == s['fuel_charges_n']
    assert {r['level']: r['n'] for r in f['accuracy']['rows']} == {
        k: v for k, v in s['fuel_levels'].items() if v}
    assert sum(r['pct'] for r in f['accuracy']['rows']) == 100
    assert sum(r['charges'] for r in f['regions']) == s['fuel_charges_n']
    assert {x['title'] for x in s['fuel_sources']} <= {x['title'] for x in f['sources']}
    # the credit of the source, never its short name
    assert not [x for x in f['sources'] if '_' in x['title']], f['sources']
    assert not [r for r in f['regions'] if '_' in r['source'] or r['source'].startswith('Source:')]
    # several countries, written out, never a code
    names = {r['region'].split(' · ')[0] for r in f['regions']}
    assert {'Deutschland', 'Frankreich', 'Österreich', 'Italien'} <= names, names
    assert not [x for x in names if re.fullmatch(r'[A-Z]{2}(-\w+)?', x)]
    assert s['fuel_grade'] == 'e5' and s['fuel_grade_label'] == 'Super E5' == f['grade_label']
    assert not [x for x in _strings(f) if RAW_KEY.search(x) or '{' in x]


def test_a_months_bar_is_what_the_report_says_for_that_month(app):
    from models.database import AppConfig  # noqa: F401 - the app is loaded
    _setting(app, 'app_language', 'en')
    whole = _report(app)['fuel_compare']
    today = date.today()
    y, m = (today.year, today.month - 3) if today.month > 3 else (today.year - 1, today.month + 9)
    one = _report(app, 'preset=custom&start=%04d-%02d-01&end=%04d-%02d-%02d'
                  % (y, m, y, m, monthrange(y, m)[1]))
    s = one['summary']
    label = '%s %d' % (['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct',
                        'Nov', 'Dec'][m - 1], y)
    i = whole['labels'].index(label)
    assert whole['saved'][i] == pytest.approx(s['ice_cost_eur'] - s['ratio_cost'], abs=0.05)
    assert one['fuel_compare']['by'] == 'week'
    assert whole['price'][i] == pytest.approx(s['fuel_price_avg'], abs=0.002)


def test_a_dearer_electric_car_is_said_so_everywhere(app, monkeypatch):
    """A fuel price of next to nothing: driving on electricity is dearer. The
    one verdict (summary.cost_saved_eur) goes below zero instead of stopping
    there, the bars do the same and the PDF says "dearer"."""
    from models.database import ChargeFuelRef, db
    with app.app_context():
        old = {r.charge_id: r.price_app for r in ChargeFuelRef.query.all()}
        for r in ChargeFuelRef.query.all():
            r.price_app = 0.01
        db.session.commit()
    try:
        data = _report(app)
        saved = [v for v in data['fuel_compare']['saved'] if v is not None]
        assert min(saved) < 0
        s = data['summary']
        assert s['cost_saved_eur'] < 0
        assert s['cost_saved_eur'] == pytest.approx(s['ice_cost_eur'] - s['ratio_cost'], abs=0.001)
        _setting(app, 'app_language', 'en')
        from services import report_service as R
        texts = []
        old_multi = R.EVReport.multi_cell
        monkeypatch.setattr(R.EVReport, 'multi_cell',
                            lambda self, w, h, text='', *a, **k: texts.append(text) or old_multi(self, w, h, text, *a, **k))
        assert app.test_client().get('/report/export.pdf').status_code == 200
        assert 'dearer than the fuel car' in texts[0] and ' saved' not in texts[0], texts[0]
    finally:
        with app.app_context():
            for r in ChargeFuelRef.query.all():
                r.price_app = old[r.charge_id]
            db.session.commit()


@pytest.mark.parametrize('lang', LANGS)
def test_page_data_and_pdf_in_every_language(app, lang, monkeypatch):
    _setting(app, 'app_language', lang)
    page = app.test_client().get('/report').get_data(as_text=True)
    assert 'id="fcmp"' in page and 'id="plotFuelSaved"' in page
    assert not RAW_KEY.search(re.sub(r'<script[\s\S]*?</script>', '', page))
    f = _report(app)['fuel_compare']
    assert not [x for x in _strings(f) if RAW_KEY.search(x) or '{' in x]
    assert f['accuracy']['text'].endswith('.') and f['grade_label']
    # the licence line word for word, without the English lead-in
    assert not [x for x in f['sources'] if x['title'].startswith('Source:')], f['sources']
    assert not [r for r in f['accuracy']['rows'] + f['regions']
                if (r.get('level_label') or r.get('label'))[:1].islower()]

    from services import report_service as R
    titles, texts = [], []
    old_title, old_multi = R.EVReport.section_title, R.EVReport.multi_cell

    def title(self, text, need=0):
        titles.append(text)
        return old_title(self, text, need)

    def multi(self, w, h, text='', *a, **k):
        texts.append(text)
        return old_multi(self, w, h, text, *a, **k)

    monkeypatch.setattr(R.EVReport, 'section_title', title)
    monkeypatch.setattr(R.EVReport, 'multi_cell', multi)
    r = app.test_client().get('/report/export.pdf')
    assert r.status_code == 200 and r.data[:4] == b'%PDF'
    words = json.load(open(os.path.join(ROOT, 'translations', lang + '.json'), encoding='utf-8'))
    assert words['report.fcmp_title'] in titles, titles
    sentence = texts[0]
    assert '{' not in sentence and 'EUR' in sentence and 'L/100 km' in sentence, sentence


def test_the_period_of_the_address_is_marked_from_the_start(app):
    page = app.test_client().get('/report?range=all').get_data(as_text=True)
    assert 'btn-outline-primary active" data-preset="all"' in page
    assert 'btn-outline-primary" data-preset="month"' in page
    assert 'btn-outline-primary active" data-preset="month"' in app.test_client().get('/report?range=x').get_data(as_text=True)


def test_miles_and_us_dollars_read_in_gallons(app, monkeypatch):
    _setting(app, 'app_language', 'en')
    _setting(app, 'distance_unit', 'mi')
    _setting(app, 'currency', 'USD')
    try:
        page = app.test_client().get('/report').get_data(as_text=True)
        assert '"vol": "gal"' in page and '"volL": 3.785411784' in page
        assert 'vol: c.vol, volL: c.volL' in page      # and the page's U hands them on
        assert 'gal/100 mi' in page
        from services import report_service as R
        texts = []
        old = R.EVReport.multi_cell
        monkeypatch.setattr(R.EVReport, 'multi_cell',
                            lambda self, w, h, text='', *a, **k: texts.append(text) or old(self, w, h, text, *a, **k))
        r = app.test_client().get('/report/export.pdf')
        assert r.status_code == 200
        assert 'gal/100 mi' in texts[0] and '/gal' in texts[0], texts[0]
    finally:
        _setting(app, 'distance_unit', 'km')
        _setting(app, 'currency', 'EUR')
