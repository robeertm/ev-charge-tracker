"""Italy - MIMIT Osservaprezzi carburanti (station level, since 2015).

Ministero delle Imprese e del Made in Italy, Italian Open Data License 2.0
(IODL 2.0). Two kinds of files:

  * ``prezzo_alle_8`` - the price of every station at 08:00 of a day
    (``idImpianto|descCarburante|prezzo|isSelf|dtComu``); the archive holds
    one tar.gz per quarter (``.../categorized/prezzo_alle_8/<year>/<year>_<q>_tr.tar.gz``,
    about 50 MB each, one CSV per day); the file of the latest extraction (today or yesterday) is
    ``.../images/exportCSV/prezzo_alle_8.csv``. A quarter is archived only
    after it is over, so the days of the running quarter other than today
    are not available yet (reported as missing, picked up on a later run).
  * ``anagrafica_impianti_attivi`` - the stations with position and province.
    The quarterly archive of it is 110 MB per quarter, so the current list
    (3.5 MB) is used for every day: a station that has since closed is not
    in it (its prices of the past are left out, a small, slowly growing
    bias).

The separator is ``|`` since 2026-02-10 and ``;`` before; it is read from
the header line. A station shows a self-service and a served price: the
self-service price is used, the served one only when there is no other.
Only "Benzina", "Gasolio" and "GPL" are read (the plain petrol at about
RON 95, diesel, LPG); special brands are left out.
"""
from __future__ import annotations

import csv
import io
import logging
import re
import tarfile
from datetime import date, timedelta
from typing import Callable, Iterable, Iterator, Optional

from . import base, stations as st

logger = logging.getLogger(__name__)

SOURCE = 'it_mimit'
STAGE = 1
COUNTRIES = frozenset({'IT'})
PAGE_URL = 'https://www.mimit.gov.it/it/open-data/elenco-dataset/carburanti-prezzi-praticati-e-anagrafica-degli-impianti'
TODAY_URL = 'https://www.mimit.gov.it/images/exportCSV/prezzo_alle_8.csv'
STATIONS_URL = 'https://www.mimit.gov.it/images/exportCSV/anagrafica_impianti_attivi.csv'
QUARTER_URL = 'https://opendatacarburanti.mise.gov.it/categorized/prezzo_alle_8/%d/%d_%d_tr.tar.gz'
FIRST_YEAR = 2015
MAX_DOWNLOAD = 120 * 1024 * 1024
MIN_ROWS = 1
META = base.meta(
    'Ministero delle Imprese e del Made in Italy - Osservaprezzi carburanti',
    PAGE_URL, 'IODL 2.0',
    'Source: Ministero delle Imprese e del Made in Italy (MIMIT), Osservaprezzi carburanti, IODL 2.0',
    levels=['area', 'region'])
FUELS = {'benzina': ('petrol', 'ron95'), 'gasolio': ('diesel', 'standard'),
         'gpl': ('lpg', 'standard')}
LAT_RANGE = (35.0, 48.0)
LON_RANGE = (6.0, 19.0)
_DAY_NAME = re.compile(r'prezzo_alle_8-(\d{8})\.csv$')


# ── parsing ─────────────────────────────────────────────────────────────
def _rows(text: str) -> Iterator[dict]:
    """Records of a MIMIT CSV: skips the ``Estrazione del ...`` line, takes
    the separator from the header, keys the columns by their lower-case
    name."""
    lines = iter(text.splitlines())
    header = None
    for ln in lines:
        low = ln.strip().lower()
        if low.startswith('idimpianto'):
            header = ln
            break
    if header is None:
        raise base.SourceError('no header line (layout changed?)')
    sep = '|' if header.count('|') >= header.count(';') else ';'
    names = [c.strip().lower() for c in header.split(sep)]
    for rec in csv.reader(lines, delimiter=sep, quoting=csv.QUOTE_NONE):
        if len(rec) < len(names) - 1 or not rec:
            continue
        yield dict(zip(names, (c.strip() for c in rec)))


def parse_stations(text: str) -> dict:
    """``{id: (lat, lon, 'IT-<province>')}`` of the station register."""
    out = {}
    for r in _rows(text):
        lat = st.coord(r.get('latitudine'), *LAT_RANGE)
        lon = st.coord(r.get('longitudine'), *LON_RANGE)
        if lat is None or lon is None or not r.get('idimpianto'):
            continue
        prov = re.sub(r'[^A-Za-z]', '', r.get('provincia', '')).upper()
        out[r['idimpianto']] = (lat, lon, ('IT-' + prov) if len(prov) == 2 else '')
    return out


def parse_prices(text: str) -> dict:
    """``{id: {(fuel, grade): price}}`` of one day file (self-service price
    first)."""
    best = {}
    for r in _rows(text):
        fuel = FUELS.get(r.get('desccarburante', '').strip().lower())
        v = base.num(r.get('prezzo'), 0.2, 6.0)
        sid = r.get('idimpianto')
        if not fuel or v is None or not sid:
            continue
        selfs = r.get('isself') in ('1', 'true', 'True')
        cur = best.setdefault(sid, {}).get(fuel)
        if cur is None or (selfs and not cur[1]):
            best[sid][fuel] = (v, selfs)
    return {sid: {f: p for f, (p, _s) in fs.items()} for sid, fs in best.items()}


def feed_day(cond: st.Condenser, day: date, text: str, register: dict, relevant: Callable) -> int:
    n = 0
    for sid, prices in parse_prices(text).items():
        pos = register.get(sid)
        if pos is None:
            continue
        n += 1
        lat, lon, region = pos
        if relevant(lat, lon, region):
            cond.add_station(day, lat, lon, region, prices)
    return n


def quarter_of(d: date) -> tuple:
    return d.year, (d.month - 1) // 3 + 1


def _decode(data: bytes) -> str:
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return data.decode('latin-1')


def read_quarter(path: str, days: set, handle: Callable) -> set:
    """Feed the day files of ``days`` out of a quarterly tar.gz, forward
    only (nothing is unpacked to disk). Returns the days found."""
    found = set()
    try:
        with tarfile.open(path, 'r|gz') as tar:
            for member in tar:
                if not member.isfile():
                    continue
                m = _DAY_NAME.search(member.name)
                if not m:
                    continue
                try:
                    d = date(int(m.group(1)[:4]), int(m.group(1)[4:6]), int(m.group(1)[6:8]))
                except ValueError:
                    continue
                if d not in days:
                    continue
                fh = tar.extractfile(member)
                if fh is None:
                    continue
                handle(d, _decode(fh.read(MAX_DOWNLOAD)))
                found.add(d)
                if found >= days:
                    break
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise base.SourceError('archive not readable: %s' % exc)
    return found


# ── fetching ────────────────────────────────────────────────────────────
def fetch(countries, get: Callable, since: Optional[date] = None, points=None,
          report: Optional[dict] = None, spool_dir: Optional[str] = None,
          today: Optional[date] = None) -> list:
    if countries is not None and 'IT' not in set(countries):
        return []
    today = today or date.today()
    oldest = base.cutoff(since) if since else date(FIRST_YEAR, 1, 1)
    pts = [p for p in st.clean_points(points) if p.day >= oldest and p.day.year >= FIRST_YEAR]
    if not pts:
        return []
    days = {p.day for p in pts if p.day <= today}
    if not days:
        return []
    done, missing, errors = set(), set(), []
    with st.Spool(spool_dir) as spool:
        p = spool.fetch(get, STATIONS_URL, max_bytes=MAX_DOWNLOAD)
        with open(p, 'rb') as fh:
            register = parse_stations(_decode(fh.read()))
        spool.drop(p)
        if not register:
            raise base.SourceError('station list empty')
        regions = st.locate_regions(pts, register.values())
        cond = st.Condenser(pts, regions=regions)
        dlat = st.FALLBACK_KM / 111.0

        def relevant(lat, lon, region):
            if region in regions:
                return True
            return any(abs(q.lat - lat) <= dlat
                       and st.haversine_km(q.lat, q.lon, lat, lon) <= st.FALLBACK_KM for q in pts)

        def handle(d, text):
            feed_day(cond, d, text, register, relevant)

        by_q = {}
        for d in sorted(days):
            by_q.setdefault(quarter_of(d), set()).add(d)
        for (y, q), qdays in sorted(by_q.items()):
            left = set(qdays)
            if quarter_of(today) != (y, q):         # the running quarter is not archived yet
                try:
                    path = spool.fetch(get, QUARTER_URL % (y, y, q), max_bytes=MAX_DOWNLOAD)
                    try:
                        left -= read_quarter(path, qdays, handle)
                    finally:
                        spool.drop(path)
                except Exception as exc:  # noqa: BLE001 - quarter not archived yet, offline ...
                    errors.append('%d/Q%d: %s' % (y, q, str(exc)[:160]))
            if left & {today, today - timedelta(days=1)}:
                try:                                  # the file of the latest extraction
                    path = spool.fetch(get, TODAY_URL, max_bytes=MAX_DOWNLOAD)
                    with open(path, 'rb') as fh:
                        text = _decode(fh.read())
                    spool.drop(path)
                    m = re.search(r'Estrazione del (\d{4}-\d{2}-\d{2})', text[:200])
                    ex = date.fromisoformat(m.group(1)) if m else None
                    if ex in left:
                        handle(ex, text)
                        left.discard(ex)
                except Exception as exc:  # noqa: BLE001
                    errors.append('today: %s' % str(exc)[:160])
            done |= qdays - left
            missing |= left
        stats = spool.stats()
    rows = cond.rows(SOURCE, 'IT')
    st.report_into(report, days_done=sorted(done), days_missing=sorted(missing),
                   errors=errors, rows=len(rows), **stats)
    if not rows and errors:
        raise base.SourceError('; '.join(errors[:3]))
    return rows
