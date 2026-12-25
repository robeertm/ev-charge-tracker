# -*- coding: utf-8 -*-
"""Station-history adapters (S4): France, Spain, Italy and the Tankerkönig
live query. Every download is a small invented fixture built here - nothing
touches the network.

Run with:  python3 -m pytest tests/test_fuel_price_stations.py
"""
import io
import json
import os
import random
import sys
import tarfile
import zipfile
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services.fuel_price.sources import (base, es_miteco, fr_prix_carburants as fr,   # noqa: E402
                                         it_mimit, stations as st, tankerkoenig as tk,
                                         STATION_ADAPTERS, LIVE_ADAPTERS)

DAY = date(2026, 12, 20)
PARIS = (48.8566, 2.3522)


def _check(rows):
    assert base.validate(rows, min_rows=1) is None


# ── stations.py ───────────────────────────────────────────────────────
def test_geometry_and_cell():
    assert st.haversine_km(*PARIS, *PARIS) == 0
    assert 110 < st.haversine_km(0.5, 10, 1.5, 10) < 112
    assert st.cell_centre(48.8566, 2.3522) == (48.86, 2.35)
    assert st.coord('41,65', 27, 44) == 41.65 and st.coord('-0,88', -19, 5) == -0.88
    assert st.coord('0', -90, 90) is None and st.coord('x', -90, 90) is None and st.coord('99', 27, 44) is None


def test_points_from_charges_skips_unusable():
    cs = [SimpleNamespace(date=DAY, location_lat=48.8, location_lon=2.3),
          SimpleNamespace(date=datetime(2026, 12, 21, 8), location_lat='48.9', location_lon='2.4'),
          SimpleNamespace(date=DAY, location_lat=None, location_lon=None),
          SimpleNamespace(date=DAY, location_lat=0, location_lon=0),
          SimpleNamespace(date=None, location_lat=48, location_lon=2)]
    pts = st.points_from_charges(cs)
    assert [p.day for p in pts] == [DAY, date(2026, 12, 21)]
    assert st.points_from_charges(cs, keep=lambda c: False) == []


def test_condenser_median_radius_and_fallback():
    pt = st.Point(DAY, 48.8566, 2.3522)
    c = st.Condenser([pt])
    petrol = ('petrol', 'ron95')
    # 3 stations inside 5 km (median 1.8), one at ~10 km that must not count
    for lat, lon, price in ((48.857, 2.353, 1.7), (48.860, 2.350, 1.8), (48.855, 2.360, 2.1),
                            (48.93, 2.352, 1.1)):
        c.add_station(DAY, lat, lon, 'FR-75', {petrol: price})
    c.add_station(DAY + timedelta(days=1), 48.857, 2.353, 'FR-75', {petrol: 9.9})   # other day: ignored
    rows = c.rows('x', 'FR')
    area = [r for r in rows if r['level'] == 'area']
    assert len(area) == 1 and area[0]['price'] == 1.8 and area[0]['stations'] == 3
    assert (area[0]['lat'], area[0]['lon']) == (48.86, 2.35)        # cell centre, not the charge
    assert area[0]['station_key'] == 'c48.86,2.35' and area[0]['period_start'] == area[0]['period_end'] == '2026-12-20'
    reg = [r for r in rows if r['level'] == 'region']
    assert len(reg) == 1 and reg[0]['region'] == 'FR-75' and reg[0]['stations'] == 4
    _check(rows)

    far = st.Condenser([pt])
    far.add_station(DAY, 48.93, 2.352, 'FR-75', {petrol: 1.1})       # ~8 km: only the fallback ring
    far.add_station(DAY, 48.96, 2.352, 'FR-75', {petrol: 1.3})
    far.add_station(DAY, 49.30, 2.352, 'FR-75', {petrol: 5.0})       # beyond 15 km
    a = [r for r in far.rows('x', 'FR') if r['level'] == 'area'][0]
    assert a['price'] == 1.2 and a['stations'] == 2


def test_condenser_region_is_the_majority_not_the_nearest():
    pt = st.Point(DAY, 45.46, 9.19)
    c = st.Condenser([pt])
    f = ('diesel', 'standard')
    c.add_station(DAY, 45.4600, 9.1900, 'IT-MO', {f: 2.0})       # a bogus position in the register
    for i in range(4):
        c.add_station(DAY, 45.46 + i * 0.002, 9.19, 'IT-MI', {f: 1.9})
    assert c.region_of_point(0) == 'IT-MI'
    assert st.locate_regions([pt], [(45.46, 9.19, 'IT-MO')] + [(45.46 + i * 0.002, 9.19, 'IT-MI') for i in range(4)]) == {'IT-MI'}


def test_condenser_limits_region_medians_and_dedupes_cells():
    p1, p2 = st.Point(DAY, 48.8566, 2.3522), st.Point(DAY, 48.8570, 2.3524)   # same cell, same day
    c = st.Condenser([p1, p2], regions={'FR-75'})
    f = ('diesel', 'standard')
    c.add_station(DAY, 48.857, 2.353, 'FR-75', {f: 1.5})
    c.add_station(DAY, 45.0, 5.0, 'FR-38', {f: 1.4})                 # region not wanted
    rows = c.rows('x', 'FR')
    assert [r['level'] for r in rows].count('area') == 1
    assert [r['region'] for r in rows if r['level'] == 'region'] == ['FR-75']


def test_spool_deletes_everything_and_counts(tmp_path):
    with st.Spool(str(tmp_path)) as sp:
        p = sp.fetch(lambda url, **kw: b'x' * 1000, 'u')
        q = sp.fetch(lambda url, **kw: b'y' * 500, 'u')
        assert os.path.exists(p) and os.path.exists(q)
        sp.drop(p)
        assert not os.path.exists(p)
        assert sp.stats() == {'downloaded_bytes': 1500, 'peak_raw_bytes': 1500}
        d = sp.dir
    assert not os.path.exists(d) and os.listdir(tmp_path) == []


# ── France ────────────────────────────────────────────────────────────
def _pdv(i, lat, lon, cp, prices):
    px = ''.join('<prix nom="%s" id="1" maj="%s" valeur="%s"/>' % p for p in prices)
    return ('<pdv id="%s" latitude="%d" longitude="%d" cp="%s" pop="R"><adresse>x</adresse>'
            '<ville>V</ville>%s</pdv>' % (i, round(lat * 100000), round(lon * 100000), cp, px))


def _fr_xml(extra=''):
    body = (
        _pdv('1', 48.857, 2.353, '75001',
             [('Gazole', '2026-12-10T08:00:00', '1.800'), ('Gazole', '2026-12-18T08:00:00', '1.900'),
              ('Gazole', '2026-12-22T08:00:00', '1.950'), ('SP98', '2026-12-18 08:00:00', '2.100'),
              ('E85', '2026-12-18T08:00:00', '0.800')]) +
        _pdv('2', 48.860, 2.350, '75002', [('Gazole', '2026-12-19T08:00:00', '2.000'),
                                           ('E10', '2026-12-19T08:00:00', '1.850')]) +
        _pdv('3', 48.855, 2.360, '75003', [('Gazole', '2026-11-01T08:00:00', '1.000')]) +   # too old
        _pdv('4', 43.30, 5.37, '13001', [('Gazole', '2026-12-19T08:00:00', '1.700')]) +      # Marseille
        extra)
    return ('<?xml version="1.0" encoding="ISO-8859-1" standalone="yes"?><pdv_liste>%s</pdv_liste>'
            % body).encode('latin-1')


def _zip(name, data):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, data)
    return buf.getvalue()


def test_fr_department_and_coordinates():
    assert fr.department('75001') == '75' and fr.department('1000') == '01'
    assert fr.department('20000') == '2A' and fr.department('20200') == '2B'
    assert fr.department('97400') == '974' and fr.department('') == ''
    assert fr._degrees('4620100') == pytest.approx(46.201) and fr._degrees('46.5') == 46.5
    assert fr._degrees('') is None and fr._degrees('0') is None


def test_fr_prices_on_uses_last_change_not_older_than_two_weeks():
    ev = {'Gazole': [(date(2026, 12, 10), 1.8), (date(2026, 12, 18), 1.9), (date(2026, 12, 22), 1.95)]}
    got = fr.prices_on(ev, [date(2026, 12, 9), date(2026, 12, 20), date(2026, 12, 23), date(2027, 1, 20)])
    assert date(2026, 12, 9) not in got                       # before the first change
    assert got[date(2026, 12, 20)][('diesel', 'standard')] == 1.9
    assert got[date(2026, 12, 23)][('diesel', 'standard')] == 1.95
    assert date(2027, 1, 20) not in got                       # 29 days stale


def test_fr_plan_files_daily_for_recent_yearly_for_old():
    plan = fr.plan_files({date(2026, 12, 20), date(2026, 3, 1), date(2025, 7, 1), date(2026, 12, 25)},
                         today=date(2026, 12, 25))
    assert plan['https://donnees.roulez-eco.fr/opendata/jour/20261220'] == {date(2026, 12, 20)}
    assert plan['https://donnees.roulez-eco.fr/opendata/annee/2026'] == {date(2026, 3, 1)}
    assert plan['https://donnees.roulez-eco.fr/opendata/annee/2025'] == {date(2025, 7, 1)}


def test_fr_fetch_end_to_end_and_no_leftovers(tmp_path):
    asked = []
    xml = _zip('PrixCarburants_quotidien_20261220.xml', _fr_xml())

    def get(url, **kw):
        asked.append(url)
        return xml
    rep = {}
    rows = fr.fetch(['FR'], get, points=[st.Point(DAY, *PARIS)], report=rep,
                    spool_dir=str(tmp_path), today=date(2026, 12, 25))
    assert asked == [fr.LATEST_URL, 'https://donnees.roulez-eco.fr/opendata/jour/20261220']
    area = {(r['fuel'], r['grade']): r for r in rows if r['level'] == 'area'}
    # diesel: station 1 = 1.90 (change of 18 Dec), station 2 = 2.00; station 3 too old (stale)
    assert area[('diesel', 'standard')]['price'] == 1.95 and area[('diesel', 'standard')]['stations'] == 2
    assert area[('petrol', 'ron98')]['price'] == 2.1 and area[('petrol', 'e10')]['price'] == 1.85
    assert ('lpg', 'standard') not in area
    region = [r for r in rows if r['level'] == 'region']
    assert {r['region'] for r in region} == {'FR-75'}             # Marseille is not around the charge
    assert all(r['source'] == 'fr_prix_carburants' and r['country'] == 'FR' and r['currency'] == 'EUR'
               for r in rows)
    assert rep['days_done'] == [DAY] and rep['days_missing'] == [] and rep['downloaded_bytes'] > 0
    assert os.listdir(tmp_path) == []                              # raw files gone
    _check(rows)


def test_fr_other_country_or_no_points_asks_nothing():
    def boom(url, **kw):
        raise AssertionError('network')
    assert fr.fetch(['DE'], boom, points=[st.Point(DAY, *PARIS)]) == []
    assert fr.fetch(['FR'], boom, points=[]) == []
    assert fr.fetch(None, boom, points=[st.Point(date(2026, 12, 30), *PARIS)], today=date(2026, 12, 25)) == []


def test_fr_failed_download_is_a_source_error():
    def get(url, **kw):
        raise OSError('offline')
    with pytest.raises(base.SourceError):
        fr.fetch(['FR'], get, points=[st.Point(DAY, *PARIS)], today=date(2026, 12, 25))


def test_fr_refuses_entity_declarations(tmp_path):
    bad = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><pdv_liste/>'
    p = tmp_path / 'bad.zip'
    p.write_bytes(_zip('x.xml', bad))
    with pytest.raises(base.SourceError):
        fr.read_file(str(p), st.Condenser([st.Point(DAY, *PARIS)]), {DAY}, lambda *a: True)


# ── Italy ─────────────────────────────────────────────────────────────
REGISTER = ('Estrazione del 2026-12-20\n'
            'idImpianto|Gestore|Bandiera|Tipo Impianto|Nome Impianto|Indirizzo|Comune|Provincia|Latitudine|Longitudine\n'
            '1|G|B|Stradale|A|Via 1|MILANO|MI|45.4642|9.1900\n'
            '2|G|B|Stradale|B|Via 2|MILANO|MI|45.4700|9.1950\n'
            '3|G|B|Stradale|C|Via 3|MILANO|MI|45.4600|9.1800\n'
            '4|G|B|Stradale|D|Via 4|ROMA|RM|41.9000|12.5000\n'
            '5|G|B|Stradale|E|Via 5|X|MI|0|0\n')


def _it_prices(day, sep='|', mult=1.0):
    rows = [(1, 'Benzina', 1.80, 1), (1, 'Benzina', 1.95, 0), (1, 'Gasolio', 1.70, 1),
            (2, 'Benzina', 1.90, 1), (2, 'Gasolio', 1.80, 0), (3, 'Benzina', 2.00, 1),
            (3, 'Blue Super', 2.50, 1), (3, 'GPL', 0.75, 1), (4, 'Benzina', 2.20, 1),
            (9, 'Benzina', 0.10, 1)]
    head = sep.join(['idImpianto', 'descCarburante', 'prezzo', 'isSelf', 'dtComu'])
    body = '\n'.join(sep.join([str(i), f, ('%.3f' % (p * mult)), str(s), '19/12/2026 20:00:00'])
                     for i, f, p, s in rows)
    return 'Estrazione del %s\n%s\n%s\n' % (day.isoformat(), head, body)


def _tgz(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as t:
        for name, text in files.items():
            data = text.encode()
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def test_it_parses_both_separators_and_prefers_self_service():
    new = it_mimit.parse_prices(_it_prices(DAY))
    old = it_mimit.parse_prices(_it_prices(DAY, sep=';'))
    assert new == old
    assert new['1'][('petrol', 'ron95')] == 1.80            # self (1.80) wins over served (1.95)
    assert new['2'][('diesel', 'standard')] == 1.80         # only a served price: used
    assert ('petrol', 'ron98') not in new['3'] and new['3'][('lpg', 'standard')] == 0.75
    reg = it_mimit.parse_stations(REGISTER)
    assert set(reg) == {'1', '2', '3', '4'}                 # the 0/0 position is dropped
    assert reg['1'] == (45.4642, 9.19, 'IT-MI')
    with pytest.raises(base.SourceError):
        list(it_mimit._rows('nothing useful'))


def test_it_fetch_from_archive_and_todays_file():
    quarter = _tgz({'./2026_3_tr/': '', './2026_3_tr/prezzo_alle_8-20260924.csv': _it_prices(date(2026, 9, 24)),
                    './2026_3_tr/prezzo_alle_8-20260925.csv': _it_prices(date(2026, 9, 25), mult=9)})
    asked = []

    def get(url, **kw):
        asked.append(url)
        if url == it_mimit.STATIONS_URL:
            return REGISTER.encode()
        if url == it_mimit.QUARTER_URL % (2026, 2026, 3):
            return quarter
        if url == it_mimit.TODAY_URL:
            return _it_prices(date(2026, 12, 24)).encode()
        raise OSError('404 ' + url)
    pts = [st.Point(date(2026, 9, 24), 45.4642, 9.19), st.Point(date(2026, 12, 24), 45.4642, 9.19),
           st.Point(date(2026, 12, 10), 45.4642, 9.19)]
    rep = {}
    rows = it_mimit.fetch(['IT'], get, points=pts, report=rep, today=date(2026, 12, 25))
    by = {(r['period_start'], r['level'], r['fuel'], r['grade']): r for r in rows}
    a = by[('2026-09-24', 'area', 'petrol', 'ron95')]
    assert a['price'] == 1.9 and a['stations'] == 3 and a['region'] == 'IT-MI'    # median 1.80/1.90/2.00
    assert by[('2026-12-24', 'area', 'petrol', 'ron95')]['price'] == 1.9
    assert by[('2026-09-24', 'region', 'diesel', 'standard')]['price'] == pytest.approx(1.75)
    assert rep['days_done'] == [date(2026, 9, 24), date(2026, 12, 24)]
    assert rep['days_missing'] == [date(2026, 12, 10)]       # running quarter, not archived yet
    assert it_mimit.QUARTER_URL % (2026, 2026, 4) not in asked
    _check(rows)


def test_it_nothing_when_station_list_is_empty():
    def get(url, **kw):
        return b'Estrazione del 2026-12-20\nidImpianto|Provincia|Latitudine|Longitudine\n'
    with pytest.raises(base.SourceError):
        it_mimit.fetch(['IT'], get, points=[st.Point(DAY, 45.4, 9.1)], today=date(2026, 12, 25))


# ── Spain ─────────────────────────────────────────────────────────────
def _es_json(stations, ok='OK'):
    return json.dumps({'Fecha': '20/12/2026 0:00:00', 'ListaEESSPrecio': stations,
                       'ResultadoConsulta': ok}).encode()


def _es_station(lat, lon, prov, g95='1,459', diesel='1,399', **kw):
    d = {'Latitud': lat, 'Longitud (WGS84)': lon, 'IDProvincia': prov, 'Precio Gasolina 95 E5': g95,
         'Precio Gasoleo A': diesel, 'Precio Gasolina 98 E5': '', 'Precio Gases licuados del petróleo': ''}
    d.update(kw)
    return d


ZARAGOZA = (41.6488, -0.8891)


def test_es_parse_decimal_comma_and_bad_rows():
    data = _es_json([_es_station('41,650', '-0,890', '50'),
                     _es_station('', '', '50'),
                     _es_station('41,66', '-0,88', '50', g95='', diesel='abc')])
    got = es_miteco.parse(data)
    assert len(got) == 1 and got[0][2] == 'ES-Z'
    assert got[0][3] == {('petrol', 'ron95'): 1.459, ('diesel', 'standard'): 1.399}
    with pytest.raises(base.SourceError):
        es_miteco.parse(b'<html>nope</html>')
    with pytest.raises(base.SourceError):
        es_miteco.parse(_es_json([], ok='ERROR'))


def test_es_nearest_provinces_include_the_own_and_the_neighbours():
    n = es_miteco.nearest_provinces(*ZARAGOZA)
    assert n[0] == '50' and len(n) == 3 and len(set(n)) == 3
    assert es_miteco.nearest_provinces(28.1, -15.4)[0] == '35'
    assert len(es_miteco.PROVINCES) == 52


def test_es_fetch_per_province_with_whole_day_fallback(tmp_path):
    asked = []

    def get(url, **kw):
        asked.append(url)
        if url.endswith('/20-12-2026/50'):
            return _es_json([_es_station('41,650', '-0,890', '50', g95='1,500'),
                             _es_station('41,640', '-0,880', '50', g95='1,600'),
                             _es_station('41,645', '-0,885', '50', g95='1,700')])
        if '/FiltroProvincia/' in url:
            raise OSError('503')                          # the other provinces: not answered
        return _es_json([_es_station('41,60', '-0,90', '50', g95='1,000'),      # other province: filtered
                         _es_station('41,70', '-0,80', '22', g95='1,800')])     # whole day
    slept = []
    rep = {}
    rows = es_miteco.fetch(['ES'], get, points=[st.Point(date(2026, 12, 20), *ZARAGOZA)], report=rep,
                           spool_dir=str(tmp_path), today=date(2026, 12, 25), sleep=slept.append)
    a = [r for r in rows if r['level'] == 'area' and r['grade'] == 'ron95'][0]
    assert a['price'] == 1.6 and a['stations'] == 3 and a['region'] == 'ES-Z'   # 1.5, 1.6, 1.7
    whole = [u for u in asked if u == es_miteco.DAY_URL % '20-12-2026']
    assert len(whole) == 1                                                       # one whole-day file, not one per province
    assert os.listdir(tmp_path) == []
    assert slept and all(s == es_miteco.PAUSE_S for s in slept)
    assert rep['days_done'] == [date(2026, 12, 20)]
    _check(rows)


def test_es_all_requests_fail_is_a_source_error():
    def get(url, **kw):
        raise OSError('503')
    with pytest.raises(base.SourceError):
        es_miteco.fetch(['ES'], get, points=[st.Point(date(2026, 12, 20), *ZARAGOZA)],
                        today=date(2026, 12, 25), sleep=lambda s: None)


# ── Tankerkönig ───────────────────────────────────────────────────────
KEY = 'abcd1234-secret-key-xyz'
BERLIN = (52.5200, 13.4050)


def _tk_json(prices, ok=True):
    return json.dumps({'ok': ok, 'message': 'bad key' if not ok else None, 'status': 'ok',
                       'stations': [{'id': str(i), 'price': p, 'isOpen': p is not None and p > 0}
                                    for i, p in enumerate(prices)]}).encode()


@pytest.fixture
def tk_on(monkeypatch, tmp_path):
    vals = {'tankerkoenig_enabled': 'true', 'tankerkoenig_key': KEY}
    monkeypatch.setattr(tk, '_setting', lambda k, d='': vals.get(k, d))
    monkeypatch.delenv('EV_TANKERKOENIG', raising=False)
    return str(tmp_path), vals


def test_tk_is_off_by_default_and_needs_key_and_switch(monkeypatch):
    vals = {}
    monkeypatch.setattr(tk, '_setting', lambda k, d='': vals.get(k, d))
    assert tk.enabled() is False
    vals['tankerkoenig_enabled'] = 'true'
    assert tk.enabled() is False                                   # no key
    vals['tankerkoenig_key'] = KEY
    assert tk.enabled() is True
    monkeypatch.setenv('EV_TANKERKOENIG', 'off')
    assert tk.enabled() is False
    s = tk.status()
    assert KEY not in json.dumps(s) and s['key_set'] is True and s['enabled'] is False


def test_tk_url_rounds_position_and_uses_radius_and_type():
    url = tk.build_url(52.5231, 13.4119, 'e5', KEY)
    assert 'lat=52.50' in url and 'lng=13.40' in url and 'rad=10' in url and 'type=e5' in url
    assert tk.round_position(52.5231, 13.4119) == (52.5, 13.4)
    assert tk.round_position(52.5280, 13.4300) == (52.55, 13.45)


def test_tk_query_median_of_open_stations_and_live_row():
    asked = []

    def get(url, **kw):
        asked.append(url)
        return _tk_json([1.799, 1.859, None, 1.919, 0])
    row = tk.query(DAY, *BERLIN, 'petrol', 'ron95', get, key=KEY)
    assert row['price'] == 1.859 and row['stations'] == 3 and row['level'] == 'area'
    assert row['live'] is True and row['grade'] == 'ron95' and row['country'] == 'DE'
    assert (row['lat'], row['lon']) == (52.5, 13.4) and row['period_start'] == '2026-12-20'
    assert len(asked) == 1
    assert tk.query(DAY, *BERLIN, 'lpg', 'standard', get, key=KEY) is None      # not published
    assert len(asked) == 1
    _check([row])


def test_tk_error_never_contains_the_key():
    def get(url, **kw):
        raise OSError('connection to %s failed' % url)
    with pytest.raises(base.SourceError) as e:
        tk.query(DAY, *BERLIN, 'diesel', 'standard', get, key=KEY)
    assert KEY not in str(e.value)
    with pytest.raises(base.SourceError):
        tk.parse(_tk_json([1.8], ok=False), 'e5')


def test_tk_schedule_random_one_to_ten_minutes_once_per_charge(tk_on):
    d, _ = tk_on
    now = datetime(2026, 12, 25, 12, 0, 0)
    seen = set()
    for i in range(30):
        due = tk.schedule(i, date(2026, 12, 25), now, d, rng=random.Random(i))
        gap = (datetime.fromisoformat(due) - now).total_seconds()
        assert 60 <= gap <= 600
        seen.add(int(gap))
    assert len(seen) > 5
    assert tk.schedule(0, date(2026, 12, 25), now, d) is None                  # booked already
    assert tk.schedule(99, date(2026, 12, 20), now, d) is None                 # no history: too old
    assert tk.schedule(98, date(2026, 12, 26), now, d) is None                 # in the future


def test_tk_schedule_does_nothing_when_off(monkeypatch, tmp_path):
    monkeypatch.setattr(tk, '_setting', lambda k, d='': d)
    assert tk.schedule(1, date(2026, 12, 25), datetime(2026, 12, 25, 12), str(tmp_path)) is None
    assert tk.tick(lambda i: None, lambda *a: None, now=datetime(2026, 12, 25, 12), data_dir=str(tmp_path)) is None


def test_tk_tick_one_request_per_minute_no_retry(tk_on):
    d, _ = tk_on
    t0 = datetime(2026, 12, 25, 12, 0, 0)
    tk.schedule(1, date(2026, 12, 25), t0, d, rng=random.Random(1))
    tk.schedule(2, date(2026, 12, 25), t0, d, rng=random.Random(2))
    calls, stored = [], []

    def get(url, **kw):
        calls.append(url)
        return _tk_json([1.8, 1.9])

    def describe(cid):
        return {'day': date(2026, 12, 25), 'lat': BERLIN[0], 'lon': BERLIN[1], 'fuel': 'petrol', 'grade': 'ron95'}

    def sink(source, rows, meta, info):
        stored.append((source, rows, info))
    assert tk.tick(describe, sink, get, now=t0 + timedelta(seconds=30), data_dir=d) is None   # not due yet
    r1 = tk.tick(describe, sink, get, now=t0 + timedelta(minutes=11), data_dir=d)
    assert r1['status'] == 'done' and len(calls) == 1
    assert tk.tick(describe, sink, get, now=t0 + timedelta(minutes=11, seconds=20), data_dir=d) is None  # < 1 min
    r2 = tk.tick(describe, sink, get, now=t0 + timedelta(minutes=13), data_dir=d)
    assert r2['status'] == 'done' and len(calls) == 2
    assert tk.tick(describe, sink, get, now=t0 + timedelta(minutes=20), data_dir=d) is None   # nothing left
    assert len(stored) == 2 and stored[0][0] == 'tankerkoenig' and stored[0][2]['live'] is True
    assert KEY not in open(os.path.join(d, tk.STATE_NAME)).read()


def test_tk_tick_failure_is_not_retried_and_old_charge_is_skipped(tk_on):
    d, _ = tk_on
    t0 = datetime(2026, 12, 25, 12, 0, 0)
    tk.schedule(1, date(2026, 12, 25), t0, d, rng=random.Random(1))
    tk.schedule(2, date(2026, 12, 25), t0, d, rng=random.Random(2))
    calls = []

    def get(url, **kw):
        calls.append(url)
        raise OSError('boom ' + url)

    asked_for = []

    def describe(cid):
        asked_for.append(cid)
        day = date(2026, 12, 25) if len(asked_for) == 1 else date(2026, 12, 1)    # the 2nd job is an old charge
        return {'day': day, 'lat': 52.5, 'lon': 13.4, 'fuel': 'petrol', 'grade': 'ron95'}
    r = tk.tick(describe, lambda *a: pytest.fail('stored'), get, now=t0 + timedelta(minutes=11), data_dir=d)
    assert r['status'] == 'failed'
    r = tk.tick(describe, lambda *a: pytest.fail('stored'), get, now=t0 + timedelta(minutes=15), data_dir=d)
    assert r['status'] == 'skipped'
    assert tk.tick(describe, lambda *a: None, get, now=t0 + timedelta(hours=2), data_dir=d) is None
    assert len(calls) == 1
    state = open(os.path.join(d, tk.STATE_NAME)).read()
    assert KEY not in state


# ── registry ──────────────────────────────────────────────────────────
def test_registry_and_attribution():
    assert [m.SOURCE for m in STATION_ADAPTERS] == ['fr_prix_carburants', 'es_miteco', 'it_mimit']
    assert LIVE_ADAPTERS == (tk,)
    for m in STATION_ADAPTERS + LIVE_ADAPTERS:
        assert m.META['attribution'] and m.META['link'].startswith('https://') and m.META['license']
    assert fr.META['license'] == 'Licence Ouverte 2.0' and it_mimit.META['license'] == 'IODL 2.0'
    assert tk.META['license'] == 'CC BY 4.0'
    from services.fuel_price.sources import ADAPTERS
    assert not set(STATION_ADAPTERS) & set(ADAPTERS)          # not part of the weekly country loop
