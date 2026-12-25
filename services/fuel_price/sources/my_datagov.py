"""Malaysia data.gov.my - weekly fuel prices (``fuelprice``).

RON95, RON97 and diesel, Ringgit per litre, weekly since 2017 (the series
``level``; the file also carries weekly changes, which are skipped). Creative
Commons Attribution 4.0 (Government of Malaysia, data.gov.my).

Since the subsidy reform there are two prices per fuel: the market price
(``ron95``, ``diesel``) and the price an eligible citizen pays (``ron95_budi95``
for petrol, ``diesel_budi`` for diesel). Which one is stored is a setting
(``fuel_prices_my_subsidised``): ``fetch`` takes ``subsidised`` (default
False = market price, what a visitor pays). Where a week has no subsidised
price the market price is used.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Callable, Optional

from . import base

SOURCE = 'my_datagov'
STAGE = 1
COUNTRIES = frozenset({'MY'})
API_URL = 'https://api.data.gov.my/data-catalogue?id=fuelprice&limit=20000'
META = base.meta(
    'Government of Malaysia - data.gov.my, Weekly fuel prices',
    'https://data.gov.my/data-catalogue/fuelprice', 'CC BY 4.0',
    'Source: data.gov.my (Government of Malaysia), Weekly fuel prices, CC BY 4.0')
MIN_ROWS = 100
_PETROL = (('ron95', 'ron95', 'ron95_budi95'), ('ron97', 'ron97', None))
_DIESEL = ('diesel', 'diesel_budi')


def parse(data: bytes, subsidised: bool = False, since: Optional[date] = None) -> list:
    try:
        recs = json.loads(data)
    except ValueError:
        raise base.SourceError('data.gov.my answered without JSON')
    if not isinstance(recs, list):
        raise base.SourceError('unexpected answer')
    oldest = base.cutoff(since)
    rows = []
    for rec in recs:
        if not isinstance(rec, dict) or rec.get('series_type', 'level') != 'level':
            continue
        d = base.as_date(rec.get('date'))
        if d is None or d < oldest:
            continue
        period = base.week_of(d)
        for grade, market, subsid in _PETROL:
            v = base.num(rec.get(subsid) if subsidised and subsid else None, 0.5, 10) \
                or base.num(rec.get(market), 0.5, 10)
            if v is not None:
                rows.append(base.make_row(SOURCE, 'MY', 'petrol', grade, period, v, 'MYR', 'L'))
        v = base.num(rec.get(_DIESEL[1]) if subsidised else None, 0.5, 10) \
            or base.num(rec.get(_DIESEL[0]), 0.5, 10)
        if v is not None:
            rows.append(base.make_row(SOURCE, 'MY', 'diesel', 'standard', period, v, 'MYR', 'L'))
    return rows


def fetch(countries, get: Callable, since: Optional[date] = None,
          subsidised: bool = False) -> list:
    if countries is not None and 'MY' not in set(countries):
        return []
    return parse(get(API_URL, max_bytes=20 * 1024 * 1024, accept='application/json'),
                 subsidised, since)
