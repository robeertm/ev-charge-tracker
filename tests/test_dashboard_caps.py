# -*- coding: utf-8 -*-
"""Dashboard cards by capability (v3.0.220).

The dashboard shows what the car's data source delivers: a car with a
vendor energy report gets the energy card and no Kia tiles, a car without
one keeps the old dashboard, a mixed fleet gets exactly one energy card for
the car that has a report. The pure parts (rule set, grid widths) run in
process; the rendered pages run in a subprocess on a throwaway data folder
like test_energy_days.py (``config`` fixes DATA_DIR at import time).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services.vehicle import capabilities as caps  # noqa: E402


# ── rule set (pure) ───────────────────────────────────────────────────
def test_xpeng_via_home_assistant_with_energy_report():
    seen = {'live_soc', 'range', 'odometer', 'position', 'energy_daily',
            'charging', caps.SYNCED}
    got = caps.resolve(caps.declared('homeassistant'), seen)
    assert {'energy_daily', 'live_soc', 'range', 'odometer', 'position'} <= got
    # nothing of what a Kia cloud sends and Home Assistant never did
    for c in ('battery_12v', 'soh', 'regen', 'consumption_30d', 'doors_locks',
              'tires', 'portable_charge', 'charge_eta'):
        assert c not in got, c


def test_partial_capability_needs_data_once_the_car_has_synced():
    decl = caps.declared('homeassistant')
    assert 'live_soc' in caps.resolve(decl, set())               # nothing synced yet
    assert 'live_soc' not in caps.resolve(decl, {caps.SYNCED})   # synced, no SoC ever


def test_fresh_kia_keeps_its_tiles_and_gets_no_energy_card():
    got = caps.resolve(caps.declared('kia'), set())
    assert {'live_soc', 'battery_12v', 'soh', 'doors_locks', 'charge_limits'} <= got
    assert 'energy_daily' not in got and 'charging' not in got


def test_data_beats_the_matrix():
    # an unknown brand declares nothing — stored data still proves it
    got = caps.resolve(caps.declared('no_such_brand'), {'battery_12v', 'trips'})
    assert got == {'battery_12v', 'trips'}


def test_history_plots_only_with_a_value():
    series = {'soc': [50, None], 'range_km': [None, 200], 'odometer_km': [1, 2],
              'battery_12v': [None, None], 'soh': [], 'regen_kwh': [None]}
    assert caps.history_plots(series) == ['vhSoc', 'vhRange', 'vhOdo']
    assert caps.history_plots(None) == []


# ── grid widths: every row full, never a hole ─────────────────────────
def test_grid_examples():
    assert caps.grid_classes([1, 1, 1], 3) == [4, 4, 4]
    assert caps.grid_classes([1, 1, 1, 2], 3) == [4, 4, 4, 12]
    assert caps.grid_classes([1] * 7 + [2], 3) == [4] * 6 + [4, 8]   # Kia: as before
    assert caps.grid_classes([1, 1, 1], 2) == [6, 6, 12]
    assert caps.grid_classes([1, 1], 3) == [6, 6]
    assert caps.grid_classes([2], 3) == [12]
    assert caps.grid_classes([], 3) == []


def test_grid_rows_always_sum_to_twelve():
    for per_row in (2, 3):
        for n in range(0, 9):
            for with_map in (False, True):
                weights = [1] * n + ([2] if with_map else [])
                spans = caps.grid_classes(weights, per_row)
                assert len(spans) == len(weights)
                # walk the rows the browser would build
                row = 0
                for s in spans:
                    row += s
                    assert row <= 12, (per_row, weights, spans)
                    if row == 12:
                        row = 0
                assert row == 0, (per_row, weights, spans)


# ── rendered pages (subprocess) ───────────────────────────────────────
_SCRIPT = r"""
import json, re, sys
from datetime import date, datetime, timedelta
sys.path.insert(0, %(root)r)
from app import create_app
from models.database import db, AppConfig, Vehicle, VehicleSync, Charge
from services import energy_days as ed
app = create_app()
c = app.test_client()
today = date.today()
with app.app_context():
    AppConfig.set('vehicle_sync_enabled', 'false')
    x = Vehicle.query.order_by(Vehicle.id).first()
    x.name, x.api_brand, x.api_username, x.api_password, x.auto_sync = (
        'Test G6', 'homeassistant', 'http://127.0.0.1:9', 'dummy', False)
    k = Vehicle(name='Test Niro', api_brand='kia', api_username='u@example.invalid',
                api_password='dummy', auto_sync=False)
    db.session.add(k); db.session.commit()
    xid, kid = x.id, k.id
    now = datetime.now()
    for i in range(3):
        db.session.add(VehicleSync(vehicle_id=xid, timestamp=now - timedelta(hours=5 + i),
                                   soc_percent=60 - i, odometer_km=1000 + i))
        db.session.add(VehicleSync(vehicle_id=kid, timestamp=now - timedelta(hours=5 + i),
                                   soc_percent=70 - i, odometer_km=5000 + i,
                                   battery_12v_percent=88, battery_soh_percent=97.0))
    for vid, odo in ((xid, 900), (kid, 4800)):
        for j in range(2):
            db.session.add(Charge(vehicle_id=vid, date=today - timedelta(days=10 - j),
                                  kwh_loaded=30.0, eur_per_kwh=0.3, odometer=odo + 100 * j,
                                  charge_type='AC', soc_from=20, soc_to=80))
    db.session.commit()
    days = [dict(day=(today - timedelta(days=d)).isoformat(), km=20.0 + d, kwh_per_100km=20.0 + d / 10,
                 kwh_total=5.0, kwh_drive=4.5, kwh_park=0.5, kwh_recovered=1.0,
                 avg_speed_kmh=40.0, avg_temp_c=float(d %% 9 - 3)) for d in range(1, 71)]
    ed.apply_import({'vehicle_id': xid, 'session': 'ok', 'days': days})
    w30 = ed.summarize(ed.window(ed.all_rows(xid), 30))

def page(vid, url='/'):
    c.post('/api/vehicles/select', json={'vehicle_id': vid})
    r = c.get(url)
    return r.status_code, r.get_data(as_text=True)

res = {'w30_per100': w30['kwh_per_100km'], 'w30_km': w30['km']}
for key, vid in (('x', xid), ('k', kid), ('all', 'all')):
    code, h = page(vid)
    res[key] = {
        'code': code,
        'energy_cards': len(re.findall(r'id="energyCard\d+"', h)),
        'tile_12v': 'id="v12v"' in h,
        'tile_soc': 'id="vSoc"' in h,
        'plots': re.findall(r'data-chart="(vh\w+)"', h),
        'weather': 'id="weatherChart"' in h,
        'nav_energy': 'href="/energy"' in h,
        'order': [h.find(x) for x in ('id="vSoc"', 'id="dashMonth"', 'class="ev-fold"')],
        'name_on_card': 'Test G6' in h[h.find('energyCard'):h.find('energyCard') + 600] if 'energyCard' in h else False,
        'dash': '-' if key != 'x' else h,
    }
code, h = page(xid, '/report')
res['report'] = [code, 'href="/report/energy"' in h, 'report-tabs' in h]
res['panes'] = {m[0]: re.findall(r'<canvas id="(plot\w+)"', m[1]) for m in re.findall(r'(?s)id="pane-(\w+)"(.*?)(?=id="pane-|id="reportOverlay)', h)}
code, h = page(xid, '/report/energy?range=30')
res['energy'] = [code, h]
r = c.get('/energy?range=7')
res['old'] = [r.status_code, r.headers.get('Location', '')]
r = c.get('/report/energy.csv?range=7')
res['csv'] = [r.status_code, r.headers.get('Content-Type', ''), r.get_data(as_text=True)]
# miles: the vendor report is stored in km, the pages follow the owner's unit
with app.app_context():
    AppConfig.set('distance_unit', 'mi')
code, h = page(xid)
card = h[h.find('id="energyCard'):h.find('id="energyCard') + 9000]
res['mi_card'] = ['kWh/100 mi' in card, 'kWh/100 km' in card]
code, h = page(xid, '/report/energy?range=30')
h = re.sub(r'(?s)<script.*?</script>', '', h)   # visible text only
res['mi_report'] = [code, 'kWh/100 mi' in h, 'kWh/100 km' in h, ' km<' in h]
print(json.dumps(res))
"""


def _run():
    d = tempfile.mkdtemp(prefix='evct-caps-')
    try:
        script = _SCRIPT % {'root': ROOT} + "\nsys.stdout.flush()\nimport os\nos._exit(0)\n"
        p = subprocess.run([sys.executable, '-c', script], cwd=ROOT,
                           env=dict(os.environ, EV_DATA_DIR=d, SECRET_KEY='caps-test'),
                           capture_output=True, text=True, timeout=240)
        assert p.returncode == 0, p.stderr[-3000:]
        last = [ln for ln in p.stdout.splitlines() if ln.startswith('{')]
        assert last, p.stdout[-1500:] + p.stderr[-1500:]
        return json.loads(last[-1])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_dashboard_and_report_pick_cards_by_capability():
    out = _run()
    x, k, fleet = out['x'], out['k'], out['all']
    for v in (x, k, fleet):
        assert v['code'] == 200
        assert not v['nav_energy']          # no second menu way to the energy page
        # state of charge first, then this month, then the sections that fold
        assert -1 < v['order'][0] < v['order'][1] < v['order'][2], v['order']

    # XPENG with energy report: energy card, no Kia tiles, no empty plots,
    # and the weather card gives way to the report's temperature analysis
    assert x['energy_cards'] == 1 and x['tile_soc'] and not x['tile_12v']
    assert x['plots'] == ['vhSoc', 'vhOdo']
    assert not x['weather']
    assert not x['name_on_card']            # one car in view: no name needed
    # car without energy report: dashboard as before
    assert k['energy_cards'] == 0 and k['tile_12v'] and k['weather']
    assert {'vhSoc', 'vhOdo', 'vh12v', 'vhSoh'} <= set(k['plots'])
    # mixed fleet: exactly one energy card, labelled with its car
    assert fleet['energy_cards'] == 1 and fleet['name_on_card']

    # dashboard 30-day figures == report 30-day figures (one window function)
    html = x['dash']
    per100 = ('%.1f' % out['w30_per100']).replace('.', ',')
    assert 'Ø ' + per100 + ' kWh/100 km' in html
    code, energy = out['energy']
    assert code == 200 and per100 in energy

    # report: tabs, month comparison, period comparison, export
    assert out['report'] == [200, True, True]
    assert list(out['panes']) == ['cost', 'use', 'charge', 'trips']
    assert sum(map(len, out['panes'].values())) == 16 and all(out['panes'].values())
    assert 'Monatsvergleich' in energy and 'en-months' in energy
    assert 'Gegenüber den 30 Tagen davor' in energy
    assert 'href="/report/energy.csv?range=30"' in energy
    assert out['old'][0] == 301 and out['old'][1].endswith('/report/energy?range=7')
    code, ctype, csv = out['csv']
    assert code == 200 and ctype.startswith('text/csv')
    lines = csv.strip().splitlines()
    # miles mode converts the vendor's km figures on card and report
    assert out['mi_card'] == [True, False]
    assert out['mi_report'] == [200, True, False, False]
    assert lines[0].startswith('day,provisional,from,to,km,') and len(lines) == 8   # header + 7 days


# ── money and the daily log (pure) ────────────────────────────────────
def test_money_follows_the_page_language():
    from services import units as U
    from services.i18n import set_language
    U.set_currency('EUR')
    try:
        want = {'de': '1.234,50 €', 'fr': '1.234,50 €', 'es': '1.234,50 €',
                'it': '1.234,50 €', 'nl': '€ 1.234,50', 'en': '€1,234.50'}
        for lang, s in want.items():
            set_language(lang)
            assert U.money(1234.5) == s, lang
        set_language('de')
        assert U.money(55, 0) == '55 €' and U.money(None) == '–'
        U.set_currency('CHF')
        set_language('en')
        assert U.money(9) == 'CHF 9.00'
    finally:
        set_language('de')
        U.set_currency('EUR')


def test_parked_days_fold_into_one_block():
    from datetime import date, timedelta
    from types import SimpleNamespace as R
    from services import energy_days as ed
    d0 = date(2026, 11, 30)
    km = [12, 0, 0.4, 0, 30, 0, 8]          # newest first
    rows = [R(day=d0 - timedelta(days=i), km=k, kwh_park=0.5, kwh_total=1.0 + k / 10,
              avg_temp_c=2.0) for i, k in enumerate(km)]
    log = ed.log_entries(rows)
    kinds = ['idle' if 'idle' in e else 'day' for e in log]
    assert kinds == ['day', 'idle', 'day', 'day', 'day']   # a lone parked day stays a row
    b = log[1]['idle']
    assert b['n'] == 3 and b['kwh_park'] == 1.5 and b['label'] == '27.–29.11.2026'
    assert ed.span_label(date(2026, 10, 28), date(2026, 11, 3)) == '28.10.–03.11.2026'
    assert ed.span_label(date(2025, 12, 30), date(2026, 1, 2)) == '30.12.2025–02.01.2026'
