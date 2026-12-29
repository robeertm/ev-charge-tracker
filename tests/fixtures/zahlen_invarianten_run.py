# -*- coding: utf-8 -*-
"""Driver of tests/test_zahlen_invarianten.py (runs in a fresh interpreter).

Builds a demo database with TWO cars, opens every page that prints a figure
for each car and for the fleet, in kilometres and in miles, and prints what
it saw as one JSON document. The test file only asks questions of that
document. A fresh interpreter, because ``config`` fixes the data folder when
it is imported and other test files empty ``sys.modules``.

Made-up values only: no identifiers, no places, no names.

    car 1 "Alpha"  charges + odometer syncs with a vendor regeneration counter
    car 2 "Beta"   its cloud reports MILES (stored in km), charges, odometer
                   syncs and the vendor's daily energy report (50 days)
"""
import json
import os
import re
import sys
import tempfile
import zlib
from datetime import date, datetime, timedelta

ROOT = sys.argv[1]
sys.path.insert(0, ROOT)
os.environ['EV_DATA_DIR'] = tempfile.mkdtemp(prefix='evct-zahlen-')
os.environ.setdefault('SECRET_KEY', 'zahlen-invarianten')

from app import create_app  # noqa: E402
from models.database import (AppConfig, Charge, EnergyDay, ThgQuota, Vehicle,  # noqa: E402
                             VehicleSync, db)

app = create_app()
client = app.test_client()


def seed():
    for v in Vehicle.query.all():
        db.session.delete(v)
    db.session.commit()
    a = Vehicle(name='Alpha', battery_kwh=64.0, recuperation_kwh_per_km=0.086,
                fossil_co2_per_km=164.0, is_archived=False, auto_sync=False)
    b = Vehicle(name='Beta', battery_kwh=77.0, recuperation_kwh_per_km=0.09,
                fossil_co2_per_km=150.0, is_archived=False, auto_sync=False,
                distance_source_unit='mi')
    db.session.add_all([a, b])
    db.session.commit()

    def charge(v, d, odo, kwh, price, typ='AC', loss=None, co2=None, hour=None):
        db.session.add(Charge(vehicle_id=v.id, date=d, odometer=odo, kwh_loaded=kwh,
                              eur_per_kwh=price, total_cost=round(kwh * price, 2),
                              charge_type=typ, loss_pct=loss, co2_kg=co2,
                              charge_hour=hour, soc_from=20, soc_to=80))

    # car 1: three months, the odometer runs 20 000 -> 21 300 km
    charge(a, date(2026, 9, 3), 20000, 30.0, 0.30, 'AC', 10, 6.0, 19)
    charge(a, date(2026, 9, 21), 20350, 28.5, 0.30, 'AC', 12, 5.5, 20)
    charge(a, date(2026, 10, 8), 20700, 22.0, 0.55, 'DC', None, 4.0, 13)
    charge(a, date(2026, 10, 26), 21000, 31.5, 0.30, 'AC', 9, 6.2, 19)
    charge(a, date(2026, 11, 14), 21300, 25.0, 0.32, 'AC', 11, 5.0, 18)
    # car 2 (cloud in miles, stored in km): 8 000 -> 9 400 km
    charge(b, date(2026, 10, 2), 8000, 40.0, 0.28, 'AC', 8, 8.0, 20)
    charge(b, date(2026, 10, 19), 8480, 42.0, 0.28, 'AC', 8, 8.4, 21)
    charge(b, date(2026, 11, 5), 8950, 35.0, 0.60, 'DC', None, 7.0, 14)
    charge(b, date(2026, 11, 24), 9400, 38.0, 0.28, 'AC', 9, 7.6, 19)
    db.session.add(ThgQuota(vehicle_id=b.id, year_from=2026, year_to=2026, amount_eur=60.0))
    # odometer syncs; car 1 also reports a monotonic regeneration counter
    for i, d in enumerate([date(2026, 9, 3) + timedelta(days=10 * k) for k in range(10)]):
        db.session.add(VehicleSync(vehicle_id=a.id, timestamp=datetime.combine(d, datetime.min.time()) + timedelta(hours=8),
                                   odometer_km=20000 + 150 * i, soc_percent=60,
                                   regen_cumulative_kwh=100.0 + 11.0 * i))
    for i, d in enumerate([date(2026, 10, 2) + timedelta(days=9 * k) for k in range(8)]):
        db.session.add(VehicleSync(vehicle_id=b.id, timestamp=datetime.combine(d, datetime.min.time()) + timedelta(hours=8),
                                   odometer_km=8000 + 200 * i, soc_percent=60))
    # car 2: the vendor's daily energy report, 50 days, China time
    day0 = date(2026, 10, 19)
    for k in range(50):
        d = day0 + timedelta(days=k)
        km = 0.0 if k % 7 == 3 else round(18 + (k * 7) % 41 + 0.4, 1)
        drive = round(km * 0.19, 2) if km else 0.0
        park = round(0.3 + (k % 4) * 0.1, 2)
        rec = round(km * 0.045, 2)
        db.session.add(EnergyDay(
            vehicle_id=b.id, day=d, source='xpeng_web', km=km,
            kwh_per_100km=round((drive + park) / km * 100, 1) if km else None,
            kwh_total=round(drive + park, 2), kwh_drive=drive, kwh_park=park,
            kwh_recovered=rec, avg_speed_kmh=44.0 if km else None,
            avg_temp_c=round(8 - k * 0.2, 1),
            source_updated_at=datetime.combine(d + timedelta(days=1), datetime.min.time()) + timedelta(hours=6),
            imported_at=datetime.now()))
    db.session.commit()
    AppConfig.set('app_language', 'en')
    AppConfig.set('vehicle_sync_enabled', 'false')
    return a.id, b.id


# ── reading the pages ────────────────────────────────────────────────
def num(s):
    """The first number in a printed string ('1,234.5 kWh' -> 1234.5)."""
    m = re.search(r'-?\d[\d,]*(?:\.\d+)?', s.replace(' ', '').replace('\xa0', ''))
    return float(m.group(0).replace(',', '')) if m else None


def tags(html):
    html = re.sub(r'<script[^>]*>.*?</script>', ' ', html, flags=re.S)
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html)).strip()


def kpi(html, label_key):
    """(value, sub-line) of the tile whose label is ``label_key`` in the
    dashboard's section over all time (this month has tiles of the same name)."""
    from services.i18n import t
    label = re.escape(t(label_key))
    m = re.search(r'kpi-label[^>]*>\s*' + label + r'\s*(?:<|\Z).*?ev-tile-v[^>]*>(.*?)</div>'
                  r'(?:\s*<div class="ev-tile-sub[^>]*>(.*?)</div>)?', html[max(0, html.find('data-fold="total"')):], re.S)
    if not m:
        return None
    return {'value': tags(m.group(1)), 'sub': tags(m.group(2) or '')}


def pdf_text(data):
    """Text of the fpdf2 report, read from its content streams."""
    out = []
    for m in re.finditer(rb'stream\r?\n(.*?)\r?\nendstream', data, re.S):
        try:
            raw = zlib.decompress(m.group(1))
        except Exception:
            continue
        if b' Tj' not in raw and b'TJ' not in raw:
            continue
        for s in re.findall(rb'\(((?:\\.|[^\\)])*)\)\s*Tj', raw):
            out.append(s.decode('latin-1').replace('\\(', '(').replace('\\)', ')').replace('\\\\', '\\'))
    return ' | '.join(out)


def observe(vid_pick, unit, with_pdf=True):
    """Everything the surfaces print for one car (or 'all') in one unit."""
    from services import energy_days as ed
    from services import stats_service as S
    from services import units as U
    client.post('/settings', data={'action': 'save_units', 'distance_unit': unit})
    client.post('/api/vehicles/select', json={'vehicle_id': vid_pick})
    vid = vid_pick if isinstance(vid_pick, int) else None
    obs = {'unit': unit, 'pick': vid_pick, 'factor': U.KM_PER_MI if unit == 'mi' else 1.0}

    # the services (what the pages are built from)
    s = S.get_summary_stats(vehicle_id=vid)
    s = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in s.items() if k != 'regen_stats'}
    obs['stats'] = s
    obs['monthly'] = S.get_monthly_stats(vehicle_id=vid)
    obs['yearly'] = S.get_yearly_stats(vehicle_id=vid)
    obs['acdc'] = S.get_ac_dc_stats(vehicle_id=vid)
    chart = S.get_chart_data(vehicle_id=vid)
    obs['chart'] = {k: chart[k] for k in ('monthly_kwh', 'monthly_cost', 'cumulative_kwh',
                                          'cumulative_cost', 'monthly_count')}
    basis = S.tracked_basis(vid)
    obs['basis'] = {k: basis[k] for k in ('km', 'kwh', 'cost', 'co2', 'ok', 'odometer')}

    # the dashboard, as printed
    r = client.get('/')
    if r.status_code == 302:                   # first visit of a session: set-up redirect
        r = client.get('/')
    html = r.get_data(as_text=True)
    obs['dash_status'] = r.status_code
    obs['dash'] = {key: kpi(html, key) for key in
                   ('dash.total_cost', 'dash.total_kwh', 'dash.odometer_label',
                    'dash.consumption', 'dash.recuperation', 'dash.km_by_recup')}

    # the energy report page and the dashboard's energy card
    rep_vid = vid if vid in ed.vehicles_with_days() else None
    if rep_vid is None and vid is None:
        rep_vid = ed.vehicles_with_days()[0] if ed.vehicles_with_days() else None
    obs['energy_vid'] = rep_vid
    if rep_vid:
        days = ed.days_for(rep_vid)
        done = ed.complete(days)
        obs['energy'] = {
            'days': [{'day': d.day.isoformat(), 'km': d.km, 'kwh_total': d.kwh_total,
                      'kwh_drive': d.kwh_drive, 'kwh_park': d.kwh_park,
                      'kwh_recovered': d.kwh_recovered, 'per100': d.kwh_per_100km,
                      'km_source': getattr(d, 'km_source', None),
                      'provisional': bool(d.provisional)} for d in days],
            'summary_all': ed.summarize(done),
            'summary_30': ed.summarize(ed.window(done, 30)),
            'summary_7': ed.summarize(ed.window(done, 7)),
        }
        card = ed.dashboard_card(rep_vid)
        obs['energy']['card_30'] = card['summary30']
        obs['energy']['card_all'] = card['summary_all']
        pages = {}
        for rng in ('7', '30', '90', 'all'):
            rp = client.get('/report/energy?range=' + rng)
            page = rp.get_data(as_text=True)
            pages[rng] = {'status': rp.status_code,
                          'kpi': {k: kpi(page, k) for k in ('energy.k_per100', 'energy.k_km',
                                                            'energy.k_total', 'energy.k_recovered')},
                          'csv': client.get('/report/energy.csv?range=' + rng).get_data(as_text=True)}
        obs['energy']['pages'] = pages

    # the report page's feed and the API
    rp = client.get('/api/report?preset=all')
    obs['api_report'] = rp.get_json() if rp.status_code == 200 else {'status': rp.status_code}
    obs['api_stats'] = client.get('/api/stats').get_json()
    obs['api_stats_all'] = client.get('/api/stats?vehicle_id=all').get_json()

    # the PDF
    if with_pdf:
        pdf = client.get('/report/export.pdf')
        obs['pdf_status'] = pdf.status_code
        obs['pdf'] = pdf_text(pdf.get_data()) if pdf.status_code == 200 else ''
    return obs


with app.app_context():
    a_id, b_id = seed()
    result = {'ids': [a_id, b_id], 'obs': []}
    for unit in ('km', 'mi'):
        for pick in (a_id, b_id, 'all'):
            result['obs'].append(observe(pick, unit, with_pdf=(unit == 'km' or pick == b_id)))
    client.post('/settings', data={'action': 'save_units', 'distance_unit': 'km'})
sys.stdout.write('\n@@RESULT@@' + json.dumps(result, default=str) + '\n')
sys.stdout.flush()
os._exit(0)
