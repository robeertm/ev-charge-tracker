"""UK DESNZ Weekly road fuel prices.

Weekly average pump prices of unleaded petrol (ULSP) and diesel (ULSD) in
pence per litre, CSV since 2003 (split in a 2003-2017 and a 2018-onwards
file). Open Government Licence v3.0. The file links are read from the
GOV.UK content API of the statistics page, never hard-wired.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date
from typing import Callable, Optional

from . import base

SOURCE = 'uk_desnz'
STAGE = 1
COUNTRIES = frozenset({'GB'})
PAGE_URL = 'https://www.gov.uk/government/statistics/weekly-road-fuel-prices'
API_URL = 'https://www.gov.uk/api/content/government/statistics/weekly-road-fuel-prices'
META = base.meta(
    'UK Department for Energy Security and Net Zero - Weekly road fuel prices',
    PAGE_URL, 'Open Government Licence v3.0',
    'Contains public sector information licensed under the Open Government '
    'Licence v3.0 (DESNZ, Weekly road fuel prices)')
MIN_ROWS = 100


def csv_urls(api_json: bytes) -> list:
    """The CSV attachments of the statistics page (newest file first)."""
    try:
        doc = json.loads(api_json)
        atts = doc['details']['attachments']
    except (ValueError, KeyError, TypeError):
        raise base.SourceError('GOV.UK content API answered without attachments')
    urls = [a['url'] for a in atts
            if isinstance(a, dict) and str(a.get('url', '')).lower().endswith('.csv')]
    if not urls:
        raise base.SourceError('no CSV attachment on the statistics page')
    return urls


def parse(text: str, since: Optional[date] = None) -> list:
    """Rows of one CSV: Date, ULSP pump price, ULSD pump price (pence/litre)."""
    reader = csv.reader(io.StringIO(text.lstrip('\ufeff')))
    header = next(reader, None)
    if not header:
        return []
    col = {}
    for i, h in enumerate(header):
        hl = h.lower()
        if 'pump price' not in hl:
            continue
        if 'ulsp' in hl or 'unleaded' in hl:
            col['petrol'] = i
        elif 'ulsd' in hl or 'diesel' in hl:
            col['diesel'] = i
    if not col:
        raise base.SourceError('no pump price columns')
    oldest = base.cutoff(since)
    rows = []
    for rec in reader:
        if not rec:
            continue
        d = base.as_date(rec[0])
        if d is None or d < oldest:
            continue
        period = base.week_of(d)
        for fuel, i in col.items():
            if i >= len(rec):
                continue
            pence = base.num(rec[i], 20, 1000)
            if pence is None:
                continue
            rows.append(base.make_row(SOURCE, 'GB', fuel, 'ron95' if fuel == 'petrol' else 'standard',
                                      period, pence / 100.0, 'GBP', 'L', 'country'))
    return rows


def fetch(countries, get: Callable, since: Optional[date] = None) -> list:
    if countries is not None and 'GB' not in set(countries):
        return []
    urls = csv_urls(get(API_URL))
    rows = []
    for url in urls:
        text = get(url, max_bytes=8 * 1024 * 1024).decode('utf-8-sig', 'replace')
        rows.extend(parse(text, since))
    seen = {}
    for r in rows:                                   # overlap of the two files
        seen[(r['fuel'], r['period_start'])] = r
    return sorted(seen.values(), key=lambda r: (r['fuel'], r['period_start']))
