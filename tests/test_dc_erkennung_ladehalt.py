# -*- coding: utf-8 -*-
"""AC or DC from the charging power, place and tariff from the charging stop.

A real afternoon (anonymised: coordinates invented, odometer offset by 1000,
date changed — the shape of the data is untouched). A car read every ten
minutes through a source that never reports "charging" for a fast charge and
whose position stays frozen at the last parking place:

* 15:04 leaves work (SoC 44), 15:24 arrives at a fast charger (36 %),
* 15:34 53 %, 15:44 81 % — the car has already left (+1 km),
* 15:55 at home, 81 %, the coordinate still says "work" all along.

What the app made of it: an **AC** charge "at work" with the work tariff,
an AC loss of 17 %, an end time that kept moving with every poll at home
(16:26) and a start SoC lowered by the drive home. The stop at the charger
was left with 53 % — the last poll during the charge.

The rules pinned here, for every brand:

* more power than an AC charger delivers = DC (SoC jump × capacity ÷ time,
  counted conservatively; or the power the car reports);
* a charge takes place, operator and price from the stop it happened at,
  never from a frozen coordinate or the stop before; DC never gets the home or
  work tariff; a known charging point suggests operator and price, else the
  price stays empty and the reason says so;
* DC without a meter reading has no loss ("unknown"), not the AC model;
* the charge ends at the first poll at the top SoC;
* a charging stop is left with the SoC the charge reached;
* open auto charges are healed with the same rules, confirmed ones never.

Cases: DC fast charge, AC wallbox 11 kW, AC 22 kW, short DC with two polls.

Run with:  python3 -m pytest tests/test_dc_erkennung_ladehalt.py
"""
import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

AKKU = 80.0
TAG = datetime(2026, 3, 12)
ARBEIT = (47.10000, 9.10000)
ZUHAUSE = (47.05000, 9.30000)
SAEULE = (47.06000, 9.29000)          # the fast charger, ~1.3 km from home


def pruefe(name, ist, soll):
    print(("  OK   " if ist == soll else "  FEHL ") + name + "   ist=%r soll=%r" % (ist, soll))
    assert ist == soll, "%s: ist=%r soll=%r" % (name, ist, soll)


def _t(h, m, s=0, day=TAG):
    return day.replace(hour=h, minute=m, second=s)


@pytest.fixture
def app_ctx(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-dc-')
    fresh_app_modules(('app', 'config'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'dc-test')
    from app import create_app
    a = create_app()
    with a.app_context():
        from models.database import db, Vehicle, AppConfig
        from services import i18n
        i18n.set_language('de')
        v = Vehicle.query.order_by(Vehicle.id.asc()).first()
        v.name = 'Testwagen'
        v.battery_kwh = AKKU
        v.is_archived = False
        AppConfig.set('home_lat', str(ZUHAUSE[0]))
        AppConfig.set('home_lon', str(ZUHAUSE[1]))
        AppConfig.set('work_lat', str(ARBEIT[0]))
        AppConfig.set('work_lon', str(ARBEIT[1]))
        AppConfig.set('operator_prices', json.dumps(
            {'Arbeit': 0.30, 'Zuhause / privat': 0.33, 'Schnelllader AG': 0.59}))
        db.session.commit()
        yield a, v.id


def _sync(vid, ts, soc, odo, pos=ARBEIT, fix=None, laedt=False, kw=None):
    from models.database import db, VehicleSync
    s = VehicleSync(vehicle_id=vid, timestamp=ts, soc_percent=soc, odometer_km=odo,
                    is_charging=laedt, charge_power_kw=kw,
                    location_lat=pos[0] if pos else None,
                    location_lon=pos[1] if pos else None,
                    location_last_updated_at=fix or ts)
    db.session.add(s)
    db.session.commit()
    return s


def _stop(vid, label, pos, arr, dep, odo_a, odo_d, soc_a, soc_d, name=None, address=None):
    from models.database import db, ParkingEvent
    pe = ParkingEvent(vehicle_id=vid, label=label, arrived_at=arr, departed_at=dep,
                      last_seen_at=dep or arr, lat=pos[0] if pos else 0.0,
                      lon=pos[1] if pos else 0.0, favorite_name=name, address=address,
                      odometer_arrived=odo_a, odometer_departed=odo_d,
                      soc_arrived=soc_a, soc_departed=soc_d)
    db.session.add(pe)
    db.session.commit()
    return pe


def _nachmittag(vid, *, saeule_bekannt=True):
    """Stops as the driving log holds them, polls as the source gave them."""
    _stop(vid, 'work', ARBEIT, _t(6, 41), _t(15, 4), 1650, 1650, 44, 44)
    lade = _stop(vid, 'other' if saeule_bekannt else 'unknown',
                 SAEULE if saeule_bekannt else None, _t(15, 24), _t(15, 41),
                 1669, 1670, 36, 53,
                 address='Am Markt 1, 01234 Musterstadt' if saeule_bekannt else None)
    _stop(vid, 'home', ZUHAUSE, _t(15, 55), None, 1673, 1673, 81, 81)
    frozen = _t(14, 1)      # the frozen position: work, from before the drive
    rows = [
        (_t(15, 4, 3), 44, 1650), (_t(15, 14, 4), 40, 1657), (_t(15, 24, 9), 36, 1669),
        (_t(15, 34, 11), 53, 1670), (_t(15, 44, 33), 81, 1671), (_t(15, 55, 12), 81, 1673),
        (_t(16, 5, 35), 81, 1673),
    ]
    out = []
    for ts, soc, odo in rows:
        out.append(_sync(vid, ts, soc, odo, pos=ARBEIT, fix=frozen))
    return lade, out


def _ladungen():
    from models.database import Charge
    return Charge.query.order_by(Charge.id.asc()).all()


# ══════════════════════════════════════════════════════════════════════
# The rule itself
# ══════════════════════════════════════════════════════════════════════

def test_01_klassifizierung_der_vier_faelle(app_ctx):
    from services.charge_kind import classify
    dc = classify(36, 81, AKKU, 20.4)
    pruefe('DC-Schnellladung 36->81 % in 20 min', dc['type'], 'DC')
    pruefe('Begründung nennt die mittlere Leistung', dc['reasons'][0].split(':')[0], 'dc_power')
    ac11 = classify(30, 70, AKKU, 180, place_label='home')
    pruefe('AC-Wallbox 11 kW: 32 kWh in 3 h', ac11['type'], 'AC')
    pruefe('AC 11 kW ohne Begründung', ac11['reasons'], [])
    ac22 = classify(30, 80, AKKU, 120, place_label='home')
    pruefe('AC 22 kW: 40 kWh in 2 h = 20 kW', ac22['type'], 'AC')
    kurz = classify(20, 45, AKKU, 10, samples=2)
    pruefe('kurze DC-Ladung mit 2 Abfragen', kurz['type'], 'DC')
    pruefe('… mit Begründung "nur zwei Abfragen"', 'few_samples' in kurz['reasons'], True)
    grenz = classify(30, 38, AKKU, 15, samples=2)
    pruefe('Grenzfall 8 % in 15 min: DC unsicher', grenz['reasons'][0].split(':')[0], 'dc_unsure')
    gemeldet = classify(30, 35, AKKU, 60, reported_max_kw=48.0)
    pruefe('gemeldete 48 kW = DC', gemeldet['type'], 'DC')
    zoe = classify(30, 70, 52.0, 30, ac_limit=43.0)
    pruefe('Auto mit 43-kW-AC-Lader: 41 kW sind noch AC', zoe['type'], 'AC')
    ueber_auto = classify(30, 70, AKKU, 120, ac_limit=11.0)
    pruefe('16 kW bei einem 11-kW-AC-Lader: DC, mit Hinweis auf die Einstellung',
           (ueber_auto['type'], ueber_auto['reasons'][0].split(':')[0]), ('DC', 'dc_over_car'))
    heim_knapp = classify(30, 70, AKKU, 120, ac_limit=11.0, place_label='home')
    pruefe('16 kW an der Heim-Wallbox: bleibt AC, aber mit Hinweis',
           (heim_knapp['type'], heim_knapp['reasons'][0].split(':')[0]), ('AC', 'power_unsure'))
    heim_dc = classify(20, 80, AKKU, 25, place_label='home', reported_max_kw=48.0)
    pruefe('DC an der Heim-Wallbox wird angezweifelt', 'dc_at_ac_place' in heim_dc['reasons'], True)
    heim_fenster = classify(20, 80, AKKU, 25, place_label='home')
    pruefe('Fensterleistung allein macht an der Heim-Wallbox kein DC',
           (heim_fenster['type'], heim_fenster['reasons'][0].split(':')[0]), ('AC', 'power_unsure'))


# ══════════════════════════════════════════════════════════════════════
# The real afternoon, poll by poll
# ══════════════════════════════════════════════════════════════════════

def test_02_schnellladung_wird_dc_am_ladehalt_ohne_arbeitstarif(app_ctx):
    import app as A
    _, vid = app_ctx
    lade, rows = _nachmittag(vid)
    for s in rows:
        A._detect_auto_charge_from_soc_rise(s)
    l = _ladungen()
    pruefe('genau eine Ladung', len(l), 1)
    c = l[0]
    pruefe('Typ DC', c.charge_type, 'DC')
    pruefe('SoC von', c.soc_from, 36)
    pruefe('SoC bis', c.soc_to, 81)
    pruefe('Ende = erste Abfrage mit 81 % (15:44), nicht die Heimfahrt',
           (c.charge_end_hour, c.charge_end_min), (15, 44))
    pruefe('kWh bei DC = ins Akku (45 % x 80)', c.kwh_loaded, 36.0)
    pruefe('Verlust bei DC ohne Zähler unbekannt', (c.loss_kwh, c.loss_pct), (None, None))
    pruefe('Ort vom Ladehalt (Koordinate)', (c.location_lat, c.location_lon), SAEULE)
    pruefe('Name "Schnellladen · Ort"', c.location_name, 'Schnellladen · Am Markt 1, Musterstadt')
    pruefe('kein Arbeitstarif', (c.operator, c.eur_per_kwh), (None, None))
    pruefe('Kosten leer statt falsch', c.total_cost, None)
    pruefe('zur Prüfung markiert', bool(c.needs_review), True)
    pruefe('Begründung: DC aus Leistung + Preis unbekannt',
           [r.split(':')[0] for r in c.review_reason.split(',')], ['dc_power', 'price_unknown'])


def test_03_ladehalt_ohne_position_heisst_schnellladen_und_bleibt_offen(app_ctx):
    import app as A
    _, vid = app_ctx
    _, rows = _nachmittag(vid, saeule_bekannt=False)
    for s in rows:
        A._detect_auto_charge_from_soc_rise(s)
    c = _ladungen()[0]
    pruefe('Typ DC', c.charge_type, 'DC')
    pruefe('kein Ort aus der eingefrorenen Koordinate', (c.location_lat, c.location_lon), (None, None))
    pruefe('Name ohne Ort', c.location_name, 'Schnellladen')
    pruefe('kein Tarif', (c.operator, c.eur_per_kwh), (None, None))
    pruefe('Begründung Ort unbekannt', 'place_unknown' in c.review_reason, True)


def test_04_bekannter_ladepunkt_schlaegt_betreiber_und_preis_vor(app_ctx):
    import app as A
    from models.database import db, Charge
    _, vid = app_ctx
    frueher = Charge(vehicle_id=vid, date=date(2026, 2, 1), charge_hour=12,
                     charge_type='DC', soc_from=20, soc_to=70, kwh_loaded=41.0,
                     eur_per_kwh=0.55, operator='Schnelllader AG',
                     location_lat=SAEULE[0] + 0.0003, location_lon=SAEULE[1],
                     needs_review=False)
    db.session.add(frueher)
    db.session.commit()
    _, rows = _nachmittag(vid)
    for s in rows:
        A._detect_auto_charge_from_soc_rise(s)
    c = [x for x in _ladungen() if x.id != frueher.id][0]
    pruefe('Betreiber vom selben Ladepunkt', c.operator, 'Schnelllader AG')
    pruefe('aktueller Preis aus den Einstellungen', c.eur_per_kwh, 0.59)
    pruefe('Kosten gerechnet', c.total_cost, round(0.59 * 36.0, 2))
    pruefe('Preis nicht mehr unbekannt', 'price_unknown' in c.review_reason, False)


def test_05_ac_wallbox_11_kw_zuhause_bleibt_ac_mit_heimtarif(app_ctx):
    import app as A
    _, vid = app_ctx
    _stop(vid, 'home', ZUHAUSE, _t(17, 0), None, 1700, 1700, 30, 30)
    soc = 30
    for i in range(0, 19):            # 17:00 … 20:00, +2.2 %/10 min ≈ 10.6 kW net
        s = _sync(vid, _t(17, 0) + timedelta(minutes=10 * i), int(round(soc)), 1700, pos=ZUHAUSE)
        soc += 40 / 18.0
        A._detect_auto_charge_from_soc_rise(s)
    c = _ladungen()[0]
    pruefe('AC', c.charge_type, 'AC')
    pruefe('Heimtarif', (c.operator, c.eur_per_kwh), ('Zuhause / privat', 0.33))
    pruefe('Name = Zuhause', c.location_name, 'Home')
    pruefe('AC-Verlust gerechnet', c.loss_kwh is not None and c.loss_kwh > 0, True)


def test_06_ac_22_kw_am_ladehalt_bleibt_ac(app_ctx):
    import app as A
    from models.database import db, Vehicle
    _, vid = app_ctx
    db.session.get(Vehicle, vid).max_ac_kw = 22.0      # a car with a 22-kW charger
    db.session.commit()
    _stop(vid, 'other', SAEULE, _t(9, 0), _t(11, 5), 1800, 1800, 30, 80,
          address='Bahnhofstr. 2, 01234 Musterstadt')
    soc = 30
    for i in range(0, 13):            # 09:00 … 11:00, 50 % in 2 h = 20 kW net
        s = _sync(vid, _t(9, 0) + timedelta(minutes=10 * i), int(round(soc)), 1800, pos=SAEULE)
        soc += 50 / 12.0
        A._detect_auto_charge_from_soc_rise(s)
    c = _ladungen()[0]
    pruefe('AC', c.charge_type, 'AC')
    pruefe('Name "Ladehalt · Ort"', c.location_name, 'Ladehalt · Bahnhofstr. 2, Musterstadt')
    pruefe('Begründung nur Preis unbekannt', c.review_reason, 'price_unknown')


def test_07_kurze_dc_ladung_mit_zwei_abfragen(app_ctx):
    import app as A
    _, vid = app_ctx
    _stop(vid, 'other', SAEULE, _t(10, 0), None, 1900, 1900, 20, 20)
    A._detect_auto_charge_from_soc_rise(_sync(vid, _t(10, 0), 20, 1900, pos=SAEULE))
    A._detect_auto_charge_from_soc_rise(_sync(vid, _t(10, 10), 45, 1900, pos=SAEULE))
    c = _ladungen()[0]
    pruefe('DC', c.charge_type, 'DC')
    pruefe('Begründung nur zwei Abfragen', 'few_samples' in c.review_reason, True)
    pruefe('zur Prüfung', bool(c.needs_review), True)


def test_08_primaerer_detektor_mit_gemeldeter_leistung(app_ctx):
    import app as A
    _, vid = app_ctx
    _stop(vid, 'home', ZUHAUSE, _t(18, 0), None, 2000, 2000, 40, 40)
    _sync(vid, _t(18, 0), 40, 2000, pos=ZUHAUSE)
    _sync(vid, _t(18, 10), 41, 2000, pos=ZUHAUSE, laedt=True, kw=11.0)
    _sync(vid, _t(19, 10), 54, 2000, pos=ZUHAUSE, laedt=True, kw=11.0)
    ende = _sync(vid, _t(20, 10), 66, 2000, pos=ZUHAUSE)
    A._detect_auto_charge(ende)
    c = _ladungen()[0]
    pruefe('AC bei gemeldeten 11 kW', c.charge_type, 'AC')
    pruefe('Heimtarif', c.operator, 'Zuhause / privat')


# ══════════════════════════════════════════════════════════════════════
# The stop, the driving log, healing
# ══════════════════════════════════════════════════════════════════════

def test_09_abfahrts_soc_des_ladehalts(app_ctx):
    from services.trips_service import recompute_pe_soc
    _, vid = app_ctx
    lade, _ = _nachmittag(vid)
    recompute_pe_soc(lade)
    pruefe('Ladehalt verlassen mit dem SoC der Ladung, nicht 53 %', lade.soc_departed, 81)


def test_10_bestand_heilen_offene_ja_bestaetigte_nie(app_ctx):
    import app as A
    from models.database import db, Charge
    from services.charge_kind import SOC_RISE_NOTE
    _, vid = app_ctx
    _nachmittag(vid)
    alt = dict(vehicle_id=vid, date=TAG.date(), charge_hour=15, charge_start_min=24,
               charge_end_hour=16, charge_end_min=26, soc_from=35, soc_to=81,
               kwh_loaded=44.47, charge_type='AC', eur_per_kwh=0.30,
               location_name='Work', operator='Arbeit', location_lat=ARBEIT[0],
               location_lon=ARBEIT[1], loss_kwh=7.67, loss_pct=17.25,
               notes=SOC_RISE_NOTE)
    offen = Charge(needs_review=True, **alt)
    bestaetigt = Charge(needs_review=False, **alt)
    db.session.add_all([offen, bestaetigt])
    db.session.commit()
    vorher = {k: getattr(bestaetigt, k) for k in alt}

    r = A.heal_auto_charges(days=3650)
    pruefe('eine Ladung geheilt', (r['changed'], r['to_dc']), (1, 1))
    pruefe('offen -> DC', offen.charge_type, 'DC')
    pruefe('offen: Ende 15:44', (offen.charge_end_hour, offen.charge_end_min), (15, 44))
    pruefe('offen: Start-SoC ohne Heimfahrt', offen.soc_from, 36)
    pruefe('offen: kein Arbeitstarif', (offen.operator, offen.price_source, offen.cost_estimated),
           (None, 'estimate', True))
    assert offen.eur_per_kwh != 0.30
    pruefe('offen: Ort vom Ladehalt', (offen.location_lat, offen.location_lon), SAEULE)
    pruefe('offen: Verlust unbekannt', offen.loss_kwh, None)
    pruefe('bestätigte Ladung unverändert',
           {k: getattr(bestaetigt, k) for k in alt}, vorher)
    r2 = A.heal_auto_charges(days=3650)
    pruefe('zweiter Lauf ändert nichts', (r2['changed'], r2['stops']), (0, 0))


def test_11_bericht_und_dashboard_zeigen_dc(app_ctx):
    import app as A
    from services.stats_service import get_ac_dc_stats, get_summary_stats
    a, vid = app_ctx
    _, rows = _nachmittag(vid)
    for s in rows:
        A._detect_auto_charge_from_soc_rise(s)
    st = get_ac_dc_stats(vehicle_id=vid)
    pruefe('Bericht AC/DC: eine DC-Ladung', (st.get('DC') or {}).get('count'), 1)
    pruefe('Bericht AC/DC: keine AC-Ladung', 'AC' in st, False)
    pruefe('Dashboard-Zähler DC', get_summary_stats(vehicle_id=vid).get('dc_count'), 1)
    html = a.test_client().get('/history').get_data(as_text=True)
    pruefe('Verlauf zeigt die Begründung', 'mehr als ein AC-Lader liefert' in html, True)
    pruefe('Verlauf zeigt den Namen des Ladehalts', 'Schnellladen' in html, True)


def test_12_fahrtenbuch_nennt_den_ladehalt(app_ctx):
    import app as A
    from services.trips_service import get_trips
    a, vid = app_ctx
    lade, rows = _nachmittag(vid, saeule_bekannt=False)
    for s in rows:
        A._detect_auto_charge_from_soc_rise(s)
    trips = get_trips(vehicle_id=vid)
    ziel = [t for t in trips if t['to'].get('id') == lade.id]
    pruefe('Fahrt zum Ladehalt gefunden', len(ziel), 1)
    pruefe('Ladehalt als DC markiert', ziel[0]['to'].get('charge'), 'DC')
    weiter = [t for t in trips if t['from'].get('id') == lade.id]
    pruefe('Weiterfahrt startet mit dem geladenen SoC', weiter[0].get('soc_used'), 0)
    html = a.test_client().get('/trips').get_data(as_text=True)
    pruefe('Fahrtenbuch zeigt "Schnellladen"', 'Schnellladen' in html, True)


def test_13_benannter_ort_wird_wiedererkannt_und_ueberlebt_neu_einordnen(app_ctx):
    from services.trips_service import _label_with_memory, reclassify_all_events
    from models.database import db, ParkingEvent
    _, vid = app_ctx
    pe = _stop(vid, 'other', SAEULE, _t(8, 0), _t(9, 0), 1, 1, 50, 50, name='Bäckerei')
    unbek = _stop(vid, 'unknown', None, _t(10, 0), _t(11, 0), 2, 2, 50, 50)
    pruefe('im Radius wiedererkannt',
           _label_with_memory(SAEULE[0] + 0.0004, SAEULE[1]), ('other', 'Bäckerei'))
    pruefe('außerhalb nicht', _label_with_memory(SAEULE[0] + 0.01, SAEULE[1]), ('other', None))
    reclassify_all_events()
    db.session.refresh(pe)
    db.session.refresh(unbek)
    pruefe('Name übersteht das Neu-Einordnen', pe.favorite_name, 'Bäckerei')
    pruefe('Platzhalter bleibt Platzhalter', unbek.label, 'unknown')


@pytest.mark.parametrize('lang', ['de', 'en', 'fr', 'es', 'it', 'nl'])
def test_14_begruendungen_in_allen_sprachen(app_ctx, lang):
    from services import i18n
    from services.charge_kind import review_texts, stop_name
    i18n.set_language(lang)
    try:
        codes = 'dc_reported:48,dc_power:106,dc_unsure:26,few_samples,dc_at_ac_place,' \
                'type_unsure,place_unknown,price_unknown,dc_over_car:16,power_unsure:14'
        texts = review_texts(codes)
        pruefe(f'{lang}: zehn Begründungen', len(texts), 10)
        pruefe(f'{lang}: Leistung eingesetzt', '106' in texts[1], True)
        pruefe(f'{lang}: kein roher Schlüssel', any('chg.' in x for x in texts), False)
        pruefe(f'{lang}: Ladehalt-Name übersetzt', stop_name('DC').startswith('chg.'), False)
        pruefe(f'{lang}: Verlust-Hinweis übersetzt',
               i18n.t('hist.loss_unknown_dc') != 'hist.loss_unknown_dc', True)
    finally:
        i18n.set_language('de')
