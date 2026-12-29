# -*- coding: utf-8 -*-
"""Charging-station data (services/station_data): coarse tiles out, local search in.

No network: the one door (``station_data.net.fetch``) is replaced by a fake
that records every URL and request body and answers from file mock-ups in the
shape of the real sources (register CSV with the original columns, Overpass
JSON, OCM POIs). Operator names are made up.
"""
import gzip
import json
import math
import os
import random
import re
import sys
import tempfile
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

# A charge position with many decimals: none of its digits may leave the install.
LAT, LON = 48.137154, 11.575382
M_PER_DEG_LAT = 111_320.0


def _north(lat, metres):
    return lat + metres / M_PER_DEG_LAT


@pytest.fixture
def app(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-stations-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'stations-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


class FakeNet:
    """Records every request; answers by URL."""

    def __init__(self, answers):
        self.answers = answers          # list of (regex, bytes or callable)
        self.calls = []

    def __call__(self, url, *, data=None, headers=None, timeout=60.0, dest=None):
        self.calls.append({'url': url, 'data': data or b'', 'headers': dict(headers or {})})
        for pat, body in self.answers:
            if re.search(pat, url):
                body = body(url, data) if callable(body) else body
                if dest is not None:
                    with open(dest, 'wb') as fh:
                        fh.write(body)
                    return dest
                return body
        raise OSError('no route for ' + url)


@pytest.fixture
def net(app, monkeypatch):
    from services import station_data
    from services.station_data import net as _net
    fake = FakeNet([])
    monkeypatch.setattr(_net, 'fetch', fake)
    monkeypatch.setattr(station_data, 'RUN_INLINE', True)
    station_data._REG_TILES.clear()
    return fake


def _overpass(elements):
    return json.dumps({'version': 0.6, 'elements': elements}).encode()


def _de_csv(rows):
    """Bundesnetzagentur register CSV: preamble, two header rows, ``;``,
    decimal commas, UTF-8 with BOM — like the published file."""
    head = ('Ladeeinrichtungs-ID;Betreiber;Anzeigename (Karte);Status;Art der Ladeeinrichtung;'
            'Anzahl Ladepunkte;Nennleistung Ladeeinrichtung [kW];Inbetriebnahmedatum;Straße;'
            'Hausnummer;Adresszusatz;Postleitzahl;Ort;Kreis/kreisfreie Stadt;Bundesland;'
            'Breitengrad;Längengrad;Standortbezeichnung;Informationen zum Parkraum;Bezahlsysteme;'
            'Öffnungszeiten;Öffnungszeiten: Wochentage;Öffnungszeiten: Tageszeiten;'
            + ';'.join(f'Steckertypen{i};Nennleistung Stecker{i};EVSE-ID{i};Public Key{i}'
                       for i in range(1, 7)))
    n = head.count(';')
    pre = ['Ladesäulenregister Bundesnetzagentur' + ';' * n, ';' * n, 'Hinweis: ' + ';' * n,
           'Letzte Aktualisierung vom: 01.12.2026' + ';' * n, ';' * n,
           'Allgemeine Informationen' + ';' * 23 + '1. Ladepunkt' + ';' * (n - 23)]
    lines = []
    for i, (op, disp, lat, lon, kw, plug) in enumerate(rows):
        cells = [str(1000 + i), op, disp, 'In Betrieb',
                 'Schnellladeeinrichtung' if kw >= 50 else 'Normalladeeinrichtung', '2', f'{kw:g}',
                 '01.06.2024', 'Musterweg', str(i + 1), '', '12345', 'Musterstadt', 'Kreis',
                 'Land', f'{lat:.6f}'.replace('.', ','), f'{lon:.6f}'.replace('.', ','), '', '',
                 '"RFID-Karte;Onlinezahlungsverfahren"', '247', '', '', plug, f'{kw:g}', '', '']
        cells += [''] * (n + 1 - len(cells))
        lines.append(';'.join(cells))
    return ('\ufeff' + '\r\n'.join(pre + [head] + lines) + '\r\n').encode('utf-8')


DE_PAGE = (b'<html><a href="https://data.bundesnetzagentur.de/Bundesnetzagentur/DE/Fachthemen/'
           b'ElektrizitaetundGas/E-Mobilitaet/Ladesaeulenregister_BNetzA_2026-12-01.csv">CSV</a></html>')


# ── the grid ────────────────────────────────────────────────────────────
def test_tile_key_is_coarse_grid():
    from services.station_data.tiles import tile_key, tile_bbox, tiles_around
    rnd = random.Random(7)
    for _ in range(2000):
        lat, lon = rnd.uniform(-89.9, 89.9), rnd.uniform(-179.99, 179.99)
        key = tile_key(lat, lon)
        s_txt, w_txt = key.split(':')
        for part in (s_txt, w_txt):
            assert re.fullmatch(r'-?\d+\.\d{2}', part), key
            assert abs(float(part) / 0.25 - round(float(part) / 0.25)) < 1e-9, key
        s, w, n, e = tile_bbox(key)
        assert s <= lat < n and w <= lon < e
    assert tile_key(LAT, LON) == '48.00:11.50'
    # a point next to a tile edge also looks at the neighbour
    assert set(tiles_around(48.24999, 11.6, 70)) == {'48.00:11.50', '48.25:11.50'}


def test_adapters_have_licence_fields():
    from services import station_data
    keys = set()
    for a in station_data.ADAPTERS:
        for f in ('key', 'name', 'licence', 'licence_url', 'attribution', 'url'):
            assert getattr(a, f), (a.key, f)
        assert a.licence_url.startswith('https://') and a.url.startswith('https://')
        assert isinstance(a.needs_key, bool)
        keys.add(a.key)
    assert {'osm', 'ocm', 'register:de', 'register:fr', 'register:nl', 'register:gb',
            'register:us', 'register:no'} <= keys
    by = {a.key: a for a in station_data.ADAPTERS}
    # ready = open licence AND no key
    assert by['osm'].ready and not by['osm'].needs_key
    assert by['register:de'].ready and not by['register:de'].needs_key
    assert by['register:fr'].ready and not by['register:fr'].needs_key
    assert by['register:us'].needs_key and not by['register:us'].ready
    assert by['register:no'].needs_key and not by['register:no'].ready
    assert not by['register:gb'].ready and not by['register:nl'].ready
    assert by['ocm'].needs_key and by['ocm'].licence == 'CC BY-SA 4.0'


# ── parsers ─────────────────────────────────────────────────────────────
def test_osm_operator_network_brand_order_and_power():
    from services.station_data import osm
    pts = osm.parse(_overpass([
        {'type': 'node', 'lat': 1.0, 'lon': 2.0,
         'tags': {'amenity': 'charging_station', 'operator': 'Op One', 'network': 'Net One',
                  'brand': 'Brand One', 'socket:type2:output': '22 kW'}},
        {'type': 'node', 'lat': 1.1, 'lon': 2.0,
         'tags': {'amenity': 'charging_station', 'network': 'Net Two', 'brand': 'Brand Two',
                  'socket:type2_combo': '2', 'socket:type2_combo:output': '150 kW'}},
        {'type': 'way', 'center': {'lat': 1.2, 'lon': 2.0},
         'tags': {'amenity': 'charging_station', 'brand': 'Brand Three', 'capacity': '4'}},
        {'type': 'node', 'lat': 1.3, 'lon': 2.0,
         'tags': {'amenity': 'charging_station', 'operator': 'unknown'}},
    ]))
    assert [p['operator'] for p in pts] == ['Op One', 'Net Two', 'Brand Three', None]
    assert pts[0]['kind'] == 'AC' and pts[0]['power_kw'] == 22
    assert pts[1]['kind'] == 'DC' and pts[1]['power_kw'] == 150
    assert pts[2]['kind'] is None and pts[2]['capacity'] == 4


def test_power_and_kind():
    from services.station_data.base import kind_from, parse_power
    assert parse_power('22 kW') == 22 and parse_power('11000 W') == 11
    assert parse_power('50;150 kW') == 150 and parse_power('3,7') == 3.7
    assert parse_power('22000') == 22 and parse_power(None) is None and parse_power('x') is None
    assert kind_from(50) == 'DC' and kind_from(49.9) == 'AC' and kind_from(None) is None
    assert kind_from(24, dc_plug=True) == 'DC'


def test_fr_irve_rows_fold_into_stations(tmp_path):
    from services.station_data import registers
    import csv
    p = tmp_path / 'irve.csv'
    cols = ['nom_amenageur', 'nom_operateur', 'nom_enseigne', 'id_station_itinerance',
            'nom_station', 'coordonneesXY', 'puissance_nominale', 'prise_type_2',
            'prise_type_combo_ccs', 'prise_type_chademo', 'consolidated_longitude',
            'consolidated_latitude']
    with open(p, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        w.writerow(['Owner A', 'Opérateur A', 'Site A', 'FRXXXE1', 'Gare', '[2.35, 48.85]',
                    '22', 'true', 'false', 'false', '2.35', '48.85'])
        w.writerow(['Owner A', 'Opérateur A', 'Site A', 'FRXXXE9', 'Gare', '[2.35, 48.85]',
                    '150', 'false', 'true', 'false', '2.35', '48.85'])
        w.writerow(['Owner B', '', 'Enseigne B', 'FRXXXE2', 'Parking', '[2.36, 48.86]',
                    '7400', 'true', 'false', 'false', '', ''])
    pts = sorted(registers.parse_fr(str(p)), key=lambda x: x['lat'])
    assert len(pts) == 2
    assert pts[0]['operator'] == 'Opérateur A' and pts[0]['kind'] == 'DC'
    assert pts[0]['power_kw'] == 150 and pts[0]['capacity'] == 2
    assert pts[1]['operator'] == 'Enseigne B' and pts[1]['lat'] == 48.86
    assert pts[1]['power_kw'] == 7.4 and pts[1]['kind'] == 'AC'


# ── lookups ─────────────────────────────────────────────────────────────
def _all_sent(fake):
    return ' '.join(c['url'] + ' ' + c['data'].decode('utf-8', 'replace')
                    + ' ' + json.dumps(c['headers']) for c in fake.calls)


def _assert_no_position(fake, lat=LAT, lon=LON):
    sent = _all_sent(fake)
    from urllib.parse import unquote_plus
    sent = unquote_plus(sent)
    for v in (lat, lon):
        for digits in (3, 4, 5, 6):
            assert f'{v:.{digits}f}' not in sent, (v, digits)
        assert str(v) not in sent
    # every coordinate-like number sent sits on the 0.25° grid
    for num in re.findall(r'-?\d{1,3}\.\d+', sent):
        x = float(num)
        assert abs(x / 0.25 - round(x / 0.25)) < 1e-9, num


def test_register_de_finds_operator_18m_away_and_sends_no_position(app, net):
    from services import station_data
    from services.station_data import tiles
    st_lat = _north(LAT, 18)
    net.answers += [
        (r'bundesnetzagentur\.de/DE/', DE_PAGE),
        (r'Ladesaeulenregister_BNetzA', _de_csv([
            ('Alpha Laden GmbH', 'Alpha', st_lat, LON, 150, 'DC Kupplung Combo, CCS'),
            ('Alpha Laden GmbH', 'Alpha', st_lat, LON, 150, 'DC Kupplung Combo, CCS'),
            ('Beta Strom AG', 'Beta', _north(LAT, 400), LON, 22, 'AC Typ 2 Steckdose'),
        ])),
        (r'overpass', _overpass([])),
    ]
    hit = station_data.lookup(LAT, LON, 'DC', fetch='sync')
    assert hit and hit['operator'] == 'Alpha' and hit['source'] == 'register:de'
    assert 17 <= hit['distance_m'] <= 19 and hit['station_kind'] == 'DC'
    assert hit['confidence'] == 'sure' and hit['power_kw'] == 150
    # 400 m away is no match
    assert station_data.lookup(_north(LAT, 400) + 0.01, LON, fetch='never') is None
    _assert_no_position(net)
    # the compact country file lies in the data folder; the download is gone
    from config import DATA_DIR
    folder = os.path.join(DATA_DIR, 'station_data')
    assert os.path.exists(os.path.join(folder, 'register-de.jsonl.gz'))
    assert not os.path.exists(os.path.join(folder, 'register-de.download'))
    with gzip.open(os.path.join(folder, 'register-de.jsonl.gz'), 'rt', encoding='utf-8') as fh:
        assert len(fh.readlines()) == 2          # two devices at one spot fold into one
    # downloaded once: a second lookup does not fetch the file again
    n = len(net.calls)
    station_data.lookup(LAT, LON, 'DC', fetch='sync')
    assert len([c for c in net.calls[n:] if 'Ladesaeulenregister' in c['url']]) == 0


def test_register_only_downloaded_for_a_charge_in_the_country(app, net):
    from services import station_data
    net.answers += [(r'overpass', _overpass([]))]
    station_data.lookup(40.4168, -3.7038, fetch='sync')         # outside DE and FR
    assert not any('bundesnetzagentur' in c['url'] or 'data.gouv' in c['url'] for c in net.calls)
    assert any('overpass' in c['url'] for c in net.calls)


def test_osm_tile_fetched_once_kept_and_no_position_sent(app, net, monkeypatch):
    from services import station_data
    from models.database import StationCache
    calls = []

    def answer(url, data):
        calls.append(data)
        return _overpass([
            {'type': 'node', 'lat': _north(LAT, 30), 'lon': LON,
             'tags': {'amenity': 'charging_station', 'network': 'Gamma Net', 'brand': 'Gamma',
                      'socket:type2:output': '11 kW'}},
        ])
    net.answers += [(r'overpass', answer), (r'bundesnetzagentur|data\.gouv', b'')]
    monkeypatch.setattr(station_data, 'ADAPTERS', tuple(a for a in station_data.ADAPTERS
                                                        if not a.key.startswith('register:')))
    hit = station_data.lookup(LAT, LON, 'AC', fetch='sync')
    assert hit['operator'] == 'Gamma Net' and hit['source'] == 'osm'
    assert hit['station_kind'] == 'AC' and 29 <= hit['distance_m'] <= 31
    row = StationCache.query.filter_by(source='osm', tile_key='48.00:11.50').one()
    assert row.status == 'ok' and row.count == 1
    q = calls[0].decode()
    assert '48.00' in q and '11.50' in q and '48.25' in q and '11.75' in q
    _assert_no_position(net)
    # kept: the next lookup does not ask again; after 90 days it does
    n = len(calls)
    station_data.lookup(LAT, LON, 'AC', fetch='sync')
    assert len(calls) == n
    row.fetched_at = datetime.now() - timedelta(days=91)
    from models.database import db
    db.session.commit()
    station_data.lookup(LAT, LON, 'AC', fetch='sync')
    assert len(calls) == n + 1


def test_ocm_only_with_key_and_by_tile(app, net, monkeypatch):
    from services import station_data
    from models.database import AppConfig
    monkeypatch.setattr(station_data, 'ADAPTERS', tuple(a for a in station_data.ADAPTERS if a.key == 'ocm'))
    poi = [{'AddressInfo': {'Title': 'Delta Hub', 'Latitude': _north(LAT, 10), 'Longitude': LON},
            'OperatorInfo': {'Title': 'Delta'}, 'Connections': [{'PowerKW': 300, 'CurrentTypeID': 30}]}]
    net.answers += [(r'openchargemap', json.dumps(poi).encode())]
    assert station_data.lookup(LAT, LON, fetch='sync') is None     # no key: off
    assert net.calls == []
    key = 'k' * 12
    AppConfig.set('ocm_api_key', key)
    hit = station_data.lookup(LAT, LON, fetch='sync')
    assert hit['operator'] == 'Delta' and hit['station_kind'] == 'DC' and hit['source'] == 'ocm'
    assert 'boundingbox' in net.calls[0]['url'] and key not in net.calls[0]['url']
    net.calls[0]['headers'].pop('X-API-Key')
    _assert_no_position(net)
    assert any(s['key'] == 'ocm' for s in station_data.attribution())


def test_switch_off_means_stage_one_only(app, net):
    from services import station_data, operator_detect
    from models.database import AppConfig
    net.answers += [(r'.', _overpass([]))]
    AppConfig.set('station_data_enabled', 'false')
    assert station_data.lookup(LAT, LON, fetch='sync') is None
    assert operator_detect.detect(LAT, LON, None, 'DC', fetch='sync')['operator'] is None
    assert net.calls == []


def test_without_network_lookup_falls_back_quietly(app, monkeypatch):
    """Under pytest the real door refuses: nothing is fetched, nothing fails."""
    from services import station_data, operator_detect
    station_data._REG_TILES.clear()
    assert station_data.lookup(LAT, LON, fetch='sync') is None
    assert station_data.lookup(LAT, LON) is None
    assert operator_detect.detect(LAT, LON, None, 'AC')['operator'] is None


def test_async_lookup_never_writes_into_the_callers_session(app, net, monkeypatch):
    """charge_place runs inside a heal with an open session: the lookup must
    neither commit it nor write. The fetch waits for the background worker."""
    from services import station_data
    from models.database import Charge, Vehicle, db
    monkeypatch.setattr(station_data, 'RUN_INLINE', False)
    started = []
    monkeypatch.setattr(station_data, '_new_worker',
                        lambda: type('T', (), {'start': lambda self: started.append(1),
                                               'is_alive': lambda self: False})())
    station_data._QUEUE.clear()
    station_data._JOBS.clear()
    v = Vehicle.query.first()
    c = Charge(vehicle_id=v.id, date=date(2026, 12, 1), kwh_loaded=5.0, charge_type='AC')
    db.session.add(c)
    assert station_data.lookup(LAT, LON, 'AC') is None
    assert started, 'missing data is fetched by the background worker'
    db.session.rollback()
    assert Charge.query.count() == 0
    station_data._QUEUE.clear()
    station_data._JOBS.clear()


def test_detect_prefers_sure_station_over_guessed_history(app, net, monkeypatch):
    from services import station_data, operator_detect
    from models.database import Charge, Vehicle, db
    monkeypatch.setattr(station_data, 'ADAPTERS', tuple(a for a in station_data.ADAPTERS if a.key == 'osm'))
    vid = Vehicle.query.first().id
    for op in ('Old One', 'Old Two'):
        db.session.add(Charge(vehicle_id=vid, date=date(2026, 11, 1), kwh_loaded=9.0,
                              charge_type='DC', operator=op, location_lat=_north(LAT, 5),
                              location_lon=LON))
    db.session.commit()
    assert operator_detect.detect(LAT, LON, None, 'DC', fetch='never')['confidence'] == 'guess'
    net.answers += [(r'overpass', _overpass([
        {'type': 'node', 'lat': _north(LAT, 12), 'lon': LON,
         'tags': {'amenity': 'charging_station', 'operator': 'Epsilon',
                  'socket:type2_combo:output': '300 kW'}}]))]
    r = operator_detect.detect(LAT, LON, None, 'DC', fetch='sync')
    assert r['operator'] == 'Epsilon' and r['source'] == 'osm' and r['confidence'] == 'sure'
    assert r['station_kind'] == 'DC'


def test_two_operators_within_50m_is_a_guess(app, net, monkeypatch):
    from services import station_data
    monkeypatch.setattr(station_data, 'ADAPTERS', tuple(a for a in station_data.ADAPTERS if a.key == 'osm'))
    net.answers += [(r'overpass', _overpass([
        {'type': 'node', 'lat': _north(LAT, 40), 'lon': LON, 'tags': {'operator': 'Zeta'}},
        {'type': 'node', 'lat': _north(LAT, 46), 'lon': LON, 'tags': {'operator': 'Eta'}},
    ]))]
    hit = station_data.lookup(LAT, LON, fetch='sync')
    assert hit['operator'] == 'Zeta' and hit['confidence'] == 'guess'


def test_operator_route_and_settings_switch(app, net, monkeypatch):
    from services import station_data
    from models.database import AppConfig
    monkeypatch.setattr(station_data, 'ADAPTERS', tuple(a for a in station_data.ADAPTERS if a.key == 'osm'))
    net.answers += [(r'overpass', _overpass([
        {'type': 'node', 'lat': _north(LAT, 8), 'lon': LON,
         'tags': {'operator': 'Theta', 'socket:type2:output': '22 kW'}}]))]
    client = app.test_client()
    d = client.post(f'/api/locations/operator?lat={LAT}&lon={LON}').get_json()
    assert d['operator'] == 'Theta' and d['source'] == 'osm' and d['station_kind'] == 'AC'
    _assert_no_position(net)
    html = client.get('/settings').get_data(as_text=True)
    assert 'id="stationData"' in html and 'data-station-sources' in html
    assert 'OpenStreetMap' in html and 'ODbL 1.0' in html
    client.post('/settings', data={'action': 'save_station_data', 'station_data': '0'})
    assert AppConfig.get('station_data_enabled') == 'false'
    html = client.get('/settings').get_data(as_text=True)
    assert 'data-station-sources' not in html
    client.post('/settings', data={'action': 'save_station_data', 'station_data': ['0', '1']})
    assert AppConfig.get('station_data_enabled') == 'true'


def test_third_party_notices_name_the_data_licences():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    text = ' '.join(open(os.path.join(root, 'THIRD-PARTY-NOTICES.md'), encoding='utf-8').read().split())
    gen = ' '.join(open(os.path.join(root, 'scripts', 'drittlizenzen.py'), encoding='utf-8').read().split())
    for needle in ('## Charging-station data', 'Open Database License 1.0',
                   'Creative Commons Attribution 4.0', 'Licence Ouverte 2.0',
                   'Attribution-ShareAlike 4.0', 'Bundesnetzagentur'):
        assert needle in text and needle in gen, needle
