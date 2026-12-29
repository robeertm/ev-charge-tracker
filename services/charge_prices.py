# -*- coding: utf-8 -*-
"""What a kWh usually costs, per country — the built-in last resort.

``services/bundled/charge_prices.json.gz`` (built by
``tools/build_charge_prices.py``) is part of the program, so a fresh install
without a network has an answer for every country. ``usual(country, use, day)``
knows four uses:

* ``home``    household electricity, tax included, by half-year,
* ``work``    small business electricity, tax included, by half-year,
* ``ac`` / ``dc``  the usual price at a public charger. Only today's figure is
  known; an earlier year follows the household price of the country.

A country without a figure for public chargers: household price × a factor. A
country in no table: the world average. Nothing here is ever a confirmed
price; the caller shows it as an estimate (services/price_estimate.py).
"""
from __future__ import annotations

import gzip
import json
import logging
import os
from datetime import date
from functools import lru_cache

logger = logging.getLogger(__name__)

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bundled', 'charge_prices.json.gz')
USES = ('home', 'work', 'ac', 'dc')
PUBLIC_FACTOR = {'ac': 1.4, 'dc': 1.8}
YEAR_FACTOR = (0.6, 1.15)       # how far an earlier year may move the public price
WORLD = 'WORLD'
# The country a currency / an app language points to when nothing else does.
_CURRENCY_HOME = {'USD': 'US', 'GBP': 'GB', 'CHF': 'CH', 'DKK': 'DK', 'NOK': 'NO', 'BGN': 'BG'}
_LANGUAGE_HOME = {'de': 'DE', 'fr': 'FR', 'es': 'ES', 'it': 'IT', 'nl': 'NL'}


@lru_cache(maxsize=1)
def table() -> dict:
    with gzip.open(FILE, 'rt', encoding='utf-8') as fh:
        return json.load(fh)


def countries() -> list:
    return sorted(c for c in table()['household'] if c != 'EU')


def _half(day: date) -> str:
    return f'{day.year}-S{1 if day.month <= 6 else 2}'


def _at(series: dict, day: date):
    """The value of the half-year of ``day``: the last one published before
    it, else the first one there is."""
    if not series:
        return None
    key = _half(day)
    before = [k for k in series if k <= key]
    return series[max(before)] if before else series[min(series)]


def usual(country, use: str, day: date) -> dict:
    """``{'price', 'currency', 'country'}`` in the currency of the table;
    ``country`` is what the figure stands for ('EU' and 'WORLD' = averages)."""
    t = table()
    cc = str(country or '').upper()
    if cc not in t['household']:
        cc = WORLD
    if cc == WORLD:
        cur, home = t['world']
        price = home * PUBLIC_FACTOR.get(use, 1.0)
        return {'price': price, 'currency': cur, 'country': WORLD}
    cur = t['currency'][cc]
    house = t['household'][cc]
    if use == 'home':
        price = _at(house, day)
    elif use == 'work':
        price = _at(t['business'].get(cc) or house, day)
    else:
        now = house[max(house)]
        then = _at(house, day)
        pub = t['public'].get(cc)
        price = pub[0 if use == 'ac' else 1] if pub else now * PUBLIC_FACTOR[use]
        price *= min(max(then / now, YEAR_FACTOR[0]), YEAR_FACTOR[1])
    return {'price': price, 'currency': cur, 'country': cc}


def _reference(amount: float, src: str, dst: str, day: date):
    try:
        from services.fuel_price import fx
        hit = fx.convert(amount, src, dst, day)
        return hit[0] if hit else None
    except Exception:
        logger.debug('no reference rate %s/%s', src, dst, exc_info=True)
        return None


def convert(amount: float, src: str, dst: str, day: date):
    """Daily reference rate when it is there, else the built-in rate; None
    for a currency nobody knows."""
    if src == dst:
        return amount
    hit = _reference(amount, src, dst, day)
    if hit is not None:
        return hit
    rates = dict(table()['fx'], EUR=1.0)
    if src not in rates or dst not in rates:
        return None
    return amount / rates[src] * rates[dst]


def nice(price: float) -> float:
    """An estimate is not known to a tenth of a cent: two decimals, none for
    currencies where a kWh costs tens."""
    if price >= 10:
        return float(round(price))
    if price >= 1:
        return round(price, 1) if price >= 3 else round(price, 2)
    return round(price, 2) if price >= 0.1 else round(price, 3)


def usual_in(currency: str, country, use: str, day: date):
    """(price in ``currency``, country the figure stands for) or (None, cc)."""
    u = usual(country, use, day)
    if u['currency'] != currency and _reference(1.0, u['currency'], currency, day) is None:
        # Without the rate of that day today's price goes with the built-in
        # rate of today (a price of 2020 at a rate of today is neither).
        day = date.today()
        u = usual(country, use, day)
    p = convert(u['price'], u['currency'], currency, day)
    return (nice(p) if p is not None else None), u['country']


def country_hint(currency: str, language: str = '', seen: str = '') -> str:
    """The country to assume when no charge, no place and no setting names
    one: the browser's country when it pays in this currency, else the one
    country of the currency, else the one of the app language, else the
    European average."""
    from services.units import COUNTRY_CURRENCY
    cur = (currency or '').upper()
    seen = (seen or '').upper()
    if seen and COUNTRY_CURRENCY.get(seen) == cur:
        return seen
    if cur != 'EUR':
        if cur in _CURRENCY_HOME:
            return _CURRENCY_HOME[cur]
        found = [c for c, v in COUNTRY_CURRENCY.items() if v == cur]
        if found:
            return found[0]
    return _LANGUAGE_HOME.get((language or '').split('-')[0].lower()) or 'EU'
