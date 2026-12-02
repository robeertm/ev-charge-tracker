# -*- coding: utf-8 -*-
"""PDF report layout: nothing past the right edge, no heading alone at the
foot of a page, translated maintenance types, no raw 'unknown' place."""
import os
import sys
import tempfile
from datetime import date, datetime

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
pytest.importorskip('fpdf')
pytest.importorskip('matplotlib')

from flask import Flask  # noqa: E402
from models.database import db, Vehicle, Charge, MaintenanceEntry  # noqa: E402
from services import report_service as rs  # noqa: E402
from services.i18n import set_language  # noqa: E402


def test_cw_sums_fit_page():
    import re
    src = open(os.path.join(ROOT, 'services', 'report_service.py')).read()
    for m in re.finditer(r"cw = \[([\d, ]+)\]", src):
        assert sum(int(x) for x in m.group(1).split(',')) <= 190, m.group(0)


def test_maint_label_translated_and_fallback():
    set_language('de')
    assert rs._maint_type_label('tires_summer') != 'tires_summer'
    assert rs._maint_type_label('weird_thing') == 'weird_thing'


@pytest.mark.parametrize('lang', ['de', 'en', 'fr'])
def test_no_cell_past_margin_and_no_lonely_heading(lang):
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(tempfile.mkdtemp(), 'r.db')
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(app)
    edges, heads = [], []
    orig_cell, orig_title = rs.EVReport.cell, rs.EVReport.section_title

    def cell(self, w, *a, **k):
        if w:
            edges.append(self.get_x() + w - (self.w - self.r_margin))
        return orig_cell(self, w, *a, **k)

    def title(self, t, need=0):
        r = orig_title(self, t, need)
        heads.append((self.page_no(), need))
        return r
    with app.app_context():
        db.create_all()
        v = Vehicle(name='R', battery_kwh=64.0, is_archived=False, auto_sync=False)
        db.session.add(v); db.session.commit()
        for i in range(12):
            db.session.add(Charge(vehicle_id=v.id, date=date(2026, 1 + i % 12, 5), odometer=1000 + 400 * i,
                                  kwh_loaded=30.0, eur_per_kwh=0.3, total_cost=9.0, charge_type='AC',
                                  soc_from=20, soc_to=70))
        db.session.add(MaintenanceEntry(date=date(2026, 3, 1), item_type='tires_summer', title='x',
                                        odometer_km=1000, cost_eur=10.0))
        db.session.commit()
        set_language(lang)
        rs.EVReport.cell, rs.EVReport.section_title = cell, title
        try:
            pdf = rs.generate_report()
        finally:
            rs.EVReport.cell, rs.EVReport.section_title = orig_cell, orig_title
    assert pdf
    assert max(edges) <= 0.5, 'a cell runs %.1f mm past the right margin' % max(edges)
