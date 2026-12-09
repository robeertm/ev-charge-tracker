# -*- coding: utf-8 -*-
"""The same figure reads the same on every page.

Why this exists. Ticket 2351 started with 16.7 kWh/100 km on one page and
27.9 on another, daily kilometres that did not add up, and a 30-day average
worked out a third way. Each page had its own tests; nothing asked the
pages the SAME question. This file does, on one demo database with two cars
(car 2's cloud reports miles, its history is stored in km) and the daily
energy report of car 2:

    * a period is the sum of its days (km, kWh, cost, CO2, count) — months,
      years, AC/DC split, the cumulative chart, the report feed;
    * kWh/100 km is kWh ÷ km of the SAME sums, wherever it is printed;
    * the kilometres brought by recuperation are worked out with the
      consumption the tile names (recovered kWh ÷ consumption without
      regeneration);
    * dashboard tiles, Report → Energy per day, the statistics service, the
      PDF export and the API agree to the printed digit — and in miles every
      one of them is the km value ÷ 1.609344 (rates × 1.609344), the API
      stays in km;
    * the fleet view adds up the cars; it never mixes their odometers.

A deviation is a bug in the app: fix the app, never loosen a test here.

The demo is built and read in a fresh interpreter
(``tests/fixtures/zahlen_invarianten_run.py``): ``config`` fixes the data
folder at import time and other files empty ``sys.modules``. About two
minutes, almost all of it the PDF.

Run with:  python3 -m pytest tests/test_zahlen_invarianten.py -n 2
"""
import csv
import io
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRIVER = os.path.join(ROOT, 'tests', 'fixtures', 'zahlen_invarianten_run.py')
MI = 1.609344
MARK = '@@RESULT@@'


@pytest.fixture(scope='module')
def demo():
    """{(unit, pick): observation}; pick is a vehicle id or 'all'."""
    cached = os.environ.get('ZAHLEN_INVARIANTEN_JSON')   # development shortcut
    if cached:
        with open(cached, encoding='utf-8') as fh:
            raw = fh.read().split(MARK)[1]
    else:
        p = subprocess.run([sys.executable, DRIVER, ROOT], cwd=ROOT, capture_output=True,
                           text=True, timeout=900)
        assert p.returncode == 0 and MARK in p.stdout, (p.stderr or p.stdout)[-3000:]
        raw = p.stdout.split(MARK)[1]
    doc = json.loads(raw)
    out = {(o['unit'], o['pick']): o for o in doc['obs']}
    out['ids'] = doc['ids']
    return out


def _views(demo):
    a, b = demo['ids']
    return [(u, p) for u in ('km', 'mi') for p in (a, b, 'all')]


def _num(s):
    m = re.search(r'-?\d[\d,]*(?:\.\d+)?', (s or '').replace('−', '-'))
    return float(m.group(0).replace(',', '')) if m else None


def _printed(value, nd):
    """What a page prints for ``value``: rounded to ``nd`` digits."""
    return round(value + 0.0, nd)


def _close(a, b, tol):
    return abs(a - b) <= tol + 1e-9


# ── 1. a period is the sum of its days ───────────────────────────────
def test_months_years_types_and_chart_add_up_to_the_summary(demo):
    for key in _views(demo):
        o = demo[key]
        s = o['stats']
        for f, name, tol in (('kwh', 'total_kwh', 0.15), ('cost', 'total_cost', 0.05),
                             ('co2', 'total_co2_kg', 0.05)):
            months = sum(m[f] for m in o['monthly'])
            years = sum(y[f] for y in o['yearly'])
            assert _close(months, s[name], tol * max(len(o['monthly']), 1)), (key, f, 'months', months, s[name])
            assert _close(years, s[name], tol * max(len(o['yearly']), 1)), (key, f, 'years', years, s[name])
        assert sum(m['count'] for m in o['monthly']) == s['total_charges'], key
        assert sum(y['count'] for y in o['yearly']) == s['total_charges'], key
        # AC + DC (+ PV) split
        assert _close(sum(v['total_kwh'] for v in o['acdc'].values()), s['total_kwh'], 0.15), key
        assert _close(sum(v['total_cost'] for v in o['acdc'].values()), s['total_cost'], 0.05), key
        assert sum(v['count'] for v in o['acdc'].values()) == s['total_charges'], key
        # the cumulative charts end on the totals
        c = o['chart']
        assert _close(c['cumulative_kwh'][-1], s['total_kwh'], 0.15), key
        assert _close(c['cumulative_cost'][-1], s['total_cost'], 0.05), key
        assert sum(c['monthly_count']) == s['total_charges'], key


def test_the_fleet_is_the_sum_of_its_cars(demo):
    a, b = demo['ids']
    for unit in ('km', 'mi'):
        fleet, one, two = (demo[(unit, p)]['stats'] for p in ('all', a, b))
        for k in ('total_kwh', 'total_cost', 'total_co2_kg', 'total_charges', 'total_km',
                  'km_basis', 'total_recuperation', 'charge_cycles'):
            tol = 0.2 if k in ('total_kwh', 'total_cost', 'total_co2_kg', 'total_recuperation') else 1.0
            assert _close(fleet[k], one[k] + two[k], tol), (unit, k, fleet[k], one[k], two[k])
        # a ratio of the fleet is the ratio of the summed bases, not an average of ratios
        bs = {p: demo[(unit, p)]['basis'] for p in ('all', a, b)}
        assert _close(bs['all']['km'], bs[a]['km'] + bs[b]['km'], 0.01)
        assert _close(bs['all']['kwh'], bs[a]['kwh'] + bs[b]['kwh'], 0.01)


def test_the_report_feed_matches_the_statistics_for_every_view(demo):
    """/api/report (the report page) and the statistics service print the
    same totals; its kilometres are the cars' own spans, added up."""
    for key in _views(demo):
        o = demo[key]
        s, r = o['stats'], o['api_report']['summary']
        assert _close(r['total_kwh'], s['total_kwh'], 0.15), key
        assert _close(r['total_cost'], s['total_cost'], 0.05), key
        assert _close(r['total_co2_kg'], s['total_co2_kg'], 0.05), key
        assert r['count_charges'] == s['total_charges'], key
        assert _close(r['total_km'], s['km_basis'], 0.5), (key, r['total_km'], s['km_basis'])
        assert _close(r['avg_efficiency_kwh_per_100km'], s['consumption_with_recup'], 0.01), key


# ── 2. kWh/100 km = kWh ÷ km of the same sums ────────────────────────
def test_consumption_is_kwh_over_km_of_the_same_sums(demo):
    for key in _views(demo):
        o = demo[key]
        s, b = o['stats'], o['basis']
        assert b['ok'], key
        assert _close(s['km_basis'], b['km'], 0.05) and _close(s['total_kwh'], b['kwh'], 0.15), key
        assert _close(s['consumption_with_recup'], b['kwh'] / b['km'] * 100, 0.002), key
        without = (b['kwh'] + s['total_recuperation']) / b['km'] * 100
        assert _close(s['consumption_without_recup'], without, 0.002), key
        r = o['api_report']['summary']
        assert _close(r['avg_efficiency_kwh_per_100km'], r['ratio_kwh'] / r['total_km'] * 100, 0.01), key
        assert _close(r['avg_eur_per_100km'], r['ratio_cost'] / r['total_km'] * 100, 0.01), key
        assert _close(s['cost_per_100km'], s['total_cost'] / b['km'] * 100, 0.7), (key, 'eur/100km')


def test_the_energy_report_divides_its_own_sums(demo):
    a, b = demo['ids']
    for unit in ('km', 'mi'):
        e = demo[(unit, b)]['energy']
        for name in ('summary_all', 'summary_30', 'summary_7'):
            s = e[name]
            assert s['kwh_per_100km'] == round(s['kwh_total'] / s['km'] * 100, 1), (unit, name)
            assert s['kwh_per_100km_drive'] == round(s['kwh_drive'] / s['km'] * 100, 1), (unit, name)
            assert _close(s['kwh_total'], s['kwh_drive'] + s['kwh_park'], 0.11), (unit, name)
        # each finished day divides too
        for d in e['days']:
            if d['km'] and not d['provisional']:
                assert d['per100'] == round(d['kwh_total'] / d['km'] * 100, 1), d


# ── 3. recuperation: km with the basis the tile names ────────────────
def test_recuperation_km_are_worked_out_with_the_consumption_named(demo):
    for key in _views(demo):
        o = demo[key]
        s = o['stats']
        # charge-based tile: km = recovered kWh ÷ consumption without regeneration
        assert abs(s['recup_extra_km'] - round(s['total_recuperation'] / (s['consumption_without_recup'] / 100))) <= 1, key


def test_the_report_cars_recuperation_follows_the_named_basis(demo):
    a, b = demo['ids']
    for unit in ('km', 'mi'):
        h = demo[(unit, b)]['api_stats']['energy_report']
        s = demo[(unit, b)]['energy']['summary_all']
        assert h and _close(h['km'], s['km'], 0.01) and _close(h['kwh_total'], s['kwh_total'], 0.01)
        assert _close(h['gross_per100'], (s['kwh_total'] + s['kwh_recovered']) / s['km'] * 100, 0.001)
        # recovered kWh ÷ the gross consumption = the km the tile prints
        assert _close(h['recup_km'], s['kwh_recovered'] / h['gross_per100'] * 100, 0.01)
        assert _close(h['recup_share_pct'], h['recup_km'] / s['km'] * 100, 0.001)
        assert demo[(unit, a)]['api_stats']['energy_report'] is None     # car 1 has no report


# ── 4. dashboard, energy report, statistics, PDF and API agree ───────
def _dash(o, key):
    d = o['dash'][key]
    assert d, (o['unit'], o['pick'], key, 'tile missing')
    return d


def _expect_dist(km, unit, nd=0):
    return round(km / MI, nd) if unit == 'mi' else round(km, nd)


def _expect_rate(per_km, unit, nd=1):
    return round(per_km * MI, nd) if unit == 'mi' else round(per_km, nd)


def test_dashboard_tiles_print_the_statistics_figures(demo):
    a, b = demo['ids']
    for key in _views(demo):
        o = demo[key]
        unit = o['unit']
        s = o['stats']
        assert o['dash_status'] == 200, key
        assert _num(_dash(o, 'dash.total_cost')['value']) == _printed(s['total_cost'], 0), key
        assert _num(_dash(o, 'dash.total_kwh')['value']) == _printed(s['total_kwh'], 0), key
        assert _num(_dash(o, 'dash.odometer_label')['value']) == _expect_dist(s['total_km'], unit), key
        if key[1] == b:
            continue                      # car 2 prints the vendor report's figures — see below
        assert _num(_dash(o, 'dash.consumption')['value']) == _expect_rate(s['consumption_with_recup'], unit), key
        assert _num(_dash(o, 'dash.consumption')['sub']) == _expect_rate(s['consumption_without_recup'], unit), key
        assert _num(_dash(o, 'dash.recuperation')['value']) == _printed(s['total_recuperation'], 0), key
        assert _num(_dash(o, 'dash.km_by_recup')['value']) == _expect_dist(s['recup_extra_km'], unit), key


def test_the_report_car_prints_the_same_figures_everywhere(demo):
    """Car 2 has a vendor energy report: dashboard tiles, the report page
    (range All), the PDF and the API print ONE consumption, ONE recuperation
    and ONE km-by-recuperation."""
    a, b = demo['ids']
    for unit in ('km', 'mi'):
        o = demo[(unit, b)]
        e = o['energy']
        s = e['summary_all']
        h = o['api_stats']['energy_report']
        cons = _expect_rate(s['kwh_per_100km'], unit)
        # dashboard
        assert _num(_dash(o, 'dash.consumption')['value']) == cons, unit
        assert _num(_dash(o, 'dash.recuperation')['value']) == round(s['kwh_recovered'], 1), unit
        assert _num(_dash(o, 'dash.km_by_recup')['value']) == _expect_dist(h['recup_km'], unit), unit
        # report page, range All
        kp = e['pages']['all']['kpi']
        assert _num(kp['energy.k_per100']['value']) == cons, unit
        assert _num(kp['energy.k_km']['value']) == _expect_dist(s['km'], unit, 1), unit
        assert _num(kp['energy.k_total']['value']) == round(s['kwh_total'], 1), unit
        assert _num(kp['energy.k_recovered']['value']) == round(s['kwh_recovered'], 1), unit
        # the PDF
        pdf = o['pdf']
        assert o['pdf_status'] == 200 and pdf, unit
        assert re.search(r'\| %.1f kWh/100 %s \|' % (cons, unit), pdf), (unit, cons, pdf[:900])
        assert re.search(r'\| %s kWh \|' % re.escape(f'{h["recovered"]:,.0f}'), pdf), (unit, pdf[:900])
        assert re.search(r'\| %s %s \|' % (re.escape(f'{int(_expect_dist(h["recup_km"], unit)):,}'), unit), pdf), (unit, pdf[:900])
        # the API: km, whatever the page shows
        assert _close(h['per100'], s['kwh_per_100km'], 0.001) and _close(h['recovered'], s['kwh_recovered'], 0.001)


def test_the_pdf_prints_the_statistics_figures_for_every_car(demo):
    a, b = demo['ids']
    for key in _views(demo):
        o = demo[key]
        if 'pdf' not in o:
            continue
        unit, s, pdf = o['unit'], o['stats'], o['pdf']
        assert o['pdf_status'] == 200, key
        assert f'{s["total_kwh"]:,.0f} kWh' in pdf, key
        assert f'EUR {s["total_cost"]:,.0f}' in pdf, key
        assert f'{int(_expect_dist(s["total_km"], unit)):,} {unit}' in pdf, (key, pdf[:600])
        if key[1] != b:
            cons = _expect_rate(s['consumption_with_recup'], unit)
            assert f'{cons:.1f} kWh/100 {unit}' in pdf, (key, cons, pdf[:600])
            assert f'{s["total_recuperation"]:,.0f} kWh' in pdf, key
            assert f'{int(_expect_dist(s["recup_extra_km"], unit)):,} {unit}' in pdf, key
        assert f'EUR {_expect_rate(s["cost_per_100km"], unit, 2):.2f}' in pdf, (key, pdf[:700])


def test_the_api_follows_the_picker_and_stays_in_km(demo):
    a, b = demo['ids']
    for key in _views(demo):
        o = demo[key]
        api, s = o['api_stats'], o['stats']
        for k in ('total_kwh', 'total_cost', 'total_km', 'total_charges', 'consumption_with_recup',
                  'consumption_without_recup', 'total_recuperation', 'recup_extra_km', 'cost_per_100km'):
            assert _close(api[k], s[k], 1e-6), (key, k, api[k], s[k])
    for unit in ('km', 'mi'):
        fleet = demo[(unit, 'all')]['stats']
        for k in ('total_kwh', 'total_cost', 'total_km'):
            assert _close(demo[(unit, a)]['api_stats_all'][k], fleet[k], 1e-6), (unit, k)
    # the unit never reaches the API: the same km in both
    for p in (a, b, 'all'):
        assert demo[('km', p)]['api_stats']['total_km'] == demo[('mi', p)]['api_stats']['total_km']
        assert demo[('km', p)]['api_report']['summary']['total_km'] == \
            demo[('mi', p)]['api_report']['summary']['total_km']


# ── 5. the energy report: a period is the sum of its days ────────────
def _csv_sum(text, col):
    rows = list(csv.DictReader(io.StringIO(text)))
    vals = [float(r[col]) for r in rows if r.get(col) not in (None, '')]
    return round(sum(vals), 1), rows


def test_every_range_of_the_energy_report_is_the_sum_of_its_days(demo):
    a, b = demo['ids']
    for unit in ('km', 'mi'):
        e = demo[(unit, b)]['energy']
        for rng, name in (('7', 'summary_7'), ('30', 'summary_30'), ('all', 'summary_all')):
            s = e[name]
            csv_text = e['pages'][rng]['csv']
            finished = [r for r in csv.DictReader(io.StringIO(csv_text)) if r['provisional'] == '0']
            assert len(finished) == s['days'], (unit, rng)
            for col, field in (('km', 'km'), ('kwh_total', 'kwh_total'), ('kwh_drive', 'kwh_drive'),
                               ('kwh_park', 'kwh_park'), ('kwh_recovered', 'kwh_recovered')):
                total = round(sum(float(r[col]) for r in finished if r[col] != ''), 1)
                assert _close(total, s[field], 0.06 * max(s['days'], 1) ** 0.5), (unit, rng, col, total, s[field])
        # dashboard card and report page cut the same window
        assert e['card_30'] == e['summary_30'] and e['card_all'] == e['summary_all']
        # the report page's range tiles print the summary of that range
        for rng, name in (('7', 'summary_7'), ('30', 'summary_30'), ('all', 'summary_all')):
            s, kp = e[name], e['pages'][rng]['kpi']
            assert _num(kp['energy.k_total']['value']) == round(s['kwh_total'], 1), (unit, rng)
            assert _num(kp['energy.k_km']['value']) == _expect_dist(s['km'], unit, 1), (unit, rng)
            assert _num(kp['energy.k_per100']['value']) == _expect_rate(s['kwh_per_100km'], unit), (unit, rng)


def test_the_windows_nest(demo):
    a, b = demo['ids']
    e = demo[('km', b)]['energy']
    for field in ('km', 'kwh_total', 'kwh_recovered'):
        assert e['summary_7'][field] <= e['summary_30'][field] <= e['summary_all'][field]
    assert e['summary_all']['days'] == len([d for d in e['days'] if not d['provisional']])


# ── 6. miles: every rate and length is the km figure converted ───────
def test_in_miles_everything_is_the_km_figure_converted(demo):
    for p in demo['ids'] + ['all']:
        km, mi = demo[('km', p)], demo[('mi', p)]
        assert km['stats'] == mi['stats'], p                       # computed in km, whatever is shown
        assert _num(mi['dash']['dash.odometer_label']['value']) == round(
            _num(km['dash']['dash.odometer_label']['value']) / MI) or \
            abs(_num(mi['dash']['dash.odometer_label']['value'])
                - _num(km['dash']['dash.odometer_label']['value']) / MI) <= 1, p
        cons_km = _num(km['dash']['dash.consumption']['value'])
        cons_mi = _num(mi['dash']['dash.consumption']['value'])
        assert abs(cons_mi - cons_km * MI) <= 0.11, (p, cons_km, cons_mi)
