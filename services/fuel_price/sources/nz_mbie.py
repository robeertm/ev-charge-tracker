"""New Zealand MBIE weekly fuel price monitoring (``weekly-table.csv``).

Weekly retail prices of 91 and 95 petrol and diesel. Creative Commons
Attribution 4.0 (Ministry of Business, Innovation and Employment).

The ministry's site sits behind a bot-protection service that answers
scripted downloads with a challenge page; the adapter reports that as
"blocked by the source" and keeps the old data (see ``docs/fuel-prices.md``).
The parser accepts the long layout (Week, Fuel, Variable, Value, Unit) and a
wide layout (one column per fuel) so a small change of the file does not
break it; ``EV_FUEL_NZ_URL`` points at a mirror.
"""
from __future__ import annotations

import csv
import io
import os
import re
from datetime import date
from typing import Callable, Optional

from . import base

SOURCE = 'nz_mbie'
STAGE = 1
COUNTRIES = frozenset({'NZ'})
URL = 'https://www.mbie.govt.nz/assets/Data-Files/Energy/weekly-table.csv'
PAGE_URL = ('https://www.mbie.govt.nz/building-and-energy/energy-and-natural-resources/'
            'energy-statistics-and-technologies/energy-statistics/weekly-fuel-price-monitoring')
META = base.meta(
    'New Zealand Ministry of Business, Innovation and Employment - Weekly fuel price monitoring',
    PAGE_URL, 'CC BY 4.0',
    'Source: Ministry of Business, Innovation and Employment (New Zealand), '
    'Weekly fuel price monitoring, CC BY 4.0')
MIN_ROWS = 100


def url() -> str:
    return (os.environ.get('EV_FUEL_NZ_URL') or URL).strip()


def _fuel_of(text: str):
    t = (text or '').lower()
    if 'diesel' in t:
        return 'diesel', 'standard'
    if 'lpg' in t:
        return 'lpg', 'standard'
    for code in ('98', '95', '91'):
        if code in t:
            return 'petrol', 'ron' + code
    if 'premium' in t:
        return 'petrol', 'ron95'
    if 'regular' in t or 'petrol' in t or 'unleaded' in t:
        return 'petrol', 'ron91'
    return None


def _retail_variable(text: str) -> bool:
    t = (text or '').lower()
    return 'retail' in t and not any(w in t for w in ('margin', 'excl', 'wholesale', 'tax', 'levy', 'discount'))


def _value(raw, unit_text: str) -> Optional[float]:
    v = base.num(raw, 0, 100000)
    if v is None:
        return None
    unit = (unit_text or '').lower()
    if 'cent' in unit or v > 20:               # cents per litre
        v = v / 100.0
    return v if 0.5 < v < 6 else None


def parse(text: str, since: Optional[date] = None) -> list:
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    names = [n.strip() for n in (reader.fieldnames or [])]
    if not names:
        raise base.SourceError('empty file')
    low = {n.lower(): n for n in names}
    date_col = next((low[k] for k in low if k in ('week', 'date', 'week ending', 'period')), None)
    if not date_col:
        raise base.SourceError('no date column')
    oldest = base.cutoff(since)
    out = {}
    long_layout = 'fuel' in low and 'value' in low
    for rec in reader:
        rec = {(k or '').strip(): v for k, v in rec.items()}
        d = base.as_date(rec.get(date_col))
        if d is None or d < oldest:
            continue
        if long_layout:
            if 'variable' in low and not _retail_variable(rec.get(low['variable'])):
                continue
            fg = _fuel_of(rec.get(low['fuel']))
            v = _value(rec.get(low['value']), rec.get(low.get('unit', ''), ''))
            if fg and v is not None:
                out[(fg, d)] = v
        else:
            for col, raw in rec.items():
                if col == date_col or not _retail_variable(col) and 'price' not in col.lower():
                    continue
                fg = _fuel_of(col)
                v = _value(raw, col)
                if fg and v is not None:
                    out[(fg, d)] = v
    return [base.make_row(SOURCE, 'NZ', fg[0], fg[1], base.week_of(d), v, 'NZD', 'L', 'country')
            for (fg, d), v in sorted(out.items(), key=lambda kv: (kv[0][1], kv[0][0]))]


def fetch(countries, get: Callable, since: Optional[date] = None) -> list:
    if countries is not None and 'NZ' not in set(countries):
        return []
    text = get(url(), max_bytes=20 * 1024 * 1024, accept='text/csv,*/*').decode('utf-8-sig', 'replace')
    if '<html' in text[:300].lower():
        raise base.SourceError('blocked by the source (HTML instead of CSV)')
    return parse(text, since)
