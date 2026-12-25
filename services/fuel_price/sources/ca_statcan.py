"""Statistics Canada table 18-10-0001-01 - monthly retail fuel prices.

Regular and premium unleaded gasoline and diesel at self-service stations,
monthly, for about 20 cities, since 1979. Cents per litre in the file, CAD
per litre in the rows. Statistics Canada Open Licence.

City rows come as published. Province and national rows are DERIVED
(unweighted mean of the published cities, ``derived`` = True) so that a
charge outside the listed cities still finds a Canadian price.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from collections import defaultdict
from datetime import date
from typing import Callable, Optional

from . import base

SOURCE = 'ca_statcan'
STAGE = 1
COUNTRIES = frozenset({'CA'})
API_URL = 'https://www150.statcan.gc.ca/t1/wds/rest/getFullTableDownloadCSV/18100001/en'
FALLBACK_ZIP = 'https://www150.statcan.gc.ca/n1/tbl/csv/18100001-eng.zip'
META = base.meta(
    'Statistics Canada - Table 18-10-0001-01 Monthly average retail prices for gasoline and fuel oil, by geography',
    'https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=1810000101',
    'Statistics Canada Open Licence',
    'Source: Statistics Canada, Table 18-10-0001-01. Adapted according to the '
    'Statistics Canada Open Licence.')
MIN_ROWS = 500
_FUEL = {
    'regular unleaded gasoline at self service filling stations': ('petrol', 'regular'),
    'premium unleaded gasoline at self service filling stations': ('petrol', 'premium'),
    'diesel fuel at self service filling stations': ('diesel', 'standard'),
}
_PROVINCES = {
    'newfoundland and labrador': 'CA-NL', 'prince edward island': 'CA-PE',
    'nova scotia': 'CA-NS', 'new brunswick': 'CA-NB', 'quebec': 'CA-QC',
    'ontario': 'CA-ON', 'manitoba': 'CA-MB', 'saskatchewan': 'CA-SK',
    'alberta': 'CA-AB', 'british columbia': 'CA-BC', 'yukon': 'CA-YT',
    'northwest territories': 'CA-NT', 'nunavut': 'CA-NU'}


def zip_url(api_json: bytes) -> str:
    try:
        doc = json.loads(api_json)
        url = doc['object']
    except (ValueError, KeyError, TypeError):
        raise base.SourceError('Statistics Canada answered without a download link')
    if not str(url).startswith('https://'):
        raise base.SourceError('unexpected download link')
    return url


def split_geo(geo: str):
    """"Toronto, Ontario" → ("Toronto", "CA-ON"); several cities in one
    name ("Charlottetown and Summerside, Prince Edward Island") stay one
    place."""
    city, _, prov = (geo or '').rpartition(',')
    return city.strip(), _PROVINCES.get(prov.strip().lower())


def parse_csv(text: str, since: Optional[date] = None) -> list:
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    oldest = base.cutoff(since)
    cities = {}                        # (city, prov, fuel, grade, month) → price
    for rec in reader:
        fg = _FUEL.get((rec.get('Type of fuel') or '').strip().lower())
        if not fg:
            continue
        ref = (rec.get('REF_DATE') or '').strip()
        try:
            y, m = int(ref[:4]), int(ref[5:7])
        except ValueError:
            continue
        if date(y, m, 1) < oldest:
            continue
        city, prov = split_geo(rec.get('GEO'))
        if not prov or not city:
            continue
        cents = base.num(rec.get('VALUE'), 20, 600)
        if cents is None:
            continue
        cities[(city, prov, fg[0], fg[1], y, m)] = cents / 100.0
    rows = []
    prov_acc = defaultdict(list)
    nat_acc = defaultdict(list)
    for (city, prov, fuel, grade, y, m), cad in cities.items():
        period = base.month_of(y, m)
        rows.append(base.make_row(SOURCE, 'CA', fuel, grade, period, cad, 'CAD', 'L',
                                  'city', prov, city))
        prov_acc[(prov, fuel, grade, y, m)].append(cad)
    for (prov, fuel, grade, y, m), vals in prov_acc.items():
        mean = sum(vals) / len(vals)
        rows.append(base.make_row(SOURCE, 'CA', fuel, grade, base.month_of(y, m), mean,
                                  'CAD', 'L', 'region', prov, derived=True))
        nat_acc[(fuel, grade, y, m)].append(mean)
    for (fuel, grade, y, m), vals in nat_acc.items():
        rows.append(base.make_row(SOURCE, 'CA', fuel, grade, base.month_of(y, m),
                                  sum(vals) / len(vals), 'CAD', 'L', 'country', derived=True))
    return rows


def parse_zip(data: bytes, since: Optional[date] = None) -> list:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise base.SourceError('table download is not a zip file')
    name = next((n for n in zf.namelist()
                 if n.lower().endswith('.csv') and 'metadata' not in n.lower()), None)
    if not name:
        raise base.SourceError('table download holds no CSV')
    return parse_csv(zf.read(name).decode('utf-8-sig', 'replace'), since)


def fetch(countries, get: Callable, since: Optional[date] = None) -> list:
    if countries is not None and 'CA' not in set(countries):
        return []
    try:
        url = zip_url(get(API_URL))
    except base.SourceError:
        url = FALLBACK_ZIP
    return parse_zip(get(url, max_bytes=60 * 1024 * 1024), since)
