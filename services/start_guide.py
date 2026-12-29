# -*- coding: utf-8 -*-
"""The start page of an installation without data: three steps (connect the
car, price of electricity, first charge or an import) and what the car will
roughly cost, estimated from the first page on.

A step is done when the thing itself exists, never because a button was
pressed: a connected car, a price, a charge. Looking at the page stores nothing
(tests/test_reads_have_no_effect.py); that it was seen comes as a POST of its
own. Each step can be skipped and taken
up again later. As soon as there is anything to show, the dashboard takes the
page's place; what is still open then stands in one line above it, and only
where the start page was seen before. An installation that already had data
never meets any of this.
"""
from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)

STEPS = ('car', 'price', 'charge')
SKIP_KEY = 'start_skipped'
SEEN_KEY = 'start_guide'            # 'open' once the page was shown, 'closed' when dismissed
#: Name the app gives the first car before anybody named one (app.py).
SEED_NAME = 'Mein Auto'
#: Share of the energy at the socket that arrives in the battery.
SOCKET_SHARE = 0.90
MAX_PRICE = 100000.0


# ── the car ───────────────────────────────────────────────────────────
def connected(v) -> bool:
    """Has this car everything its brand needs to answer? A stored token or
    password, or what the brand asks for instead (some have no password)."""
    if v is None or not (v.api_brand or '').strip():
        return False
    if (v.api_password or '').strip():
        return True
    from services.vehicle.catalog import credentials_present
    return credentials_present(v.api_brand, v.api_username or '', '', v.api_vin or '',
                               v.api_pin or '', v.api_region or '')


def _cars():
    from models.database import Vehicle
    return Vehicle.query.filter_by(is_archived=False).order_by(Vehicle.id.asc()).all()


def placeholder():
    """The car every installation starts with, as long as it is only that: one
    car, no brand, no model, no access, no row of any kind. The first real car
    takes its place instead of standing next to an empty one."""
    from models.database import (Charge, MaintenanceEntry, ParkingEvent, ThgQuota, Vehicle,
                                 VehicleSync, VehicleTrip)
    cars = Vehicle.query.limit(2).all()
    if len(cars) != 1:
        return None
    v = cars[0]
    if any((getattr(v, k, None) or '') for k in ('api_brand', 'api_username', 'api_password',
                                                 'api_vin', 'brand', 'model')):
        return None
    for m in (Charge, VehicleSync, VehicleTrip, ParkingEvent, MaintenanceEntry, ThgQuota):
        if m.query.filter(m.vehicle_id == v.id).first() is not None:
            return None
    return v


def adopt_placeholder():
    """The placeholder, ready to become the car somebody is adding, or None."""
    v = placeholder()
    if v is not None:
        # the build's reference figure was never chosen by anybody
        v.fossil_co2_per_km = None
        v.is_archived = False
    return v


def car_name(v) -> str:
    """The name of a car for the page: "My car" in the page language as long
    as it is the first car of the installation and nobody has named it."""
    from services.i18n import t
    name = getattr(v, 'name', None) or ''
    if name == SEED_NAME and not any(getattr(v, k, None) for k in ('api_brand', 'brand', 'model')):
        return t('start.my_car')
    return name


def brands():
    """(key, label) of every brand offered to somebody starting today."""
    from services.vehicle.catalog import BRANDS
    rows = [(b.key, b.label) for b in BRANDS if not b.legacy]
    return sorted(rows, key=lambda r: r[1].lower())


# ── the price ─────────────────────────────────────────────────────────
def _home_names():
    """"Home / private" in every language of the app: the name the price at
    home is filed under depends on the language it was typed in."""
    from services.i18n import SUPPORTED_LANGUAGES, _load_lang
    out = []
    for code, _label in SUPPORTED_LANGUAGES:
        name = (_load_lang(code) or {}).get('set.op_home_private')
        if name and name.strip() not in out:
            out.append(name.strip())
    return out


def _price_map():
    from models.database import AppConfig
    try:
        m = json.loads(AppConfig.get('operator_prices', '{}') or '{}')
    except (TypeError, ValueError):
        return {}
    return m if isinstance(m, dict) else {}


def home_price():
    """The price per kWh at home somebody typed in, or None."""
    m = _price_map()
    for name in _home_names():
        try:
            p = float(m.get(name) or 0)
        except (TypeError, ValueError):
            continue
        if p > 0:
            return p
    return None


def _any_price() -> bool:
    if home_price() is not None or _price_map():
        return True
    from models.database import TariffPrice
    return TariffPrice.query.filter(TariffPrice.per_kwh > 0).first() is not None


def _suggest(cc, code):
    """One country of the list: the usual household price as it is typed."""
    from services import typical_values, units
    p = typical_values.electricity('AC', cc or None, code)[0]
    text = '%g' % (p or 0)
    return {'cc': cc, 'price': text, 'nd': len(text.partition('.')[2]), 'code': code,
            'sign': units.CURRENCIES[code]}


def _country():
    from services import charge_prices, geo_region, typical_values, units
    cc = geo_region.get_home()[0]
    if cc:
        return cc
    try:
        from flask import request
        langs = [l for l, _q in request.accept_languages]
    except Exception:
        langs = []
    cc = units.country_of(langs)
    if cc:
        return cc
    cc = typical_values.country()
    if cc in charge_prices.countries():         # not "EU", the average
        return cc
    from services.i18n import get_language
    # "fr" alone names no country; its largest one is still the best guess
    lang = get_language()
    return lang.upper() if units.get_currency() == 'EUR' and lang in ('de', 'fr', 'es', 'it', 'nl') else None


def _currency_for(cc):
    """The currency prices of this country are typed in: its own where the app
    offers it, else the one the app counts in."""
    from services import units
    own = units.COUNTRY_CURRENCY.get((cc or '').upper())
    return own if own in units.CURRENCIES else units.get_currency()


def _may_change_currency() -> bool:
    """Only while no amount has been entered: money is never converted."""
    from models.database import Charge
    return not _any_price() and Charge.query.first() is None


def price_choices():
    """[{cc, price, nd, code, sign}] for the country list, price as typed."""
    from services import charge_prices, units
    free = _may_change_currency()
    return [_suggest(cc, _currency_for(cc) if free else units.get_currency())
            for cc in charge_prices.countries()]


def save_price(raw, country):
    """Store the price at home (and the country it was chosen for)."""
    from models.database import AppConfig
    from services import charge_prices, geo_region, tariff_store, units
    from services.i18n import t
    try:
        p = float(str(raw or '').strip().replace(' ', '').replace(',', '.'))
    except ValueError:
        return False
    if not 0 < p <= MAX_PRICE:                  # nan fails both comparisons
        return False
    cc = (country or '').strip().upper()
    if cc in charge_prices.countries():
        code = _currency_for(cc)
        if code != units.get_currency() and _may_change_currency():
            AppConfig.set('currency', code)
        if cc != geo_region.get_home()[0]:
            geo_region.set_home(cc)
    m = _price_map()
    key = next((n for n in _home_names() if n in m), t('set.op_home_private'))
    m[key] = round(p, 4)
    AppConfig.set('operator_prices', json.dumps(m))
    try:
        tariff_store.sync_flat_prices(m)
    except Exception as e:
        from models.database import db
        db.session.rollback()
        logger.warning('price at home not mirrored into the tariffs: %s', e)
    return True


# ── what to expect ────────────────────────────────────────────────────
def expect(vehicle):
    """Estimated figures of a car that has not driven yet: per km and for one
    full battery. Always answers; every number is a guess and shown as one."""
    from services import typical_values as typ
    from services.vehicle_figures import battery_basis, fossil_g_per_km, ice_cost_model
    cap, basis = battery_basis(vehicle)
    cons = typ.consumption(cap, getattr(vehicle, 'brand', None), getattr(vehicle, 'model', None))
    socket = cons / 100.0 / SOCKET_SHARE        # kWh from the socket per km
    own = home_price()
    price = own if own is not None else typ.electricity('AC', _country())[0]
    ice = ice_cost_model(vehicle)['cost_per_100km'] / 100.0
    return {'cap': cap, 'typical_car': basis in ('default', 'class'), 'own_price': own is not None,
            'price': price, 'cost_km': socket * price, 'ice_km': ice,
            'range_km': cap / cons * 100.0, 'full_kwh': cap / SOCKET_SHARE,
            'full_cost': cap / SOCKET_SHARE * price,
            'co2_km': fossil_g_per_km(vehicle) / 1000.0 - socket * typ.grid_kg_per_kwh(_country())}


def fresh() -> bool:
    """Nothing at all recorded, for no car. (One car without data next to
    others that have some is no reason for a start page.)"""
    from datetime import date
    from models.database import Charge
    from services import drive_cost
    return Charge.query.first() is None and drive_cost.window(date.min, date.today(), None)['km'] < 1


# ── the steps ─────────────────────────────────────────────────────────
def skipped():
    from models.database import AppConfig
    raw = (AppConfig.get(SKIP_KEY, '') or '').split(',')
    return [s for s in STEPS if s in raw]


def set_skipped(step, on=True):
    from models.database import AppConfig
    if step not in STEPS:
        return
    now = set(skipped())
    now.add(step) if on else now.discard(step)
    AppConfig.set(SKIP_KEY, ','.join(s for s in STEPS if s in now))


def _steps():
    from models.database import Charge
    cars = _cars()
    done = {'car': any(connected(v) for v in cars), 'price': _any_price(),
            'charge': Charge.query.first() is not None}
    skip = skipped()
    return cars, {s: 'done' if done[s] else ('skipped' if s in skip else 'open') for s in STEPS}


def page(vehicle=None):
    """Everything the start page shows."""
    from models.database import AppConfig
    from services import units
    cars, state = _steps()
    choices = price_choices()
    cc = _country()
    chosen = next((c for c in choices if c['cc'] == cc), None)
    if chosen is None:
        cc, chosen = '', _suggest('', units.get_currency())
    return {'seen': bool(AppConfig.get(SEEN_KEY)), 'state': state, 'done': sum(1 for s in state.values() if s == 'done'),
            'open': sum(1 for s in state.values() if s == 'open'),
            'car': next((v for v in cars if connected(v)), None),
            'waiting': next((v for v in cars if (v.api_brand or '').strip() and not connected(v)), None),
            'brands': brands(), 'choices': choices, 'country': cc, 'suggest': chosen,
            'home_price': home_price(), 'expect': expect(vehicle or (cars[0] if cars else None))}


def rest():
    """The open steps for the line above the dashboard, or None. Only where
    the start page was shown before and nobody closed the line."""
    from models.database import AppConfig
    if AppConfig.get(SEEN_KEY) != 'open':
        return None
    state = _steps()[1]
    # charges come by themselves once a car is connected
    left = [s for s in STEPS if state[s] == 'open' and not (s == 'charge' and state['car'] == 'done')]
    return left or None


def register(app, t):
    from flask import flash, redirect, request

    app.jinja_env.globals['car_name'] = car_name

    @app.route('/start/seen', methods=['POST'])
    def start_seen():
        # sent by the start page itself; "closed" is never opened again
        from models.database import AppConfig
        if not AppConfig.get(SEEN_KEY):
            AppConfig.set(SEEN_KEY, 'open')
        return '', 204

    @app.route('/start/price', methods=['POST'])
    def start_price():
        if save_price(request.form.get('price'), request.form.get('country')):
            set_skipped('price', False)
        else:
            flash(t('start.price_bad'), 'warning')
        return redirect('/')

    @app.route('/start/skip', methods=['POST'])
    def start_skip():
        set_skipped(request.form.get('step', ''), request.form.get('undo') != '1')
        return redirect('/')

    @app.route('/start/close', methods=['POST'])
    def start_close():
        from models.database import AppConfig
        AppConfig.set(SEEN_KEY, 'closed')
        return redirect('/')
