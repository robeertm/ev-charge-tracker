# -*- coding: utf-8 -*-
"""Which operator runs the charging point? A chain of sources, one interface.

``detect(lat, lon, country, kind, ...)`` returns ``{'operator', 'source',
'distance_m', 'confidence', 'power_kw'}`` (``operator`` None = nobody knows).
``confidence`` is ``'sure'`` or ``'guess'``.

Stage 1 (this file): our own knowledge.

1. A wallbox measurement overlapping the charge, or a stop labelled "home"
   → the private home charger (sure). A stop labelled "work" → work (sure).
   Both only for AC: a DC charge is never at home or at work.
2. Earlier confirmed charges within ``OWN_CHARGES_M`` of the spot: sure when
   all of them name the same operator, else a guess (the most recent one's
   operator wins).

Stage 2: open charging-station data (``services/station_data``: national
registers, OpenStreetMap, optionally Open Charge Map), kept locally; only a
coarse 0.25° tile ever leaves the install. Nearest station with an operator
within 50 m; its power tells AC/DC (≥ 50 kW or a DC plug = DC).

The first source with a sure answer wins; a guess only stands when no later
source is sure. No coordinates are written to the log.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

SURE, GUESS = 'sure', 'guess'
# Earlier charges this close count as "the same charging point". (150 m stay
# the radius of the AC place memory in charge_kind; here stage 1 is stricter.)
OWN_CHARGES_M = 50.0
AC_PLACE_MEMORY_M = 150.0


def _result(operator=None, source=None, distance_m=None, confidence=None, power_kw=None):
    return {'operator': operator, 'source': source, 'distance_m': distance_m,
            'confidence': confidence, 'power_kw': power_kw, 'price': None}


def _valid(lat, lon) -> bool:
    try:
        return (lat is not None and lon is not None
                and -90 <= float(lat) <= 90 and -180 <= float(lon) <= 180
                and not (float(lat) == 0 and float(lon) == 0))
    except (TypeError, ValueError):
        return False


def _wallbox_overlaps(start, end) -> bool:
    if start is None or end is None:
        return False
    try:
        from models.database import WallboxCharge
        s = int(start.timestamp())
        e = int(end.timestamp())
        return WallboxCharge.query.filter(WallboxCharge.start_ts <= e,
                                          WallboxCharge.end_ts >= s).first() is not None
    except Exception:
        logger.debug('wallbox lookup failed', exc_info=True)
        return False


def from_home_work(lat, lon, country, kind, *, label=None, start=None, end=None, **_):
    if kind == 'DC':
        return None
    from services.i18n import t
    if label == 'home' or _wallbox_overlaps(start, end):
        return _result(t('set.op_home_private'), 'home', 0.0, SURE)
    if label == 'work':
        return _result(t('set.op_work'), 'work', 0.0, SURE)
    return None


def from_own_charges(lat, lon, country, kind, *, exclude_id=None, **_):
    """Earlier CONFIRMED charges at the same spot (the old suggest_operator)."""
    if not _valid(lat, lon):
        return None
    from models.database import Charge
    from services.trips_service import _haversine_m
    d = 0.002   # ~220 m in latitude, generous box before the exact distance
    q = Charge.query.filter(
        Charge.needs_review.isnot(True),
        Charge.operator.isnot(None),
        Charge.location_lat.between(float(lat) - d, float(lat) + d),
        Charge.location_lon.between(float(lon) - 2 * d, float(lon) + 2 * d),
    )
    if exclude_id is not None:
        q = q.filter(Charge.id != exclude_id)
    near = []
    for c in q.order_by(Charge.date.desc()).limit(50).all():
        dist = _haversine_m(float(lat), float(lon), c.location_lat, c.location_lon)
        if dist <= AC_PLACE_MEMORY_M:
            near.append((dist, c))
    if not near:
        return None
    close = [(dist, c) for dist, c in near if dist <= OWN_CHARGES_M]
    pool = close or ([] if kind == 'DC' else near)
    if not pool:
        return None
    same = [(dist, c) for dist, c in pool if kind and c.charge_type == kind]
    dist, c = (same or pool)[0]
    ops = {x.operator for _, x in pool}
    conf = SURE if close and len(ops) == 1 else GUESS
    res = _result(c.operator, 'own_charges', round(dist, 1), conf)
    # an estimated price is nobody's confirmation: it is never handed on
    res['price'] = next((x.eur_per_kwh for _, x in [(dist, c)] + (same or pool)
                         if x.eur_per_kwh is not None and not x.cost_estimated), None)
    return res


def used_before(operator) -> int:
    """How well the user knows this operator: a tariff for it counts like a
    charge, plus the confirmed charges filed under its name."""
    from services import operator_match, tariff_pricing
    n = 1 if tariff_pricing.tariff_of(None, operator) is not None else 0
    from models.database import Charge, db
    for name, count in (db.session.query(Charge.operator, db.func.count(Charge.id))
                        .filter(Charge.needs_review.isnot(True), Charge.operator.isnot(None))
                        .group_by(Charge.operator).all()):
        if operator_match.same(name, operator):
            n += count
    return n


def from_station_data(lat, lon, country, kind, *, fetch='async', power_kw=None, **_):
    """Open charging-station data (stage 2). ``fetch='sync'`` only where a
    person waits for the answer; otherwise missing data is fetched in the
    background and this source answers next time."""
    if not _valid(lat, lon):
        return None
    from services import station_data
    hit = station_data.lookup(lat, lon, kind, fetch=fetch, power_kw=power_kw, used=used_before)
    if not hit:
        return None
    res = _result(hit['operator'], hit['source'], hit['distance_m'], hit['confidence'],
                  hit.get('power_kw'))
    res['station_kind'] = hit.get('station_kind')
    res['station_name'] = hit.get('name')
    res['station_price'] = hit.get('price')
    res['candidates'] = hit.get('candidates') or []
    return res


SOURCES = (from_home_work, from_own_charges, from_station_data)


def detect(lat, lon, country=None, kind=None, **ctx) -> dict:
    """First source with a sure answer wins; a guess stands only when no later
    source is sure. No answer → operator None."""
    first_guess = None
    for src in SOURCES:
        try:
            res = src(lat, lon, country, kind, **ctx)
        except Exception:
            logger.warning('operator source %s failed', src.__name__, exc_info=True)
            continue
        if res and res.get('operator'):
            if res.get('confidence') != GUESS:
                return res
            first_guess = first_guess or res
    return first_guess or _result()
