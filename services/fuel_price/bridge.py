"""The joint between the source adapters (``sources/``) and the cache.

The adapters speak their own row format (``sources/base.py``: grades
``ron95``/``standard``, unit ``L``/``gal_us``, levels ``country``/``region``/
``city``/``area``); the cache (``core.store_rows``) speaks the cascade's
(``e5``/``diesel``, ``l``/``gal``, ``station``/``area``/``region``/
``country``/``world``/``estimate``). ``to_core_rows`` translates, ``sink``
is the ``sink(source, rows, meta, info)`` the fetch loops are handed.

``register_all`` makes every adapter known to ``core`` as a ``FuelSource``
(name, licence, attribution, link for the tooltip of the report, and the
region keys a charge's ISO region maps to: ``FR-75`` → ``75``).
"""
from __future__ import annotations

import logging
from typing import Iterable, Optional

from . import core

logger = logging.getLogger(__name__)

#: adapter (fuel, grade) → cascade grade. The order inside one target grade
#: is the preference when a source publishes two of them for the same day
#: (RON 98 before RON 97 for "premium").
GRADE_MAP = {
    ('petrol', 'ron95'): 'e5',
    ('petrol', 'e10'): 'e10',
    ('petrol', 'ron91'): 'regular',
    ('petrol', 'regular'): 'regular',
    ('petrol', 'ron98'): 'premium',
    ('petrol', 'ron97'): 'premium',
    ('petrol', 'premium'): 'premium',
    ('diesel', 'standard'): 'diesel',
    ('diesel', 'diesel'): 'diesel',
    ('lpg', 'standard'): 'lpg',
    ('lpg', 'lpg'): 'lpg',
}
_GRADE_RANK = {k: i for i, k in enumerate(GRADE_MAP)}
UNIT_MAP = {'l': 'l', 'gal_us': 'gal', 'gal': 'gal', 'kg': 'kg'}
#: sources whose plain ``country`` rows are world-database figures (stage 4)
WORLD_SOURCES = ('worldbank',)


def _level(row: dict, source: str) -> Optional[str]:
    lv = str(row.get('level') or '').strip().lower()
    if lv == 'country':
        if row.get('estimated') or source == 'estimate':
            return 'estimate'
        if source in WORLD_SOURCES:
            return 'world'
        return 'country'
    if lv == 'region':
        return 'region' if row.get('region') else None
    if lv == 'area':
        return 'area' if row.get('lat') is not None and row.get('lon') is not None else None
    # 'city': a single town without a position - the state/prefecture row of
    # the same source answers the region stage better than a town mean
    return None


def to_core_rows(rows: Iterable[dict], source: Optional[str] = None) -> list:
    """Adapter rows → rows for ``core.store_rows``. Unusable rows (a grade
    the cascade has no name for, a city row, an area without a position)
    are left out; two rows that land on the same key keep the preferred
    grade."""
    best: dict = {}
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        src = str(source or r.get('source') or '').strip()
        fuel = str(r.get('fuel') or '').strip().lower()
        g_in = str(r.get('grade') or '').strip().lower()
        grade = GRADE_MAP.get((fuel, g_in))
        unit = UNIT_MAP.get(str(r.get('unit') or 'L').strip().lower())
        level = _level(r, src)
        if not src or grade is None or unit is None or level is None:
            continue
        out = {'source': src, 'country': r.get('country'), 'region': r.get('region') or None,
               'station_key': r.get('station_key') or None, 'fuel': fuel, 'grade': grade,
               'period_start': r.get('period_start'), 'period_end': r.get('period_end'),
               'price': r.get('price'), 'currency': r.get('currency'), 'unit': unit,
               'level': level, 'lat': r.get('lat'), 'lon': r.get('lon')}
        key = (src, str(out['country'] or '').upper(), out['region'] or '',
               out['station_key'] or '', grade, str(out['period_start']))
        rank = _GRADE_RANK.get((fuel, g_in), 99)
        if key not in best or rank < best[key][0]:
            best[key] = (rank, out)
    return [v[1] for v in best.values()]


def sink(source: str, rows: list, meta: Optional[dict] = None, info: Optional[dict] = None) -> dict:
    """``sink(source, rows, meta, info)`` for the fetch loops: translate and
    store. Returns the counts of ``core.store_rows``."""
    core_rows = to_core_rows(rows, source)
    counts = core.store_rows(core_rows, source=source)
    counts['dropped'] = len(rows or []) - len(core_rows)
    logger.info('fuel prices %s stored: %s', source, counts)
    return counts


class AdapterSource(core.FuelSource):
    """An adapter module as ``core.FuelSource``: its credits for the report
    and the region keys. ``fetch`` stays with the adapter and the loops."""

    def __init__(self, mod, levels: tuple, countries):
        m = getattr(mod, 'META', {}) or {}
        self.name = mod.SOURCE
        self.licence = m.get('license') or m.get('licence') or ''
        self.attribution = m.get('attribution') or ''
        self.link = m.get('link') or ''
        self.needs_key = bool(m.get('needs_key'))
        self.levels = levels
        self.countries = tuple(sorted(countries)) if countries else ('*',)

    def region_keys(self, country, region, lat=None, lon=None) -> list:
        cc = (country or '').upper()
        reg = (region or '').upper()
        if reg.startswith(cc + '-') and len(reg) > len(cc) + 1:
            return [reg[len(cc) + 1:]]
        return []


_registered = False


def register_all() -> int:
    """Make every adapter known to ``core`` (once). Returns how many."""
    global _registered
    from . import sources as S
    from .sources import estimate
    mods = list(S.ADAPTERS) + list(S.STATION_ADAPTERS) + list(S.LIVE_ADAPTERS) + [estimate]
    n = 0
    for mod in mods:
        name = getattr(mod, 'SOURCE', '')
        if not name:
            continue
        if mod is estimate:
            levels = ('estimate',)
        elif name in WORLD_SOURCES:
            levels = ('world',)
        elif mod in S.STATION_ADAPTERS:
            levels = ('area', 'region')
        elif mod in S.LIVE_ADAPTERS:
            levels = ('area',)
        else:
            levels = ('country', 'region')
        try:
            core.register(AdapterSource(mod, levels, getattr(mod, 'COUNTRIES', None)))
            n += 1
        except ValueError:
            logger.debug('fuel source %s not registered', name, exc_info=True)
    _registered = True
    return n


def ensure_registered() -> None:
    if not _registered:
        register_all()
