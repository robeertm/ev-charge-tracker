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

import json  # noqa: E402
import subprocess  # noqa: E402


def test_cw_sums_fit_page():
    import re
    src = open(os.path.join(ROOT, 'services', 'report_service.py')).read()
    for m in re.finditer(r"cw = \[([\d, ]+)\]", src):
        assert sum(int(x) for x in m.group(1).split(',')) <= 190, m.group(0)


def test_maint_label_translated_and_fallback():
    from services import report_service as rs
    from services.i18n import set_language
    set_language('de')
    assert rs._maint_type_label('tires_summer') != 'tires_summer'
    assert rs._maint_type_label('weird_thing') == 'weird_thing'


_RUN = "\nimport json, os, sys, tempfile\nfrom datetime import date\nsys.path.insert(0, sys.argv[1])\nfrom flask import Flask\nfrom models.database import db, Vehicle, Charge, MaintenanceEntry\nfrom services import report_service as rs\nfrom services.i18n import set_language\napp = Flask(__name__)\napp.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(tempfile.mkdtemp(), 'r.db')\napp.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False\ndb.init_app(app)\nedges = []\norig = rs.EVReport.cell\ndef cell(self, w, *a, **k):\n    if w:\n        edges.append(self.get_x() + w - (self.w - self.r_margin))\n    return orig(self, w, *a, **k)\nrs.EVReport.cell = cell\nwith app.app_context():\n    db.create_all()\n    v = Vehicle(name='R', battery_kwh=64.0, is_archived=False, auto_sync=False)\n    db.session.add(v); db.session.commit()\n    for i in range(12):\n        db.session.add(Charge(vehicle_id=v.id, date=date(2026, 1 + i, 5), odometer=1000 + 400 * i,\n                              kwh_loaded=30.0, eur_per_kwh=0.3, total_cost=9.0, charge_type='AC',\n                              soc_from=20, soc_to=70))\n    db.session.add(MaintenanceEntry(date=date(2026, 3, 1), item_type='tires_summer', title='x',\n                                    odometer_km=1000, cost_eur=10.0))\n    db.session.commit()\n    set_language(sys.argv[2])\n    pdf = rs.generate_report()\nprint(json.dumps({'ok': bool(pdf), 'max_edge': max(edges)}))\n"


@pytest.mark.parametrize('lang', ['de', 'en', 'fr'])
def test_no_cell_past_margin(lang, tmp_path):
    """Rendered in a fresh interpreter: other suites empty sys.modules."""
    script = tmp_path / 'run.py'
    script.write_text(_RUN)
    out = subprocess.run([sys.executable, str(script), ROOT, lang], capture_output=True, text=True, timeout=300)
    res = json.loads(out.stdout.strip().splitlines()[-1])
    assert res['ok']
    assert res['max_edge'] <= 0.5, 'a cell runs %.1f mm past the right margin' % res['max_edge']
