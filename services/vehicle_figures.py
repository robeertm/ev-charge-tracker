"""Per-vehicle figures every statistic is built on.

One rule for all of them: a number about a car is computed from THAT car's
data and settings. When a setting is missing the answer is a documented
default (per cell chemistry where it matters) or "unknown" — never the
value of another car in the same installation, and never the old
single-car settings that only ever described the primary vehicle.

Background (v3.0.224): on an installation whose first car (archived) had
covered 93 000 km, the second car's "CO2 saved vs. a combustion car" chart
divided the old car's odometer by the new car's 190 kWh and showed 15 t
saved after 580 km; the battery line used a flat 100 kg/kWh, and the
recuperation rate shown for the new car was measured on the old one.
Single-car installations were hit too: the absolute odometer was used as
"kilometres driven" even when tracking started at 56 000 km, which put the
consumption at 2-3 kWh/100 km.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

# ── battery production CO2 (kg CO2e per kWh of pack capacity) ─────────
# Cradle-to-gate, pack level. Midpoints of published ranges:
#   LFP  75 kg/kWh (range ~55-110): Chinese LFP pack LCA with factory
#        inventory data ~75 kg/kWh (2026), Nature Communications 2024
#        (LFP cells 54-69 kg/kWh, 5th-95th percentile), Scientific
#        Reports 2023 (LFP pack on the Chinese grid ~109 kg/kWh).
#   NMC  85 kg/kWh (range ~60-115): IVL Swedish Environmental Research
#        Institute 2019 (61-106 kg/kWh), Nature Communications 2024
#        (NMC811 59-115 kg/kWh).
# A value entered on the vehicle always wins.
BATTERY_CO2_DEFAULTS = {'lfp': 75.0, 'lmfp': 75.0, 'nmc': 85.0}
BATTERY_CO2_RANGES = {'lfp': (55, 110), 'lmfp': (55, 110), 'nmc': (60, 115)}

# Recuperation when nothing about the car is known: a share of the car's
# OWN consumption (cars with a counter or report recover 18-30 % of what
# they draw from the plug), else this share of a typical 18 kWh/100 km.
# The former fixed 0.086 kWh/km was one particular car's measured value.
RECUP_DEFAULT_SHARE = 0.2
RECUP_DEFAULT_KWH_PER_KM = round(RECUP_DEFAULT_SHARE * 0.18, 4)
# That fixed value still sits in the car rows older versions filled in by
# themselves: exactly this figure is the old default, not the owner's.
RECUP_LEGACY_KWH_PER_KM = 0.086
# Fuel-car reference (g CO2 per km) when the car has none of its own.
FOSSIL_DEFAULT_G_PER_KM = 164.0
# km per kWh charged when the car's own ratio cannot be formed
# (20 kWh/100 km at the plug, losses included).
KM_PER_KWH_DEFAULT = 5.0
# A ratio outside this band means the charge history is incomplete
# (charges missing between two odometer readings) — not a real car.
PLAUSIBLE_KWH_PER_100KM = (8.0, 60.0)
MIN_BASIS_KM = 50


def vehicle_row(vehicle_id):
    from models.database import Vehicle, db, request_refs
    if not isinstance(vehicle_id, int):
        return None
    row = db.session.get(Vehicle, vehicle_id)
    refs = request_refs('vehicles')
    if refs is not None:
        refs[vehicle_id] = row          # keeps the row in the session's identity map
    return row


def primary_vehicle_id():
    """The car the flat legacy settings (AppConfig) mirror: the first
    non-archived vehicle, else the first one — the same rule as
    ``app.mirror_primary_vehicle_to_legacy_config``."""
    from models.database import Vehicle
    v = (Vehicle.query.filter_by(is_archived=False).order_by(Vehicle.id.asc()).first()
         or Vehicle.query.order_by(Vehicle.id.asc()).first())
    return v.id if v is not None else None


def battery_basis(vehicle) -> tuple:
    """``(usable kWh, basis)`` of ONE car: its own entry; for the primary car
    the flat legacy setting (both ``own``); else what its name, its model or
    the class of the model says (``name``, ``model``, ``class``); else the
    build default (``default``). Never another car's pack.
    (No import of ``app`` — the background sync uses it.)"""
    from config import Config
    if vehicle is not None and vehicle.battery_kwh:
        try:
            own = float(vehicle.battery_kwh)
        except (TypeError, ValueError):
            own = 0.0
        if own == float(Config.BATTERY_CAPACITY_KWH):
            # The first car of an installation used to be created with the build
            # default: where the name or the model says otherwise, nobody typed it.
            from services.typical_values import battery
            kwh, basis = battery(vehicle.brand, vehicle.model)
            if kwh and basis != 'class' and abs(float(kwh) - own) > 0.1 * own:
                return float(kwh), basis
        if own:
            return own, 'own'
    if vehicle is not None and vehicle.id == primary_vehicle_id():
        from models.database import AppConfig
        try:
            raw = AppConfig.get('battery_kwh')
            if raw not in (None, ''):
                return float(raw), 'own'
        except (TypeError, ValueError):
            pass
    if vehicle is not None:
        from services.typical_values import battery
        kwh, basis = battery(vehicle.brand, vehicle.model)
        if kwh:
            return float(kwh), basis
    return float(Config.BATTERY_CAPACITY_KWH), 'default'


def own_battery_kwh(vehicle) -> float:
    """Usable capacity of ONE car, see ``battery_basis``."""
    return battery_basis(vehicle)[0]


def chemistry_family(vehicle) -> str | None:
    k = ((getattr(vehicle, 'battery_chemistry', None) or '').strip().lower())
    if not k:
        return None
    if k in ('lfp', 'lmfp'):
        return k
    if k.startswith('nmc') or k == 'nca':
        return 'nmc'
    return None


def battery_co2_per_kwh(vehicle) -> tuple[float, str]:
    """(kg CO2e per kWh of capacity, source). Source is ``vehicle`` for a
    value entered on the car, else the chemistry family whose default
    applies (``lfp``/``lmfp``/``nmc``); an unknown chemistry uses the NMC
    figure (the most common pack) and says so with ``nmc_assumed``."""
    if vehicle is not None and vehicle.battery_co2_per_kwh:
        try:
            v = float(vehicle.battery_co2_per_kwh)
            if v > 0:
                return v, 'vehicle'
        except (TypeError, ValueError):
            pass
    fam = chemistry_family(vehicle)
    if fam in BATTERY_CO2_DEFAULTS:
        return BATTERY_CO2_DEFAULTS[fam], fam
    return BATTERY_CO2_DEFAULTS['nmc'], 'nmc_assumed'


def battery_production(vehicle) -> dict | None:
    """Battery production CO2 of one car: gross pack size when known (the
    cells that were built), else the usable capacity."""
    if vehicle is None:
        return None
    kwh = vehicle.battery_kwh_gross or vehicle.battery_kwh
    try:
        kwh = float(kwh) if kwh else None
    except (TypeError, ValueError):
        kwh = None
    if not kwh:
        return None
    per_kwh, source = battery_co2_per_kwh(vehicle)
    fam = source if source in BATTERY_CO2_RANGES else (
        'nmc' if source == 'nmc_assumed' else None)
    return {'kg': round(kwh * per_kwh, 0), 'per_kwh': per_kwh, 'source': source,
            'kwh': kwh, 'range': BATTERY_CO2_RANGES.get(fam)}


def fossil_reference(vehicle) -> dict:
    """The combustion car one car's CO2 saving is measured against:
    ``g`` per km, ``name`` (free text on the car, or None) and ``source``
    — ``vehicle`` when the car (or, for the primary car, the legacy flat
    setting) carries a value, else ``default`` (FOSSIL_DEFAULT_G_PER_KM)."""
    name = None
    if getattr(vehicle, 'fossil_ref_source', None) in ('catalog', 'auto'):
        from services.car_names import pretty
        name = pretty((getattr(vehicle, 'fossil_ref_label', None) or '').strip() or None)
    if vehicle is not None and vehicle.fossil_co2_per_km:
        try:
            return {'g': float(vehicle.fossil_co2_per_km), 'name': name, 'source': 'vehicle'}
        except (TypeError, ValueError):
            pass
    if vehicle is not None and vehicle.id == primary_vehicle_id():
        from models.database import AppConfig
        try:
            raw = AppConfig.get('fossil_co2_per_km')
            if raw not in (None, ''):
                return {'g': float(raw), 'name': name, 'source': 'vehicle'}
        except (TypeError, ValueError):
            pass
    return {'g': FOSSIL_DEFAULT_G_PER_KM, 'name': name, 'source': 'default'}


def fossil_g_per_km(vehicle) -> float:
    return fossil_reference(vehicle)['g']


# ── fuel car: litres per 100 km and the cost of them ──────────────────
# g CO2/km per (L/100 km), tank-to-wheel: petrol 2.35 kg/L, diesel 2.65 kg/L,
# LPG 1.66 kg/L, CNG 2.7 kg/kg (shown against L-equivalent).
FOSSIL_G_PER_L100 = {'petrol': 23.8, 'diesel': 26.5, 'lpg': 16.6, 'cng': 27.0}
FOSSIL_FUELS = tuple(FOSSIL_G_PER_L100)
# 7 L x 1.65 per L: the former fixed comparison, kept as the fallback.
LEGACY_ICE_COST_PER_100KM = 11.55
LEGACY_ICE_LITRES = 7.0
FUEL_PRICE_DEFAULT = round(LEGACY_ICE_COST_PER_100KM / LEGACY_ICE_LITRES, 2)  # 1.65


def normalize_fuel(raw) -> str:
    """Catalogue fuel code → one of FOSSIL_FUELS. Hybrids count as their
    base fuel; unknown/empty → petrol."""
    f = str(raw or '').strip().lower()
    if f.startswith('hybrid_'):
        f = f[7:]
    return f if f in FOSSIL_G_PER_L100 else 'petrol'


def fossil_fuel(vehicle) -> str:
    """Fuel of the comparison car: the stored ``fossil_ref_fuel``; for a car
    chosen before it was stored, looked up by name in the catalogue; else
    petrol. Only reads: a page view must not write (a locked database would
    take the whole report down)."""
    stored = getattr(vehicle, 'fossil_ref_fuel', None)
    if stored:
        return normalize_fuel(stored)
    label = (getattr(vehicle, 'fossil_ref_label', None) or '').strip()
    if not label or getattr(vehicle, 'fossil_ref_source', None) not in ('catalog', 'auto'):
        return 'petrol'
    from models.database import request_refs
    seen = request_refs('fossil_fuel')
    if seen is not None and label in seen:
        return seen[label]
    fuel = 'petrol'
    try:
        from services import ice_catalog as IC
        for r in IC.search(label, limit=30):
            if (r.get('label') or '').strip().lower() == label.lower():
                fuel = normalize_fuel(r.get('fuel'))
                break
    except Exception:  # noqa: BLE001
        pass
    if seen is not None:
        seen[label] = fuel
    return fuel


# Real use is above the WLTP figure. The European Commission's on-board meter
# data (OBFCM, cars of 2021/2022) found petrol and diesel cars about 20 % above
# it; the surcharge is off until the owner switches it on.
REAL_USE_KEY = 'fuel_real_consumption'          # 'true' = add the surcharge
REAL_PCT_KEY = 'fuel_real_consumption_pct'
REAL_PCT_DEFAULT = 20.0
REAL_PCT_MAX = 100.0
REAL_SOURCE_LINK = ('https://climate.ec.europa.eu/news-other-reads/news/first-commission-report-'
                    'real-world-co2-emissions-cars-and-vans-using-data-board-fuel-consumption-'
                    '2024-03-18_en')


def real_surcharge() -> dict:
    """``{'on': bool, 'pct': float}`` as set in Settings."""
    from models.database import AppConfig
    try:
        pct = float(str(AppConfig.get(REAL_PCT_KEY) or REAL_PCT_DEFAULT).replace(',', '.'))
    except (TypeError, ValueError):
        pct = REAL_PCT_DEFAULT
    if not 0 <= pct <= REAL_PCT_MAX:
        pct = REAL_PCT_DEFAULT
    return {'on': (AppConfig.get(REAL_USE_KEY) or '') == 'true', 'pct': pct}


def fossil_l_per_100km(vehicle) -> dict:
    """Litres per 100 km of the comparison car: the car's own typed value
    (``fossil_l_per_100km``) wins, else WLTP CO2 divided by the fuel's
    factor, plus the real-use surcharge when switched on. ``source`` is
    ``typed`` or ``co2``; ``real_pct`` is the surcharge that was added."""
    typed = getattr(vehicle, 'fossil_l_per_100km', None)
    try:
        if typed and float(typed) > 0:
            return {'l': float(typed), 'source': 'typed', 'fuel': fossil_fuel(vehicle)}
    except (TypeError, ValueError):
        pass
    fuel = fossil_fuel(vehicle)
    litres = fossil_g_per_km(vehicle) / FOSSIL_G_PER_L100[fuel]
    extra = real_surcharge()
    pct = extra['pct'] if extra['on'] else 0.0
    return {'l': round(litres * (1 + pct / 100.0), 1), 'source': 'co2', 'fuel': fuel,
            'real_pct': pct}


def fuel_price() -> tuple[float, str]:
    """(price per litre, source). ``fuel_price_fallback`` when set; else the
    old ``ice_cost_per_100km`` when the user changed it (price = that / 7 L);
    else what a litre usually costs in the app's currency (1.65 in euro)."""
    from models.database import AppConfig
    try:
        raw = AppConfig.get('fuel_price_fallback')
        if raw not in (None, ''):
            v = float(str(raw).replace(',', '.'))
            if v > 0:
                return v, 'setting'
    except (TypeError, ValueError):
        pass
    try:
        old = AppConfig.get('ice_cost_per_100km')
        if old not in (None, '') and abs(float(old) - LEGACY_ICE_COST_PER_100KM) > 0.005:
            return float(old) / LEGACY_ICE_LITRES, 'legacy'
    except (TypeError, ValueError):
        pass
    from services import units
    from services.typical_values import fuel
    return fuel(units.get_currency()) or FUEL_PRICE_DEFAULT, 'default'


def ice_cost_model(vehicle) -> dict:
    """What a km in the comparison car costs: ``cost_per_100km`` plus the
    assumption (litres, price) for the report's sub-line."""
    price, psrc = fuel_price()
    lit = fossil_l_per_100km(vehicle) if vehicle is not None else {
        'l': LEGACY_ICE_LITRES, 'source': 'default', 'fuel': 'petrol'}
    if psrc == 'legacy':
        # an old explicit per-100-km cost stays authoritative as before
        from models.database import AppConfig
        per100 = float(AppConfig.get('ice_cost_per_100km'))
        return {'cost_per_100km': per100, 'l_per_100km': lit['l'], 'price': price,
                'fuel': lit['fuel'], 'source': 'legacy'}
    return {'cost_per_100km': lit['l'] * price, 'l_per_100km': lit['l'], 'price': price,
            'fuel': lit['fuel'], 'source': lit['source'] if psrc == 'setting' else lit['source']}


# ── recuperation from the vendor's daily energy report ─────────────────
AUTO_RECUP_KEY = 'recup_rate_auto_v{vid}'
REPORT_MAX_KWH_PER_KM = 0.25   # a day above this is a reporting glitch
REPORT_MIN_DAYS = 3
REPORT_MIN_KM = 30.0


def report_recup_rate(vehicle_id, days: int = 30, today: date | None = None):
    """kWh recovered per km over the last ``days`` days of the vendor's
    daily energy report: sum recovered / sum km of the days with a drive.
    Days with less than 1 km or an implausible rate are left out. Too few
    days → the window widens to 90 days; still too few → None."""
    try:
        from models.database import EnergyDay
    except Exception:
        return None
    if not isinstance(vehicle_id, int):
        return None
    today = today or date.today()
    for span in (days, 90):
        rows = (EnergyDay.query.filter(EnergyDay.vehicle_id == vehicle_id,
                                       EnergyDay.day >= today - timedelta(days=span))
                .all())
        good = [(r.km, r.kwh_recovered) for r in rows
                if r.km is not None and r.kwh_recovered is not None and r.km >= 1
                and 0 <= r.kwh_recovered / r.km <= REPORT_MAX_KWH_PER_KM]
        km = sum(k for k, _ in good)
        if len(good) >= REPORT_MIN_DAYS and km >= REPORT_MIN_KM:
            return round(sum(e for _, e in good) / km, 4)
    return None


def refresh_auto_recup_rate(vehicle_id) -> bool:
    """Carry the report-derived rate into the car's recuperation setting
    and keep it current. A value the owner typed in is never overwritten:
    the setting is only written while it is empty or still holds the value
    this function wrote last time (remembered in AppConfig). Returns True
    when the setting changed. Does not commit."""
    from models.database import AppConfig, db
    v = vehicle_row(vehicle_id)
    if v is None:
        return False
    rate = report_recup_rate(vehicle_id)
    if rate is None:
        return False
    key = AUTO_RECUP_KEY.format(vid=vehicle_id)
    marker = AppConfig.get(key, '') or ''
    current = v.recuperation_kwh_per_km
    owned_by_auto = current is None or (marker and _same(current, marker))
    if not owned_by_auto:
        return False
    if current is not None and _same(current, rate):
        return False
    v.recuperation_kwh_per_km = rate
    entry = db.session.get(AppConfig, key)
    if entry:
        entry.value = repr(rate)
    else:
        db.session.add(AppConfig(key=key, value=repr(rate)))
    if v.id == primary_vehicle_id():
        entry = db.session.get(AppConfig, 'recuperation_kwh_per_km')
        if entry:
            entry.value = str(rate)
    return True


def recup_rate_is_auto(vehicle) -> bool:
    if vehicle is None or vehicle.recuperation_kwh_per_km is None:
        return False
    from models.database import AppConfig
    marker = AppConfig.get(AUTO_RECUP_KEY.format(vid=vehicle.id), '') or ''
    return bool(marker) and _same(vehicle.recuperation_kwh_per_km, marker)


def _same(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-6
    except (TypeError, ValueError):
        return False


def static_recup_rate(vehicle_id) -> tuple[float, str]:
    """The car's own recuperation rate without a vendor counter:
    its setting (``report`` when carried over from the energy report,
    else ``configured``), then the report rate itself, then — only for the
    primary car — the legacy flat setting, then the documented default."""
    v = vehicle_row(vehicle_id)
    if v is not None and v.recuperation_kwh_per_km and not _same(v.recuperation_kwh_per_km, RECUP_LEGACY_KWH_PER_KM):
        return float(v.recuperation_kwh_per_km), ('report' if recup_rate_is_auto(v) else 'configured')
    r = report_recup_rate(vehicle_id) if v is not None else None
    if r is not None:
        return r, 'report'
    if v is not None and v.id == primary_vehicle_id():
        from models.database import AppConfig
        try:
            raw = AppConfig.get('recuperation_kwh_per_km')
            if raw not in (None, '') and not _same(raw, RECUP_LEGACY_KWH_PER_KM):
                return float(raw), 'configured'
        except (TypeError, ValueError):
            pass
    if v is not None:
        b = km_basis(v.id, battery_kwh=v.battery_kwh)
        if b['ok'] and b['km_per_kwh']:
            return round(RECUP_DEFAULT_SHARE / b['km_per_kwh'], 4), 'default'
    return RECUP_DEFAULT_KWH_PER_KM, 'default'


# ── kilometres actually tracked for one car ────────────────────────────
def _of(model, vehicle_id):
    """Row filter for one car; ``None`` = rows from before vehicles existed."""
    if vehicle_id is None:
        return model.vehicle_id.is_(None)
    return model.vehicle_id == vehicle_id


def _readings(vehicle_id):
    """[(datetime, odometer_km, soc_or_None, kind)] of one car, sorted."""
    from models.database import Charge, VehicleSync
    out = []
    for c in (Charge.query.filter(_of(Charge, vehicle_id),
                                  Charge.odometer.isnot(None), Charge.odometer > 0).all()):
        hour = c.charge_hour if isinstance(c.charge_hour, int) and 0 <= c.charge_hour < 24 else 0
        ts = datetime.combine(c.date, datetime.min.time()) + timedelta(hours=hour)
        out.append((ts, float(c.odometer), c.soc_from, 'charge_start'))
        out.append((ts + timedelta(seconds=1), float(c.odometer), c.soc_to, 'charge_end'))
    try:
        rows = (VehicleSync.query.with_entities(VehicleSync.timestamp, VehicleSync.odometer_km,
                                                VehicleSync.soc_percent)
                .filter(_of(VehicleSync, vehicle_id),
                        VehicleSync.odometer_km.isnot(None), VehicleSync.odometer_km > 0)
                .order_by(VehicleSync.timestamp.asc()).all())
        if rows:
            # first and last are enough for the span
            for r in (rows[0], rows[-1]):
                out.append((r[0], float(r[1]), r[2], 'sync'))
    except Exception:
        pass
    out.sort(key=lambda r: r[0])
    return out


def km_basis(vehicle_id, battery_kwh=None) -> dict:
    """What one car drove while the tracker watched it, and what it took.

    ``km`` runs from the first odometer reading (charge or vehicle sync)
    to the newest; ``kwh`` is the energy charged from that first reading
    on, minus what is still stored in the battery compared with the start
    (state of charge at both ends, converted back to the plug with the
    car's own charging efficiency). ``ok`` is False when the ratio is
    implausible — charges missing between two readings — so callers fall
    back instead of showing 2 kWh/100 km.
    """
    from models.database import Charge
    res = {'km': 0.0, 'kwh': 0.0, 'cost': 0.0, 'co2': 0.0, 'ok': False,
           'start': None, 'start_odo': None, 'end_odo': None, 'odometer': None,
           'charges_kwh': 0.0, 'stored_kwh': 0.0, 'km_per_kwh': None}
    reads = _readings(vehicle_id)
    if not reads:
        return res
    first, last = reads[0], max(reads, key=lambda r: (r[1], r[0]))
    newest = reads[-1]
    res['odometer'] = max(r[1] for r in reads)
    res['start'] = first[0].date()
    res['start_odo'] = first[1]
    res['end_odo'] = last[1]
    km = last[1] - first[1]
    charges = (Charge.query.filter(_of(Charge, vehicle_id),
                                   Charge.date >= first[0].date()).all())
    kwh = sum(c.kwh_loaded or 0 for c in charges)
    res['charges_kwh'] = kwh
    stored_plug = 0.0
    if battery_kwh and first[2] is not None and newest[2] is not None:
        with_loss = [c for c in charges if c.kwh_loaded and c.loss_kwh is not None
                     and 0 <= c.loss_kwh < c.kwh_loaded]
        eff = 0.9
        if with_loss:
            tot = sum(c.kwh_loaded for c in with_loss)
            eff = sum(c.kwh_loaded - c.loss_kwh for c in with_loss) / tot if tot else 0.9
        eff = min(max(eff, 0.7), 1.0)
        stored = (float(newest[2]) - float(first[2])) / 100.0 * float(battery_kwh)
        stored_plug = stored / eff
        if kwh - stored_plug < 0.3 * kwh:
            stored_plug = 0.0
    consumed = kwh - stored_plug
    share = consumed / kwh if kwh > 0 else 0.0
    res['stored_kwh'] = round(stored_plug, 2)
    res['km'] = float(km) if km > 0 else 0.0
    res['kwh'] = consumed
    res['cost'] = sum(c.total_cost or 0 for c in charges) * share
    res['co2'] = sum(c.co2_kg or 0 for c in charges) * share
    if km >= MIN_BASIS_KM and consumed > 0:
        per100 = consumed / km * 100
        lo, hi = PLAUSIBLE_KWH_PER_100KM
        if lo <= per100 <= hi:
            res['ok'] = True
            res['km_per_kwh'] = km / consumed
    return res
