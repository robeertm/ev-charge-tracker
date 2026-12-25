"""World Bank Global Fuel Prices Database (stage 4).

Monthly retail prices of regular and premium gasoline, diesel, LPG and more
for about 170 countries, December 2015 to April 2025, US dollars per litre.
Open Database License (ODbL) - the attribution line has to travel with the
data. It stands behind every national source: it only answers for a country
no stage 1 source covers. After its last month the price is an estimate
(``estimate.py``), clearly marked.

The workbook layout is read tolerantly: a sheet per product or one long
sheet; countries as ISO codes or English names; months as date columns
(wide) or one date column (long). ``EV_FUEL_WB_URL`` points at the file (a
mirror, or a newer edition); without it the download link is looked up in
the World Bank data catalogue. What the file really holds is judged by the
check before the swap (rows, plausible 0.3-4 EUR per litre), a failure
keeps the old data.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime
from typing import Callable, Optional

from . import base
from .countries import to_alpha2

SOURCE = 'worldbank'
STAGE = 4
COUNTRIES = None                     # any country the national sources do not cover
CATALOG_URL = 'https://datacatalogapi.worldbank.org/ddhxext/DatasetView?dataset_unique_id=0066829&version=latest'
PAGE_URL = 'https://datacatalog.worldbank.org/search/dataset/0066829/global-fuel-prices-database'
META = base.meta(
    'World Bank - Global Fuel Prices Database',
    PAGE_URL, 'ODbL 1.0',
    'Source: The World Bank, Global Fuel Prices Database, licensed under the '
    'Open Database License (ODbL). Estimates after the last published month are '
    'computed by this app and are not World Bank data.')
MIN_ROWS = 100


def url() -> Optional[str]:
    return (os.environ.get('EV_FUEL_WB_URL') or '').strip() or None


def find_download(catalog_json: bytes) -> str:
    """An .xlsx/.csv link anywhere in the catalogue record."""
    try:
        doc = json.loads(catalog_json)
    except ValueError:
        raise base.SourceError('catalogue answered without JSON')
    found = []

    def walk(o):
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str) and o.startswith('https://') and re.search(r'\.(xlsx|csv)(\?|$)', o, re.I):
            found.append(o)
    walk(doc)
    if not found:
        raise base.SourceError('no data file in the catalogue record')
    found.sort(key=lambda u: (not u.lower().split('?')[0].endswith('.xlsx'), len(u)))
    return found[0]


def _product(text: str):
    t = (text or '').lower()
    if 'diesel' in t:
        return 'diesel', 'standard'
    if 'lpg' in t:
        return 'lpg', 'standard'
    if any(w in t for w in ('gasoline', 'petrol')):
        if 'premium' in t:
            return 'petrol', 'premium'
        return 'petrol', 'regular'
    return None


def _month_of(v) -> Optional[tuple]:
    d = base.as_date(v)
    if d:
        return d.year, d.month
    m = re.match(r'^(\d{4})[-/ ]?M?(\d{1,2})$', str(v or '').strip())
    if m and 1 <= int(m.group(2)) <= 12:
        return int(m.group(1)), int(m.group(2))
    return None


def _sheet_rows(ws, default_product, oldest) -> list:
    rows_in = list(ws.iter_rows(values_only=True))
    for hi, head in enumerate(rows_in[:15]):
        cells = list(head)
        month_cols = [(i, _month_of(c)) for i, c in enumerate(cells) if _month_of(c)
                      and isinstance(c, (datetime, date, str)) and not _is_plain_number(c)]
        names = [re.sub(r'[^a-z0-9]+', '', str(c or '').lower()) for c in cells]
        country_col = next((i for i, n in enumerate(names)
                            if n in ('iso3', 'iso2', 'isocode', 'countrycode', 'code', 'country',
                                     'countryname', 'economy')), None)
        if len(month_cols) >= 6 and country_col is not None:          # wide
            return _wide(rows_in[hi + 1:], cells, names, month_cols, country_col, default_product, oldest)
        date_col = next((i for i, n in enumerate(names) if n in ('date', 'month', 'period')), None)
        price_col = next((i for i, n in enumerate(names) if 'price' in n or n in ('value', 'usdl')), None)
        if date_col is not None and price_col is not None and country_col is not None:   # long
            prod_col = next((i for i, n in enumerate(names) if n in ('fuel', 'product', 'fueltype')), None)
            return _long(rows_in[hi + 1:], date_col, price_col, country_col, prod_col, default_product, oldest)
    return []


def _is_plain_number(c) -> bool:
    return isinstance(c, (int, float)) and not isinstance(c, bool)


def _wide(data, head, names, month_cols, ccol, product, oldest) -> list:
    out = []
    code_col = next((i for i, n in enumerate(names) if n in ('iso3', 'iso2', 'isocode', 'countrycode', 'code')), ccol)
    for rec in data:
        if not rec or ccol >= len(rec):
            continue
        iso2 = to_alpha2(rec[code_col] if code_col < len(rec) else None) or to_alpha2(rec[ccol])
        if not iso2:
            continue
        for i, ym in month_cols:
            if i >= len(rec) or date(ym[0], ym[1], 1) < oldest:
                continue
            v = base.num(rec[i], 0.01, 10)
            if v is not None:
                out.append(base.make_row(SOURCE, iso2, product[0], product[1],
                                         base.month_of(*ym), v, 'USD', 'L', 'country'))
    return out


def _long(data, dcol, pcol, ccol, prodcol, default_product, oldest) -> list:
    out = []
    for rec in data:
        if not rec or max(dcol, pcol, ccol) >= len(rec):
            continue
        iso2 = to_alpha2(rec[ccol])
        ym = _month_of(rec[dcol])
        prod = (_product(str(rec[prodcol])) if prodcol is not None and prodcol < len(rec) else None) \
            or default_product
        v = base.num(rec[pcol], 0.01, 10)
        if not (iso2 and ym and prod and v is not None) or date(ym[0], ym[1], 1) < oldest:
            continue
        out.append(base.make_row(SOURCE, iso2, prod[0], prod[1], base.month_of(*ym), v,
                                 'USD', 'L', 'country'))
    return out


def parse_xlsx(data: bytes, countries=None, since: Optional[date] = None) -> list:
    wb = base.xlsx_sheets(data)
    oldest = base.cutoff(since)
    rows = []
    for ws in wb.worksheets:
        prod = _product(ws.title)
        rows.extend(_sheet_rows(ws, prod, oldest))
    if countries is not None:
        want = set(countries)
        rows = [r for r in rows if r['country'] in want]
    return rows


def last_month(rows: list, country: str, fuel: str, grade: str) -> Optional[dict]:
    """The newest row of one country/fuel/grade (what an estimate starts from)."""
    best = None
    for r in rows:
        if r['country'] == country and r['fuel'] == fuel and r['grade'] == grade \
                and (best is None or r['period_start'] > best['period_start']):
            best = r
    return best


def fetch(countries, get: Callable, since: Optional[date] = None) -> list:
    if countries is not None and not set(countries):
        return []
    link = url() or find_download(get(CATALOG_URL, max_bytes=2 * 1024 * 1024))
    data = get(link, max_bytes=40 * 1024 * 1024)
    rows = parse_xlsx(data, countries, since)
    if not rows:
        raise base.SourceError('no prices found in the World Bank file')
    return rows
