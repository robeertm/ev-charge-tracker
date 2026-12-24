# -*- coding: utf-8 -*-
"""Country and region of a charge, worked out on this machine.

The border file is a small invented map (squares called "Land A" ...), the
coordinates are invented too; nothing here touches the network.

Run with:  python3 -m pytest tests/test_geo_region.py
"""
import json
import os
import sys
import types
from datetime import datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from flask import Flask                                              # noqa: E402

from models.database import db, AppConfig, GeocodeCache             # noqa: E402
from services import geo_region as G                                 # noqa: E402

LANGS = ('de', 'en', 'fr', 'es', 'it', 'nl')


def _sq(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]


def _feat(props, polys):
    if len(polys) == 1:
        geom = {'type': 'Polygon', 'coordinates': polys[0]}
    else:
        geom = {'type': 'MultiPolygon', 'coordinates': polys}
    return {'type': 'Feature', 'properties': props, 'geometry': geom}


def _adm1_text():
    """Real-looking places for the self-check, plus a country with a hole and
    a country with two parts (one of them an island)."""
    f = [
        _feat({'iso_a2': 'DE', 'iso_3166_2': 'DE-BE', 'name': 'Land-Berlin'}, [[_sq(13, 52, 14, 53)]]),
        _feat({'iso_a2': 'DE', 'iso_3166_2': 'DE-SN', 'name': 'Land-Sachsen'}, [[_sq(14, 50.5, 15, 51.5)]]),
        _feat({'iso_a2': '-99', 'adm0_a3': 'FRA', 'iso_3166_2': 'FR-75', 'name': 'Paris'},
              [[_sq(2, 48, 3, 49)]]),
        _feat({'iso_a2': 'US', 'iso_3166_2': '-99', 'postal': 'NY', 'name': 'New York'},
              [[_sq(-75, 40, -73, 41.5)]]),
        _feat({'iso_a2': 'AU', 'iso_3166_2': 'AU-NSW', 'name': 'NSW'}, [[_sq(150, -34.5, 152, -33)]]),
        # a ring with a hole (the hole belongs to the next feature)
        _feat({'iso_a2': 'XA', 'iso_3166_2': 'XA-O', 'name': 'Ring'},
              [[_sq(0, 0, 10, 10), _sq(4, 4, 6, 6)]]),
        _feat({'iso_a2': 'XB', 'iso_3166_2': 'XB-I', 'name': 'Inner'}, [[_sq(4, 4, 6, 6)]]),
        # two parts: mainland and a far island
        _feat({'iso_a2': 'XC', 'iso_3166_2': 'XC-M', 'name': 'Mainland'},
              [[_sq(20, 0, 22, 2)], [_sq(30, 30, 30.5, 30.5)]]),
    ]
    return json.dumps({'type': 'FeatureCollection', 'features': f})


def _adm0_text():
    f = [
        _feat({'ISO_A2': 'DE', 'ISO_A2_EH': 'DE', 'NAME': 'Germany'}, [[_sq(5, 47, 15, 55)]]),
        _feat({'ISO_A2': '-99', 'ISO_A2_EH': 'FR', 'NAME': 'France'}, [[_sq(-5, 41, 5, 51)]]),
        _feat({'ISO_A2': 'US', 'ISO_A2_EH': 'US', 'NAME': 'United States'}, [[_sq(-125, 25, -66, 49)]]),
        _feat({'ISO_A2': 'AU', 'ISO_A2_EH': 'AU', 'NAME': 'Australia'}, [[_sq(113, -44, 154, -10)]]),
        _feat({'ISO_A2': '-99', 'ISO_A2_EH': '-99', 'NAME': 'Nowhere'}, [[_sq(80, 80, 81, 81)]]),
    ]
    return json.dumps({'type': 'FeatureCollection', 'features': f})


@pytest.fixture(autouse=True)
def small_sizes(monkeypatch):
    """The checks are sized for the real file; the invented map is smaller."""
    monkeypatch.setattr(G, 'MIN_FEATURES', {'adm1': 5, 'adm0': 4})
    monkeypatch.setattr(G, 'MIN_COUNTRIES', {'adm1': 4, 'adm0': 4})
    monkeypatch.setattr(G, '_words_cache', {})
    with G._lock:
        G._point_cache.clear()
        G._doc_cache.update({'key': None, 'doc': None})
    monkeypatch.delenv('EV_GEO_BORDERS', raising=False)
    yield


@pytest.fixture
def datadir(tmp_path, monkeypatch):
    d = str(tmp_path / 'data')
    os.makedirs(d)
    monkeypatch.setattr(G, '_data_dir', lambda: d)
    return d


@pytest.fixture
def app(tmp_path):
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + str(tmp_path / 'g.db')
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
        yield a


def _fetch(adm1=True, adm0=True):
    def fetch(url):
        if 'admin_1' in url or url == G.ADM1_URL:
            if not adm1:
                raise OSError('offline')
            return _adm1_text()
        if not adm0:
            raise OSError('offline')
        return _adm0_text()
    return fetch


def _charge(**kw):
    base = dict(location_lat=None, location_lon=None, location_name=None, operator=None,
                operator_source=None, wallbox_charge_id=None)
    base.update(kw)
    return types.SimpleNamespace(**base)


def _install(datadir, adm1=True):
    r = G.update(fetch=_fetch(adm1=adm1), data_dir=datadir)
    assert r['result'] == 'updated', r
    return r


# ── geometry ────────────────────────────────────────────────────────────
def test_simplify_drops_points_on_a_line_and_keeps_corners():
    pts = [(0, 0), (1, 0.0001), (2, 0), (3, 0.0002), (4, 0), (4, 4), (0, 4), (0, 0)]
    out = G._simplify(pts, 0.01)
    assert (0, 0) in out and (4, 0) in out and (4, 4) in out and (0, 4) in out
    assert len(out) < len(pts)


def test_tiny_part_collapses_but_feature_stays():
    geom = {'type': 'Polygon', 'coordinates': [_sq(10, 10, 10.001, 10.001)]}
    polys, bbox = G.simplify_geometry(geom, 0.01)
    assert polys and bbox == [10.0, 10.0, 10.001, 10.001]


def test_hole_is_a_hole():
    doc = G.build(_adm1_text(), 'adm1')
    assert G._lookup_in(doc, 2, 2)[:2] == ('XA', 'XA-O')
    assert G._lookup_in(doc, 5, 5)[:2] == ('XB', 'XB-I')


def test_multipolygon_island_is_found():
    doc = G.build(_adm1_text(), 'adm1')
    assert G._lookup_in(doc, 30.2, 30.2)[:2] == ('XC', 'XC-M')
    assert G._lookup_in(doc, 1, 21)[:2] == ('XC', 'XC-M')


def test_ids_from_odd_properties():
    doc = G.build(_adm1_text(), 'adm1')
    by = {f[2]: f for f in doc['features']}
    assert by['Paris'][0] == 'FR' and by['Paris'][1] == 'FR-75'      # "-99" country fixed by A3
    assert by['New York'][1] == 'US-NY'                              # code from the postal field


def test_just_off_a_polygon_is_near_not_lost():
    doc = G.build(_adm1_text(), 'adm1')
    hit = G._lookup_in(doc, 52.5, 12.97)       # 0.03 degrees west of Land-Berlin
    assert hit[0] == 'DE' and hit[3] == 'borders_near'
    assert G._lookup_in(doc, 52.5, 5.0) is None


# ── the file: build, check, swap ───────────────────────────────────────
def test_update_writes_and_lookup_answers(datadir):
    _install(datadir)
    assert os.path.exists(os.path.join(datadir, G.FILE_NAME))
    assert G.locate(52.5, 13.4, use_geocode=False)[:3] == ('DE', 'DE-BE', 'borders')
    assert G.country_of_point(51.0, 14.5, use_geocode=False) == 'DE'
    assert G.region_of_point(51.0, 14.5, use_geocode=False) == ('DE', 'DE-SN')
    assert G.locate(0.5, -40, use_geocode=False) is None


def test_validate_refuses_small_or_wrong_files(datadir):
    doc = G.build(_adm1_text(), 'adm1')
    G.validate(doc)
    small = dict(doc, features=doc['features'][:2])
    with pytest.raises(G.SourceError):
        G.validate(small)
    bad = json.loads(json.dumps(doc))
    for f in bad['features']:                     # every country code scrambled
        f[0] = 'ZZ'
    with pytest.raises(G.SourceError):
        G.validate(bad)
    with pytest.raises(G.SourceError):
        G.validate(doc, dict(doc, features=doc['features'] * 3))   # far smaller than before


def test_failed_update_keeps_the_old_file(datadir):
    _install(datadir)
    before = open(os.path.join(datadir, G.FILE_NAME), 'rb').read()
    r = G.update(fetch=_fetch(adm1=False), data_dir=datadir, force=True)
    assert r['result'] == 'failed'
    assert open(os.path.join(datadir, G.FILE_NAME), 'rb').read() == before
    st = G._read_state(datadir)
    assert st['last_error'] and st['last_result'] == 'failed'
    assert datetime.fromisoformat(st['next_check']) > datetime.now()


def test_countries_only_fallback_and_never_replaces_admin1(datadir):
    r = G.update(fetch=_fetch(adm1=False), data_dir=datadir)
    assert r['result'] == 'updated' and r['layer'] == 'adm0'
    assert G.locate(52.5, 13.4, use_geocode=False)[:3] == ('DE', None, 'borders_country')
    # the fine file arrives later and replaces the countries-only one ...
    assert G.update(fetch=_fetch(), data_dir=datadir, force=True)['layer'] == 'adm1'
    # ... and then a failing fine source is NOT answered by the coarse file
    r = G.update(fetch=_fetch(adm1=False), data_dir=datadir, force=True)
    assert r['result'] == 'failed'
    assert G.locate(52.5, 13.4, use_geocode=False)[1] == 'DE-BE'


def test_switch_off(datadir, monkeypatch):
    monkeypatch.setenv('EV_GEO_BORDERS', 'off')
    assert G.update(fetch=_fetch(), data_dir=datadir) == {'result': 'disabled'}
    assert not G.auto_enabled()
    assert G.tick(datadir) is None


def test_tick_follows_the_date(datadir, monkeypatch):
    monkeypatch.setattr(G, '_http_get_text', _fetch())
    assert G.tick(datadir)['result'] == 'updated'          # nothing recorded yet: due
    assert G.tick(datadir) is None                         # next check is months away
    assert G.due(datadir, now=datetime.now() + timedelta(days=400))


def test_only_https_sources():
    with pytest.raises(G.SourceError):
        G._http_get_text('http://example.invalid/x.geojson')


# ── region_of: the four stages ─────────────────────────────────────────
def _geocode(lat, lon, address):
    db.session.add(GeocodeCache(lat_key=G._key(lat), lon_key=G._key(lon), address='x',
                                raw_json=json.dumps({'address': address})))
    db.session.commit()


def test_stage_a_uses_the_geocode_cache_without_a_border_file(app, datadir):
    _geocode(51.05, 13.74, {'country_code': 'de', 'ISO3166-2-lvl4': 'DE-SN'})
    assert G.region_of(_charge(location_lat=51.05, location_lon=13.74)) == ('DE', 'DE-SN', 'geocode')


def test_stage_a_falls_back_to_lvl6_and_ignores_foreign_codes(app, datadir):
    _geocode(48.0, 7.0, {'country_code': 'fr', 'ISO3166-2-lvl6': 'FR-67'})
    _geocode(48.5, 7.5, {'country_code': 'fr', 'ISO3166-2-lvl4': 'DE-XX'})
    assert G.region_of(_charge(location_lat=48.0, location_lon=7.0)) == ('FR', 'FR-67', 'geocode')
    assert G.region_of(_charge(location_lat=48.5, location_lon=7.5)) == ('FR', None, 'geocode')


def test_stage_a_never_asks_nominatim(app, datadir, monkeypatch):
    import services.geocode_service as gs
    monkeypatch.setattr(gs, '_fetch_nominatim', lambda *a, **k: pytest.fail('network'))
    monkeypatch.setattr(G, '_ensure_async', lambda: None)
    assert G.region_of(_charge(location_lat=51.0, location_lon=14.5))[2] == 'unknown'


def test_stage_b_borders_when_no_geocode_entry(app, datadir):
    _install(datadir)
    assert G.region_of(_charge(location_lat=51.0, location_lon=14.5)) == ('DE', 'DE-SN', 'borders')


def test_one_coordinate_one_code_borders_win_over_a_different_cut(app, datadir):
    _install(datadir)
    _geocode(48.5, 2.5, {'country_code': 'fr', 'ISO3166-2-lvl4': 'FR-IDF'})
    assert G.region_of(_charge(location_lat=48.5, location_lon=2.5)) == ('FR', 'FR-75', 'geocode+borders')


def test_stage_b_result_is_cached_per_rounded_coordinate(app, datadir, monkeypatch):
    _install(datadir)
    calls = []
    real = G._lookup_in
    monkeypatch.setattr(G, '_lookup_in', lambda *a: calls.append(1) or real(*a))
    G.region_of(_charge(location_lat=51.00001, location_lon=14.50001))
    G.region_of(_charge(location_lat=51.00004, location_lon=14.50004))    # same 4-decimal key
    assert len(calls) == 1


def test_stage_c_home_and_work_without_coordinate(app, datadir):
    G.set_home('DE', 'DE-SN')
    assert G.region_of(_charge(wallbox_charge_id=7)) == ('DE', 'DE-SN', 'home')
    assert G.region_of(_charge(operator_source='work')) == ('DE', 'DE-SN', 'home')
    for lang in LANGS:                                   # the place names of every app language
        with open(os.path.join(ROOT, 'translations', lang + '.json'), encoding='utf-8') as fh:
            name = json.load(fh)['set.op_home_private']
        assert G.region_of(_charge(operator=name))[2] == 'home', lang


def test_stage_d_default_and_unknown(app, datadir):
    assert G.region_of(_charge(operator='Some Provider')) == (None, None, 'unknown')
    G.set_home('NL')
    assert G.region_of(_charge(operator='Some Provider')) == ('NL', None, 'default')


def test_a_coordinate_beats_the_home_label(app, datadir):
    _install(datadir)
    G.set_home('NL')
    c = _charge(location_lat=51.0, location_lon=14.5, wallbox_charge_id=1)
    assert G.region_of(c)[:2] == ('DE', 'DE-SN')


def test_charge_in_the_open_sea_falls_back_to_home_setting(app, datadir):
    _install(datadir)
    G.set_home('NL')
    assert G.region_of(_charge(location_lat=0.5, location_lon=-40.0)) == ('NL', None, 'default')


def test_bad_or_zero_coordinates_are_not_a_place(app, datadir):
    _install(datadir)
    for la, lo in ((0, 0), (None, 5), (95, 5), ('x', 'y'), (float('nan'), 1)):
        assert G.locate(la, lo) is None


# ── settings ───────────────────────────────────────────────────────────
def test_set_home_validates_codes(app):
    assert G.set_home('de', 'de-sn') == ('DE', 'DE-SN')
    assert G.get_home() == ('DE', 'DE-SN')
    with pytest.raises(ValueError):
        G.set_home('DEU')
    with pytest.raises(ValueError):
        G.set_home('DE', 'FR-75')                  # region of another country
    assert G.get_home() == ('DE', 'DE-SN')         # the refused call changed nothing
    assert G.set_home('') == (None, None)
    assert G.get_home() == (None, None)


def test_home_is_never_stored_by_the_suggestion(app):
    assert G.suggest_home(['en-GB', 'en']) == 'GB'
    assert G.suggest_home(['de'], 'SEK') == 'SE'            # one country uses it
    assert G.suggest_home(['de'], 'CHF') is None            # two countries: no guess
    assert G.suggest_home(['de'], 'EUR') is None            # many countries: no guess
    assert G.get_home() == (None, None)


def test_regions_of_and_countries(datadir):
    _install(datadir)
    assert G.regions_of('de') == [('DE-BE', 'Land-Berlin'), ('DE-SN', 'Land-Sachsen')]
    assert 'DE' in G.countries()


def test_translations_have_every_key_in_every_language():
    keys = ('set.home_region_title', 'set.home_country', 'set.home_region', 'set.home_region_hint',
            'set.home_region_suggest', 'set.home_region_save', 'set.geo_borders_adm1',
            'set.geo_borders_adm0', 'set.geo_borders_none', 'flash.home_region_saved',
            'flash.home_region_invalid')
    for lang in LANGS:
        with open(os.path.join(ROOT, 'translations', lang + '.json'), encoding='utf-8') as fh:
            d = json.load(fh)
        for k in keys:
            assert d.get(k), (lang, k)
        assert '{country}' in d['set.home_region_suggest'], lang
        assert '{n}' in d['set.geo_borders_adm1'] and '{c}' in d['set.geo_borders_adm1'], lang


# ── the Settings card ──────────────────────────────────────────────────
@pytest.fixture
def real_app(fresh_app_modules, tmp_path, monkeypatch):
    d = str(tmp_path / 'appdata')
    os.makedirs(d)
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'geo-test')
    monkeypatch.setenv('EV_GEO_BORDERS', 'off')            # no fetch from a page view
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


def test_settings_card_saves_and_shows_the_home_region(real_app):
    from services import geo_region as GR
    c = real_app.test_client()
    html = c.get('/settings', headers={'Accept-Language': 'nl-NL,nl'}).get_data(as_text=True)
    assert 'name="home_country"' in html and 'placeholder="NL"' in html     # suggested, not stored
    assert GR.get_home() == (None, None)
    r = c.post('/settings', data={'action': 'save_home_region', 'home_country': 'de',
                                  'home_region': 'de-sn'})
    assert r.status_code in (302, 303)
    assert GR.get_home() == ('DE', 'DE-SN')
    html = c.get('/settings').get_data(as_text=True)
    assert 'value="DE"' in html and 'value="DE-SN"' in html
    c.post('/settings', data={'action': 'save_home_region', 'home_country': 'DEU'})
    assert GR.get_home() == ('DE', 'DE-SN')                  # refused: nothing changed
