# -*- coding: utf-8 -*-
"""A fast charge, a silence, the next poll at home: still DC, one message.

A real afternoon (anonymised: coordinates and address invented, date changed,
odometer offset by 1000 — the shape of the data is untouched). A car read
every ten minutes through a source that never reports "charging" for a fast
charge:

* 13:17 arrives at a fast charger, 13:19 29 %, 13:29 45 %, 13:40 76 %,
  13:50 95 % — more than 100 kW;
* then no poll for two hours (a network call without a time limit hung inside
  the sync while its database session held the write lock);
* 16:13 the next poll finds the car at home, 2 km on, at 99 %.

What the app made of it: the late poll was folded into the charge, the window
became 13:19–16:13, the average fell from 100 to 19 kW, the stop with the
longest overlap was now "home" — and healing turned the charge into **AC at
home**. The push had gone out at the first step: "29 → 45 %", while the car
went on to 99 %.

The rules pinned here:

* the fastest step between two polls at the same odometer is proof — a later,
  diluted average never turns a proven DC charge back into AC;
* the stop is the one the car stood at while the SoC rose;
* a top SoC first seen after the car left ends the charge at the departure;
* a spot where earlier confirmed charges were DC makes a charge there DC;
* a confirmed (hand-corrected) charge is never touched;
* one push per charge, when it is over, with its final figures;
* the grid-intensity lookup (a network call) never runs while the row is
  changed, and it has a time limit.

Run with:  python3 -m pytest tests/test_dc_nach_abfrageluecke.py
"""
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

AKKU = 80.0
TAG = datetime(2026, 4, 21)
ARBEIT = (47.20000, 9.00000)
ZUHAUSE = (47.05000, 9.30000)
SAEULE = (47.06500, 9.30500)          # the fast charger, ~1.7 km from home
ADRESSE = 'Am Ring 3, 01234 Musterstadt'


def pruefe(name, ist, soll):
    print(("  OK   " if ist == soll else "  FEHL ") + name + "   ist=%r soll=%r" % (ist, soll))
    assert ist == soll, "%s: ist=%r soll=%r" % (name, ist, soll)


def _t(h, m, s=0, day=TAG):
    return day.replace(hour=h, minute=m, second=s)


@pytest.fixture
def app_ctx(fresh_app_modules, tmp_path, monkeypatch):
    d = tempfile.mkdtemp(prefix='evct-luecke-')
    fresh_app_modules(('app', 'config'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'luecke-test')
    from app import create_app
    a = create_app()
    from services import notify_service
    monkeypatch.setattr(notify_service, 'STATE_PATH', tmp_path / 'notify_state.json')
    gesendet = []
    monkeypatch.setattr(notify_service, 'notify',
                        lambda event, message, title=None: gesendet.append(
                            (event, title, message)) or {'sent': ['ntfy']})
    with a.app_context():
        from models.database import db, Vehicle, AppConfig
        from services import i18n
        i18n.set_language('de')
        v = Vehicle.query.order_by(Vehicle.id.asc()).first()
        v.name = 'Testwagen'
        v.battery_kwh = AKKU
        v.max_ac_kw = 11.0
        v.is_archived = False
        AppConfig.set('home_lat', str(ZUHAUSE[0]))
        AppConfig.set('home_lon', str(ZUHAUSE[1]))
        AppConfig.set('work_lat', str(ARBEIT[0]))
        AppConfig.set('work_lon', str(ARBEIT[1]))
        AppConfig.set('operator_prices', json.dumps({'Zuhause / privat': 0.33}))
        db.session.commit()
        yield a, v.id, gesendet, d


def _sync(vid, ts, soc, odo, pos, fix=None, confirmed=None):
    from models.database import db, VehicleSync
    s = VehicleSync(vehicle_id=vid, timestamp=ts, soc_percent=soc, odometer_km=odo,
                    is_charging=False, charge_power_kw=0.0,
                    location_lat=pos[0], location_lon=pos[1],
                    location_last_updated_at=fix or ts, confirmed_at=confirmed)
    db.session.add(s)
    db.session.commit()
    return s


def _stop(vid, label, pos, arr, dep, odo, soc_a, soc_d, name=None, address=None):
    from models.database import db, ParkingEvent
    pe = ParkingEvent(vehicle_id=vid, label=label, arrived_at=arr, departed_at=dep,
                      last_seen_at=dep or arr, lat=pos[0], lon=pos[1],
                      favorite_name=name, address=address,
                      odometer_arrived=odo, odometer_departed=odo,
                      soc_arrived=soc_a, soc_departed=soc_d)
    db.session.add(pe)
    db.session.commit()
    return pe


def _ladungen(vid):
    from models.database import Charge
    return Charge.query.filter(Charge.vehicle_id == vid).order_by(Charge.id.asc()).all()


def _poll(A, vid, s, now=None):
    """What _save_vehicle_sync does after a new row, in that order."""
    A._detect_auto_charge_from_soc_rise(s)
    A.heal_auto_charges(vehicle_id=vid, days=3650)
    A._release_charge_notices(vid, s, now=now or s.timestamp)


def _halte(vid):
    _stop(vid, 'work', ARBEIT, _t(6, 39), _t(12, 59), 2354, 38, 37, name='Work')
    _stop(vid, 'other', SAEULE, _t(13, 17, 25), _t(14, 16, 13), 2374, 29, 95,
          address=ADRESSE)
    _stop(vid, 'home', ZUHAUSE, _t(14, 22, 13), None, 2376, 99, 99, name='Home')


def _nachmittag_mit_luecke(A, vid):
    _halte(vid)
    out = []
    s = _sync(vid, _t(13, 9, 50), 33, 2361, ARBEIT, confirmed=_t(13, 9, 51))
    A._release_charge_notices(vid, s, now=s.timestamp)
    for ts, soc in ((_t(13, 19, 52), 29), (_t(13, 29, 54), 45), (_t(13, 40, 23), 76),
                    (_t(13, 50, 52), 95)):
        s = _sync(vid, ts, soc, 2374, SAEULE, fix=_t(13, 17, 26))
        _poll(A, vid, s)
        out.append(s)
    # two hours of silence, then a poll at home
    s = _sync(vid, _t(16, 13, 1), 99, 2376, ZUHAUSE, fix=_t(16, 3, 54),
              confirmed=_t(16, 28, 12))
    _poll(A, vid, s)
    out.append(s)
    return out


# ══════════════════════════════════════════════════════════════════════

def test_01_schnellladung_ueber_die_luecke_bleibt_dc_am_ladehalt(app_ctx):
    import app as A
    _, vid, gesendet, _ = app_ctx
    _nachmittag_mit_luecke(A, vid)
    l = _ladungen(vid)
    pruefe('genau eine Ladung', len(l), 1)
    c = l[0]
    pruefe('Typ DC', c.charge_type, 'DC')
    pruefe('SoC 29 -> 99', (c.soc_from, c.soc_to), (29, 99))
    pruefe('Beginn 13:19', (c.charge_hour, c.charge_start_min), (13, 19))
    pruefe('Ende = Abfahrt von der Säule (14:16), nicht die Abfrage zu Hause',
           (c.charge_end_hour, c.charge_end_min), (14, 16))
    pruefe('Ort vom Ladehalt, nicht Zuhause', (c.location_lat, c.location_lon), SAEULE)
    pruefe('Name "Schnellladen · Ort"', c.location_name, 'Schnellladen · Am Ring 3, Musterstadt')
    pruefe('kein Heimtarif, nur eine Schätzung', (c.cost_estimated, c.price_source, c.tariff_id),
           (True, 'estimate', None))
    pruefe('kWh bei DC = ins Akku (70 % x 80)', c.kwh_loaded, 56.0)
    pruefe('Verlust bei DC ohne Zähler unbekannt', (c.loss_kwh, c.loss_pct), (None, None))
    codes = [r.split(':')[0] for r in c.review_reason.split(',')]
    pruefe('kein "AC oder DC prüfen"', 'power_unsure' in codes, False)
    pruefe('DC belegt', any(x in codes for x in ('dc_power', 'dc_peak')), True)
    pruefe('weiter zur Prüfung markiert', bool(c.needs_review), True)

    r2 = A.heal_auto_charges(vehicle_id=vid, days=3650)
    pruefe('zweiter Heil-Lauf ändert nichts', r2['changed'], 0)


def test_02_genau_eine_meldung_mit_dem_endstand(app_ctx):
    import app as A
    _, vid, gesendet, _ = app_ctx
    _halte(vid)
    for ts, soc in ((_t(13, 19, 52), 29), (_t(13, 29, 54), 45), (_t(13, 40, 23), 76),
                    (_t(13, 50, 52), 95)):
        _poll(A, vid, _sync(vid, ts, soc, 2374, SAEULE, fix=_t(13, 17, 26)))
    pruefe('keine Meldung mitten in der Ladung', gesendet, [])
    s = _sync(vid, _t(16, 13, 1), 99, 2376, ZUHAUSE, fix=_t(16, 3, 54))
    _poll(A, vid, s)
    pruefe('eine Meldung', len(gesendet), 1)
    ev, title, msg = gesendet[0]
    pruefe('Ereignis Ladung', ev, 'charge')
    pruefe('Endstand 29 -> 99 %', msg.startswith('29\u2009\u2192\u200999\u202f%'), True)
    pruefe('Ort der Säule', 'Schnellladen' in msg, True)
    # more polls at home: unchanged, nothing new
    A._release_charge_notices(vid, s, now=_t(16, 28, 12))
    _poll(A, vid, _sync(vid, _t(16, 33, 34), 99, 2376, ZUHAUSE))
    _poll(A, vid, _sync(vid, _t(17, 3, 43), 98, 2380, ARBEIT))
    pruefe('bleibt bei einer Meldung', len(gesendet), 1)


def test_03_ohne_luecke_eine_meldung_nach_dem_ende(app_ctx):
    import app as A
    _, vid, gesendet, _ = app_ctx
    _stop(vid, 'other', SAEULE, _t(13, 17, 25), _t(14, 12, 0), 2374, 29, 99, address=ADRESSE)
    _stop(vid, 'home', ZUHAUSE, _t(14, 18, 0), None, 2376, 99, 99, name='Home')
    zeiten = []
    for ts, soc, odo, pos in ((_t(13, 19, 52), 29, 2374, SAEULE),
                              (_t(13, 29, 54), 45, 2374, SAEULE),
                              (_t(13, 40, 23), 76, 2374, SAEULE),
                              (_t(13, 50, 52), 95, 2374, SAEULE),
                              (_t(14, 0, 55), 99, 2374, SAEULE),
                              (_t(14, 10, 57), 99, 2374, SAEULE),
                              (_t(14, 21, 0), 99, 2376, ZUHAUSE),
                              (_t(14, 31, 2), 99, 2376, ZUHAUSE)):
        _poll(A, vid, _sync(vid, ts, soc, odo, pos))
        zeiten.append((ts, len(gesendet)))
    l = _ladungen(vid)
    pruefe('eine Ladung', len(l), 1)
    pruefe('DC', l[0].charge_type, 'DC')
    pruefe('Ende 14:00 (erste Abfrage mit 99 %)',
           (l[0].charge_end_hour, l[0].charge_end_min), (14, 0))
    pruefe('genau eine Meldung', len(gesendet), 1)
    erste = next(ts for ts, n in zeiten if n == 1)
    pruefe('Meldung erst nach dem Ende (beim Wegfahren)', erste, _t(14, 21, 0))
    pruefe('mit dem Endstand', gesendet[0][2].startswith('29\u2009\u2192\u200999'), True)


def test_04_bekannter_dc_ort_zieht_dc(app_ctx):
    import app as A
    from models.database import db, Charge
    _, vid, gesendet, _ = app_ctx
    # an earlier charge at this charger, corrected to DC by hand
    db.session.add(Charge(vehicle_id=vid, date=(TAG - timedelta(days=14)).date(),
                          charge_hour=15, charge_start_min=24, charge_end_hour=15,
                          charge_end_min=44, charge_type='DC', soc_from=36, soc_to=81,
                          kwh_loaded=36.0, location_lat=SAEULE[0], location_lon=SAEULE[1],
                          location_name='Schnellladen · Am Ring 3, Musterstadt',
                          needs_review=False))
    db.session.commit()
    _stop(vid, 'other', SAEULE, _t(10, 0), _t(13, 30), 2400, 40, 80, address=ADRESSE)
    # two polls three hours apart: 10.7 kW on average — alone that says AC
    _poll(A, vid, _sync(vid, _t(10, 2), 40, 2400, SAEULE))
    _poll(A, vid, _sync(vid, _t(13, 2), 80, 2400, SAEULE))
    c = [x for x in _ladungen(vid) if x.needs_review][0]
    pruefe('DC am bekannten Schnelllade-Ort', c.charge_type, 'DC')
    pruefe('Begründung', 'dc_place' in c.review_reason.split(','), True)

    from services.charge_kind import classify
    r = classify(40, 80, AKKU, 180, place_label='other', ac_limit=11.0)
    pruefe('ohne Ortswissen bliebe es AC', r['type'], 'AC')


def test_05_handkorrektur_gewinnt(app_ctx):
    import app as A
    from models.database import db
    _, vid, gesendet, _ = app_ctx
    _nachmittag_mit_luecke(A, vid)
    c = _ladungen(vid)[0]
    # the owner corrects it (here: to AC with a meter reading) and confirms it
    c.charge_type = 'AC'
    c.kwh_loaded = 61.0
    c.needs_review = False
    db.session.commit()
    vorher = (c.charge_type, c.kwh_loaded, c.soc_from, c.soc_to,
              c.charge_end_hour, c.charge_end_min, c.location_name)
    A.heal_auto_charges(vehicle_id=vid, days=3650)
    _poll(A, vid, _sync(vid, _t(16, 33, 34), 99, 2376, ZUHAUSE))
    db.session.refresh(c)
    pruefe('Handkorrektur bleibt', (c.charge_type, c.kwh_loaded, c.soc_from, c.soc_to,
                                     c.charge_end_hour, c.charge_end_min, c.location_name),
           vorher)


def test_06_bestaetigt_vor_dem_ende_keine_meldung(app_ctx):
    import app as A
    from models.database import db
    _, vid, gesendet, _ = app_ctx
    _halte(vid)
    for ts, soc in ((_t(13, 19, 52), 29), (_t(13, 29, 54), 45)):
        _poll(A, vid, _sync(vid, ts, soc, 2374, SAEULE, fix=_t(13, 17, 26)))
    c = _ladungen(vid)[0]
    c.needs_review = False            # confirmed in the app while still at the charger
    db.session.commit()
    _poll(A, vid, _sync(vid, _t(16, 13, 1), 99, 2376, ZUHAUSE))
    pruefe('keine Meldung über eine schon bestätigte Ladung', gesendet, [])


def test_07_ac_zuhause_bleibt_ac_eine_meldung(app_ctx):
    import app as A
    _, vid, gesendet, _ = app_ctx
    _stop(vid, 'home', ZUHAUSE, _t(17, 0), None, 2500, 40, 70, name='Home')
    soc = 40
    ts = _t(17, 5)
    while soc < 70:                  # 11 kW wallbox: ~2 % per 10 minutes
        _poll(A, vid, _sync(vid, ts, soc, 2500, ZUHAUSE))
        soc += 2
        ts += timedelta(minutes=10)
    _poll(A, vid, _sync(vid, ts, 70, 2500, ZUHAUSE))
    for k in range(1, 5):
        _poll(A, vid, _sync(vid, ts + timedelta(minutes=10 * k), 70, 2500, ZUHAUSE),
              now=ts + timedelta(minutes=10 * k))
    l = _ladungen(vid)
    pruefe('eine Ladung', len(l), 1)
    pruefe('AC', l[0].charge_type, 'AC')
    pruefe('eine Meldung', len(gesendet), 1)


def test_08_co2_abruf_ohne_schreibsperre_und_mit_zeitlimit(app_ctx, monkeypatch):
    import app as A
    from models.database import AppConfig
    from services import entsoe_service
    _, vid, gesendet, d = app_ctx
    AppConfig.set('entsoe_api_key', 'probe')
    gesperrt = []

    def _abruf(api_key, a, b, country_code='DE'):
        # a second connection must be able to write: nobody holds the lock
        con = sqlite3.connect(os.path.join(d, 'ev_tracker.db'), timeout=0)
        try:
            con.execute('BEGIN IMMEDIATE')
            con.execute('ROLLBACK')
        except sqlite3.OperationalError as e:
            gesperrt.append(str(e))
        finally:
            con.close()
        return 300

    echt = entsoe_service.get_co2_intensity_window
    monkeypatch.setattr(entsoe_service, 'get_co2_intensity_window', _abruf)
    _nachmittag_mit_luecke(A, vid)
    pruefe('Ladung mit CO2', _ladungen(vid)[0].co2_g_per_kwh, 300)
    pruefe('nie mit gehaltener Schreibsperre abgefragt', gesperrt, [])

    import entsoe
    gesehen = {}

    class _Client:
        def __init__(self, *a, **k):
            gesehen.update(k)
            raise RuntimeError('kein Netz im Test')

    monkeypatch.setattr(entsoe, 'EntsoePandasClient', _Client)
    echt('probe', _t(13, 0), _t(14, 0))      # the real lookup, without network
    pruefe('ENTSO-E mit Zeitlimit', gesehen.get('timeout'), entsoe_service.REQUEST_TIMEOUT_S)


@pytest.mark.parametrize('lang', ['de', 'en', 'fr', 'es', 'it', 'nl'])
def test_09_neue_begruendungen_in_allen_sprachen(app_ctx, lang):
    from services import i18n
    from services.charge_kind import review_texts
    i18n.set_language(lang)
    try:
        texts = review_texts('dc_peak:132,dc_place')
        pruefe(f'{lang}: zwei Begründungen', len(texts), 2)
        pruefe(f'{lang}: Leistung eingesetzt', '132' in texts[0], True)
        pruefe(f'{lang}: kein roher Schlüssel', any('chg.' in x for x in texts), False)
    finally:
        i18n.set_language('de')
