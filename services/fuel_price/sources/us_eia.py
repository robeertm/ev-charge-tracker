"""US Energy Information Administration - weekly retail pump prices (bulk).

One download, ``PET.zip`` (about 55 MB, 370 MB unpacked), refreshed by the
EIA once a week; it is read line by line and only the needed series are
kept: regular, midgrade and premium gasoline (all formulations) and No. 2
diesel, for the nation, the PADD oil districts, nine states and ten cities.
Dollars per US gallon, public domain ("Source: U.S. Energy Information
Administration"). The same file carries the daily Brent spot price, which
``estimate`` uses; ``parse_zip`` returns both from the one read.

No API key. The bulk file is fetched at most once a week (the runner's
weekly clock), never per charge.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date
from typing import Callable, Optional

from . import base

SOURCE = 'us_eia'
STAGE = 1
COUNTRIES = frozenset({'US'})
BULK_URL = 'https://www.eia.gov/opendata/bulk/PET.zip'
META = base.meta(
    'U.S. Energy Information Administration - Petroleum & Other Liquids, weekly retail prices',
    'https://www.eia.gov/petroleum/gasdiesel/', 'Public domain (U.S. government work)',
    'Source: U.S. Energy Information Administration (EIA)')
MIN_ROWS = 1000
BRENT_SERIES = 'PET.RBRTE.D'

_SERIES_RE = re.compile(r'^PET\.EM[MD]_(EPMR|EPMM|EPMP|EPD2D)_PTE_([A-Z0-9]+)_DPG\.W$')
# cheap pre-filter on the head of a line, so only a few thousand of the
# 180,000 series are parsed as JSON
_WANTED_LINE = re.compile(rb'^\{\s*"series_id"\s*:\s*"(?:PET\.EM[MD]_|PET\.RBRTE\.D")')
_PRODUCT = {'EPMR': ('petrol', 'regular'), 'EPMM': ('petrol', 'midgrade'),
            'EPMP': ('petrol', 'premium'), 'EPD2D': ('diesel', 'standard')}
# EIA area code → (level, region key)
_PADD = {'R10': 'PADD1', 'R1X': 'PADD1A', 'R1Y': 'PADD1B', 'R1Z': 'PADD1C',
         'R20': 'PADD2', 'R30': 'PADD3', 'R40': 'PADD4', 'R50': 'PADD5',
         'R5XCA': 'PADD5XCA'}
_STATES = {'SCA': 'US-CA', 'SCO': 'US-CO', 'SFL': 'US-FL', 'SMA': 'US-MA', 'SMN': 'US-MN',
           'SNY': 'US-NY', 'SOH': 'US-OH', 'STX': 'US-TX', 'SWA': 'US-WA'}
# city area code → (name, state)
_CITIES = {'Y05LA': ('Los Angeles', 'US-CA'), 'Y05SF': ('San Francisco', 'US-CA'),
           'Y35NY': ('New York City', 'US-NY'), 'Y44HO': ('Houston', 'US-TX'),
           'Y48SE': ('Seattle', 'US-WA'), 'YBOS': ('Boston', 'US-MA'),
           'YCLE': ('Cleveland', 'US-OH'), 'YDEN': ('Denver', 'US-CO'),
           'YMIA': ('Miami', 'US-FL'), 'YORD': ('Chicago', 'US-IL')}


def area_of(code: str):
    """(level, region, station_key) of an EIA area code, or None when the
    area is not one we keep."""
    if code == 'NUS':
        return 'country', '', ''
    if code in _PADD:
        return 'region', _PADD[code], ''
    if code in _STATES:
        return 'region', _STATES[code], ''
    if code in _CITIES:
        name, state = _CITIES[code]
        return 'city', state, name
    return None


def parse_series(doc: dict, oldest: date) -> list:
    """Rows of one EIA series document (``series_id``, ``data``)."""
    m = _SERIES_RE.match(str(doc.get('series_id') or ''))
    if not m:
        return []
    area = area_of(m.group(2))
    if area is None:
        return []
    if 'gallon' not in str(doc.get('units') or '').lower():
        return []
    fuel, grade = _PRODUCT[m.group(1)]
    level, region, key = area
    rows = []
    for pt in doc.get('data') or []:
        try:
            d = base.as_date(pt[0])
        except (TypeError, IndexError):
            continue
        v = base.num(pt[1] if len(pt) > 1 else None, 0.5, 20)
        if d is None or v is None or d < oldest:
            continue
        rows.append(base.make_row(SOURCE, 'US', fuel, grade, base.week_of(d), v, 'USD',
                                  'gal_us', level, region, key))
    return rows


def parse_zip(data: bytes, since: Optional[date] = None):
    """(rows, brent) from the bulk file. ``brent`` maps ISO date → USD per
    barrel (daily)."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise base.SourceError('PET.zip is not a zip file')
    names = [n for n in zf.namelist() if n.lower().endswith('.txt')]
    if not names:
        raise base.SourceError('PET.zip holds no data file')
    oldest = base.cutoff(since)
    rows, brent = [], {}
    with zf.open(names[0]) as fh:
        for raw in fh:
            if not _WANTED_LINE.match(raw):
                continue
            try:
                doc = json.loads(raw)
            except ValueError:
                continue
            if doc.get('series_id') == BRENT_SERIES:
                for pt in doc.get('data') or []:
                    d = base.as_date(pt[0])
                    v = base.num(pt[1] if len(pt) > 1 else None, 1, 500)
                    if d and v and d >= oldest:
                        brent[d.isoformat()] = v
                continue
            rows.extend(parse_series(doc, oldest))
    return rows, brent


def fetch_with_brent(countries, get: Callable, since: Optional[date] = None):
    data = get(BULK_URL, max_bytes=150 * 1024 * 1024, timeout=600)
    rows, brent = parse_zip(data, since)
    if countries is not None and 'US' not in set(countries):
        rows = []
    return rows, brent


def fetch(countries, get: Callable, since: Optional[date] = None) -> list:
    return fetch_with_brent(countries, get, since)[0]
