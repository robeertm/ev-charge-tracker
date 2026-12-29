# -*- coding: utf-8 -*-
"""Built-in standard values for an installation where nobody entered anything.

A tracker that only knows kilometres and a state of charge can still say what
driving cost, about. These are the numbers for that: a price of electricity
per country, the battery and the consumption of a car by its model or, when
the model is unknown, by its class. Everything here is an estimate, is shown
as one, works without the network and gives way to any real figure.

The price of electricity is not kept here: ``services/charge_prices.py`` has
the one table, shared with the estimated price of a charge.
"""
from __future__ import annotations

from datetime import date

#: A litre of petrol in other currencies than the euro, rounded national
#: averages of 2026: only for the comparison with a combustion car, until the
#: user sets a price.
FUEL_PRICE = {
    'AED': 2.7, 'AUD': 1.85, 'BGN': 2.4, 'BRL': 6.2, 'CAD': 1.45, 'CHF': 1.75, 'CNY': 7.6,
    'CZK': 34.5, 'DKK': 14.0, 'GBP': 1.35, 'HKD': 29.0, 'HUF': 590.0, 'ILS': 7.3, 'INR': 103.0,
    'ISK': 300.0, 'JPY': 175.0, 'KRW': 1690.0, 'MXN': 23.8, 'NOK': 21.0, 'NZD': 2.65,
    'PLN': 5.9, 'RON': 7.4, 'SEK': 15.5, 'SGD': 2.85, 'TRY': 54.0, 'UAH': 60.0, 'USD': 0.85,
    'ZAR': 21.5,
}

#: kg CO2 per kWh of the public grid, yearly averages rounded (life cycle).
#: Only for energy without a charge in the log; every logged charge keeps the
#: figure of its own day and hour.
GRID_CO2 = {
    'AT': 0.10, 'BE': 0.12, 'BG': 0.30, 'CH': 0.04, 'CY': 0.51, 'CZ': 0.41, 'DE': 0.34,
    'DK': 0.14, 'EE': 0.34, 'ES': 0.15, 'FI': 0.07, 'FR': 0.05, 'GB': 0.21, 'GR': 0.32,
    'HR': 0.17, 'HU': 0.18, 'IE': 0.28, 'IS': 0.03, 'IT': 0.29, 'LT': 0.16, 'LU': 0.14,
    'LV': 0.14, 'MT': 0.48, 'NL': 0.27, 'NO': 0.03, 'PL': 0.61, 'PT': 0.11, 'RO': 0.24,
    'SE': 0.03, 'SI': 0.23, 'SK': 0.10, 'TR': 0.47, 'UA': 0.24, 'RS': 0.67,
    'AE': 0.49, 'AU': 0.55, 'BR': 0.10, 'CA': 0.17, 'CN': 0.56, 'HK': 0.65, 'IL': 0.57,
    'IN': 0.71, 'JP': 0.48, 'KR': 0.42, 'MX': 0.48, 'NZ': 0.11, 'SG': 0.49, 'US': 0.37,
    'ZA': 0.70,
}
GRID_CO2_DEFAULT = 0.25

#: Usable battery in kWh by body when the model is unknown (class averages).
CLASS_BATTERY = {'hatchback': 50.0, 'sedan': 75.0, 'wagon': 77.0, 'crossover': 70.0,
                 'suv': 77.0, 'van': 75.0}


def country(currency=None) -> str:
    """The country prices are taken from when no charge says one: the home
    country from Settings, the home coordinates, else what currency, browser
    and app language point to ('EU': an average)."""
    from services import charge_prices, geo_region, units
    cc, _region = geo_region.get_home()
    if cc:
        return cc
    try:
        from services.weather_service import _get_home_coords
        home = _get_home_coords()
        cc = geo_region.country_of_point(home[0], home[1]) if home else None
    except Exception:
        cc = None
    if cc:
        return cc
    try:
        from models.database import AppConfig
        language, seen = AppConfig.get('app_language') or '', AppConfig.get('country_seen') or ''
    except Exception:
        language = seen = ''
    return charge_prices.country_hint(currency or units.get_currency(), language, seen)


def fuel(currency):
    """Usual price of a litre of petrol, None for the euro and for a currency
    without an entry (the build default applies)."""
    return FUEL_PRICE.get((currency or '').upper())


def electricity(kind='AC', cc=None, currency=None):
    """``(price per kWh at the plug, country it stands for)`` in the app's
    currency, today: household electricity, for ``DC`` the usual price of a
    fast charger. Always answers. Solar is free unless Settings names a value."""
    from services import charge_prices, units
    kind = (kind or 'AC').upper()
    if kind == 'PV':
        try:
            from models.database import AppConfig
            return max(0.0, float(AppConfig.get('pv_price_eur_per_kwh') or 0.0)), None
        except (TypeError, ValueError):
            return 0.0, None
    currency = (currency or units.get_currency() or 'EUR').upper()
    return charge_prices.usual_in(currency, cc or country(currency), 'dc' if kind == 'DC' else 'home',
                                  date.today())


def grid_kg_per_kwh(cc=None) -> float:
    return GRID_CO2.get((cc or country() or '').upper(), GRID_CO2_DEFAULT)


def battery(brand, model):
    """``(usable kWh, 'name' | 'model' | 'class')`` of a car nobody entered a
    battery for, or ``(None, None)`` without any hint."""
    from services import ev_name_hints as hints
    if not (brand or '').strip() and not (model or '').strip():
        return None, None
    _core, h = hints.parse_name(brand, model)
    if h.get('battery_kwh') and 10 <= h['battery_kwh'] <= 250:
        return h['battery_kwh'], 'name'
    if not (model or '').strip():
        return None, None
    from services.ice_suggest import ev_profile, _spec_rows
    prof = ev_profile(brand=brand, model=model)
    rows = [r for r in _spec_rows(brand, model) if r.get('net_kwh') or r.get('gross_kwh')]
    if h.get('drive'):
        rows = [r for r in rows if r.get('drive') == h['drive']] or rows
    sizes = sorted(r.get('net_kwh') or round(r['gross_kwh'] * 0.94, 1) for r in rows)
    if sizes:
        if h.get('long'):
            return sizes[-1], 'model'
        if h.get('standard'):
            return sizes[0], 'model'
        return sizes[len(sizes) // 2], 'model'
    if prof.get('body') in CLASS_BATTERY:
        return CLASS_BATTERY[prof['body']], 'class'
    return None, None


def consumption(battery_kwh, brand=None, model=None) -> float:
    """kWh per 100 km out of the battery in mild weather, for a car that has
    no usable day of its own yet. From the weight and the body of the model;
    without them from the size of the battery (27 kWh: 14.5, 60: 17.5, 80: 19)."""
    base = 12.0 + 0.09 * float(battery_kwh or 0)
    try:
        if (model or '').strip():
            from services.ice_suggest import _spec_rows
            rows = [r for r in _spec_rows(brand, model) if r.get('curb_kg')]
            if rows:
                kg = sorted(r['curb_kg'] for r in rows)[len(rows) // 2]
                extra = {'suv': 2.0, 'crossover': 1.0, 'van': 4.5}.get(rows[0].get('body'), 0.0)
                base = 7.5 + 4.6 * kg / 1000.0 + extra
    except Exception:                           # pragma: no cover - a guess must not fail
        pass
    return round(min(max(base, 12.0), 28.0), 1)
