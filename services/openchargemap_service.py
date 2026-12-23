"""Nearest charging-station / operator lookup via Open Charge Map (OCM).

Open Charge Map (https://openchargemap.org) is a free, community-run open
registry of ~600k charging stations worldwide, each with operator name,
coordinates, connector power and (sometimes) usage cost. It's the one
resource from the `awesome-ev-charging` list that maps directly onto this
app's existing charge-form workflow: we already capture the car's GPS at
the moment of charging and reverse-geocode it via Nominatim — OCM lets us
take that same coordinate and derive *which CPO* the charge happened at,
so the operator field (and thus the price auto-fill) can be pre-filled.

The lookup goes through ``services.station_data`` (national
registers, OpenStreetMap, and Open Charge Map only when a key is set), always
for a whole coarse tile — the exact position never leaves the install. The
old per-position cache (``OcmCache``) is no longer read or written. This
module keeps the pure helpers that read an OCM POI (used by
``services/station_data/ocm.py``) and ``nearest_operator`` for the charge
form. Open Charge Map data is CC BY-SA 4.0; its key is optional and stored in
``AppConfig['ocm_api_key']``.
"""
from __future__ import annotations

import json
import logging
import math
from typing import Optional

logger = logging.getLogger(__name__)

# Only *suggest* an operator when the picked station is this close. The
# station search itself stops at 50 m (services/station_data/base.MATCH_M).
DEFAULT_MAX_DISTANCE_M = 150


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres between two WGS84 points."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = (math.sin(dphi / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2)
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _operator_from_poi(poi: dict) -> Optional[str]:
    """Extract a clean CPO name from one OCM POI object.

    Prefers the expanded ``OperatorInfo.Title``. OCM uses a handful of
    placeholder operators for "unknown"; those are treated as no-operator
    so we never auto-fill a meaningless value.
    """
    if not isinstance(poi, dict):
        return None
    op = poi.get('OperatorInfo') or {}
    if not isinstance(op, dict):
        return None
    title = (op.get('Title') or '').strip()
    if not title:
        return None
    low = title.lower()
    if low in ('(unknown operator)', 'unknown', 'unknown operator',
               '(business owner at site)', 'private individual',
               'private owner', 'test operator'):
        return None
    return title


def _station_title(poi: dict) -> Optional[str]:
    """Human-readable station label from ``AddressInfo.Title``."""
    if not isinstance(poi, dict):
        return None
    ai = poi.get('AddressInfo') or {}
    if not isinstance(ai, dict):
        return None
    title = (ai.get('Title') or '').strip()
    return title or None


def _max_power_kw(poi: dict) -> Optional[float]:
    """Highest per-connector PowerKW advertised at the station, if any."""
    conns = poi.get('Connections')
    if not isinstance(conns, list):
        return None
    powers = []
    for c in conns:
        if isinstance(c, dict):
            try:
                p = float(c.get('PowerKW'))
                if p > 0:
                    powers.append(p)
            except (TypeError, ValueError):
                continue
    return max(powers) if powers else None


def pick_nearest(pois: list, lat: float, lon: float) -> Optional[dict]:
    """From a list of OCM POI objects pick the closest one to (lat, lon)
    and return a compact normalised dict, or ``None`` if the list is empty.

    Distance is recomputed locally with haversine rather than trusting
    OCM's ``AddressInfo.Distance`` — that field's unit depends on the
    request and isn't present in every response shape.
    """
    if not isinstance(pois, list):
        return None
    best = None
    best_d = None
    for poi in pois:
        ai = (poi or {}).get('AddressInfo') or {}
        try:
            plat = float(ai.get('Latitude'))
            plon = float(ai.get('Longitude'))
        except (TypeError, ValueError):
            continue
        d = _haversine_m(lat, lon, plat, plon)
        if best_d is None or d < best_d:
            best_d = d
            best = poi
    if best is None:
        return None
    return {
        'operator': _operator_from_poi(best),
        'title': _station_title(best),
        'distance_m': int(round(best_d)),
        'power_kw': _max_power_kw(best),
        'poi': best,
    }


def nearest_operator(lat: float, lon: float,
                     max_distance_m: int = DEFAULT_MAX_DISTANCE_M) -> Optional[dict]:
    """Return ``{'operator', 'title', 'distance_m', 'power_kw', 'source',
    'confidence', 'station_kind'}`` for the charging station nearest to
    (lat, lon), or ``None``.

    This no longer asks Open Charge Map for the exact position.
    It goes through ``services.station_data``: national registers,
    OpenStreetMap and — only with a key — Open Charge Map, each asked for a
    whole coarse tile (0.25°) and kept locally. A person waits for this answer
    (the GPS button of the charge form), so a missing tile is fetched right
    away. Stations farther than ``min(max_distance_m, 50 m)`` are no match.
    """
    from services import station_data
    hit = station_data.lookup(lat, lon, None, fetch='sync')
    if not hit or hit['distance_m'] > max_distance_m:
        return None
    return {'operator': hit['operator'], 'title': hit.get('name'),
            'distance_m': int(round(hit['distance_m'])), 'power_kw': hit.get('power_kw'),
            'source': hit['source'], 'confidence': hit['confidence'],
            'station_kind': hit.get('station_kind')}


def _apply_distance_gate(row, max_distance_m: int) -> Optional[dict]:
    """Turn a cache row into the public result dict, honouring the
    caller's distance gate. A station outside the gate still counts as a
    resolved lookup (we don't refetch) but yields ``None``."""
    if row.distance_m is None:
        return None
    if row.distance_m > max_distance_m:
        return None
    power_kw = None
    if row.raw_json:
        try:
            power_kw = _max_power_kw(json.loads(row.raw_json))
        except Exception:
            power_kw = None
    return {
        'operator': row.operator,
        'title': row.title,
        'distance_m': row.distance_m,
        'power_kw': power_kw,
    }
