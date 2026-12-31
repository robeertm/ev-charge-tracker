"""What the pages show and save about fuel prices (plan S7).

* the one-time window after the update (``AppConfig`` mark ``fuel_intro_v1``:
  ``due`` = installation that had charges when this version first started,
  ``fresh`` = it had none, ``shown`` = the window was opened once);
* the narrow line in the report while nothing was worked out yet;
* the section "Fuel prices" in Settings.

Nothing here talks to the network. The Tankerkönig key is written only, never
handed back to a page.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Optional

from . import backfill, core

logger = logging.getLogger(__name__)

MARK = 'fuel_intro_v1'
KEY_NAME = 'tankerkoenig_key'
KEY_SWITCH = 'tankerkoenig_enabled'
KEY_RE = re.compile(r'^[A-Za-z0-9-]{10,64}$')
L100_MIN, L100_MAX = 1.0, 40.0

#: the area a source covers, as shown next to its name ('' = the whole world)
AREA = {'eu_oil_bulletin': 'EU', 'uk_desnz': 'GB', 'us_eia': 'US', 'ca_statcan': 'CA',
        'nz_mbie': 'NZ', 'jp_anre': 'JP', 'my_datagov': 'MY', 'fr_prix_carburants': 'FR',
        'es_miteco': 'ES', 'it_mimit': 'IT', 'worldbank': '', 'estimate': ''}


class Invalid(ValueError):
    """A value the user typed cannot be taken; ``args[0]`` names it."""


def _get(key: str, default: str = '') -> str:
    from models.database import AppConfig
    return AppConfig.get(key, default) or default


def _has_charges() -> bool:
    from models.database import Charge, db
    return db.session.query(Charge.id).first() is not None


def _has_position() -> bool:
    from models.database import Charge, db
    return (db.session.query(Charge.id)
            .filter(Charge.location_lat.isnot(None), Charge.location_lon.isnot(None))
            .first()) is not None


# ── the one-time window ─────────────────────────────────────────────────
def at_boot() -> None:
    """Decide once, at the first start of a version with fuel prices: an
    installation with charges gets the window; a new one has nothing to
    confirm and works prices out as charges arrive."""
    from models.database import AppConfig
    if AppConfig.get(MARK):
        return
    if _has_charges():
        AppConfig.set(MARK, 'due')
    else:
        AppConfig.set(MARK, 'fresh')
        backfill.give_consent()


def due() -> bool:
    return _get(MARK) == 'due' and not backfill.env_disabled()


def claim() -> bool:
    """The page is about to open the window. True for exactly one caller,
    also across tabs and workers."""
    from models.database import AppConfig, db
    if not due():
        return False
    n = (AppConfig.query.filter_by(key=MARK, value='due')
         .update({'value': 'shown'}, synchronize_session=False))
    db.session.commit()
    return n == 1


# ── the line in the report ──────────────────────────────────────────────
def line() -> Optional[dict]:
    """``None`` = no line. ``ask``: nothing was confirmed yet, so the button
    opens the window (fuel, country) instead of starting straight away."""
    if backfill.env_disabled() or not _has_charges():
        return None
    st = backfill.status()
    if not st['running']:
        if st['finished_at'] and not st['stopped_by_user']:
            return None
        if st['consent']['state'] != 'pending' and not st['stopped_by_user']:
            return None
    return {'running': bool(st['running']),
            'ask': st['consent']['state'] == 'pending'}


# ── what the window and the settings show ───────────────────────────────
def vehicles() -> list:
    """The cars whose comparison matters: every car that is not archived and
    every car with charges."""
    from models.database import Charge, Vehicle, db
    from services import vehicle_figures as VF
    from services.car_names import pretty
    from services.start_guide import car_name
    used = {r[0] for r in db.session.query(Charge.vehicle_id).distinct().all()}
    out = []
    for v in Vehicle.query.order_by(Vehicle.is_archived, Vehicle.id).all():
        if v.is_archived and v.id not in used:
            continue
        model = VF.fossil_l_per_100km(v)
        wltp = VF.fossil_g_per_km(v) / VF.FOSSIL_G_PER_L100[model['fuel']]
        label = ''
        if v.fossil_ref_source in ('catalog', 'auto') and v.fossil_ref_label:
            label = pretty(v.fossil_ref_label)
        out.append({'id': v.id, 'name': car_name(v), 'archived': bool(v.is_archived),
                    'fuel': model['fuel'], 'label': label,
                    'typed': v.fossil_l_per_100km, 'auto_l': round(wltp, 1),
                    'litres': model['l']})
    return out


def country_guess(languages=None) -> str:
    """The saved home, else where most located charges were, else what the
    browser language or the currency suggests."""
    from models.database import Charge
    from services import geo_region, units
    home = geo_region.get_home()[0]
    if home:
        return home
    found: Counter = Counter()
    q = (Charge.query.filter(Charge.location_lat.isnot(None), Charge.location_lon.isnot(None))
         .order_by(Charge.date.desc()).limit(40))
    for c in q.all():
        cc = geo_region.region_of(c)[0]
        if cc:
            found[cc] += 1
    if found:
        return found.most_common(1)[0][0]
    return geo_region.suggest_home(languages, _get('currency') or units.get_currency()) or ''


def key_state() -> dict:
    from .sources import tankerkoenig
    st = tankerkoenig.status()
    return {'set': st['key_set'], 'on': st['switch'], 'env_off': st['env_disabled'],
            'link': tankerkoenig.PAGE_URL}


def intro_context(languages=None) -> dict:
    """Everything the window shows."""
    from services import geo_region, vehicle_figures as VF
    ask = not _has_position()
    country = country_guess(languages)
    home_cc, home_reg = geo_region.get_home()
    return {'due': due(), 'vehicles': vehicles(), 'ask_country': ask,
            'country': country, 'region': home_reg or '',
            'countries': geo_region.countries() if ask else [],
            'fuels': list(VF.FOSSIL_FUELS), 'fixed_price': VF.fuel_price()[0],
            'key': key_state()}


def _stamp_per_source() -> dict:
    from sqlalchemy import func
    from models.database import FuelPrice, db
    rows = (db.session.query(FuelPrice.source, func.max(FuelPrice.period_start),
                             func.max(FuelPrice.fetched_at))
            .group_by(FuelPrice.source).all())
    return {r[0]: (r[1], r[2]) for r in rows}


def source_rows() -> list:
    """Every price source with licence, switch and when it was last asked."""
    from .sources import ADAPTERS, STATION_ADAPTERS, estimate, runner
    stamps = _stamp_per_source()
    state = runner.read_state()
    station_state = (backfill.load_state().get('fetch') or {}).get('stations') or {}
    off = core.disabled_sources()
    out = []
    for mod in list(ADAPTERS) + list(STATION_ADAPTERS) + [estimate]:
        src = mod.SOURCE
        meta = mod.META
        newest, fetched = stamps.get(src, (None, None))
        failed = ((state.get(src) or {}).get('last_result') == 'failed'
                  or (station_state.get(src) or {}).get('result') == 'failed')
        out.append({'name': src, 'title': meta.get('name') or src, 'link': meta.get('link'),
                    'licence': meta.get('license') or '', 'area': AREA.get(src, ''),
                    'on': src not in off, 'newest': newest, 'fetched': fetched,
                    'failed': failed})
    return out


def settings_context(languages=None) -> dict:
    from services import vehicle_figures as VF
    from .sources import runner
    price, how = VF.fuel_price()
    return {'vehicles': vehicles(), 'fuels': list(VF.FOSSIL_FUELS),
            'fixed': _get('fuel_price_fallback'), 'fixed_now': price, 'fixed_how': how,
            'real': VF.real_surcharge(), 'real_link': VF.REAL_SOURCE_LINK,
            'weekly': runner._setting('fuel_prices_auto', 'true') != 'false',
            'env_off': backfill.env_disabled(), 'prices_env_off': runner.env_disabled(),
            'sources': source_rows(), 'key': key_state()}


# ── saving ──────────────────────────────────────────────────────────────
def _number(raw, lo: float, hi: float, name: str) -> Optional[float]:
    s = str(raw or '').strip().replace(',', '.')
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        raise Invalid(name) from None
    if not lo <= v <= hi:
        raise Invalid(name)
    return v


def _check_key(raw) -> str:
    key = str(raw or '').strip()
    if key and not KEY_RE.match(key):
        raise Invalid('key')
    return key


def _set_home(country, region) -> None:
    from services import geo_region
    try:
        geo_region.set_home(country, region)
    except ValueError:
        raise Invalid('country') from None


def _store_key(key: str) -> None:
    from models.database import AppConfig
    AppConfig.set(KEY_NAME, key)
    AppConfig.set(KEY_SWITCH, 'true')


def _set_fuel(vehicle, fuel: str) -> None:
    from services import ice_web, vehicle_figures as VF
    if fuel != VF.fossil_fuel(vehicle) and vehicle.fossil_ref_source == 'auto':
        ice_web.choose_again(vehicle, fuel)
    else:
        vehicle.fossil_ref_fuel = fuel


def _mirror_cars(cars) -> None:
    """The single-car code paths still read the flat AppConfig copy."""
    from services import ice_web
    for v in cars:
        ice_web._mirror(v)


def save_intro(data: dict) -> None:
    """The confirmation of the window: fuel per car, home only when it was
    asked for, an own Tankerkönig key. Checked first, written after."""
    from models.database import Vehicle, db
    from services import vehicle_figures as VF
    fuels = data.get('vehicles') if isinstance(data.get('vehicles'), dict) else {}
    chosen = []
    for vid, fuel in fuels.items():
        v = db.session.get(Vehicle, int(vid)) if str(vid).isdigit() else None
        if v is None or fuel not in VF.FOSSIL_FUELS:
            raise Invalid('fuel')
        chosen.append((v, fuel))
    key = _check_key(data.get('key'))
    country = str(data.get('country') or '').strip()
    if country:
        _set_home(country, str(data.get('region') or '').strip())
    for v, fuel in chosen:
        _set_fuel(v, fuel)                # also when unchanged: confirmed
    db.session.commit()
    _mirror_cars([v for v, _fuel in chosen])
    if key:
        _store_key(key)


def save_settings(form) -> None:
    """The section in Settings. Checked first, written after."""
    from models.database import AppConfig, Vehicle, db
    from services import vehicle_figures as VF
    cars = []
    for v in Vehicle.query.all():
        fuel = form.get('fuel_%d' % v.id)
        if fuel is None:
            continue
        if fuel not in VF.FOSSIL_FUELS:
            raise Invalid('fuel')
        litres = _number(form.get('l100_%d' % v.id), L100_MIN, L100_MAX, 'litres')
        cars.append((v, fuel, litres))
    fixed = _number(form.get('fixed_price'), 0.01, core.MAX_PRICE, 'price')
    pct = _number(form.get('real_pct'), 0, VF.REAL_PCT_MAX, 'pct')
    key = _check_key(form.get('tk_key'))
    if 'home_country' in form:
        _set_home(form.get('home_country', ''), form.get('home_region', ''))

    for v, fuel, litres in cars:
        if fuel != VF.fossil_fuel(v):
            _set_fuel(v, fuel)
        if litres != v.fossil_l_per_100km:
            v.fossil_l_per_100km = litres
    db.session.commit()
    _mirror_cars([v for v, _fuel, _litres in cars])
    AppConfig.set('fuel_price_fallback', '' if fixed is None else '%g' % fixed)
    AppConfig.set(VF.REAL_USE_KEY, 'true' if form.get('real_on') else 'false')
    AppConfig.set(VF.REAL_PCT_KEY, '' if pct is None else '%g' % pct)
    AppConfig.set('fuel_prices_auto', 'true' if form.get('weekly') else 'false')

    listed = set(form.getlist('source_listed'))
    if listed:
        before = core.disabled_sources()
        after = (before - listed) | (listed - set(form.getlist('source_on')))
        if after != before:
            AppConfig.set(core.OFF_KEY, ','.join(sorted(after)))
            core.bump_generation()

    if form.get('tk_remove'):
        AppConfig.set(KEY_NAME, '')
        AppConfig.set(KEY_SWITCH, 'false')
    elif key:
        _store_key(key)
    elif 'tk_listed' in form:
        AppConfig.set(KEY_SWITCH, 'true' if form.get('tk_on') else 'false')
