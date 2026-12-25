"""France - prix-carburants.gouv.fr open data (station level, since 2007).

Ministry of the Economy, Licence Ouverte 2.0. Every station reports each
price change; the files hold those changes with their time stamp:

  * yearly ZIP with one XML per year (``.../opendata/annee/<year>``, from
    2007; 35-40 MB zipped, about 400 MB unzipped - read as a stream, never
    held in memory),
  * daily ZIP with the state of one day (``.../opendata/jour/<yyyymmdd>``,
    about 1 MB, the last 30 days).

Station tag ``<pdv id latitude longitude cp>`` (coordinates in 1/100000
degree), children ``<prix nom maj valeur>``. The price of a station on a
day is its last change on or before that day (not older than
``MAX_STALE_DAYS``). Read only for the days the user charged on, condensed
at once (see ``stations.py``), the ZIPs deleted afterwards.
"""
from __future__ import annotations

import logging
import re
import zipfile
from datetime import date
from typing import Callable, Iterator, Optional
from xml.etree import ElementTree as ET

from . import base, stations as st

logger = logging.getLogger(__name__)

SOURCE = 'fr_prix_carburants'
STAGE = 1
COUNTRIES = frozenset({'FR'})
PAGE_URL = 'https://www.prix-carburants.gouv.fr/rubrique/opendata/'
YEAR_URL = 'https://donnees.roulez-eco.fr/opendata/annee/%d'
DAY_URL = 'https://donnees.roulez-eco.fr/opendata/jour/%s'
LATEST_URL = 'https://donnees.roulez-eco.fr/opendata/jour'
FIRST_YEAR = 2007
DAILY_WINDOW_DAYS = 28
MAX_STALE_DAYS = st.MAX_STALE_DAYS
MAX_ZIP = 120 * 1024 * 1024
MAX_XML = 2 * 1024 * 1024 * 1024
MIN_ROWS = 1
META = base.meta(
    'Ministère de l\'Économie - prix-carburants.gouv.fr (prix des carburants en France)',
    PAGE_URL, 'Licence Ouverte 2.0',
    'Source: Ministère de l\'Économie, prix-carburants.gouv.fr, Licence Ouverte 2.0',
    levels=['area', 'region'])
FUELS = {'Gazole': ('diesel', 'standard'), 'SP95': ('petrol', 'ron95'),
         'SP98': ('petrol', 'ron98'), 'E10': ('petrol', 'e10'),
         'GPLc': ('lpg', 'standard')}


# ── parsing ─────────────────────────────────────────────────────────────
def department(cp: str) -> str:
    """Département code from the postcode ('' when it is no postcode)."""
    s = re.sub(r'\D', '', str(cp or ''))
    if not s:
        return ''
    s = s.zfill(5)[:5]
    if s[:2] == '20':
        return '2A' if int(s) < 20200 else '2B'
    if s[:2] in ('97', '98'):
        return s[:3]
    return s[:2]


def _degrees(text: str) -> Optional[float]:
    t = str(text or '').strip()
    if not t:
        return None
    try:
        v = float(t) if '.' in t else float(t) / 100000.0
    except ValueError:
        return None
    return v if -180 <= v <= 180 and v != 0 else None


def _day_of(maj: str) -> Optional[date]:
    try:
        return date.fromisoformat(str(maj or '').strip()[:10])
    except ValueError:
        return None


def iter_stations(fh) -> Iterator[dict]:
    """Stations of a prix-carburants XML (file object, read as a stream):
    ``{'id', 'lat', 'lon', 'region', 'events': {nom: [(date, price)]}}``."""
    try:
        for _ev, el in ET.iterparse(fh, events=('end',)):
            if el.tag != 'pdv':
                continue
            lat, lon = _degrees(el.get('latitude')), _degrees(el.get('longitude'))
            dep = department(el.get('cp'))
            events = {}
            for px in el.findall('prix'):
                nom = px.get('nom')
                if nom not in FUELS:
                    continue
                d = _day_of(px.get('maj'))
                v = base.num(px.get('valeur'), 0.2, 6.0)
                if d is None or v is None:
                    continue
                events.setdefault(nom, []).append((d, v))
            el.clear()
            if lat is None or lon is None:
                continue
            yield {'id': el.get('id'), 'lat': lat, 'lon': lon,
                   'region': ('FR-' + dep) if dep else '', 'events': events}
    except ET.ParseError as exc:
        raise base.SourceError('XML not readable: %s' % exc)


def prices_on(events: dict, days: list) -> dict:
    """``{day: {(fuel, grade): price}}`` - per fuel the last change on or
    before the day, not older than ``MAX_STALE_DAYS``."""
    out = {}
    for nom, evs in events.items():
        evs = sorted(evs)
        fuel = FUELS[nom]
        k = -1
        for d in days:                      # days ascending
            while k + 1 < len(evs) and evs[k + 1][0] <= d:
                k += 1
            if k >= 0 and (d - evs[k][0]).days <= MAX_STALE_DAYS:
                out.setdefault(d, {})[fuel] = evs[k][1]
    return out


def read_file(path: str, cond: st.Condenser, days: set, relevant: Callable) -> int:
    """Feed one zipped XML to the condenser for the given days. Returns the
    number of stations looked at."""
    n = 0
    wanted = sorted(d for d in days if cond.wants_day(d))
    with zipfile.ZipFile(path) as z:
        names = [i for i in z.infolist() if i.filename.lower().endswith('.xml')]
        if not names:
            raise base.SourceError('no XML in the archive')
        for info in names:
            if info.file_size > MAX_XML:
                raise base.SourceError('XML larger than 2 GB')
            with z.open(info) as fh:
                head = fh.read(4096)
            if b'<!ENTITY' in head:
                raise base.SourceError('XML with entity declarations refused')
            with z.open(info) as fh:
                for s in iter_stations(fh):
                    n += 1
                    if not relevant(s['lat'], s['lon'], s['region']):
                        continue
                    for d, prices in prices_on(s['events'], wanted).items():
                        cond.add_station(d, s['lat'], s['lon'], s['region'], prices)
    return n


def station_positions(path: str) -> Iterator[tuple]:
    """(lat, lon, region) of every station of a file (no prices)."""
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if not info.filename.lower().endswith('.xml'):
                continue
            with z.open(info) as fh:
                head = fh.read(4096)
            if b'<!ENTITY' in head:
                raise base.SourceError('XML with entity declarations refused')
            with z.open(info) as fh:
                for s in iter_stations(fh):
                    yield s['lat'], s['lon'], s['region']


# ── fetching ────────────────────────────────────────────────────────────
def plan_files(days, today: Optional[date] = None) -> dict:
    """``{url: set(days)}``: the daily file for each of the last
    ``DAILY_WINDOW_DAYS``, the yearly file for older days."""
    today = today or date.today()
    out = {}
    for d in sorted(days):
        if d.year < FIRST_YEAR or d > today:
            continue
        if (today - d).days <= DAILY_WINDOW_DAYS:
            out.setdefault(DAY_URL % d.strftime('%Y%m%d'), set()).add(d)
        else:
            out.setdefault(YEAR_URL % d.year, set()).add(d)
    return out


def fetch(countries, get: Callable, since: Optional[date] = None, points=None,
          report: Optional[dict] = None, spool_dir: Optional[str] = None,
          today: Optional[date] = None) -> list:
    """Condensed rows for ``points`` (``stations.Point``: day, lat, lon of
    the charges in France). Nothing is asked for when France is not wanted
    or there are no points."""
    if countries is not None and 'FR' not in set(countries):
        return []
    oldest = base.cutoff(since) if since else date(FIRST_YEAR, 1, 1)
    pts = [p for p in st.clean_points(points) if p.day >= oldest]
    if not pts:
        return []
    cond0 = st.Condenser(pts)
    plan = plan_files(cond0.days, today)
    if not plan:
        return []
    done, missing = set(), set()
    with st.Spool(spool_dir) as spool:
        regions = set()
        try:
            p = spool.fetch(get, LATEST_URL, max_bytes=MAX_ZIP)
            regions = st.locate_regions(pts, station_positions(p))
            spool.drop(p)
        except Exception as exc:  # noqa: BLE001 - no region rows then, the areas still work
            logger.warning('fr_prix_carburants: station list not read: %s', str(exc)[:200])
        cond = st.Condenser(pts, regions=regions)
        relevant = _relevant(pts, regions)
        errors = []
        for url, days in sorted(plan.items()):
            try:
                path = spool.fetch(get, url, max_bytes=MAX_ZIP)
                try:
                    read_file(path, cond, days, relevant)
                finally:
                    spool.drop(path)
                done |= days
            except Exception as exc:  # noqa: BLE001
                missing |= days
                errors.append(str(exc)[:200] or exc.__class__.__name__)
                logger.warning('fr_prix_carburants: %s: %s', url.rsplit('/', 1)[-1], errors[-1])
        stats = spool.stats()
    rows = cond.rows(SOURCE, 'FR')
    st.report_into(report, days_done=sorted(done), days_missing=sorted(missing),
                   errors=errors, rows=len(rows), **stats)
    if not rows and errors:
        raise base.SourceError('; '.join(errors[:3]))
    return rows


def _relevant(pts: list, regions: set) -> Callable:
    dlat = st.FALLBACK_KM / 111.0

    def check(lat, lon, region):
        if region in regions:
            return True
        for p in pts:
            if abs(p.lat - lat) <= dlat and st.haversine_km(p.lat, p.lon, lat, lon) <= st.FALLBACK_KM:
                return True
        return False
    return check
