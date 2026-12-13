"""Suggest comparable fuel cars for an electric car.

Two halves:

* ``ev_profile`` - what the tracker knows about the user's own car: power
  (kW), curb weight, wheelbase, drive and body. It takes what the user typed
  on the vehicle first, then the bundled open-ev-data table
  (``services/vehicle/ev_specs_service``) for the car's make and model. When
  that table lists several versions with different power, the profile says
  so (``variants``) and the dialog asks which one it is.

* ``suggest`` - the three closest fuel cars from the downloaded catalogue
  (``services/ice_catalog``):
    - power within a band around the electric car's power (+-20 %, widened
      to 30 / 45 % when fewer than three models fit),
    - similar mass: an electric car carries its battery, so it is compared
      with a fuel car about 3.5 kg per kWh of battery lighter (plus the 75 kg
      driver the source includes),
    - similar size via the wheelbase when both sides know it,
    - the same body class (SUV / car / van) when both sides know it; the
      EEA table has no body, the fallback table has one,
    - a fuel car stronger than the electric car counts as further away than
      an equally distant weaker one: a stronger comparison car would make
      the saving look better than it is,
    - one row per make and model, different makes first.
  Each suggestion says why (``reasons``). Neither source has the drive type,
  so an all-wheel-drive electric car is matched on power, mass and body.
"""
from __future__ import annotations

import math
import re
from typing import Optional

from services.car_names import pretty

BANDS = (0.20, 0.30, 0.45)
MASS_PER_BATTERY_KWH = 3.5     # kg an electric car is heavier per kWh of battery
DRIVER_KG = 75.0               # the source's mass in running order includes a driver
DEFAULT_BATTERY_KWH = 60.0
W_POWER, W_MASS, W_SIZE, W_POPULAR = 1.0, 0.6, 0.4, 0.015
REASON_MASS = 0.12             # within 12 % → "similar mass"
REASON_SIZE = 0.05             # within 5 % → "similar size"
W_BODY = 0.15                  # other body class (both known)
STRONGER = 1.5                 # power distance factor for a stronger fuel car
# body style of the spec table → coarse class shared with the catalogue
_EV_BODY = {
    'suv': 'suv', 'crossover': 'suv', 'suv_coupe': 'suv', 'mini_suv': 'suv',
    'sedan': 'car', 'hatchback': 'car', 'fastback': 'car', 'coupe': 'car',
    'convertible': 'car', 'shooting_brake': 'car', 'wagon': 'car', 'estate': 'car',
    'van': 'van', 'mpv': 'van', 'minivan': 'van',
}


def body_class(body) -> Optional[str]:
    b = str(body or '').strip().lower()
    return _EV_BODY.get(b) or (b if b in ('suv', 'car', 'van') else None)


def _f(v) -> Optional[float]:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def _spec_rows(brand: str, model: str) -> list:
    try:
        from services.vehicle.ev_specs_service import search
    except Exception:  # pragma: no cover
        return []
    from services import ev_name_hints as NH
    brand, model = (brand or '').strip(), (model or '').strip()
    if not brand and not model:
        return []
    # The name is cleaned first: "Hyundai Ioniq 5 AWD LR 72,6kWh MY21" is the
    # model "ioniq 5" plus hints (the hints are applied in ``ev_profile``).
    # A model typed with its year may hit only a model-year row that carries
    # no power yet; the same version of other years usually has it. So: the
    # make with the plain model, then the plain model alone - the first set
    # that knows a power wins. Only whole words count, so "ioniq 5" never
    # returns the "ioniq 6 2025" rows.
    core, _hints = NH.parse_name(brand, model)
    no_year = ' '.join(w for w in model.split() if not re.fullmatch(r'(19|20)\d\d', w))
    queries = []        # (query, whole words of the plain model it must match)
    for q, strict in (('%s %s' % (brand, core), core), (core, core),
                      ('%s %s' % (brand, model), ''), (model, ''),
                      ('%s %s' % (brand, no_year), ''), (no_year, '')):
        q = q.strip()
        if q and q not in [x[0] for x in queries]:
            queries.append((q, strict))
    first = []
    for q, strict in queries:
        hits = [r for r in search(q, limit=120)
                if not strict or NH.word_match(strict, r.get('model', ''), r.get('make', ''))]
        if any(r.get('power_kw') for r in hits):
            return hits
        first = first or hits
    return first or NH.builtin_rows(brand, model)


def ev_profile(vehicle=None, *, brand=None, model=None, variant=None,
               power_kw=None, curb_kg=None, battery_kwh=None) -> dict:
    """What we know about the electric car. Arguments override the vehicle."""
    if vehicle is not None:
        brand = brand if brand is not None else vehicle.brand
        model = model if model is not None else vehicle.model
        power_kw = power_kw if power_kw is not None else getattr(vehicle, 'power_kw', None)
        curb_kg = curb_kg if curb_kg is not None else getattr(vehicle, 'curb_kg', None)
        battery_kwh = battery_kwh if battery_kwh is not None else (
            vehicle.battery_kwh_gross or vehicle.battery_kwh)
    power_kw, curb_kg, battery_kwh = _f(power_kw), _f(curb_kg), _f(battery_kwh)
    prof = {'brand': brand or '', 'model': model or '', 'power_kw': power_kw,
            'curb_kg': curb_kg, 'battery_kwh': battery_kwh, 'wheelbase_mm': None,
            'drive': None, 'body': None, 'source': 'input' if power_kw else None,
            'variants': [], 'variant': None}
    from services import ev_name_hints as NH
    _core, hints = NH.parse_name(brand, model)
    battery_kwh = battery_kwh or hints.get('battery_kwh')
    prof['battery_kwh'] = battery_kwh
    rows = [r for r in _spec_rows(brand, model) if r.get('power_kw')]
    if variant:
        picked = [r for r in rows if r.get('variant') == variant]
        rows = picked or rows
    if battery_kwh and len(rows) > 1:
        near = [r for r in rows if r.get('net_kwh') and abs(r['net_kwh'] - battery_kwh) <= 1.5
                or r.get('gross_kwh') and abs(r['gross_kwh'] - battery_kwh) <= 1.5]
        rows = near or rows
    if len(rows) > 1 and not variant:
        # what the name itself says: "AWD", "RWD", "Long Range", "SR"
        notes = []
        if hints.get('drive'):
            same = [r for r in rows if r.get('drive') == hints['drive']]
            if same:
                rows = same
                notes.append(hints['drive'])
        if len(rows) > 1 and hints.get('long'):
            lng = [r for r in rows if 'long' in str(r.get('variant') or '').lower()]
            if not lng:
                top = max((r.get('gross_kwh') or r.get('net_kwh') or 0) for r in rows)
                lng = [r for r in rows if (r.get('gross_kwh') or r.get('net_kwh') or 0) == top]
            if lng:
                rows = lng
                notes.append('long range')
        if len(rows) > 1 and hints.get('standard'):
            std = [r for r in rows if 'standard' in str(r.get('variant') or '').lower()]
            if std:
                rows = std
                notes.append('standard range')
        if notes:
            prof['name_hints'] = notes
    if power_kw:
        # the user's figure decides; the table only adds what is missing
        close = [r for r in rows if abs(r['power_kw'] - power_kw) <= max(5.0, 0.05 * power_kw)]
        rows = close
    powers = sorted({r['power_kw'] for r in rows})
    if rows and len(powers) == 1:
        r = rows[0]
        prof['power_kw'] = prof['power_kw'] or r['power_kw']
        prof['curb_kg'] = prof['curb_kg'] or _f(r.get('curb_kg'))
        prof['wheelbase_mm'] = _f(r.get('wheelbase_mm'))
        prof['drive'] = r.get('drive')
        prof['body'] = r.get('body')
        prof['battery_kwh'] = prof['battery_kwh'] or _f(r.get('gross_kwh') or r.get('net_kwh'))
        prof['variant'] = r.get('variant') if len(rows) == 1 or variant else None
        prof['source'] = prof['source'] or ('builtin' if r.get('builtin') else 'spec')
    elif len(powers) > 1:
        seen = set()
        # newest model year first, so each version is offered once with its
        # latest figures
        for r in sorted(rows, key=lambda r: r.get('variant') or '', reverse=True):
            name = (r.get('variant') or '').split(' · ', 1)[-1]
            k = (r['power_kw'], r.get('drive'), name)
            if k in seen:
                continue
            seen.add(k)
            prof['variants'].append({'variant': r.get('variant'), 'name': name,
                                     'power_kw': r['power_kw'],
                                     'drive': r.get('drive'), 'curb_kg': r.get('curb_kg'),
                                     'net_kwh': r.get('net_kwh')})
        prof['variants'].sort(key=lambda v: (v['power_kw'], v.get('variant') or ''))
    return prof


def auto_profile(vehicle) -> tuple[dict, str]:
    """The profile the *automatic* choice works with, and how it got its power.

    ``ev_profile`` asks the owner when a model has versions with different
    power. The automatic choice cannot ask, and a car without a power must not
    silently stay on the EU mean either. So: the power comes from (1) the
    value entered on the car, (2) the spec table narrowed down by the name
    and battery size ("AWD", "Long Range", "72,6 kWh"), (3) the built-in
    table of common cars. When versions of different power remain, the
    weakest one is taken - a stronger comparison car would make the saving
    look better than it is - and the reason says so.
    """
    prof = ev_profile(vehicle)
    if prof.get('power_kw'):
        how = {'input': 'power entered on the car', 'builtin': 'built-in table of common cars'}.get(
            prof.get('source'), 'spec table')
        if prof.get('name_hints'):
            how += ' narrowed by the name (%s)' % ', '.join(prof['name_hints'])
        return prof, how
    vs = prof.get('variants') or []
    if vs:
        low = min(vs, key=lambda v: (v['power_kw'], v.get('variant') or ''))
        picked = ev_profile(vehicle, variant=low.get('variant'))
        if not picked.get('power_kw'):
            picked['power_kw'] = low['power_kw']
            picked['drive'] = picked.get('drive') or low.get('drive')
            picked['curb_kg'] = picked.get('curb_kg') or _f(low.get('curb_kg'))
        picked['source'] = picked.get('source') or 'spec'
        return picked, ('lowest of %d versions (%s kW), the model name does not tell which one'
                        % (len(vs), '/'.join(str(int(v['power_kw'])) for v in
                                             sorted(vs, key=lambda v: v['power_kw']))))
    return prof, ''


def target_mass(profile: dict) -> Optional[float]:
    curb = _f(profile.get('curb_kg'))
    if not curb:
        return None
    batt = _f(profile.get('battery_kwh')) or DEFAULT_BATTERY_KWH
    return curb + DRIVER_KG - MASS_PER_BATTERY_KWH * batt


def _dist(a, b):
    return abs(math.log(a / b)) if a and b else None


def suggest(profile: dict, catalog_rows: list, n: int = 3) -> list:
    """Up to ``n`` comparable fuel cars, best first. Empty when the power of
    the electric car is unknown or the catalogue is empty."""
    kw0 = _f(profile.get('power_kw'))
    if not kw0 or not catalog_rows:
        return []
    kg0 = target_mass(profile)
    wb0 = _f(profile.get('wheelbase_mm'))
    body0 = body_class(profile.get('body'))
    best = {}
    for band in BANDS:
        best = {}
        lo, hi = kw0 * (1 - band), kw0 * (1 + band)
        for r in catalog_rows:
            kw = _f(r.get('kw'))
            if not kw or kw < lo or kw > hi or not _f(r.get('co2')):
                continue
            score = W_POWER * _dist(kw, kw0) * (STRONGER if kw > kw0 else 1.0)
            body = body_class(r.get('body'))
            same_body = None
            if body0 and body:
                same_body = body == body0
                if not same_body:
                    score += W_BODY
            dm = _dist(_f(r.get('kg')), kg0)
            if dm is not None:
                score += W_MASS * dm
            elif kg0:
                score += W_MASS * 0.15          # unknown mass: a mild penalty
            ds = _dist(_f(r.get('wb')), wb0)
            if ds is not None:
                score += W_SIZE * ds
            score -= W_POPULAR * math.log10((r.get('n') or 0) + 1)
            key = (_k(r.get('make')), _k(r.get('model')))
            if key not in best or score < best[key][0]:
                best[key] = (score, r, dm, ds, same_body)
        if len(best) >= n:
            break
    ranked = sorted(best.values(), key=lambda t: t[0])
    picked, makes = [], set()
    for t in ranked:                       # different makes first
        if len(picked) >= n:
            break
        mk = _k(t[1].get('make'))
        if mk not in makes:
            picked.append(t)
            makes.add(mk)
    for t in ranked:                       # then fill up
        if len(picked) >= n:
            break
        if t not in picked:
            picked.append(t)
    picked.sort(key=lambda t: t[0])
    out = []
    for score, r, dm, ds, same_body in picked:
        reasons = [{'code': 'power', 'ice_kw': int(round(r['kw'])), 'ev_kw': int(round(kw0))}]
        if dm is not None and dm <= REASON_MASS:
            reasons.append({'code': 'mass'})
        if ds is not None and ds <= REASON_SIZE:
            reasons.append({'code': 'size'})
        if same_body:
            reasons.append({'code': 'body', 'body': body0})
        kw = r.get('kw')
        out.append({
            'label': ('%s %s' % (pretty(r.get('make') or ''), pretty(r.get('model') or ''))).strip(),
            'make': r.get('make'), 'model': r.get('model'), 'fuel': r.get('fuel'),
            'kw': kw, 'ps': int(round(kw * 1.35962)) if kw else None,
            'kg': r.get('kg'), 'wb': r.get('wb'), 'body': r.get('body'),
            'co2_g_km': int(round(r['co2'])), 'year': r.get('year'), 'n': r.get('n'),
            'reasons': reasons, 'score': round(score, 4),
        })
    return out


def _k(text) -> str:
    return ' '.join(str(text or '').lower().split())
