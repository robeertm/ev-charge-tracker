# -*- coding: utf-8 -*-
"""Shared pieces of the station adapters: the adapter description, the
station record, power parsing, AC/DC and the nearest-station match."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

# A station this close counts as "the charger the car stood at".
MATCH_M = 50.0
# A car park of fast chargers is larger than that and registers put one point
# in its middle: for a DC charge a station up to here is still a suggestion.
FAR_DC_M = 150.0
# A charger whose rating is below this share of the power the car took is not
# the one it stood at.
POWER_FITS = 0.85
# At or above this power a station is a DC fast charger.
DC_MIN_KW = 50.0

# Placeholder operator values that say nothing.
_NO_NAME = {'', 'unknown', 'unbekannt', 'inconnu', 'yes', 'no', 'none', 'n/a', 'na',
            'private', 'privat', '-', '?', 'keine angabe', 'non renseigné'}


@dataclass(frozen=True)
class Adapter:
    """One open data source. ``mode`` is ``tile`` (asked for one coarse tile at
    a time) or ``country`` (one national file, searched locally)."""
    key: str
    name: str
    licence: str
    licence_url: str
    attribution: str
    url: str
    mode: str = 'tile'
    needs_key: bool = False
    # Ready to use: open licence, no key, adapter implemented.
    ready: bool = True
    countries: tuple = ()
    # (south, west, north, east) of the country, generous at the borders.
    bbox: tuple | None = None
    note: str = ''
    extra: dict = field(default_factory=dict, compare=False, hash=False)

    def covers(self, lat: float, lon: float) -> bool:
        if self.bbox is None:
            return True
        s, w, n, e = self.bbox
        return s <= lat <= n and w <= lon <= e


def clean_name(value) -> str | None:
    if value is None:
        return None
    text = ' '.join(str(value).split()).strip()
    if text.lower() in _NO_NAME:
        return None
    return text[:120]


_NUM = re.compile(r'(\d+(?:[.,]\d+)?)\s*(kw|kva|mw|w)?', re.I)


def parse_power(value) -> float | None:
    """Highest power in kW from a free text such as ``"22 kW"``, ``"50;150 kW"``,
    ``"11000 W"`` or a bare number (a bare number above 1000 is read as W)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        values = [(float(value), '')]
    else:
        values = [(float(n.replace(',', '.')), (u or '').lower())
                  for n, u in _NUM.findall(str(value))]
    best = None
    for num, unit in values:
        if unit == 'w' or (not unit and num > 1000):
            num /= 1000.0
        elif unit == 'mw':
            num *= 1000.0
        if 0 < num <= 2000 and (best is None or num > best):
            best = num
    return round(best, 1) if best is not None else None


def kind_from(power_kw: float | None, dc_plug: bool | None = None) -> str | None:
    """AC or DC of a station: a DC plug or at least 50 kW → DC; a known power
    below that → AC; nothing known → None."""
    if dc_plug:
        return 'DC'
    if power_kw is None:
        return None
    return 'DC' if power_kw >= DC_MIN_KW else 'AC'


_PRICE = re.compile(r'(\d{1,4}(?:[.,]\d{1,4})?)\s*(€|eur|euro|chf|gbp|£|usd|\$|[a-z]{3}|kr|zł)?\s*'
                    r'(?:ttc|ttc\.|inkl\.?)?\s*(?:/|per|pro|par|le|al|por)\s*kwh', re.I)
_SIGN = {'€': 'EUR', 'EURO': 'EUR', '£': 'GBP', '$': 'USD', 'ZŁ': 'PLN'}


def parse_price(value) -> dict | None:
    """``{'eur_kwh', 'currency'}`` from a published price such as
    ``"0.49 EUR/kWh"`` or ``"0,45€ / kWh"``. Only a single plain price per
    kWh counts; anything with several prices says too little."""
    hits = {(float(n.replace(',', '.')), (u or '').upper()) for n, u in _PRICE.findall(str(value or ''))}
    if len(hits) != 1:
        return None
    price, unit = hits.pop()
    cur = _SIGN.get(unit, unit) or 'EUR'
    if len(cur) != 3 or not 0 < price < 1000 or (cur in ('EUR', 'GBP', 'CHF', 'USD') and not 0.05 <= price <= 2):
        return None
    return {'per_kwh': round(price, 4), 'currency': cur}


def station(lat, lon, operator=None, name=None, power_kw=None, kind=None,
            capacity=None, price=None) -> dict | None:
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    try:
        capacity = int(capacity) if capacity not in (None, '') else None
    except (TypeError, ValueError):
        capacity = None
    out = {'lat': round(lat, 6), 'lon': round(lon, 6), 'operator': clean_name(operator),
           'name': clean_name(name), 'power_kw': power_kw, 'kind': kind,
           'capacity': capacity}
    price = parse_price(price)
    if price:
        out['price'] = price
    return out


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def best_match(points, lat, lon, kind=None, max_m: float = MATCH_M, *,
               power_kw=None, used=None) -> dict | None:
    """Nearest station with an operator within ``max_m``.

    A station of the charge's own kind (AC/DC) is preferred over one of the
    other kind; a station of unknown kind counts as matching. ``power_kw``
    (what the car took): a weaker charger was not it. ``used(operator)`` says
    how often this operator was used before (a tariff counts): among several
    in reach the only known one wins, when it is about as near as the nearest.

    ``confidence`` is ``sure`` when every station that fits names the same
    operator or usage decided, otherwise ``guess``; then ``candidates`` lists
    one entry per operator for the question "which one was it?"."""
    far = max_m if kind != 'DC' else max(max_m, FAR_DC_M)
    near = []
    for p in points or ():
        if not p or not p.get('operator'):
            continue
        d = haversine_m(lat, lon, p['lat'], p['lon'])
        if d <= far:
            near.append((d, p))
    if not near:
        return None
    near.sort(key=lambda x: x[0])
    close = [x for x in near if x[0] <= max_m]
    pool = close or near
    fitting = [x for x in pool if not kind or x[1].get('kind') in (None, kind)] or pool
    if power_kw:
        strong = [x for x in fitting
                  if not x[1].get('power_kw') or x[1]['power_kw'] >= power_kw * POWER_FITS]
        fitting = strong or fitting
    ops = {}
    for d, p in fitting:
        ops.setdefault(p['operator'].casefold(), (d, p))
    d, p = fitting[0]
    # Without knowing the kind every station in reach has a say.
    sure = len({x[1]['operator'].casefold() for x in (fitting if power_kw else pool)}) == 1
    if len(ops) > 1 and used is not None:
        known = [x for x in ops.values() if used(x[1]['operator'])]
        if len(known) == 1 and known[0][0] <= d + 30:
            d, p = known[0]
            sure = True
    out = {'operator': p['operator'], 'name': p.get('name'),
           'distance_m': round(d, 1), 'power_kw': p.get('power_kw'),
           'station_kind': p.get('kind'), 'price': p.get('price'),
           'confidence': 'sure' if sure and close else 'guess'}
    out['candidates'] = [] if out['confidence'] == 'sure' else [
        {'operator': q['operator'], 'distance_m': round(e, 1), 'power_kw': q.get('power_kw'),
         'kind': q.get('kind')} for e, q in sorted(ops.values(), key=lambda x: x[0])]
    return out
