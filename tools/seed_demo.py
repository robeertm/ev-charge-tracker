#!/usr/bin/env python3
"""Fill an EMPTY installation with a plausible demo dataset.

Why this exists: every screen of this app is a view onto history. A fresh
install shows empty charts and "no data yet", so there is no honest way to
show what the app looks like — and no way for someone evaluating it to see
anything before they have driven and charged for a month.

    docker exec ev-charge-tracker python tools/seed_demo.py

Two years of one fictional car: home AC, public DC, PV surplus, trips,
parking, maintenance and the sync history behind the vehicle page. The random
generator is SEEDED, so the same command always produces the same numbers and
a screenshot taken today matches one taken next year.

🔴 Refuses to touch a database that already holds charges. Nobody's real
history gets mixed with invented numbers.

🔴 Every place in here is invented. Coordinates point at city centres and
motorway services, never at a home — this file lives in a public repository.
"""
import os
import math
import random
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app                                     # noqa: E402
from models.database import (Charge, MaintenanceEntry, ParkingEvent,  # noqa: E402
                             ThgQuota, Vehicle, VehicleSync, VehicleTrip, db)

RNG = random.Random(20260909)          # fixed: same picture every time
TAGE = int(os.environ.get("EV_SEED_DAYS", "730"))   # days back from today (730 = two years)

# Invented places. Coordinates are city centres / motorway services.
ORTE = [
    ("Home", "Home wallbox", 51.0504, 13.7373, "AC"),
    ("City Power", "Market Square car park", 51.0493, 13.7381, "AC"),
    ("Autohof Nord", "A4 services, north side", 51.1200, 13.6200, "DC"),
    ("Ladepark Süd", "Ring road retail park", 50.9800, 13.7900, "DC"),
    ("Stadtwerke", "Central station, level 2", 51.0400, 13.7320, "AC"),
    ("Highway Charge", "A17 services", 50.9100, 13.8300, "DC"),
]
# Where the drives of the last weeks go: (label, name, address, lat, lon, km one way)
KETTE_TAGE = 45
ARBEIT = ("work", "Work", "Business park, gate 2", 51.1105, 13.7950, 18.4)
ZIELE = [
    ("favorite", "Supermarket", "Ring road retail park", 50.9800, 13.7900, 9.2),
    ("favorite", "Swimming pool", "Lido car park", 51.0890, 13.6510, 12.7),
    ("favorite", "Lake", "Lakeside car park", 51.1660, 13.6020, 24.5),
    ("favorite", "Old Town", "Market Square car park", 51.0493, 13.7381, 5.6),
    ("favorite", "Hiking trail", "Forest car park", 50.9160, 14.0560, 38.3),
]
WARTUNG = [
    ("inspection", "Annual service", 380.0),
    ("tires_winter", "Winter tyres fitted", 120.0),
    ("tires_summer", "Summer tyres fitted", 120.0),
    ("tuv", "Roadworthiness test", 145.0),
    ("wiper", "Wiper blades replaced", 39.9),
    ("brakes", "Brake fluid change", 89.0),
    ("cabin_filter", "Cabin filter replaced", 55.0),
]


def _stromkosten(art):
    """Prices that look like a real tariff sheet, not like round numbers."""
    if art == "PV":
        return round(RNG.uniform(0.0, 0.10), 4)      # own solar, feed-in value
    if art == "AC":
        return round(RNG.uniform(0.28, 0.36), 4)     # home tariff
    return round(RNG.uniform(0.49, 0.79), 4)         # public fast charging


# Fuel prices of the demo (EUR per litre, invented but plausible) and places
# abroad some older fast charges move to, so the comparison with the fuel car
# has more than one country. Invented names, general areas, no real address.
SPRIT = {"DE": 1.72, "FR": 1.84, "AT": 1.57, "IT": 1.81}
AUSLAND = [
    ("FR", "FR-GES", "Autoroute Est", "Services on the eastern motorway", 47.7508, 7.3359),
    ("AT", "AT-5", "Alpen Ladepark", "A1 services near the lakes", 47.8314, 13.0006),
    ("IT", "IT-32", "Brenner Sud", "A22 services, south ramp", 46.4820, 11.3308),
]


def _spritpreise(heute, start):
    """Weekly pump prices per country in the price cache, the country of every
    place in the geocode cache, then the price of every charge - all local,
    nothing is fetched."""
    import json
    from models.database import AppConfig, GeocodeCache
    from services import geo_region
    from services.fuel_price import bridge, core
    rng = random.Random(20261231)
    bridge.ensure_registered()
    AppConfig.set("fuel_prices_auto", "false")       # the demo keeps its own figures
    rows = []
    monday = start - timedelta(days=start.weekday() + 28)
    w = 0
    while monday <= heute:
        for land, basis in SPRIT.items():
            welle = 0.09 * math.sin(w / 8.0) + 0.04 * math.sin(w / 2.7)
            rows.append({"source": "eu_oil_bulletin", "country": land, "fuel": "petrol", "grade": "e5",
                         "period_start": monday, "period_end": monday + timedelta(days=6),
                         "price": round(basis + welle + rng.uniform(-0.012, 0.012), 3),
                         "currency": "EUR", "unit": "l", "level": "country"})
        monday += timedelta(days=7)
        w += 1
    core.store_rows(rows)
    plaetze = [("DE", "DE-SN", o[2], o[3]) for o in ORTE] + [(a[0], a[1], a[4], a[5]) for a in AUSLAND]
    for land, region, lat, lon in plaetze:
        db.session.add(GeocodeCache(
            lat_key=geo_region._key(lat), lon_key=geo_region._key(lon),
            raw_json=json.dumps({"address": {"country_code": land.lower(), "ISO3166-2-lvl4": region}})))
    AppConfig.set("home_country", "DE")
    db.session.commit()
    for c in Charge.query.order_by(Charge.date.asc()).all():
        core.resolve_and_store(c)


def _energietage(vid, heute, gefahren, tage=60):
    """v3.0.220: a vendor energy report for the last ``tage`` days, so the
    dashboard's energy card and Report -> Energy have something to show in
    screenshots. Own generator: the numbers above stay what they were.
    Consumption rises when it is cold, like a real car."""
    from services import energy_days as ed
    rng = random.Random(20261207)
    days = []
    for back in range(tage, 0, -1):
        d = heute - timedelta(days=back)
        jahrestag = d.timetuple().tm_yday
        temp = round(9.5 - 9.0 * math.cos(2 * math.pi * (jahrestag - 15) / 365.0)
                     + rng.uniform(-3.5, 3.5), 1)
        km = gefahren.get(d, 0.0)
        per100 = round(15.5 + 0.32 * max(0.0, 18 - temp) + rng.uniform(-1.2, 1.2), 1)
        drive = round(km * per100 / 100, 1)
        park = round(rng.uniform(0.2, 1.4), 1)
        hvac = round(drive * rng.uniform(0.06, 0.16), 1)
        days.append({
            'day': d.isoformat(), 'km': km,
            'kwh_per_100km': per100 if km else None,
            'kwh_total': round(drive + park, 1), 'kwh_drive': drive, 'kwh_park': park,
            'kwh_recovered': round(drive * rng.uniform(0.14, 0.24), 1),
            'avg_speed_kmh': round(rng.uniform(28, 68), 1) if km else None,
            'avg_temp_c': temp,
            'drive_categories': [{'type': '__evSys', 'kwh': round(drive - hvac, 1)},
                                 {'type': '__hvac', 'kwh': hvac}] if km else [],
            'park_categories': [{'type': '__battRecharging', 'kwh': round(park * .4, 1)},
                                {'type': '__others', 'kwh': round(park * .6, 1)}],
        })
    ed.apply_import({'vehicle_id': vid, 'session': 'ok', 'days': days})
    return len(days)


def baue(app):
    with app.app_context():
        # Guard on real HISTORY, not on the scaffold: a fresh install already
        # carries one placeholder vehicle ("Mein Auto") with no charges. Refusing
        # on that would make the script useless exactly where it is needed, and
        # adding a second vehicle would leave the app showing two.
        if Charge.query.count():
            print("This database already holds charges — refusing to seed. "
                  "Demo numbers must never mix with a real history.")
            return 1

        heute = date.today()
        start = heute - timedelta(days=TAGE)

        werte = dict(
            name="Demo EV", brand="demo", model="Compact 64",
            color="#3b82f6", icon="mdi:car-electric",
            battery_kwh=64.0, battery_kwh_gross=67.5,
            battery_soh_baseline=100.0, battery_co2_per_kwh=60.0,
            max_ac_kw=11.0, fossil_co2_per_km=140.0,
            recuperation_kwh_per_km=0.03,
            first_registered_at=start, acquired_at=start,
            notes="Fictional vehicle — demo data only.",
            # A demo car must never look like a connected one. The reused
            # placeholder may carry a connector brand (e.g. from a fresh
            # install), and the sync loop would then raise
            # "Unknown vehicle brand" on a car that has no account at all.
            api_brand=None, api_username=None, api_password=None,
            api_pin=None, api_region=None, api_vin=None, auto_sync=False,
        )
        auto = Vehicle.query.first()          # reuse the placeholder if present
        if auto is None:
            auto = Vehicle(**werte)
            db.session.add(auto)
        else:
            for k, v in werte.items():
                setattr(auto, k, v)
        db.session.flush()

        km = 12500                       # odometer at the start of the period
        tag = start
        ladungen = fahrten = 0
        je_tag = {}                      # kilometres of each day
        soc = 78.0                       # state of charge, carried through the days
        wege = random.Random(20261229)   # own generator, see _energietage
        kette = []                       # the drives of the last weeks, out and back

        while tag <= heute:
            um = lambda std: datetime.combine(tag, datetime.min.time()) + timedelta(hours=std)  # noqa: E731
            punkte = [(6.0, soc, km)]          # (hour, state of charge, odometer) of the day

            # Driving days: what a trip takes out of the battery is what the
            # state of charge falls by, so the books of the app add up.
            strecke = round(RNG.uniform(8, 140), 1) if RNG.random() < 0.78 else 0
            los = RNG.randint(7, 12) + RNG.randint(0, 59) / 60
            ziel = None
            if strecke and (heute - tag).days < KETTE_TAGE:
                ziel = ARBEIT if tag.weekday() < 5 and wege.random() < 0.8 else wege.choice(ZIELE)
                strecke = round(2 * ziel[5] + wege.uniform(-0.6, 1.4), 1)
                los = (7 if ziel is ARBEIT else 9) + wege.uniform(0.2, 0.9)
                zurueck = 15.0 + wege.uniform(0.0, 0.5) if ziel is ARBEIT else los + wege.uniform(2.5, 4.5)
                if tag == heute and um(zurueck + 1) > datetime.now():
                    strecke = 0                 # not driven yet
            if strecke:
                fahrzeit = int(strecke / RNG.uniform(0.55, 1.15))
                verbrauch = round(RNG.uniform(13.2, 22.6), 1)
            if strecke and ziel:
                halb = strecke / 2
                je_weg = max(1, round(halb / wege.uniform(0.75, 1.0)))
                je_soc, je_km = halb * verbrauch / 64.0, int(halb)
                hin, her = um(los), um(zurueck)
                kette.append((ziel, hin, hin + timedelta(minutes=je_weg), her, her + timedelta(minutes=je_weg),
                              (soc, soc - je_soc, soc - 2 * je_soc), (km, km + je_km, km + int(strecke))))
                for ab in (hin, her):
                    db.session.add(VehicleTrip(
                        vehicle_id=auto.id, trip_date=tag, start_time=ab,
                        drive_minutes=je_weg, idle_minutes=wege.randint(0, 4),
                        distance_km=round(halb, 1), avg_speed_kmh=round(halb / (je_weg / 60.0), 1),
                        max_speed_kmh=wege.randint(85, 130),
                        regen_kwh_per_100km=round(wege.uniform(1.4, 4.8), 2),
                        consumption_kwh_per_100km=verbrauch))
                punkte += [(los + je_weg / 60.0, soc - je_soc, km + je_km, ziel),
                           (zurueck + je_weg / 60.0, soc - 2 * je_soc, km + int(strecke))]
                soc -= 2 * je_soc
                km += int(strecke)
                je_tag[tag] = strecke
                fahrten += 2
            elif strecke:
                db.session.add(VehicleTrip(
                    vehicle_id=auto.id, trip_date=tag,
                    start_time=um(los),
                    drive_minutes=fahrzeit, idle_minutes=RNG.randint(2, 40),
                    distance_km=strecke,
                    avg_speed_kmh=round(strecke / (fahrzeit / 60.0), 1),
                    max_speed_kmh=RNG.randint(85, 165),
                    regen_kwh_per_100km=round(RNG.uniform(1.4, 4.8), 2),
                    consumption_kwh_per_100km=verbrauch,
                ))
                soc -= strecke * verbrauch / 64.0
                km += int(strecke)
                je_tag[tag] = strecke
                fahrten += 1
                punkte.append((los + fahrzeit / 60.0, soc, km))
            soc -= RNG.uniform(0.2, 0.9)       # standing costs a little every day

            # Charged the way a commuter charges: mostly at home, some days
            # not at all, always before the battery is too low for a long trip.
            if soc < 46 or (soc < 72 and RNG.random() < 0.45):
                art = RNG.choices(["AC", "DC", "PV"], weights=[62, 18, 20])[0]
                ort = RNG.choice([o for o in ORTE if o[4] == art or art == "PV"])
                soc_von = int(round(soc))
                soc_bis = RNG.randint(max(soc_von + 12, 76), 100 if art != "DC" else 88)
                netto = (soc_bis - soc_von) / 100.0 * 64.0
                verlust = round(netto * RNG.uniform(0.03, 0.11), 2)
                kwh = round(netto + verlust, 2)
                preis = _stromkosten(art)
                start_h = RNG.randint(16, 19)
                dauer = 1 if art == "DC" else max(1, round(kwh / 11.0))
                co2 = RNG.randint(38, 62) if art == "PV" else RNG.randint(160, 480)
                c = Charge(
                    vehicle_id=auto.id, date=tag,
                    charge_hour=start_h,
                    charge_end_hour=(start_h + dauer) % 24,
                    odometer=km, eur_per_kwh=preis, kwh_loaded=kwh,
                    total_cost=round(kwh * preis, 2), charge_type=art,
                    soc_from=soc_von, soc_to=soc_bis, soc_charged=soc_bis - soc_von,
                    loss_kwh=verlust, loss_pct=round(verlust / kwh * 100, 1),
                    co2_g_per_kwh=co2, co2_kg=round(kwh * co2 / 1000.0, 2),
                    co2_estimated=(RNG.random() < 0.08),
                    location_lat=ort[2], location_lon=ort[3],
                    location_name=ort[1], operator=ort[0],
                    start_fee_eur=(round(RNG.uniform(0.3, 0.8), 2) if art == "DC" else None),
                )
                db.session.add(c)
                ladungen += 1
                punkte += [(start_h, soc, km), (start_h + dauer, soc_bis, km)]
                soc = float(soc_bis)
            punkte.append((23.9, soc, km))

            # A sync roughly twice a day keeps the vehicle page's history dense.
            for stunde, stand, km_stand, *wo in punkte:
                if um(stunde) > datetime.now():
                    continue                   # the car has not been there yet
                db.session.add(VehicleSync(
                    vehicle_id=auto.id,
                    timestamp=um(stunde),
                    soc_percent=int(round(stand)),
                    odometer_km=km_stand, is_charging=False,
                    # less range in winter, as every car shows it
                    estimated_range_km=int(64 * 0.9 * stand / 100 * 5.6 * (
                        0.94 - 0.13 * math.cos((tag.timetuple().tm_yday - 20) / 365.0 * 2 * math.pi))),
                    battery_12v_percent=RNG.randint(82, 100),
                    battery_soh_percent=round(100.0 - (heute - tag).days / TAGE * 3.4, 1),
                    consumption_30d_kwh_per_100km=round(RNG.uniform(14.5, 20.5), 1),
                    # Ohne diese beiden zeigt das Dashboard "Total 0 kWh"
                    # direkt neben "Year 1642 kWh" — sichtbar widerspruechlich.
                    total_regenerated_kwh=round(km_stand * 0.031, 1),
                    regen_cumulative_kwh=round(km_stand * 0.031, 1),
                    location_lat=wo[0][3] if wo else ORTE[0][2],
                    location_lon=wo[0][4] if wo else ORTE[0][3],
                ))
            tag += timedelta(days=1)

        # Parking, maintenance, quota
        # 🔴 Die App leitet die Fahrten aus PAAREN aufeinanderfolgender
        # Parkereignisse ab (Kilometerstand bei Abfahrt -> naechste Ankunft).
        # Zufaellige Kilometerstaende ergaben dort eine "laengste Fahrt" von
        # 6678 km. Also die Halte aus den Fahrten selbst: zu Hause, das Ziel,
        # wieder zu Hause, mit denselben Zeiten, Kilometern und Ladestaenden.
        def halt(wo, von, bis, soc_an, soc_ab, stand):
            db.session.add(ParkingEvent(
                vehicle_id=auto.id, arrived_at=von, departed_at=bis,
                last_seen_at=bis - timedelta(minutes=5) if bis else datetime.now(),
                label=wo[0], favorite_name=wo[1] if wo[0] == "favorite" else None, address=wo[2],
                lat=wo[3], lon=wo[4], odometer_arrived=stand, odometer_departed=stand if bis else None,
                soc_arrived=int(round(soc_an)), soc_departed=int(round(soc_ab)) if bis else None))

        zuhause = ("home", "Home", "Home wallbox", ORTE[0][2], ORTE[0][3])
        if kette:
            an, soc_an = kette[0][1] - timedelta(hours=13), kette[0][5][0]
            for ziel, hin, dort, her, daheim, ladung, staende in kette:
                halt(zuhause, an, hin, soc_an, ladung[0], staende[0])
                halt(ziel, dort, her, ladung[1], ladung[1], staende[1])
                an, soc_an = daheim, ladung[2]
            halt(zuhause, an, None, soc_an, soc_an, km)
        for j, (typ, titel, preis) in enumerate(WARTUNG):
            d = heute - timedelta(days=RNG.randint(30, 700))
            db.session.add(MaintenanceEntry(
                vehicle_id=auto.id, date=d, item_type=typ, title=titel,
                odometer_km=km - RNG.randint(500, 20000),
                cost_eur=preis, notes="Demo entry",
                next_due_km=km + RNG.randint(5000, 20000),
                next_due_date=d + timedelta(days=365),
            ))
        for jahr in (heute.year - 2, heute.year - 1):
            db.session.add(ThgQuota(vehicle_id=auto.id, year_from=jahr,
                                    year_to=jahr, amount_eur=float(RNG.randint(75, 320))))

        # Ohne Wetter bleibt die Kachel "Consumption vs temperature" leer —
        # ein leeres Feld im wichtigsten Bildschirmfoto. Es braucht BEIDES:
        # die Temperaturen UND eine hinterlegte Heimatkoordinate, denn danach
        # sucht get_consumption_temperature_correlation die Reihe. Ohne sie
        # bleibt die Kachel leer, obwohl Wetterdaten in der Datenbank stehen.
        from models.database import AppConfig, WeatherCache
        AppConfig.set("home_lat", str(ORTE[0][2]))
        AppConfig.set("home_lon", str(ORTE[0][3]))
        AppConfig.set("work_lat", str(ARBEIT[3]))
        AppConfig.set("work_lon", str(ARBEIT[4]))
        lat_k, lon_k = "%.2f" % ORTE[0][2], "%.2f" % ORTE[0][3]
        d = start
        while d <= heute:
            jahrestag = d.timetuple().tm_yday
            mittel = 9.5 - 9.0 * math.cos(2 * math.pi * (jahrestag - 15) / 365.0)
            db.session.add(WeatherCache(
                date=d, lat_key=lat_k, lon_key=lon_k,
                temp_mean_c=round(mittel + RNG.uniform(-4.0, 4.0), 1)))
            d += timedelta(days=1)

        db.session.flush()
        # every fourth older fast charge happened abroad (own order, the
        # numbers above stay what they were)
        alte = [c for c in Charge.query.filter(Charge.charge_type == "DC",
                                                Charge.date < heute - timedelta(days=KETTE_TAGE))
                .order_by(Charge.date.asc()).all()]
        for n, c in enumerate(alte[1::4]):
            land, _region, betreiber, name, lat, lon = AUSLAND[n % len(AUSLAND)]
            c.location_lat, c.location_lon = lat, lon
            c.operator, c.location_name = betreiber, name
        db.session.commit()
        _spritpreise(heute, start)
        tage_energie = _energietage(auto.id, heute, je_tag)
        print("Seeded: %d charges, %d trips, %d km driven, %d maintenance entries, "
              "%d energy-report days."
              % (ladungen, fahrten, km - 12500, len(WARTUNG), tage_energie))
        return 0


if __name__ == "__main__":
    # The seed works the fuel prices out itself; a new database would let the
    # app's background run start beside it and write the same rows.
    os.environ["EV_FUEL_BACKFILL"] = "off"
    sys.exit(baue(create_app()))
