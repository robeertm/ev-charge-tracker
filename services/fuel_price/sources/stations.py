"""Shared pieces of the station-history adapters (France, Spain, Italy).

The official files list every station with its price of the day. Nothing of
that is kept: while a file is read, the prices are condensed at once into two
kinds of rows around the charges of the user,

  * ``area``    the median price of the stations within 5 km of the charge
                coordinate on the charge day (15 km when there is none within
                5 km); the row carries the centre of a 0.01 degree cell
                (about 1 km), never the exact coordinate of the charge;
  * ``region``  the median price of all stations of the département /
                province on that day.

The coordinate of a charge stays on the device: the bulk files are
downloaded as they are (no request carries a position) and are searched
locally. The downloaded files live in a spool folder and are deleted when
the run is over (``Spool``); only the condensed rows are handed back, in the
row format of ``base.py``.

Privacy note for the rows themselves: an area row is keyed by its cell, so
two charges of one day in one cell share a row.
"""
from __future__ import annotations

import logging
import math
import os
import shutil
import tempfile
from collections import Counter, namedtuple
from datetime import date, datetime
from statistics import median
from typing import Callable, Iterable, Iterator, Optional

from . import base

logger = logging.getLogger(__name__)

AREA_KM = 5.0
FALLBACK_KM = 15.0
CELL_DEG = 0.01
# A price older than this on the day it is looked up is not used (a station
# whose price was not touched for two weeks has probably left the register).
MAX_STALE_DAYS = 14

Point = namedtuple('Point', 'day lat lon')


# ── geometry ────────────────────────────────────────────────────────────
def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0088 * 2 * math.asin(min(1.0, math.sqrt(a)))


def coord(value, lo: float, hi: float) -> Optional[float]:
    """A coordinate cell (text with a decimal comma or point) inside
    [lo, hi], else None. 0 is not a position."""
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(str(value).strip().replace(',', '.'))
    except ValueError:
        return None
    if v != v or v == 0.0 or not (lo <= v <= hi):
        return None
    return v


def cell_centre(lat: float, lon: float) -> tuple:
    """The centre of the 0.01 degree cell holding the position."""
    return (round(round(lat / CELL_DEG) * CELL_DEG, 2), round(round(lon / CELL_DEG) * CELL_DEG, 2))


def points_from_charges(charges: Iterable, keep: Optional[Callable] = None) -> list:
    """``Point`` list from charge objects (``date``, ``location_lat``,
    ``location_lon``); charges without a usable position or day are left
    out. ``keep(charge)`` can restrict to one country."""
    out = []
    for c in charges:
        if keep is not None and not keep(c):
            continue
        d = getattr(c, 'date', None)
        if isinstance(d, datetime):
            d = d.date()
        try:
            lat, lon = float(c.location_lat), float(c.location_lon)
        except (TypeError, ValueError, AttributeError):
            continue
        if not isinstance(d, date) or not (-90 <= lat <= 90 and -180 <= lon <= 180) \
                or (lat == 0 and lon == 0):
            continue
        out.append(Point(d, lat, lon))
    return out


def clean_points(points: Iterable) -> list:
    out = []
    for p in points or []:
        try:
            d, lat, lon = p
            if isinstance(d, datetime):
                d = d.date()
            if isinstance(d, str):
                d = date.fromisoformat(d[:10])
            out.append(Point(d, float(lat), float(lon)))
        except (TypeError, ValueError):
            continue
    return out


# ── the spool: downloads on disk, deleted at the end ────────────────────
class Spool:
    """Downloaded raw files. ``fetch`` saves the bytes of a download to a
    file in a private folder (the memory is freed), ``drop`` deletes one,
    ``close`` removes the folder. ``stats`` tells how much was downloaded
    and the most that lay on disk at once."""

    def __init__(self, base_dir: Optional[str] = None):
        if base_dir:
            os.makedirs(base_dir, exist_ok=True)
        self.dir = tempfile.mkdtemp(prefix='fuel-raw-', dir=base_dir)
        os.chmod(self.dir, 0o700)
        self.downloaded = 0
        self.peak = 0
        self._live = {}
        self._n = 0

    def fetch(self, get: Callable, url: str, **kw) -> str:
        data = get(url, **kw)
        self._n += 1
        path = os.path.join(self.dir, 'raw-%d' % self._n)
        with open(path, 'wb') as fh:
            fh.write(data)
        self.downloaded += len(data)
        self._live[path] = len(data)
        self.peak = max(self.peak, sum(self._live.values()))
        return path

    def drop(self, path: str) -> None:
        self._live.pop(path, None)
        try:
            os.remove(path)
        except OSError:
            pass

    def close(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def stats(self) -> dict:
        return {'downloaded_bytes': self.downloaded, 'peak_raw_bytes': self.peak}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# ── condensing ──────────────────────────────────────────────────────────
class Condenser:
    """Collects station prices and condenses them around the points.

    ``add_station(day, lat, lon, region, prices)`` takes one station on one
    day, ``prices`` = ``{(fuel, grade): price}``. ``regions`` limits which
    regions' medians are kept (None = all): for the big files it is worked
    out before the file is read (``locate_regions``), so memory stays small.
    """

    def __init__(self, points: Iterable, regions: Optional[set] = None,
                 area_km: float = AREA_KM, fallback_km: float = FALLBACK_KM):
        self.points = clean_points(points)
        self.area_km = area_km
        self.fallback_km = fallback_km
        self.regions = None if regions is None else set(regions)
        self.by_day = {}
        for i, p in enumerate(self.points):
            self.by_day.setdefault(p.day, []).append(i)
        self._area = {}      # (idx, fuel, grade) -> ([near], [far])
        self._reg = {}       # (region, day, fuel, grade) -> [prices]
        self._votes = {}     # idx -> (Counter near, Counter far): regions of the stations around
        self._dlat = fallback_km / 111.0

    @property
    def days(self) -> set:
        return set(self.by_day)

    def wants_day(self, day) -> bool:
        return day in self.by_day

    def add_station(self, day, lat: float, lon: float, region: Optional[str], prices: dict) -> None:
        idxs = self.by_day.get(day)
        if not idxs or not prices:
            return
        for i in idxs:
            p = self.points[i]
            if abs(p.lat - lat) > self._dlat:
                continue
            d = haversine_km(p.lat, p.lon, lat, lon)
            if d > self.fallback_km:
                continue
            if region:
                v = self._votes.setdefault(i, (Counter(), Counter()))
                v[0 if d <= self.area_km else 1][region] += 1
            for (fuel, grade), price in prices.items():
                near, far = self._area.setdefault((i, fuel, grade), ([], []))
                (near if d <= self.area_km else far).append(price)
        if region and (self.regions is None or region in self.regions):
            for (fuel, grade), price in prices.items():
                self._reg.setdefault((region, day, fuel, grade), []).append(price)

    def region_of_point(self, i: int) -> Optional[str]:
        """The region most of the stations around the point belong to (a
        register may carry a few stations with a wrong position; the nearest
        one alone is not trusted)."""
        return _winner(self._votes.get(i))

    def rows(self, source: str, country: str, currency: str = 'EUR') -> list:
        out = []
        seen = set()
        for (i, fuel, grade), (near, far) in sorted(self._area.items(), key=lambda kv: kv[0]):
            vals = near or far
            if not vals:
                continue
            p = self.points[i]
            lat, lon = cell_centre(p.lat, p.lon)
            key = ('a', lat, lon, p.day, fuel, grade)
            if key in seen:
                continue
            seen.add(key)
            out.append(base.make_row(
                source, country, fuel, grade, (base.iso(p.day), base.iso(p.day)),
                median(vals), currency, 'L', 'area', region=self.region_of_point(i) or '',
                station_key='c%.2f,%.2f' % (lat, lon), lat=lat, lon=lon, stations=len(vals)))
        for i, p in enumerate(self.points):
            reg = self.region_of_point(i)
            if not reg:
                continue
            for (r, day, fuel, grade), vals in sorted(self._reg.items()):
                if r != reg or day != p.day:
                    continue
                key = ('r', r, day, fuel, grade)
                if key in seen:
                    continue
                seen.add(key)
                out.append(base.make_row(
                    source, country, fuel, grade, (base.iso(day), base.iso(day)),
                    median(vals), currency, 'L', 'region', region=r, stations=len(vals)))
        return out


def _winner(votes) -> Optional[str]:
    """Most frequent region among the near stations, else among the far."""
    if not votes:
        return None
    for c in votes:
        if c:
            return sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    return None


def locate_regions(points: Iterable, stations: Iterable, area_km: float = AREA_KM,
                   fallback_km: float = FALLBACK_KM) -> set:
    """The regions the points lie in: the region most stations within
    ``area_km`` of a point belong to (else within ``fallback_km``).
    ``stations`` yields ``(lat, lon, region)``."""
    pts = clean_points(points)
    votes = {}
    dlat = fallback_km / 111.0
    for lat, lon, region in stations:
        if not region:
            continue
        for i, p in enumerate(pts):
            if abs(p.lat - lat) > dlat:
                continue
            d = haversine_km(p.lat, p.lon, lat, lon)
            if d <= fallback_km:
                votes.setdefault(i, (Counter(), Counter()))[0 if d <= area_km else 1][region] += 1
    return {w for w in (_winner(v) for v in votes.values()) if w}


def day_range(points: Iterable) -> tuple:
    ds = [p.day for p in points]
    return (min(ds), max(ds)) if ds else (None, None)


def iter_days(points: Iterable) -> list:
    return sorted({p.day for p in points})


def report_into(report: Optional[dict], **kw) -> None:
    if report is not None:
        report.update(kw)
