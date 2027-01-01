"""The fuel-price cascade: which published price a charge is compared with.

``resolve(charge, vehicle)`` returns the best value it can find in the local
cache (table ``fuel_prices``), with where it came from and how exact it is:

  stage 1  station / area around the charge, on the charge day
  stage 2  region (ISO 3166-2 or the source's code), day or week
  stage 3  country, week
  stage 4  world figure (month) or an estimate
  stage 5  the fixed value of the user (``fuel_price_fallback``, else 1.65)

Time rule: daily data = the mean of the charge day (the charge's own date,
local time); weekly/monthly data = the period that contains the day;
otherwise the last one published before it, at most ``MAX_AGE_DAYS`` old,
else the next stage. A value from after the charge day is never used,
except at stage 4 (flagged ``future``) when nothing earlier exists.

Prices in another currency are converted with the ECB rate of the charge
day (``fx``, fallback last rate at most 7 days old); without a rate the
candidate is skipped. Gallons are converted to litres; CNG stays per kg.

``resolve`` never touches the network - offline it answers from the cache
and at worst from stage 5. Prices come in through ``fetch_and_store`` in the
fetch loops of the sources (``FuelSource`` adapters, S3/S4).
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

FUELS = ('petrol', 'diesel', 'lpg', 'cng')
GRADES = ('e5', 'e10', 'regular', 'premium', 'diesel', 'lpg', 'cng')
FUEL_GRADES = {
    'petrol': ('e5', 'e10', 'regular', 'premium'),
    'diesel': ('diesel',),
    'lpg': ('lpg',),
    'cng': ('cng',),
}
#: order petrol grades are tried in when the user set none: "Super 95" (E5)
#: is the grade most countries publish, ``regular`` the US/JP name for it.
PETROL_ORDER = ('e5', 'regular', 'e10', 'premium')
LEVELS = ('station', 'area', 'region', 'country', 'world', 'estimate')
UNITS = ('l', 'gal', 'kg')
L_PER_GAL = 3.785411784          # US gallon

STAGE_OF_LEVEL = {'station': 1, 'area': 1, 'region': 2, 'country': 3,
                  'world': 4, 'estimate': 4, 'fixed': 5}
#: accuracy label per level, for the report ("how exact is this value")
ACCURACY = {'station': 'high', 'area': 'high', 'region': 'good', 'country': 'medium',
            'world': 'low', 'estimate': 'low', 'fixed': 'assumed'}

MAX_AGE_DAYS = 21                # a period ended at most this long before the day
FUTURE_MAX_DAYS = 366            # stage 4 only: nearest value after the day
RADIUS_KM = 10.0                 # stage 1: stations/areas around the charge
MAX_PRICE = 1_000_000.0          # per litre in any currency (IDR, VND ...)

GENERATION_KEY = 'fuel_price_data_gen'
GRADE_KEY = 'fuel_grade'          # optional preferred petrol grade
OFF_KEY = 'fuel_sources_off'      # comma list of sources the user switched off

_CC_RE = re.compile(r'^[A-Z]{2}$')
_CUR_RE = re.compile(r'^[A-Z]{3}$')
_REG_RE = re.compile(r'^[A-Z0-9][A-Z0-9-]{0,15}$')


# ── the source interface ────────────────────────────────────────────────
class FuelSource:
    """One source of published fuel prices (an adapter; concrete ones come
    with the source entries of the plan).

    ``fetch(country, period)`` returns rows (dicts with the columns of
    ``fuel_prices``: source, country, region, station_key, fuel, grade,
    period_start, period_end, price, currency, unit, level, lat, lon).
    ``period`` is ``(first_day, last_day)``. It may use the network; it is
    only ever called from a fetch loop through ``fetch_and_store``.
    ``region_keys`` translates a charge's ISO region (and coordinate) into
    the codes the source stores (PADD, département ...)."""

    name = ''
    licence = ''
    attribution = ''
    link = ''
    needs_key = False
    levels: tuple = ()
    countries: tuple = ()          # ISO 3166-1 alpha-2, or ('*',) for all
    history_from: Optional[date] = None

    def meta(self) -> dict:
        return {'name': self.name, 'licence': self.licence, 'attribution': self.attribution,
                'link': self.link, 'needs_key': bool(self.needs_key),
                'levels': list(self.levels), 'countries': list(self.countries),
                'history_from': self.history_from.isoformat() if self.history_from else None}

    def covers(self, country: str) -> bool:
        return '*' in self.countries or (country or '').upper() in self.countries

    def fetch(self, country: str, period: tuple) -> list:  # pragma: no cover - interface
        raise NotImplementedError

    def region_keys(self, country: str, region: Optional[str],
                    lat: Optional[float] = None, lon: Optional[float] = None) -> list:
        return []


_SOURCES: dict = {}


def register(source: FuelSource) -> FuelSource:
    if not source.name or not re.match(r'^[a-z0-9_]{2,32}$', source.name):
        raise ValueError('source name')
    bad = [lv for lv in source.levels if lv not in LEVELS]
    if bad:
        raise ValueError('levels: %s' % bad)
    _SOURCES[source.name] = source
    return source


def unregister(name: str) -> None:
    _SOURCES.pop(name, None)


def sources() -> list:
    return list(_SOURCES.values())


def get_source(name: str) -> Optional[FuelSource]:
    return _SOURCES.get(name)


def source_meta(name: str) -> dict:
    s = _SOURCES.get(name)
    if s:
        return s.meta()
    if name in ('setting', 'legacy', 'default'):
        return {'name': name, 'licence': None, 'attribution': None, 'link': None}
    return {'name': name}


def plain_credit(text: str) -> str:
    """A source's licence line as it is shown: word for word, only without the
    leading "Source:" - the page says that in the user's own language."""
    return re.sub(r'^Source:\s*', '', text or '')


# ── the cache ───────────────────────────────────────────────────────────
def _as_date(v) -> Optional[date]:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str) and v.strip():
        try:
            return date.fromisoformat(v.strip()[:10])
        except ValueError:
            return None
    return None


def _opt_code(v, rx) -> Optional[str]:
    s = str(v or '').strip().upper()
    if not s:
        return None
    return s if rx.match(s) else False


def clean_row(row: dict, source: Optional[str] = None) -> Optional[dict]:
    """A source row checked and normalised, or None when it is unusable."""
    try:
        src = str(source or row.get('source') or '').strip()
        cc = str(row.get('country') or '').strip().upper()
        fuel = str(row.get('fuel') or '').strip().lower()
        grade = str(row.get('grade') or '').strip().lower()
        level = str(row.get('level') or '').strip().lower()
        unit = str(row.get('unit') or 'l').strip().lower()
        cur = str(row.get('currency') or '').strip().upper()
        ps, pe = _as_date(row.get('period_start')), _as_date(row.get('period_end'))
        price = float(row.get('price'))
    except (TypeError, ValueError):
        return None
    if pe is None:
        pe = ps
    region = _opt_code(row.get('region'), _REG_RE)
    if not src or not _CC_RE.match(cc) or fuel not in FUELS or grade not in FUEL_GRADES[fuel] \
            or level not in LEVELS or unit not in UNITS or not _CUR_RE.match(cur) \
            or ps is None or pe < ps or region is False:
        return None
    if not (0 < price < MAX_PRICE) or math.isnan(price):
        return None
    if (fuel == 'cng') != (unit == 'kg'):
        return None
    station_key = str(row.get('station_key') or '').strip()[:64] or None
    lat, lon = row.get('lat'), row.get('lon')
    try:
        lat = float(lat) if lat is not None else None
        lon = float(lon) if lon is not None else None
    except (TypeError, ValueError):
        lat = lon = None
    if lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180):
        lat = lon = None
    if level in ('station', 'area') and (lat is None or lon is None):
        return None
    if level == 'station' and not station_key:
        return None
    if level == 'region' and not region:
        return None
    return {'source': src, 'country': cc, 'region': region or None, 'station_key': station_key,
            'fuel': fuel, 'grade': grade, 'period_start': ps, 'period_end': pe,
            'price': price, 'currency': cur, 'unit': unit, 'level': level,
            'lat': lat, 'lon': lon}


def _key(r) -> tuple:
    g = r.get if isinstance(r, dict) else (lambda k: getattr(r, k))
    return (g('source'), g('country'), g('region') or '', g('station_key') or '',
            g('grade'), g('period_start'))


def store_rows(rows: Iterable[dict], source: Optional[str] = None,
               now: Optional[datetime] = None) -> dict:
    """Insert or update rows in ``fuel_prices`` by their natural key.
    Returns counts; bumps the data generation when anything changed."""
    from models.database import FuelPrice, db
    now = now or datetime.now()
    counts = {'new': 0, 'changed': 0, 'same': 0, 'bad': 0}
    good = []
    for raw in rows:
        r = clean_row(raw, source)
        if r is None:
            counts['bad'] += 1
        else:
            good.append(r)
    if not good:
        return counts
    by_src: dict = {}
    for r in good:
        by_src.setdefault((r['source'], r['country']), []).append(r)
    for (src, cc), part in by_src.items():
        lo = min(r['period_start'] for r in part)
        hi = max(r['period_start'] for r in part)
        have = {_key(x): x for x in FuelPrice.query.filter(
            FuelPrice.source == src, FuelPrice.country == cc,
            FuelPrice.period_start >= lo, FuelPrice.period_start <= hi).all()}
        for r in part:
            k = _key(r)
            old = have.get(k)
            if old is None:
                obj = FuelPrice(fetched_at=now, **r)
                db.session.add(obj)
                have[k] = obj
                counts['new'] += 1
                continue
            diff = False
            for col in ('fuel', 'period_end', 'price', 'currency', 'unit', 'level', 'lat', 'lon'):
                a, b = getattr(old, col), r[col]
                same = (abs(a - b) < 1e-9) if isinstance(a, float) and isinstance(b, float) else a == b
                if not same:
                    setattr(old, col, b)
                    diff = True
            if diff:
                old.fetched_at = now
                counts['changed'] += 1
            else:
                counts['same'] += 1
    db.session.commit()
    if counts['new'] or counts['changed']:
        bump_generation()
    return counts


def _end_transaction() -> None:
    """Session clean before the network (lesson of v3.0.111): pending work
    is committed, an open read transaction closed."""
    from models.database import db
    if db.session.new or db.session.dirty or db.session.deleted:
        db.session.commit()
    else:
        db.session.rollback()


def fetch_and_store(source: FuelSource, country: str, period: tuple) -> dict:
    """The one network step of a source: fetch outside any transaction, then
    store. For the fetch loops; never called by ``resolve``."""
    _end_transaction()
    rows = source.fetch(country, period) or []
    return store_rows(rows, source=source.name)


def generation() -> str:
    from models.database import AppConfig
    return AppConfig.get(GENERATION_KEY) or '0'


def bump_generation() -> str:
    """Price or rate data changed: every stored result is due again."""
    from models.database import AppConfig
    try:
        n = int(AppConfig.get(GENERATION_KEY) or 0) + 1
    except ValueError:
        n = 1
    AppConfig.set(GENERATION_KEY, str(n))
    return str(n)


def disabled_sources() -> set:
    """Sources the user switched off in Settings: not asked any more and not
    used for charges worked out from now on."""
    try:
        from models.database import AppConfig
        raw = str(AppConfig.get(OFF_KEY) or '')
    except Exception:  # noqa: BLE001 - outside the app: nothing is off
        return set()
    return {x.strip() for x in raw.split(',') if x.strip()}


def _rows(*filters) -> list:
    """Cached prices matching ``filters``, without switched-off sources."""
    from models.database import FuelPrice
    q = FuelPrice.query.filter(*filters)
    off = disabled_sources()
    if off:
        q = q.filter(FuelPrice.source.notin_(sorted(off)))
    return q.all()


# ── the answer ──────────────────────────────────────────────────────────
@dataclass
class FuelRef:
    fuel: str
    grade: Optional[str]
    price_local: float               # per ``unit`` in ``currency``
    currency: str
    unit: str
    price_app: Optional[float]       # per ``unit`` in ``app_currency``
    app_currency: str
    fx_day: Optional[date]
    stage: int
    level: str
    source: str
    country: Optional[str] = None
    region: Optional[str] = None
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    distance_km: Optional[float] = None
    future: bool = False
    accuracy: str = 'assumed'
    match: str = ''                  # day | period | before | after | fixed | area
    inputs_hash: str = ''
    skipped: list = field(default_factory=list)   # why higher stages had nothing

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ('fx_day', 'period_start', 'period_end'):
            if d[k] is not None:
                d[k] = d[k].isoformat()
        d['source_meta'] = source_meta(self.source)
        return d


def app_currency() -> str:
    from models.database import AppConfig
    from services import units
    cur = str(AppConfig.get('currency') or units.get_currency() or 'EUR').strip().upper()
    return cur if _CUR_RE.match(cur) else 'EUR'


def grades_for(fuel: str, preferred: Optional[str] = None) -> tuple:
    if fuel != 'petrol':
        return FUEL_GRADES.get(fuel, ())
    if preferred is None:
        from models.database import AppConfig
        preferred = str(AppConfig.get(GRADE_KEY) or '').strip().lower()
    order = list(PETROL_ORDER)
    if preferred in order:
        order.remove(preferred)
        order.insert(0, preferred)
    return tuple(order)


def _distance_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0088 * 2 * math.asin(min(1.0, math.sqrt(a)))


def _per_unit(row) -> tuple:
    """(price, unit) with gallons as litres."""
    if row.unit == 'gal':
        return row.price / L_PER_GAL, 'l'
    return row.price, row.unit


def _charge_day(charge) -> Optional[date]:
    return _as_date(getattr(charge, 'date', None))


_derived_home_cache: dict = {}
DERIVE_FROM = 200                # newest located charges that say where home is


def derived_home() -> Optional[str]:
    """The country most located charges were in, for an install with no saved
    home: a charge without a position is then priced there, not at the fixed
    value. Never stored, a saved home always counts first. None without any
    located charge."""
    try:
        from sqlalchemy import func
        from models.database import Charge, db
        from services import geo_region
        located = (Charge.location_lat.isnot(None), Charge.location_lon.isnot(None))
        # asked for every charge of a run: worked out once per set of positions
        stamp = tuple(db.session.query(func.count(Charge.id), func.max(Charge.id),
                                       func.sum(Charge.location_lat),
                                       func.sum(Charge.location_lon)).filter(*located).one())
        key = (str(db.engine.url), stamp, geo_region.status().get('built'))
        if key not in _derived_home_cache:
            found: dict = {}
            for lat, lon in (db.session.query(Charge.location_lat, Charge.location_lon)
                             .filter(*located).order_by(Charge.date.desc(), Charge.id.desc())
                             .limit(DERIVE_FROM)):
                hit = geo_region.region_of_point(lat, lon)
                if hit and hit[0]:
                    found[hit[0]] = found.get(hit[0], 0) + 1
            _derived_home_cache.clear()
            _derived_home_cache[key] = (max(sorted(found), key=found.get) if found else None)
        return _derived_home_cache[key]
    except Exception:  # noqa: BLE001 - no database, no border file
        logger.debug('derived home', exc_info=True)
        return None


def _where(charge) -> tuple:
    """(country, region, lat, lon) of the charge - worked out locally."""
    lat = getattr(charge, 'location_lat', None)
    lon = getattr(charge, 'location_lon', None)
    try:
        from services import geo_region
        cc, reg, _how = geo_region.region_of(charge)
    except Exception:  # noqa: BLE001 - no border file, no settings
        cc, reg = None, None
    if not cc:
        cc = derived_home()
    try:
        lat, lon = float(lat), float(lon)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            lat = lon = None
    except (TypeError, ValueError):
        lat = lon = None
    return cc, reg, lat, lon


def _region_keys(cc: str, reg: Optional[str], lat, lon) -> list:
    keys = [reg] if reg else []
    for s in sources():
        if not s.covers(cc):
            continue
        try:
            for k in s.region_keys(cc, reg, lat, lon) or []:
                k = str(k or '').strip().upper()
                if k and k not in keys:
                    keys.append(k)
        except Exception:  # noqa: BLE001 - an adapter must not break the answer
            logger.debug('region_keys of %s', s.name, exc_info=True)
    return keys


def _pick_by_time(rows: list, day: date, allow_future: bool) -> Optional[tuple]:
    """From rows of ONE source and grade: (rows of the chosen period, match).
    Containing period (shortest first) → last before (≤ MAX_AGE_DAYS) →
    stage 4 only: first after (≤ FUTURE_MAX_DAYS)."""
    def span(r):
        return (r.period_end - r.period_start).days
    inside = [r for r in rows if r.period_start <= day <= r.period_end]
    if inside:
        best = min(span(r) for r in inside)
        chosen = [r for r in inside if span(r) == best]
        ps = max(r.period_start for r in chosen)
        chosen = [r for r in chosen if r.period_start == ps]
        return chosen, ('day' if best == 0 else 'period')
    before = [r for r in rows if r.period_end < day and (day - r.period_end).days <= MAX_AGE_DAYS]
    if before:
        pe = max(r.period_end for r in before)
        chosen = [r for r in before if r.period_end == pe]
        best = min(span(r) for r in chosen)
        return [r for r in chosen if span(r) == best], 'before'
    if allow_future:
        after = [r for r in rows if r.period_start > day
                 and (r.period_start - day).days <= FUTURE_MAX_DAYS]
        if after:
            ps = min(r.period_start for r in after)
            chosen = [r for r in after if r.period_start == ps]
            best = min(span(r) for r in chosen)
            return [r for r in chosen if span(r) == best], 'after'
    return None


_MATCH_RANK = {'day': 0, 'period': 1, 'before': 2, 'after': 3}


def _build(rows: list, match: str, day: date, fuel: str, grade: str, level: str,
           cur_app: str, distance: Optional[float], skipped: list) -> Optional[FuelRef]:
    """One value from rows of one source/period/grade: the mean (several
    stations of the area, or duplicate publications), converted."""
    vals, units, curs = [], set(), set()
    for r in rows:
        p, u = _per_unit(r)
        vals.append(p)
        units.add(u)
        curs.add(r.currency)
    if len(units) != 1 or len(curs) != 1:
        return None
    cur = curs.pop()
    unit = units.pop()
    price = sum(vals) / len(vals)
    conv = None
    try:
        from services.fuel_price import fx
        conv = fx.convert(price, cur, cur_app, day)
    except Exception:  # noqa: BLE001
        conv = None
    if conv is None:
        skipped.append('%s:%s:no-rate-%s' % (level, rows[0].source, cur))
        return None
    r0 = rows[0]
    regions = {r.region for r in rows}
    return FuelRef(fuel=fuel, grade=grade, price_local=round(price, 6), currency=cur,
                   unit=unit, price_app=round(conv[0], 6), app_currency=cur_app,
                   fx_day=conv[1], stage=STAGE_OF_LEVEL[level], level=level,
                   source=r0.source, country=r0.country,
                   region=(regions.pop() if len(regions) == 1 else None),
                   period_start=min(r.period_start for r in rows),
                   period_end=max(r.period_end for r in rows),
                   distance_km=(round(distance, 2) if distance is not None else None),
                   future=(match == 'after'), accuracy=ACCURACY[level], match=match,
                   skipped=skipped)


def _best_of_sources(rows: list, day: date, fuel: str, grades: tuple, level_of,
                     allow_future: bool, cur_app: str, skipped: list) -> Optional[FuelRef]:
    """Grade order first; within a grade the best source by match, then
    (stage 4) world before estimate, then shorter period, newer, name."""
    for grade in grades:
        g_rows = [r for r in rows if r.grade == grade]
        if not g_rows:
            continue
        cands = []
        by_src: dict = {}
        for r in g_rows:
            by_src.setdefault((r.source, level_of(r)), []).append(r)
        for (src, lvl), part in sorted(by_src.items()):
            hit = _pick_by_time(part, day, allow_future)
            if not hit:
                continue
            chosen, match = hit
            span = (chosen[0].period_end - chosen[0].period_start).days
            gap = min(abs((r.period_start - day).days) if match == 'after'
                      else max(0, (day - r.period_end).days) for r in chosen)
            rank = (_MATCH_RANK[match], 0 if lvl == 'world' else 1, span, gap, src)
            cands.append((rank, chosen, match, lvl))
        for _rank, chosen, match, lvl in sorted(cands, key=lambda c: c[0]):
            ref = _build(chosen, match, day, fuel, grade, lvl, cur_app, None, skipped)
            if ref:
                return ref
    return None


def _stage1(day, cc, lat, lon, fuel, grades, cur_app, skipped) -> Optional[FuelRef]:
    if lat is None or lon is None:
        skipped.append('station:no-coordinate')
        return None
    from models.database import FuelPrice
    # a box around the point first (cheap), the exact distance after
    dlat = RADIUS_KM / 111.0
    dlon = RADIUS_KM / max(1.0, 111.0 * math.cos(math.radians(lat)))
    rows = _rows(
        FuelPrice.country == cc, FuelPrice.fuel == fuel,
        FuelPrice.level.in_(('station', 'area')),
        FuelPrice.period_start <= day, FuelPrice.period_end >= day,
        FuelPrice.lat.between(lat - dlat, lat + dlat),
        FuelPrice.lon.between(lon - dlon, lon + dlon))
    rows = [r for r in rows if r.period_start == day and r.period_end == day]
    near = []
    for r in rows:
        d = _distance_km(lat, lon, r.lat, r.lon)
        if d <= RADIUS_KM:
            near.append((d, r))
    if not near:
        skipped.append('station:none-in-%gkm' % RADIUS_KM)
        return None
    for grade in grades:
        g = [(d, r) for d, r in near if r.grade == grade]
        if not g:
            continue
        by_src: dict = {}
        for d, r in g:
            by_src.setdefault(r.source, []).append((d, r))
        # the source with the nearest value wins; its stations are averaged
        for src, part in sorted(by_src.items(), key=lambda kv: (min(d for d, _ in kv[1]), kv[0])):
            stations = [r for _, r in part if r.level == 'station']
            use = stations or [r for _, r in part]
            dist = min(d for d, r in part if r in use)
            level = ('station' if len(use) == 1 else 'area') if stations else 'area'
            ref = _build(use, 'day', day, fuel, grade, level, cur_app, dist, skipped)
            if ref:
                return ref
    return None


def _fixed(fuel, cur_app, cc, reg) -> FuelRef:
    from services import vehicle_figures as VF
    price, src = VF.fuel_price()
    return FuelRef(fuel=fuel, grade=None, price_local=float(price), currency=cur_app,
                   unit=('kg' if fuel == 'cng' else 'l'), price_app=float(price),
                   app_currency=cur_app, fx_day=None, stage=5, level='fixed', source=src,
                   country=cc, region=reg, accuracy=ACCURACY['fixed'], match='fixed')


def _fuel_of(vehicle) -> str:
    if vehicle is None:
        return 'petrol'
    from services import vehicle_figures as VF
    return VF.fossil_fuel(vehicle)


def inputs_hash(charge, fuel: str, grades: tuple, cc, reg, lat, lon, cur_app: str) -> str:
    """Everything the answer depends on: the charge's day and place, the
    car's fuel, the grade order, the app currency, the fixed value and the
    generation of the price/rate data."""
    from services import vehicle_figures as VF
    fixed = VF.fuel_price()
    day = _charge_day(charge)
    doc = [getattr(charge, 'id', None), day.isoformat() if day else None,
           cc, reg, None if lat is None else round(lat, 4), None if lon is None else round(lon, 4),
           fuel, list(grades), cur_app, [round(fixed[0], 6), fixed[1]], generation()]
    return hashlib.sha256(json.dumps(doc, separators=(',', ':')).encode()).hexdigest()


def resolve(charge, vehicle=None, *, fuel: Optional[str] = None,
            grade: Optional[str] = None) -> FuelRef:
    """The best fuel price for ``charge`` (stage 1 → 5). Always answers;
    reads only the local tables."""
    from models.database import FuelPrice
    if vehicle is None and getattr(charge, 'vehicle_id', None):
        try:
            from models.database import Vehicle, db
            vehicle = db.session.get(Vehicle, charge.vehicle_id)
        except Exception:  # noqa: BLE001
            vehicle = None
    fuel = fuel if fuel in FUELS else _fuel_of(vehicle)
    grades = grades_for(fuel, grade)
    cur_app = app_currency()
    cc, reg, lat, lon = _where(charge)
    day = _charge_day(charge)
    h = inputs_hash(charge, fuel, grades, cc, reg, lat, lon, cur_app)
    skipped: list = []
    ref = None
    if day is None:
        skipped.append('no-day')
    elif not cc:
        skipped.append('no-country')
    else:
        ref = _stage1(day, cc, lat, lon, fuel, grades, cur_app, skipped)
        if ref is None:
            keys = _region_keys(cc, reg, lat, lon)
            if keys:
                rows = _rows(
                    FuelPrice.country == cc, FuelPrice.fuel == fuel,
                    FuelPrice.level == 'region', FuelPrice.region.in_(keys),
                    FuelPrice.period_start <= day,
                    FuelPrice.period_end >= day - timedelta(days=MAX_AGE_DAYS))
                # the ISO region before the source codes, in key order
                for k in keys:
                    part = [r for r in rows if r.region == k]
                    ref = _best_of_sources(part, day, fuel, grades, lambda r: 'region',
                                           False, cur_app, skipped)
                    if ref:
                        break
                if ref is None:
                    skipped.append('region:none')
            else:
                skipped.append('region:unknown')
        if ref is None:
            rows = _rows(
                FuelPrice.country == cc, FuelPrice.fuel == fuel, FuelPrice.level == 'country',
                FuelPrice.period_start <= day,
                FuelPrice.period_end >= day - timedelta(days=MAX_AGE_DAYS))
            ref = _best_of_sources(rows, day, fuel, grades, lambda r: 'country', False,
                                   cur_app, skipped)
            if ref is None:
                skipped.append('country:none')
        if ref is None:
            rows = _rows(
                FuelPrice.country == cc, FuelPrice.fuel == fuel,
                FuelPrice.level.in_(('world', 'estimate')),
                FuelPrice.period_start <= day + timedelta(days=FUTURE_MAX_DAYS),
                FuelPrice.period_end >= day - timedelta(days=MAX_AGE_DAYS))
            ref = _best_of_sources(rows, day, fuel, grades, lambda r: r.level, True,
                                   cur_app, skipped)
            if ref is None:
                skipped.append('world:none')
    if ref is None:
        ref = _fixed(fuel, cur_app, cc, reg)
    ref.skipped = skipped
    ref.inputs_hash = h
    return ref


# ── the stored result per charge ────────────────────────────────────────
def store_ref(charge_id: int, ref: FuelRef, now: Optional[datetime] = None, commit: bool = True):
    """Write ``ref`` into ``charge_fuel_ref`` (one row per charge)."""
    from models.database import ChargeFuelRef, db
    row = db.session.get(ChargeFuelRef, charge_id)
    if row is None:
        row = ChargeFuelRef(charge_id=charge_id)
        db.session.add(row)
    for col in ('fuel', 'grade', 'price_local', 'currency', 'unit', 'price_app', 'app_currency',
                'fx_day', 'stage', 'level', 'source', 'country', 'region', 'period_start',
                'period_end', 'distance_km', 'future', 'inputs_hash'):
        setattr(row, col, getattr(ref, col))
    row.computed_at = now or datetime.now()
    if commit:
        db.session.commit()
    return row


def is_current(charge, vehicle=None) -> bool:
    """Does the stored row still match the inputs? (cheap check for the
    background recalculation)."""
    from models.database import ChargeFuelRef, db
    row = db.session.get(ChargeFuelRef, getattr(charge, 'id', None))
    if row is None:
        return False
    if vehicle is None and getattr(charge, 'vehicle_id', None):
        from models.database import Vehicle
        vehicle = db.session.get(Vehicle, charge.vehicle_id)
    fuel = _fuel_of(vehicle)
    cc, reg, lat, lon = _where(charge)
    return row.inputs_hash == inputs_hash(charge, fuel, grades_for(fuel), cc, reg, lat, lon,
                                          app_currency())


def resolve_and_store(charge, vehicle=None, now: Optional[datetime] = None) -> FuelRef:
    ref = resolve(charge, vehicle)
    store_ref(charge.id, ref, now=now)
    return ref
