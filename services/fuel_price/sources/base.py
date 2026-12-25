"""Shared pieces of the fuel price source adapters.

An adapter is a module with

  * ``SOURCE``     short id ("eu_oil_bulletin")
  * ``STAGE``      1 = official national/regional statistics, 4 = World Bank
  * ``COUNTRIES``  ISO 3166-1 alpha-2 codes it can serve (``None`` = any)
  * ``META``       name, link, license and the attribution line to show
  * ``fetch(countries, get, since=None)``  → list of rows

``fetch`` never touches the database and never opens a socket itself: the
download goes through the ``get(url, **kw) -> bytes`` function it is handed
(``http_get`` in production, a fixture reader in the tests). Parsing is done
by plain functions that take bytes/text, so every parser can be tested
without network. Writing the rows into ``fuel_prices`` is the job of the
caller, not of an adapter.

Row format (one dict per price, all keys always present):

  source        adapter id
  country       ISO 3166-1 alpha-2 ("DE")
  region        "" for the whole country, else the place key: an ISO 3166-2
                code ("US-CA", "JP-13", "CA-ON"), or a source region id that
                is not ISO ("PADD1", "PADD5XCA" for the US oil districts)
  station_key   "" for statistics; the city name for city rows
  fuel          "petrol" | "diesel" | "lpg"
  grade         petrol: "ron91" "ron95" "ron97" "ron98", "e10" (95 with up to
                10 % ethanol, where it is published apart from "ron95") or the
                US/JP names "regular" "midgrade" "premium"; diesel/lpg: "standard"
  period_start  ISO date, first day the price counts for
  period_end    ISO date, last day (week: start + 6, month: last day)
  price         number, per ``unit``, in the MAJOR currency unit (GBP, not
                pence; CAD, not cents; EUR per litre, not per 1000 l)
  currency      ISO 4217
  unit          "L" or "gal_us" (the EIA publishes dollars per US gallon)
  level         "country" | "region" | "city" | "area"
                ("area" = the median of the stations around a point, with the
                extra keys ``lat``/``lon``; see ``stations.py``)

Optional extra keys: ``lat``/``lon`` (area rows, the rounded centre),
``stations`` (how many stations a median is made of), ``derived`` (True = computed from other published
rows, e.g. the mean of the cities of a province), ``estimated`` (True =
not published, a Brent-based estimate).
"""
from __future__ import annotations

import io
import logging
import re
import urllib.request
from datetime import date, datetime, timedelta
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

USER_AGENT = 'ev-charge-tracker fuel price updater'
# A few public sites reject every client that does not look like a browser
# (Japan's ministry answers non-browsers with an empty 202). Only those use it.
BROWSER_UA = ('Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) '
              'Chrome/124.0 Safari/537.36')
MAX_DOWNLOAD = 120 * 1024 * 1024
HISTORY_YEARS = 10           # how far back the adapters go
LITRES_PER_US_GALLON = 3.785411784

FUELS = ('petrol', 'diesel', 'lpg')
LEVELS = ('country', 'region', 'city', 'area')
ROW_KEYS = ('source', 'country', 'region', 'station_key', 'fuel', 'grade',
            'period_start', 'period_end', 'price', 'currency', 'unit', 'level')

# Plausible price per litre in euro-equivalent (the check before a swap).
MIN_EUR_PER_L = 0.3
MAX_EUR_PER_L = 4.0
# Rough rates, ONLY used to judge plausibility - never to convert a price
# that is stored or shown. Wide on purpose.
APPROX_EUR_PER_UNIT = {
    'EUR': 1.0, 'USD': 0.9, 'GBP': 1.15, 'CAD': 0.65, 'NZD': 0.55, 'JPY': 0.0062,
    'MYR': 0.2, 'AUD': 0.6, 'CHF': 1.0, 'SEK': 0.09, 'NOK': 0.085, 'DKK': 0.134,
    'PLN': 0.23, 'CZK': 0.04, 'HUF': 0.0025, 'RON': 0.2, 'BGN': 0.51,
}


class SourceError(RuntimeError):
    """A source did not deliver (network, maintenance page, bot protection,
    unexpected layout). The caller keeps the old data."""


# ── network ───────────────────────────────────────────────────────────────
def http_get(url: str, timeout: int = 180, max_bytes: int = MAX_DOWNLOAD,
             browser: bool = False, accept: str = '*/*') -> bytes:
    """GET ``url``. A bot-protection page or an empty answer is a
    ``SourceError``, not data."""
    req = urllib.request.Request(url, headers={
        'User-Agent': BROWSER_UA if browser else USER_AGENT, 'Accept': accept})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(max_bytes + 1)
    if len(body) > max_bytes:
        raise SourceError('answer larger than %d MB' % (max_bytes // (1024 * 1024)))
    if not body:
        raise SourceError('empty answer (the site may reject this client)')
    head = body[:400].lower()
    if b'_incapsula_resource' in head or (b'<html' in head and b'captcha' in body[:4000].lower()):
        raise SourceError('blocked by the source (bot protection page)')
    return body


# ── rows ──────────────────────────────────────────────────────────────────
def iso(d) -> str:
    if isinstance(d, datetime):
        d = d.date()
    return d.isoformat()


def week_of(d) -> tuple:
    """(start, end) of a weekly price: the published day and six days on."""
    if isinstance(d, datetime):
        d = d.date()
    return iso(d), iso(d + timedelta(days=6))


def month_of(year: int, month: int) -> tuple:
    first = date(year, month, 1)
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    return iso(first), iso(nxt - timedelta(days=1))


def make_row(source: str, country: str, fuel: str, grade: str, period: tuple,
             price: float, currency: str, unit: str = 'L', level: str = 'country',
             region: str = '', station_key: str = '', **extra) -> dict:
    row = {'source': source, 'country': country, 'region': region,
           'station_key': station_key, 'fuel': fuel, 'grade': grade,
           'period_start': period[0], 'period_end': period[1],
           'price': round(float(price), 5), 'currency': currency, 'unit': unit,
           'level': level}
    row.update(extra)
    return row


def num(value, low: float = 0.0, high: float = 1e9) -> Optional[float]:
    """A cell as a number inside (low, high), else None. Handles "1,234.5"
    and text cells; booleans and NaN are no numbers."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        s = value.strip().replace('\u00a0', '').replace(' ', '')
        if not s or s in ('-', '..', 'n/a', 'N/A', 'NA', 'x'):
            return None
        if s.count(',') == 1 and s.count('.') == 0:
            s = s.replace(',', '.')
        else:
            s = s.replace(',', '')
        try:
            value = float(s)
        except ValueError:
            return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v or not (low < v < high):
        return None
    return v


def as_date(value) -> Optional[date]:
    """A cell or text as a date: datetime/date, YYYY-MM-DD, YYYYMMDD,
    DD/MM/YYYY."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value or '').strip()
    for pat, fmt in ((r'^\d{4}-\d{2}-\d{2}', '%Y-%m-%d'), (r'^\d{8}$', '%Y%m%d'),
                     (r'^\d{2}/\d{2}/\d{4}$', '%d/%m/%Y')):
        if re.match(pat, s):
            try:
                return datetime.strptime(s[:10] if fmt == '%Y-%m-%d' else s, fmt).date()
            except ValueError:
                return None
    return None


def cutoff(since: Optional[date] = None, today: Optional[date] = None) -> date:
    """Oldest day an adapter keeps: ``since`` or ``HISTORY_YEARS`` back."""
    if since:
        return since
    t = today or date.today()
    return date(t.year - HISTORY_YEARS, t.month, 1)


def eur_per_litre(row: dict) -> Optional[float]:
    """Rough euro-per-litre of a row, for the plausibility check only."""
    rate = APPROX_EUR_PER_UNIT.get(row.get('currency'))
    if rate is None:
        return None
    p = row['price'] * rate
    return p / LITRES_PER_US_GALLON if row.get('unit') == 'gal_us' else p


def validate(rows: list, previous: Optional[int] = None, min_rows: int = 20,
             min_share_of_previous: float = 0.4, min_plausible: float = 0.95) -> Optional[str]:
    """None when the rows may replace the old ones, else the reason: enough
    rows, well-formed, nearly all in 0.3-4 EUR/L equivalent, and not
    suddenly far fewer than before."""
    if len(rows) < min_rows:
        return 'only %d rows (need %d)' % (len(rows), min_rows)
    bad = 0
    ok = 0
    for r in rows:
        if any(k not in r for k in ROW_KEYS) or r['fuel'] not in FUELS or r['level'] not in LEVELS:
            return 'malformed row'
        if r.get('estimated'):
            continue
        e = eur_per_litre(r)
        if e is None:
            bad += 1
        elif MIN_EUR_PER_L <= e <= MAX_EUR_PER_L:
            ok += 1
        else:
            bad += 1
    judged = ok + bad
    if judged and ok < min_plausible * judged:
        return 'only %d of %d prices plausible' % (ok, judged)
    if previous and len(rows) < min_share_of_previous * previous:
        return '%d rows, the current data has %d' % (len(rows), previous)
    return None


def meta(name: str, link: str, license_: str, attribution: str, **extra) -> dict:
    m = {'name': name, 'link': link, 'license': license_, 'attribution': attribution}
    m.update(extra)
    return m


def xlsx_sheets(data: bytes):
    """openpyxl read-only workbook over bytes (data_only)."""
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - openpyxl is a requirement
        raise SourceError('openpyxl missing') from exc
    try:
        return openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - not an xlsx = source trouble
        raise SourceError('not an Excel file: %s' % exc)


def by_country(rows: Iterable[dict], countries) -> list:
    if countries is None:
        return list(rows)
    cs = set(countries)
    return [r for r in rows if r['country'] in cs]
