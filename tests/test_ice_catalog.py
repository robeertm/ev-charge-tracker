# -*- coding: utf-8 -*-
"""Comparison fuel car: catalogue updater, suggestions, routes, dashboard.

All makes and models are invented ("Marke07 Modell 3"). The source is a
fake answering like the EEA SQL endpoint; nothing here touches the network.
"""
import json
import os
import re
import sys
import tempfile
import urllib.error
from datetime import datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

LANGS = ('de', 'en', 'fr', 'es', 'it', 'nl')
SAMPLE = {'ID': 1, 'Country': 'XX', 'Mk': 'X', 'Cn': 'Y', 'Ft': 'petrol', 'Fm': 'M',
          'Ep (KW)': 100, 'M (kg)': 1400, 'Ewltp (g/km)': 140, 'W (mm)': 2600, 'r': 1,
          'Year': 2024}


def _invented_rows(year, n_makes=20, per_make=20, extra=()):
    """Source rows as the grouped query returns them (one per make, name,
    fuel and power)."""
    rows = []
    for m in range(n_makes):
        for i in range(per_make):
            kw = 60 + (m * 7 + i * 13) % 300
            rows.append({'mk': 'MARKE%02d' % m, 'cn': 'MARKE%02d MODELL %d' % (m, i),
                         'ft': 'Petrol' if i % 3 else 'diesel', 'fm': 'M', 'kw': kw,
                         'n': 50 + i, 'co2': 90 + kw * 0.45, 'kg': 1100 + kw * 2.5,
                         'wb': 2500 + kw})
    rows.extend(extra)
    return rows


class FakeSource:
    """Answers like the SQL endpoint: table list, a sample row, existence
    probes and the grouped query (rows per table from ``data``)."""

    def __init__(self, data, list_tables=True, fail=None):
        self.data = data            # table name → list of grouped rows
        self.list_tables = list_tables
        self.fail = fail
        self.calls = []

    def __call__(self, url, params, timeout=120):
        sql = params['query']
        self.calls.append(sql)
        if self.fail:
            raise self.fail
        if 'INFORMATION_SCHEMA' in sql:
            if not self.list_tables:
                return {'errors': ['permission denied']}
            return {'results': [{'t': n} for n in self.data]}
        m = re.search(r'\[latest\]\.\[([^\]]+)\]', sql)
        table = m.group(1) if m else ''
        if table not in self.data:
            return {'errors': ['Invalid object name %s' % table]}
        if 'TOP 1 *' in sql:
            return {'results': [dict(SAMPLE)]}
        if 'TOP 1 1' in sql:
            return {'results': [{'x': 1}]}
        return {'results': list(self.data[table]) if params.get('p', 1) == 1 else []}

    def data_queries(self):
        return [c for c in self.calls if 'GROUP BY' in c]


@pytest.fixture
def IC(tmp_path, monkeypatch):
    from services import ice_catalog as IC
    monkeypatch.delenv('EV_ICE_CATALOG', raising=False)
    monkeypatch.setattr(IC, '_data_dir', lambda: str(tmp_path))
    return IC


# ── catalogue ─────────────────────────────────────────────────────────
def test_query_groups_on_the_server_with_weighted_means(IC):
    cols = IC.map_columns({'mk': 1, 'CN': 1, 'ft': 1, 'fm': 1, 'ep (kw)': 1,
                           'm (kg)': 1, 'Mt': 1, 'ewltp (g/km)': 1, 'w (mm)': 1, 'r': 1})
    assert cols['kg'] == 'm (kg)' and cols['co2'] == 'ewltp (g/km)'
    sql = IC.build_query('co2cars_2024Fv30', cols)
    assert 'GROUP BY' in sql and 'HAVING SUM(CAST([r] AS float)) >= 5' in sql
    assert "[fm] IN ('M','H','B','F')" in sql       # no plug-in hybrids, no electric
    assert 'NULLIF(SUM(CASE WHEN [ewltp (g/km)] IS NULL' in sql


def test_a_missing_column_is_a_clear_error(IC):
    with pytest.raises(IC.SourceError):
        IC.map_columns({'Mk': 1, 'Cn': 1, 'Ft': 1})


def test_choose_tables_prefers_final_and_newest_years(IC):
    names = ['co2cars_2022Fv26', 'co2cars_2023Pv27', 'co2cars_2023Fv28',
             'co2cars_2024Fv30', 'co2cars_2025Pv31', 'something_else']
    assert IC.choose_tables(names) == ['co2cars_2023Fv28', 'co2cars_2024Fv30', 'co2cars_2025Pv31']


def test_update_builds_checks_and_swaps(IC, tmp_path):
    src = FakeSource({'co2cars_2024Fv30': _invented_rows(2024),
                      'co2cars_2025Pv31': _invented_rows(2025, per_make=19)})
    res = IC.update(get_json=src)
    assert res['result'] == 'updated'
    st = IC.status()
    assert st['available'] and st['rows'] >= 400 and st['years'] == [2024, 2025]
    # the make prefix is cut from the model name, the newest year wins
    hit = [r for r in IC.search('marke03 modell', limit=50) if r['model'] == 'MODELL 2']
    assert hit and hit[0]['make'] == 'MARKE03' and hit[0]['year'] == 2025
    assert not os.path.exists(IC.paths()['prev'])
    # same tables at the source → no download at all
    src2 = FakeSource(src.data)
    assert IC.update(get_json=src2)['result'] == 'up_to_date'
    assert src2.data_queries() == []
    # a new year appears → rebuilt, the old table kept as backup
    src3 = FakeSource(dict(src.data, co2cars_2026Pv33=_invented_rows(2026)))
    assert IC.update(get_json=src3)['result'] == 'updated'
    assert IC.status()['years'] == [2024, 2025, 2026]
    assert os.path.exists(IC.paths()['prev'])
    assert IC.restore_backup() is True
    assert IC.status()['years'] == [2024, 2025]


def test_a_bad_answer_keeps_the_old_table(IC):
    good = FakeSource({'co2cars_2024Fv30': _invented_rows(2024)})
    assert IC.update(get_json=good)['result'] == 'updated'
    before = IC.status()['rows']
    tiny = FakeSource({'co2cars_2025Pv31': _invented_rows(2025, n_makes=3, per_make=5)})
    now = datetime(2026, 12, 12, 10, 0)
    res = IC.update(get_json=tiny, now=now)
    assert res['result'] == 'failed' and 'check before swap' in res['error']
    st = IC.status()
    assert st['rows'] == before and st['last_error']
    assert st['next_check'] == (now + timedelta(hours=24)).isoformat(timespec='seconds')


def test_offline_keeps_the_table_and_retries_tomorrow(IC):
    assert IC.update(get_json=FakeSource({'co2cars_2024Fv30': _invented_rows(2024)}))['result'] == 'updated'
    off = FakeSource({}, fail=urllib.error.URLError('no route'))
    now = datetime(2026, 12, 12, 10, 0)
    assert IC.update(get_json=off, now=now)['result'] == 'failed'
    assert IC.status()['available']
    assert not IC.due(now=now + timedelta(hours=23))
    assert IC.due(now=now + timedelta(hours=25))


def test_success_waits_a_month(IC):
    now = datetime(2026, 12, 12, 10, 0)
    IC.update(get_json=FakeSource({'co2cars_2024Fv30': _invented_rows(2024)}), now=now)
    assert not IC.due(now=now + timedelta(days=29))
    assert IC.due(now=now + timedelta(days=31))


def test_tables_are_probed_when_the_list_is_refused(IC):
    src = FakeSource({'co2cars_2024Fv30': _invented_rows(2024),
                      'co2cars_2025Pv31': _invented_rows(2025),
                      'co2cars_2025Fv32': _invented_rows(2025)}, list_tables=False)
    assert IC.update(get_json=src)['result'] == 'updated'
    assert 'co2cars_2025Fv32' in IC.status()['tables']
    assert 'co2cars_2025Pv31' not in IC.status()['tables']


def test_switched_off_by_environment(IC, monkeypatch):
    monkeypatch.setenv('EV_ICE_CATALOG', 'off')
    src = FakeSource({'co2cars_2024Fv30': _invented_rows(2024)})
    assert IC.update(get_json=src)['result'] == 'disabled'
    assert src.calls == []
    assert IC.tick() is None


def test_plug_in_and_electric_rows_never_enter(IC):
    rows = IC.aggregate({2024: [
        {'mk': 'A', 'cn': 'B', 'ft': 'petrol/electric', 'fm': 'P', 'kw': 200, 'n': 10, 'co2': 30},
        {'mk': 'A', 'cn': 'C', 'ft': 'electric', 'fm': 'E', 'kw': 200, 'n': 10, 'co2': 0},
        {'mk': 'A', 'cn': 'D', 'ft': 'petrol/electric', 'fm': 'H', 'kw': 150, 'n': 10, 'co2': 120},
    ]})
    assert [(r['model'], r['fuel']) for r in rows] == [('D', 'hybrid_petrol')]


# ── fallback source (EEA down) ────────────────────────────────────────
def _fb_rows(n_makes=20, per_make=10, extra=()):
    """Rows like the fallback's open data API (French field names)."""
    rows = []
    for m in range(n_makes):
        for i in range(per_make):
            kw = 60 + (m * 11 + i * 17) % 300
            rows.append({'Marque': 'MARKE%02d' % m, 'Libellé_modèle': 'MODELL %d' % i,
                         'Modèle': 'M%d' % i, 'Description_Commerciale': 'MODELL %d (%dch)' % (i, kw),
                         'Energie': 'ESSENCE' if i % 3 else 'GAZOLE',
                         'Carrosserie': 'TS TERRAINS/CHEMINS' if i % 2 else 'BERLINE',
                         'Puissance_maximale': kw, 'Masse_OM_Min': 1100 + kw * 2,
                         'Masse_OM_Max': 1150 + kw * 2, 'CO2_vitesse_mixte_Min': 90 + kw * 0.4,
                         'CO2_vitesse_mixte_Max': 100 + kw * 0.4})
    rows.extend(extra)
    return rows


class Down503:
    """The EEA during an outage: every request ends in HTTP 503; the
    fallback answers from ``rows``."""

    def __init__(self, rows=None, date='2026-11-15', eea=None):
        self.rows = rows if rows is not None else _fb_rows()
        self.date = date
        self.eea = eea                  # a FakeSource when the EEA is back
        self.fb_calls = []
        self.eea_calls = 0

    def __call__(self, url, params, timeout=120):
        if 'query' in params:
            self.eea_calls += 1
            if self.eea is not None:
                return self.eea(url, params, timeout)
            raise urllib.error.HTTPError(url, 503, 'Service Temporarily Unavailable', {}, None)
        self.fb_calls.append(url)
        if url.endswith('/lines'):
            return {'total': len(self.rows), 'results': list(self.rows)}
        return {'id': 'invented-dataset', 'count': len(self.rows), 'dataUpdatedAt': self.date + 'T00:00:00Z'}


def test_fallback_when_the_eea_is_down_and_there_is_no_table(IC):
    extra = [
        # plug-in hybrid and electric stay out
        {'Marque': 'MARKE01', 'Libellé_modèle': 'STECKER', 'Modèle': 'ST', 'Energie': 'ELEC+ESSENC HR',
         'Carrosserie': 'BERLINE', 'Puissance_maximale': 200, 'Masse_OM_Min': 1900,
         'CO2_vitesse_mixte_Min': 30, 'CO2_vitesse_mixte_Max': 35},
        {'Marque': 'MARKE01', 'Libellé_modèle': 'AKKU', 'Modèle': 'AK', 'Energie': 'ELECTRIC',
         'Carrosserie': 'BERLINE', 'Puissance_maximale': 200, 'Masse_OM_Min': 1900},
        # dotted initials, a range label holding the make, mangled accents,
        # the same version listed twice (one per option)
        {'Marque': 'Q.R.S.', 'Libellé_modèle': 'Q.R.S.', 'Modèle': 'KOMBI', 'Energie': 'ESS+ELEC HNR',
         'Description_Commerciale': 'KOMBI CompÃ©tition', 'Carrosserie': 'BREAK',
         'Puissance_maximale': 150, 'Masse_OM_Min': 1600, 'Masse_OM_Max': 1640,
         'CO2_vitesse_mixte_Min': 120, 'CO2_vitesse_mixte_Max': 130},
        {'Marque': 'Q.R.S.', 'Libellé_modèle': 'Q.R.S.', 'Modèle': 'KOMBI', 'Energie': 'ESS+ELEC HNR',
         'Description_Commerciale': 'KOMBI CompÃ©tition', 'Carrosserie': 'BREAK',
         'Puissance_maximale': 150, 'Masse_OM_Min': 1600, 'Masse_OM_Max': 1640,
         'CO2_vitesse_mixte_Min': 120, 'CO2_vitesse_mixte_Max': 130},
        {'Marque': 'MARKE02', 'Libellé_modèle': 'REIHE 5', 'Modèle': '540', 'Energie': 'GAZOLE',
         'Carrosserie': 'BREAK', 'Puissance_maximale': 250, 'Masse_OM_Min': 1900,
         'CO2_vitesse_mixte_Min': 160, 'CO2_vitesse_mixte_Max': 170},
    ]
    src = Down503(_fb_rows(extra=extra))
    now = datetime(2026, 12, 12, 10, 0)
    res = IC.update(get_json=src, now=now)
    assert res['result'] == 'updated' and res['via'] == 'fallback'
    assert src.eea_calls == 1          # a source that does not answer is not probed
    st = IC.status()
    assert st['available'] and st['source_id'] == 'fallback' and st['source_date'] == '2026-11-15'
    assert st['license'].startswith('Licence Ouverte') and '503' in st['primary_error']
    assert st['rows'] >= 150 and st['years'] == [] and st['last_error'] is None
    # while on the fallback, the EEA is looked for weekly
    assert not IC.due(now=now + timedelta(days=6)) and IC.due(now=now + timedelta(days=8))
    rows = IC.rows()
    assert not [r for r in rows if r['model'] in ('STECKER', 'AKKU')]
    qrs = [r for r in rows if r['make'] == 'QRS']
    assert len(qrs) == 1 and qrs[0]['model'] == 'KOMBI' and qrs[0]['n'] == 1
    assert qrs[0]['fuel'] == 'hybrid_petrol' and qrs[0]['co2'] == 125 and qrs[0]['kg'] == 1620
    assert qrs[0]['body'] == 'car' and qrs[0]['wb'] is None
    assert [r['model'] for r in rows if r['make'] == 'MARKE02' and r['fuel'] == 'diesel' and r['kw'] == 250] == ['540']
    assert {r['body'] for r in rows} == {'suv', 'car'}
    # same date at the fallback → nothing downloaded again
    src2 = Down503(src.rows)
    assert IC.update(get_json=src2, now=now)['result'] == 'up_to_date'
    assert not [u for u in src2.fb_calls if u.endswith('/lines')]


def test_first_round_without_a_table_ignores_an_old_failure(IC, monkeypatch):
    # an older version recorded a failure and set the next check a day ahead
    IC._write_state({'checked_at': '2026-12-12T15:06:03', 'last_result': 'failed',
                     'next_check': '2099-01-01T00:00:00'})
    monkeypatch.setattr(IC, 'auto_enabled', lambda: True)
    calls = []
    monkeypatch.setattr(IC, 'update', lambda **kw: calls.append(kw) or {'result': 'failed'})
    assert IC.tick() is None and calls == []            # a normal round respects the date
    assert IC.tick(first=True) == {'result': 'failed'}  # the first round after start does not
    IC.write_table([{'make': 'A', 'model': 'B', 'fuel': 'petrol', 'kw': 100, 'co2': 150}], {'tables': []})
    assert IC.tick(first=True) is None and len(calls) == 1   # with a table it waits as planned


def test_the_fallback_never_replaces_an_eea_table(IC):
    assert IC.update(get_json=FakeSource({'co2cars_2024Fv30': _invented_rows(2024)}))['result'] == 'updated'
    src = Down503()
    res = IC.update(get_json=src)
    assert res['result'] == 'failed' and '503' in res['error']
    assert src.fb_calls == [] and IC.status()['source_id'] == 'eea'


def test_the_eea_back_replaces_the_fallback_table(IC):
    assert IC.update(get_json=Down503())['via'] == 'fallback'
    back = Down503(eea=FakeSource({'co2cars_2024Fv30': _invented_rows(2024)}))
    res = IC.update(get_json=back)
    assert res['result'] == 'updated' and 'via' not in res
    st = IC.status()
    assert st['source_id'] == 'eea' and st['years'] == [2024] and st['license'] == 'CC BY 4.0'
    assert st['primary_error'] is None and back.fb_calls == []


def test_fallback_switched_off_and_both_down(IC, monkeypatch):
    monkeypatch.setenv('EV_ICE_CATALOG_FALLBACK', 'off')
    src = Down503()
    assert IC.update(get_json=src)['result'] == 'failed' and src.fb_calls == []
    monkeypatch.delenv('EV_ICE_CATALOG_FALLBACK')
    res = IC.update(get_json=Down503(rows=_fb_rows(n_makes=3, per_make=4)))
    assert res['result'] == 'failed' and 'fallback' in res['error'] and IC.load_local() is None


# ── suggestions ───────────────────────────────────────────────────────
def _cat():
    """Invented fuel cars around a strong, heavy electric crossover."""
    def car(mk, md, kw, kg, wb, co2, n=500):
        return {'make': mk, 'model': md, 'fuel': 'petrol', 'kw': kw, 'kg': kg,
                'wb': wb, 'co2': co2, 'n': n, 'year': 2024}
    return [
        car('Gleichwert', 'Sportkombi GT', 324, 1985, 2807, 260),   # the equivalent
        car('Leichtbau', 'Coupe R', 330, 1520, 2450, 240),
        car('Gleichwert', 'Sportkombi Basis', 195, 1850, 2807, 215),
        car('Kraftwerk', 'Gelaende S', 349, 2150, 2895, 290),
        car('Flott', 'Limousine M', 353, 1810, 2857, 230),
        car('Klein', 'Stadt 1', 74, 1150, 2500, 120, n=90000),
        car('Mittel', 'Kombi 2', 140, 1500, 2700, 150, n=50000),
    ]


def test_robert_like_case_finds_the_equivalent():
    from services import ice_suggest as S
    prof = {'power_kw': 358, 'curb_kg': 2116, 'battery_kwh': 80.8, 'wheelbase_mm': 2890}
    out = S.suggest(prof, _cat())
    labels = [o['label'] for o in out]
    assert len(out) == 3
    assert 'Gleichwert Sportkombi GT' in labels
    assert 'Klein Stadt 1' not in labels and 'Gleichwert Sportkombi Basis' not in labels
    gt = out[labels.index('Gleichwert Sportkombi GT')]
    assert gt['co2_g_km'] == 260 and gt['ps'] == 441
    codes = [r['code'] for r in gt['reasons']]
    assert codes[0] == 'power' and 'mass' in codes
    # the light coupe is less alike than the heavy equivalent
    if 'Leichtbau Coupe R' in labels:
        assert labels.index('Leichtbau Coupe R') > labels.index('Gleichwert Sportkombi GT')


def test_one_row_per_model_and_different_makes_first():
    from services import ice_suggest as S
    cat = _cat() + [{'make': 'Gleichwert', 'model': 'Sportkombi GT', 'fuel': 'diesel',
                     'kw': 330, 'kg': 1990, 'wb': 2807, 'co2': 250, 'n': 10, 'year': 2023}]
    out = S.suggest({'power_kw': 358, 'curb_kg': 2116, 'battery_kwh': 80.8}, cat)
    assert len({(o['make'], o['model']) for o in out}) == len(out)
    assert len({o['make'] for o in out}) == len(out)


def test_band_widens_when_too_few_fit():
    from services import ice_suggest as S
    out = S.suggest({'power_kw': 100}, _cat())
    assert out and all(o['kw'] for o in out)


def test_no_power_no_suggestion():
    from services import ice_suggest as S
    assert S.suggest({'power_kw': None}, _cat()) == []
    assert S.suggest({'power_kw': 200}, []) == []


def test_same_body_and_not_stronger_count():
    from services import ice_suggest as S

    def car(mk, kw, kg, body, co2):
        return {'make': mk, 'model': 'X', 'fuel': 'petrol', 'kw': kw, 'kg': kg, 'wb': None,
                'co2': co2, 'n': 1, 'year': 2026, 'body': body}
    cat = [car('Flach', 360, 1900, 'car', 230), car('Hoch', 325, 2000, 'suv', 258),
           car('Hoch2', 380, 2050, 'suv', 245), car('Hoch3', 390, 1950, 'suv', 270),
           car('Kasten', 350, 1950, 'van', 240)]
    prof = {'power_kw': 358, 'curb_kg': 2116, 'battery_kwh': 80.8, 'body': 'crossover'}
    out = S.suggest(prof, cat)
    assert [o['make'] for o in out] == ['Hoch', 'Hoch2', 'Hoch3']
    assert 'body' in [r['code'] for r in out[0]['reasons']]
    # without a body on the electric side the closest power wins again
    out = S.suggest(dict(prof, body=None), cat)
    assert out[0]['make'] == 'Flach'
    # a stronger car counts as further away than an equally distant weaker one
    two = [car('Weniger', 300, 1900, None, 200), car('Mehr', 300 * 1.2 * 1.2, 1900, None, 280)]
    assert S.suggest({'power_kw': 360}, two)[0]['make'] == 'Weniger'
    assert S.body_class('suv_coupe') == 'suv' and S.body_class('hatchback') == 'car'
    assert S.body_class('pickup') is None


def test_profile_asks_for_the_version_when_powers_differ(monkeypatch):
    from services import ice_suggest as S
    spec = [
        {'make': 'Strom', 'model': 'Kreuzer', 'variant': '2025 · Basis', 'net_kwh': 66.0,
         'power_kw': 190.0, 'curb_kg': 1995.0, 'drive': 'rwd', 'wheelbase_mm': 2890.0},
        {'make': 'Strom', 'model': 'Kreuzer', 'variant': '2025 · Allrad', 'net_kwh': 80.0,
         'power_kw': 358.0, 'curb_kg': 2116.0, 'drive': 'awd', 'wheelbase_mm': 2890.0},
        {'make': 'Strom', 'model': 'Kreuzer', 'variant': '2025 · Weit', 'net_kwh': 80.0,
         'power_kw': 218.0, 'curb_kg': 2050.0, 'drive': 'rwd', 'wheelbase_mm': 2890.0},
    ]
    monkeypatch.setattr(S, '_spec_rows', lambda b, m: [dict(r) for r in spec])
    p = S.ev_profile(brand='Strom', model='Kreuzer')
    assert p['power_kw'] is None and [v['power_kw'] for v in p['variants']] == [190.0, 218.0, 358.0]
    p = S.ev_profile(brand='Strom', model='Kreuzer', battery_kwh=66)
    assert p['power_kw'] == 190.0 and p['source'] == 'spec'
    p = S.ev_profile(brand='Strom', model='Kreuzer', variant='2025 · Allrad')
    assert p['power_kw'] == 358.0 and p['drive'] == 'awd' and p['curb_kg'] == 2116.0
    # what the owner typed wins; the table only adds what is missing
    p = S.ev_profile(brand='Strom', model='Kreuzer', power_kw=220)
    assert p['power_kw'] == 220 and p['curb_kg'] == 2050.0 and p['source'] == 'input'


def test_a_model_name_with_its_year_finds_the_power_of_other_years(monkeypatch):
    """The newest model-year row of the spec table may carry no power yet;
    a car named "<model> <year> <version>" then takes the same version of
    the other years."""
    from services import ice_suggest as S
    from services.vehicle import ev_specs_service as E
    spec = [
        {'make': 'Strom', 'model': 'Kreuzer', 'variant': '2025 · Allrad Sport', 'net_kwh': 80.0,
         'power_kw': 358.0, 'curb_kg': 2116.0, 'drive': 'awd', 'body': 'crossover'},
        {'make': 'Strom', 'model': 'Kreuzer', 'variant': '2025 · Weit', 'net_kwh': 80.0,
         'power_kw': 218.0, 'curb_kg': 2050.0, 'drive': 'rwd', 'body': 'crossover'},
        {'make': 'Strom', 'model': 'Kreuzer', 'variant': '2026 · Allrad Sport', 'net_kwh': 80.0},
    ]

    def fake_search(q, limit=40):
        toks = q.lower().split()
        return [dict(r) for r in spec
                if all(t in ('%s %s %s' % (r['make'], r['model'], r['variant'])).lower() for t in toks)]
    monkeypatch.setattr(E, 'search', fake_search)
    p = S.ev_profile(brand='Strom', model='Kreuzer 2026 Allrad Sport')
    assert p['power_kw'] == 358.0 and p['curb_kg'] == 2116.0 and p['body'] == 'crossover'
    # without a version the dialog still asks
    p = S.ev_profile(brand='Strom', model='Kreuzer')
    assert p['power_kw'] is None and len(p['variants']) == 2


def test_bundled_spec_table_carries_power_and_weight():
    with open(os.path.join(ROOT, 'services', 'vehicle', 'ev_specs.json'), encoding='utf-8') as fh:
        doc = json.load(fh)
    rows = doc['vehicles']
    assert sum(1 for r in rows if r.get('power_kw')) > 0.9 * len(rows)
    assert sum(1 for r in rows if r.get('curb_kg')) > 0.7 * len(rows)


# ── routes, form, dashboard ───────────────────────────────────────────
@pytest.fixture
def app(fresh_app_modules, monkeypatch):
    d = tempfile.mkdtemp(prefix='evct-ice-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'ice-test')
    monkeypatch.delenv('EV_ICE_CATALOG', raising=False)
    monkeypatch.setenv('EV_ICE_AUTO', 'off')      # the older tests look at the manual hint
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        from services import ice_catalog as IC
        flat = []
        for c in _cat():
            flat.append(c)
        for m in range(20):                           # filler so the table is "real-sized"
            for i in range(20):
                flat.append({'make': 'Fuell%02d' % m, 'model': 'Typ %d' % i, 'fuel': 'diesel',
                             'kw': 60 + i, 'kg': 1200, 'wb': 2550, 'co2': 120, 'n': 30,
                             'year': 2024})
        IC.write_table(flat, {'tables': ['co2cars_2024Fv30'], 'years': [2024],
                              'built_at': '2026-12-12T10:00:00', 'makes': 25})
        yield a


def _car(**kw):
    from models.database import db, Vehicle
    v = Vehicle.query.order_by(Vehicle.id.asc()).first()
    for k, val in dict(dict(name='Testwagen', brand='Strom', model='Kreuzer',
                            battery_kwh=80.0, battery_kwh_gross=80.8, power_kw=358.0,
                            curb_kg=2116.0), **kw).items():
        setattr(v, k, val)
    db.session.commit()
    from models.database import Charge
    from datetime import date
    if not Charge.query.filter_by(vehicle_id=v.id).count():   # the CO2 part needs charges
        ch = Charge(vehicle_id=v.id, date=date.today(), kwh_loaded=40.0, eur_per_kwh=0.30,
                    charge_type='AC', co2_g_per_kwh=350)
        ch.calculate_fields()
        db.session.add(ch)
        db.session.commit()
    return v


def _client(app):
    """A client past the one-time "set up your car" redirect."""
    c = app.test_client()
    with c.session_transaction() as s:
        s['cw_shown'] = True
    return c


def test_suggest_route_and_choose(app):
    v = _car()
    c = _client(app)
    d = c.get('/api/ice/suggest?vehicle_id=%d' % v.id).get_json()
    assert d['catalog']['available']
    labels = [s['label'] for s in d['suggestions']]
    assert 'Gleichwert Sportkombi GT' in labels
    # the dashboard offers it once …
    html = c.get('/').get_data(as_text=True)
    assert 'id="iceHint"' in html and 'Gleichwert Sportkombi GT' in html
    r = c.post('/api/ice/choose', json={'vehicle_id': v.id, 'co2_g_km': 260,
                                         'label': 'Gleichwert Sportkombi GT'})
    assert r.get_json()['ok']
    from models.database import db, Vehicle
    v = db.session.get(Vehicle, v.id)
    assert v.fossil_co2_per_km == 260 and v.fossil_ref_source == 'catalog'
    html = c.get('/').get_data(as_text=True)
    assert 'id="iceHint"' not in html
    assert 'id="co2CompareRef"' in html and 'Gleichwert Sportkombi GT, 260\u00a0g/km' in html


def test_no_thanks_keeps_the_value_and_hides_the_hint(app):
    v = _car(fossil_co2_per_km=260.0)
    c = _client(app)
    assert 'id="iceHint"' in c.get('/').get_data(as_text=True)
    assert c.post('/api/ice/hint', json={'vehicle_id': v.id}).get_json()['ok']
    html = c.get('/').get_data(as_text=True)
    assert 'id="iceHint"' not in html
    from models.database import db, Vehicle
    assert db.session.get(Vehicle, v.id).fossil_co2_per_km == 260.0
    assert 'own value' in html or 'eigener Wert' in html


def test_a_save_without_the_comparison_fields_keeps_them(app):
    v = _car(fossil_co2_per_km=260.0, fossil_ref_label='Gleichwert Sportkombi GT',
             fossil_ref_source='catalog')
    c = app.test_client()
    r = c.post('/vehicles/save', data={'ajax': '1', 'vehicle_id': str(v.id), 'name': 'Testwagen',
                                       'model': 'Kreuzer', 'api_brand': ''})
    assert r.status_code == 200
    from models.database import db, Vehicle
    db.session.expire_all()
    v = db.session.get(Vehicle, v.id)
    assert v.fossil_co2_per_km == 260.0 and v.fossil_ref_label == 'Gleichwert Sportkombi GT'
    assert v.brand == 'Strom' and v.power_kw == 358.0
    # typed by hand → manual, the name goes
    c.post('/vehicles/save', data={'ajax': '1', 'vehicle_id': str(v.id), 'name': 'Testwagen',
                                   'fossil_co2_per_km': '250', 'fossil_ref_present': '1',
                                   'fossil_ref_source': 'manual', 'fossil_ref_label': ''})
    db.session.expire_all()
    v = db.session.get(Vehicle, v.id)
    assert v.fossil_co2_per_km == 250 and v.fossil_ref_source == 'manual' and not v.fossil_ref_label


def test_the_dialog_starts_the_first_fetch(app, monkeypatch, tmp_path):
    from services import ice_web as W, ice_catalog as IC
    empty = tmp_path / 'leer'
    empty.mkdir()
    monkeypatch.setattr(IC, '_data_dir', lambda: str(empty))
    calls = []
    monkeypatch.setattr(W, 'run_update_async', lambda a: calls.append(1) or True)
    monkeypatch.setitem(W.KICK_UNDER_TESTS, 'on', True)
    c = app.test_client()
    d = c.post('/api/ice/suggest?power_kw=200').get_json()
    assert calls == [1] and d['catalog']['bundled'] and 'running' in d['catalog']
    # a fresh failed attempt is not repeated at once
    IC._write_state({'checked_at': datetime.now().isoformat(timespec='seconds'),
                     'last_result': 'failed'}, str(empty))
    c.post('/api/ice/suggest?power_kw=200')
    assert calls == [1]
    # switched off → never
    IC._write_state({}, str(empty))
    monkeypatch.setenv('EV_ICE_CATALOG', 'off')
    c.post('/api/ice/suggest?power_kw=200')
    assert calls == [1]


def test_the_picker_knows_the_loading_line():
    js = open(os.path.join(ROOT, 'static', 'js', 'ice_pick.js'), encoding='utf-8').read()
    assert 'T.loading' in js and 'cat.running' in js and "cat.source_id === 'fallback'" in js
    tpl = open(os.path.join(ROOT, 'templates', '_ice_pick.html'), encoding='utf-8').read()
    for k in ('ice.loading', 'ice.source_fallback', 'ice.reason_body'):
        assert k in tpl, k


def test_search_and_status_routes(app):
    c = app.test_client()
    res = c.get('/api/ice/search?q=sportkombi').get_json()['results']
    assert {r['model'] for r in res} == {'Sportkombi GT', 'Sportkombi Basis'}
    st = c.get('/api/ice/catalog').get_json()
    assert st['available'] and st['license'] == 'CC BY 4.0' and st['auto'] is True
    assert c.post('/api/ice/catalog/auto', json={'on': False}).get_json()['auto'] is False


def test_settings_and_wizard_carry_the_picker(app):
    html = app.test_client().get('/settings').get_data(as_text=True)
    for marker in ('id="iceCatalog"', 'id="vf_ice"', 'id="cw_ice"', 'js/ice_pick.js',
                   'name="power_kw"', 'id="vf_fossil_ref_label"'):
        assert marker in html, marker


def test_every_language_has_every_key():
    keys = None
    for lang in LANGS:
        with open(os.path.join(ROOT, 'translations', lang + '.json'), encoding='utf-8') as fh:
            d = json.load(fh)
        ice = {k for k in d if k.startswith('ice.')}
        assert ice, lang
        keys = ice if keys is None else keys
        assert ice == keys, lang
        assert all(d[k].strip() for k in ice), lang


# ── automatic choice, offline table, "change" on the CO2 card ─────────
def _vehicle(vid=None):
    from models.database import db, Vehicle
    db.session.expire_all()
    return db.session.get(Vehicle, vid) if vid else Vehicle.query.order_by(Vehicle.id.asc()).first()


def test_auto_pick_takes_the_best_match_for_a_car_on_the_eu_mean(app, monkeypatch):
    from services import ice_web as W
    from services.vehicle_figures import fossil_g_per_km
    v = _car()
    before = fossil_g_per_km(v)
    assert before == 164.0 and not v.fossil_ref_source
    monkeypatch.setenv('EV_ICE_AUTO', 'on')
    assert W.auto_pick_all() == 1
    v = _vehicle(v.id)
    best = W.suggestions_for(v)[1][0]
    assert v.fossil_ref_source == 'auto' and v.fossil_ref_label == best['label']
    assert v.fossil_co2_per_km == best['co2_g_km'] != 164
    want, g = best['label'], best['co2_g_km']
    # retroactive: every figure reads the car's value, nothing is stored per charge
    from services import stats_service
    assert fossil_g_per_km(v) == g and stats_service._fossil_g_of(v.id) == g
    # nothing to do the second time
    assert W.auto_pick_all() == 0
    # the dashboard names it, says "automatically" and offers "change"
    html = _client(app).get('/').get_data(as_text=True)
    assert ('%s, %d\u00a0g/km (WLTP, automatisch gewählt)' % (want, g) in html
            or '%s, %d\u00a0g/km (WLTP, chosen automatically)' % (want, g) in html)
    assert 'class="btn btn-link btn-sm p-0 px-2 ice-change-btn"' in html and 'id="iceChangeModal"' in html
    assert 'id="iceHint"' not in html


def test_auto_pick_runs_when_a_car_is_saved_and_not_when_a_page_is_read(app, monkeypatch):
    monkeypatch.setenv('EV_ICE_AUTO', 'on')
    v = _car(power_kw=None, brand='', model='')        # connected, but not known yet
    c = _client(app)
    c.get('/')
    assert not _vehicle(v.id).fossil_ref_source
    from models.database import db
    v = _vehicle(v.id)
    v.power_kw, v.brand, v.model = 358.0, 'Strom', 'Kreuzer'
    db.session.commit()
    c.get('/')
    assert not _vehicle(v.id).fossil_ref_source
    c.post('/vehicles/save', data={'vehicle_id': v.id, 'name': v.name, 'brand': 'Strom',
                                   'model': 'Kreuzer', 'power_kw': '358'})
    assert _vehicle(v.id).fossil_ref_source == 'auto'


@pytest.mark.parametrize('prep', ['manual', 'catalog', 'no_thanks', 'reset'])
def test_auto_pick_leaves_a_decision_alone(app, monkeypatch, prep):
    from models.database import db
    from services import ice_web as W
    monkeypatch.setenv('EV_ICE_AUTO', 'on')
    kw = {'manual': dict(fossil_co2_per_km=190.0, fossil_ref_source='manual'),
          'catalog': dict(fossil_co2_per_km=300.0, fossil_ref_label='Eigene Wahl', fossil_ref_source='catalog')}.get(prep, {})
    v = _car(**kw)
    c = app.test_client()
    if prep == 'no_thanks':
        assert c.post('/api/ice/hint', json={'vehicle_id': v.id}).get_json()['ok']
    if prep == 'reset':
        assert c.post('/api/ice/reset', json={'vehicle_id': v.id}).get_json()['ok']
    assert W.auto_pick_all() == 0
    v2 = _vehicle(v.id)
    assert v2.fossil_ref_source == kw.get('fossil_ref_source')
    assert v2.fossil_co2_per_km in (kw.get('fossil_co2_per_km'), 164.0, None) and (
        kw.get('fossil_co2_per_km') is None or v2.fossil_co2_per_km == kw['fossil_co2_per_km'])


def test_auto_pick_chooses_for_an_archived_car_too(app, monkeypatch):
    """Its old charges are part of the CO2 saving; the comparison car applies
    to the whole curve, back in time."""
    from services import ice_web as W
    monkeypatch.setenv('EV_ICE_AUTO', 'on')
    v = _car(is_archived=True)
    assert W.auto_pick_all() == 1
    v2 = _vehicle(v.id)
    assert v2.fossil_ref_source == 'auto' and v2.fossil_ref_label


def test_reset_goes_back_to_the_eu_mean_and_stays(app, monkeypatch):
    from services import ice_web as W
    monkeypatch.setenv('EV_ICE_AUTO', 'on')
    v = _car()
    W.auto_pick_all()
    assert _vehicle(v.id).fossil_ref_source == 'auto'
    c = app.test_client()
    assert c.post('/api/ice/reset', json={'vehicle_id': v.id}).get_json()['ok']
    v2 = _vehicle(v.id)
    assert not v2.fossil_co2_per_km and not v2.fossil_ref_source
    from services.vehicle_figures import fossil_g_per_km
    assert fossil_g_per_km(v2) == 164.0
    assert W.auto_pick_all() == 0 and not _vehicle(v.id).fossil_ref_source


def test_auto_pick_needs_a_safe_match(app, monkeypatch):
    from services import ice_web as W
    monkeypatch.setenv('EV_ICE_AUTO', 'on')
    v = _car(power_kw=5000.0, brand='', model='')      # nothing in the table is near
    assert W.auto_pick_all() == 0
    v = _car(power_kw=None, brand='', model='')        # power unknown
    assert W.auto_pick_all() == 0 and not _vehicle(v.id).fossil_ref_source


def test_a_form_save_keeps_the_auto_mark(app, monkeypatch):
    from services import ice_web as W
    monkeypatch.setenv('EV_ICE_AUTO', 'on')
    v = _car()
    W.auto_pick_all()
    c = app.test_client()
    c.post('/vehicles/save', data={'ajax': '1', 'vehicle_id': str(v.id), 'name': 'Testwagen',
                                   'fossil_co2_per_km': '260', 'fossil_ref_present': '1',
                                   'fossil_ref_source': 'auto',
                                   'fossil_ref_label': 'Gleichwert Sportkombi GT'})
    v2 = _vehicle(v.id)
    assert v2.fossil_ref_source == 'auto' and v2.fossil_ref_label == 'Gleichwert Sportkombi GT'


def test_the_shipped_table_works_without_any_download(tmp_path, monkeypatch):
    from services import ice_catalog as IC
    empty = tmp_path / 'leer'
    empty.mkdir()
    monkeypatch.setattr(IC, '_data_dir', lambda: str(empty))
    assert IC.load_local() is None
    rows = IC.rows()
    assert len(rows) >= IC.FALLBACK_MIN_ROWS
    st = IC.status()
    assert st['available'] and st['bundled'] and st['source_id'] == 'fallback'
    assert IC.search('golf') or IC.search('clio') or IC.search('208')
    # a downloaded table takes over
    IC.write_table(_cat(), {'tables': ['x'], 'years': [2024], 'built_at': '2026-12-12T10:00:00',
                            'makes': 3}, str(empty))
    assert not IC.status()['bundled'] and any(r['make'] == 'Gleichwert' for r in IC.rows())


def test_kick_still_fetches_when_only_the_shipped_table_is_there(app, monkeypatch, tmp_path):
    from services import ice_web as W, ice_catalog as IC
    empty = tmp_path / 'leer'
    empty.mkdir()
    monkeypatch.setattr(IC, '_data_dir', lambda: str(empty))
    calls = []
    monkeypatch.setattr(W, 'run_update_async', lambda a: calls.append(1) or True)
    monkeypatch.setitem(W.KICK_UNDER_TESTS, 'on', True)
    d = app.test_client().post('/api/ice/suggest?power_kw=100').get_json()
    assert calls == [1] and d['catalog']['available']      # offline suggestions + a fetch started


def test_migration_old_db_eu_mean_becomes_auto_old_choice_stays(fresh_app_modules, monkeypatch):
    """An existing install: one car on the EU mean, one with its own choice."""
    d = tempfile.mkdtemp(prefix='evct-ice-mig-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'ice-test')
    monkeypatch.delenv('EV_ICE_CATALOG', raising=False)
    monkeypatch.setenv('EV_ICE_AUTO', 'off')
    from app import create_app
    a = create_app()
    with a.app_context():
        from models.database import db, Vehicle
        from services import ice_catalog as IC, ice_web as W
        IC.write_table(_cat() + [{'make': 'Fuell', 'model': 'Typ %d' % i, 'fuel': 'diesel',
                                  'kw': 60 + i, 'kg': 1200, 'wb': 2550, 'co2': 120, 'n': 30,
                                  'year': 2024} for i in range(400)],
                       {'tables': ['t'], 'years': [2024], 'built_at': '2026-12-12T10:00:00', 'makes': 25})
        v1 = Vehicle.query.order_by(Vehicle.id.asc()).first()
        v1.name, v1.brand, v1.model, v1.power_kw = 'Alt', 'Strom', 'Kreuzer', 358.0
        v2 = Vehicle(name='Eigen', brand='Strom', model='Kreuzer', power_kw=358.0,
                     fossil_co2_per_km=222.0, fossil_ref_source='manual')
        db.session.add(v2)
        db.session.commit()
        ids = (v1.id, v2.id)
        monkeypatch.setenv('EV_ICE_AUTO', 'on')
        W._auto_seen.clear()
        assert W.auto_pick_all() == 1                 # what the start of the app runs
        db.session.expire_all()
        assert db.session.get(Vehicle, ids[0]).fossil_ref_source == 'auto'
        o = db.session.get(Vehicle, ids[1])
        assert o.fossil_co2_per_km == 222 and o.fossil_ref_source == 'manual'


# ── the automatic choice without an entered power (#3058) ─────────────
def _fleet_catalogue():
    def car(mk, md, kw, kg, co2, body):
        return {'make': mk, 'model': md, 'fuel': 'petrol', 'kw': kw, 'kg': kg,
                'wb': None, 'co2': co2, 'n': 5000, 'year': 2024, 'body': body}
    return ([car('Kleinfix', 'Zwerg %d' % i, 58 + i, 1000 + 10 * i, 118 + i, 'car') for i in range(4)]
            + [car('Mittelwerk', 'Limousine %d' % i, 160 + 4 * i, 1500, 150 + i, 'car') for i in range(4)]
            + [car('Mittelwerk', 'Allrad-SUV %d' % i, 225 + 5 * i, 1900, 190 + i, 'suv') for i in range(4)]
            + [car('Fuell', 'Typ %d' % i, 300 + i, 1700, 220, 'car') for i in range(300)])


def test_auto_pick_without_entered_power_for_the_four_real_cars(fresh_app_modules, monkeypatch, caplog):
    """Cars exactly as four installs hold them: no power, no source; one with
    the seeded 164 g/km, one with the model name carrying drive and battery."""
    import logging
    d = tempfile.mkdtemp(prefix='evct-ice-fleet-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'ice-test')
    monkeypatch.delenv('EV_ICE_CATALOG', raising=False)
    monkeypatch.setenv('EV_ICE_AUTO', 'off')
    from app import create_app
    a = create_app()
    with a.app_context():
        from models.database import db, Vehicle
        from services import ice_catalog as IC, ice_web as W
        IC.write_table(_fleet_catalogue(), {'tables': ['t'], 'years': [2024],
                                            'built_at': '2026-12-12T10:00:00', 'makes': 4})
        first = Vehicle.query.order_by(Vehicle.id.asc()).first()
        first.name, first.brand, first.model, first.battery_kwh = 'Hyundai', None, 'IONIQ 6', 77.4
        first.power_kw = first.fossil_co2_per_km = None
        cars = {
            'ioniq6': first,
            'ioniq5': Vehicle(name='Hyundai Ioniq 5 AWD LR 72,6kWh MY21', brand='Hyundai',
                              model='Hyundai Ioniq 5 AWD LR 72,6kWh MY21', battery_kwh=72.6,
                              fossil_co2_per_km=164.0),
            'twingo': Vehicle(name='Twingo', brand='Renault', model='Twingo E-Tech',
                              battery_kwh=27.5),
        }
        for v in cars.values():
            db.session.add(v)
        db.session.commit()
        ids = {k: v.id for k, v in cars.items()}
        monkeypatch.setenv('EV_ICE_AUTO', 'on')
        W._auto_seen.clear()
        with caplog.at_level(logging.INFO, logger='services.ice_web'):
            assert W.auto_pick_all() == 3
        db.session.expire_all()
        got = {k: db.session.get(Vehicle, i) for k, i in ids.items()}
        for v in got.values():
            assert v.fossil_ref_source == 'auto' and v.fossil_ref_label
        assert got['twingo'].fossil_ref_label.startswith('Kleinfix')      # ~60 kW small car
        assert 160 <= 168 and got['ioniq6'].fossil_ref_label.startswith('Mittelwerk Limousine')
        assert got['ioniq5'].fossil_ref_label.startswith('Mittelwerk Allrad-SUV')   # 239 kW SUV
        assert got['ioniq5'].fossil_co2_per_km != 164
        # one log line per car: chosen X, because ...
        lines = [r.getMessage() for r in caplog.records if 'comparison car for vehicle' in r.getMessage()]
        assert len(lines) == 3 and all(' chosen ' in ln and ' because ' in ln for ln in lines)
        assert any('lowest of 2 versions (168/239 kW)' in ln for ln in lines)
        assert any('narrowed by the name (awd' in ln for ln in lines)
        assert any('built-in table' in ln for ln in lines)


def test_auto_pick_logs_why_there_is_no_match(app, monkeypatch, caplog):
    import logging
    from services import ice_web as W
    monkeypatch.setenv('EV_ICE_AUTO', 'on')
    _car(power_kw=None, brand='Nirgends', model='Unbekanntes Auto 9000')
    W._auto_seen.clear()
    with caplog.at_level(logging.INFO, logger='services.ice_web'):
        assert W.auto_pick_all() == 0
    assert any('no match, because the power of the car is unknown' in r.getMessage()
               for r in caplog.records)


def test_name_hints_and_whole_word_search():
    from services import ev_name_hints as NH, ice_suggest as S
    core, h = NH.parse_name('Hyundai', 'Hyundai Ioniq 5 AWD LR 72,6kWh MY21')
    assert core == 'ioniq 5' and h['drive'] == 'awd' and h['long'] and h['battery_kwh'] == 72.6
    assert NH.parse_name('XPENG', 'G6 2026 AWD Performance')[0] == 'g6'
    # "ioniq 5" must not return the "ioniq 6 (2025)" rows
    rows = S._spec_rows('Hyundai', 'Ioniq 5')
    assert rows and all('5' in r['model'] for r in rows)
    # built-in table: a car the spec table lacks
    p = S.ev_profile(None, brand='Renault', model='Twingo E-Tech')
    assert p['power_kw'] == 60.0 and p['source'] == 'builtin'
