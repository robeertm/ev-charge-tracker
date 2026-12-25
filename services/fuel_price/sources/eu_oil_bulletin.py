"""EU-27 Weekly Oil Bulletin (European Commission, DG Energy).

Weekly consumer prices of Euro-super 95, automotive diesel and LPG with
taxes, per member state, history since 2005, as one XLSX. Licence CC BY 4.0.
The download link carries a changing document id, so it is read from the
bulletin page every time and never hard-wired.

Prices are euro per 1000 litres in the file; rows carry euro per litre.
"""
from __future__ import annotations

import html
import re
from datetime import date
from typing import Callable, Optional

from . import base

SOURCE = 'eu_oil_bulletin'
STAGE = 1
PAGE_URL = 'https://energy.ec.europa.eu/data-and-analysis/weekly-oil-bulletin_en'
SITE = 'https://energy.ec.europa.eu'
META = base.meta(
    'European Commission - Weekly Oil Bulletin (consumer prices with taxes)',
    PAGE_URL, 'CC BY 4.0',
    'Source: European Commission, Weekly Oil Bulletin, CC BY 4.0')
# file column prefix → ISO 3166-1 alpha-2 (the bulletin says EL for Greece;
# UK columns end in 2020 and the UK has its own, newer source)
CODES = {'AT': 'AT', 'BE': 'BE', 'BG': 'BG', 'CY': 'CY', 'CZ': 'CZ', 'DE': 'DE',
         'DK': 'DK', 'EE': 'EE', 'EL': 'GR', 'ES': 'ES', 'FI': 'FI', 'FR': 'FR',
         'HR': 'HR', 'HU': 'HU', 'IE': 'IE', 'IT': 'IT', 'LT': 'LT', 'LU': 'LU',
         'LV': 'LV', 'MT': 'MT', 'NL': 'NL', 'PL': 'PL', 'PT': 'PT', 'RO': 'RO',
         'SE': 'SE', 'SI': 'SI', 'SK': 'SK'}
COUNTRIES = frozenset(CODES.values())
CURRENCIES = {'BG': 'BGN', 'CZ': 'CZK', 'DK': 'DKK', 'HU': 'HUF', 'PL': 'PLN',
              'RO': 'RON', 'SE': 'SEK'}
# The bulletin states every price in euro; the table above is only used to
# say so in one place.
_COL_RE = re.compile(r'^([A-Z]{2})_price_with_tax_(euro95|diesel|LPG)$')
_FUELS = {'euro95': ('petrol', 'ron95'), 'diesel': ('diesel', 'standard'),
          'LPG': ('lpg', 'standard')}
MIN_ROWS = 300


def find_history_url(page_html: str) -> str:
    """The history XLSX link on the bulletin page."""
    links = re.findall(r'href="([^"]+)"', page_html)
    for href in links:
        h = html.unescape(href)
        if re.search(r'history', h, re.I) and re.search(r'\.xlsx(\?|$|&)', h + '&', re.I) \
                and '/document/download/' in h:
            return h if h.startswith('http') else SITE + h
    raise base.SourceError('no history file linked on the bulletin page')


def parse(data: bytes, countries=None, since: Optional[date] = None) -> list:
    """Rows from the history workbook (sheet "Prices with taxes")."""
    wb = base.xlsx_sheets(data)
    ws = None
    for cand in wb.worksheets:
        t = cand.title.lower()
        if 'with tax' in t:
            ws = cand
            break
    if ws is None:
        raise base.SourceError('sheet with taxes not found')
    it = ws.iter_rows(values_only=True)
    header = next(it, None)
    if not header:
        raise base.SourceError('empty sheet')
    want = None if countries is None else set(countries)
    cols = []        # (index, iso, fuel, grade)
    for i, h in enumerate(header):
        m = _COL_RE.match(str(h or '').strip())
        if not m or m.group(1) not in CODES:
            continue
        iso2 = CODES[m.group(1)]
        if want is not None and iso2 not in want:
            continue
        fuel, grade = _FUELS[m.group(2)]
        cols.append((i, iso2, fuel, grade))
    if not cols:
        raise base.SourceError('no price columns found')
    oldest = base.cutoff(since)
    rows = []
    for rec in it:
        if not rec:
            continue
        d = base.as_date(rec[0])
        if d is None or d < oldest:
            continue
        period = base.week_of(d)
        for i, iso2, fuel, grade in cols:
            if i >= len(rec):
                continue
            v = base.num(rec[i], 100, 5000)       # euro per 1000 l
            if v is None:
                continue
            rows.append(base.make_row(SOURCE, iso2, fuel, grade, period, v / 1000.0,
                                      'EUR', 'L', 'country'))
    return rows


def fetch(countries, get: Callable, since: Optional[date] = None) -> list:
    wanted = COUNTRIES if countries is None else COUNTRIES & set(countries)
    if not wanted:
        return []
    page = get(PAGE_URL).decode('utf-8', 'replace')
    data = get(find_history_url(page), max_bytes=60 * 1024 * 1024)
    return parse(data, wanted, since)
