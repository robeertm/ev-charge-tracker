# -*- coding: utf-8 -*-
"""The driving log page and its CSV with the cost of every trip.

Run with:  python3 -m pytest tests/test_trip_cost_page.py
"""
import csv
import io
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'tests', 'fixtures')]

from trip_cost_seed import seed                                    # noqa: E402


@pytest.fixture
def web(fresh_app_modules, tmp_path):
    d = str(tmp_path)
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d, SECRET_KEY='trip-cost-test')
    from app import create_app
    app = create_app()
    app.config['TESTING'] = True
    with app.app_context():
        vid = seed()[0]
    return app, vid


@pytest.mark.parametrize('lang,cost', [('de', r'\d+,\d\d\xa0€'), ('en', r'€\d+\.\d\d')])
def test_the_log_shows_cost_and_day_and_the_file_has_them_too(web, lang, cost):
    from models.database import db, AppConfig
    web, vid = web
    with web.app_context():
        AppConfig.set('app_language', lang)
        db.session.commit()
    c = web.test_client()
    with c.session_transaction() as sess:
        sess['vehicle_filter'] = vid
    page = c.get('/trips').get_data(as_text=True)
    cells = re.findall(r'<td class="text-end t-cost">(.*?)</td>', page, re.S)
    assert len(cells) == 10 and all(re.search(cost, x) and '/100 km' in x and '≈' in x for x in cells)
    assert page.count('<tr class="trip-day"') == 5
    assert re.search(r'"trip_in": "27 km ', page) and 'id="tripsUseNote"' in page
    rows = list(csv.reader(io.StringIO(c.get('/api/trips/export.csv').get_data(as_text=True)), delimiter=';'))
    assert rows[0][-2] == 'kWh' and rows[0][-1].endswith('(EUR)')
    assert len({len(r) for r in rows}) == 1 and all(float(r[-1]) > 0 and float(r[-2]) > 0 for r in rows[1:])
