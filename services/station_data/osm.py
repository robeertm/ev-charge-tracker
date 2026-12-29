# -*- coding: utf-8 -*-
"""OpenStreetMap charging stations via the Overpass API, one tile at a time."""
from __future__ import annotations

import json

from . import net
from .base import Adapter, kind_from, parse_power, station
from .tiles import tile_bbox

OVERPASS_URL = 'https://overpass-api.de/api/interpreter'

ADAPTER = Adapter(
    key='osm',
    name='OpenStreetMap',
    licence='ODbL 1.0',
    licence_url='https://opendatacommons.org/licenses/odbl/1-0/',
    attribution='© OpenStreetMap contributors',
    url='https://www.openstreetmap.org/copyright',
    mode='tile',
    needs_key=False,
    note='amenity=charging_station via Overpass, one 0.25° tile per request',
)

# Socket types that only exist as DC.
_DC_SOCKETS = {'type2_combo', 'type1_combo', 'chademo', 'tesla_supercharger',
               'tesla_supercharger_ccs', 'gb_dc'}


def query(key: str) -> str:
    """Overpass QL for a whole tile. The box is the tile itself."""
    s, w, n, e = tile_bbox(key)
    return ('[out:json][timeout:90];'
            f'nwr["amenity"="charging_station"]({s:.2f},{w:.2f},{n:.2f},{e:.2f});'
            'out center tags;')


def operator_of(tags: dict):
    """operator, then network, then brand."""
    for k in ('operator', 'network', 'brand'):
        v = (tags.get(k) or '').strip()
        if v:
            return v.split(';')[0].strip()
    return None


def _power_and_dc(tags: dict):
    powers, dc = [], False
    for k, v in tags.items():
        if not k.startswith('socket:'):
            if k in ('charging_station:output', 'maxpower'):
                p = parse_power(v)
                if p:
                    powers.append(p)
            continue
        parts = k.split(':')
        if len(parts) == 2 and parts[1] in _DC_SOCKETS and str(v).strip().lower() not in ('0', 'no'):
            dc = True
        if len(parts) == 3 and parts[2] == 'output':
            p = parse_power(v)
            if p:
                powers.append(p)
    return (max(powers) if powers else None), dc


def parse(data) -> list[dict]:
    if isinstance(data, (bytes, str)):
        data = json.loads(data)
    out = []
    for el in (data or {}).get('elements') or ():
        tags = el.get('tags') or {}
        lat, lon = el.get('lat'), el.get('lon')
        if lat is None and isinstance(el.get('center'), dict):
            lat, lon = el['center'].get('lat'), el['center'].get('lon')
        power, dc = _power_and_dc(tags)
        st = station(lat, lon, operator_of(tags), tags.get('name'), power,
                     kind_from(power, dc), tags.get('capacity'),
                     price=tags.get('charge'))
        if st:
            out.append(st)
    return out


def fetch_tile(key: str) -> list[dict]:
    body = net.fetch(OVERPASS_URL, data=('data=' + _quote(query(key))).encode(),
                     headers={'Content-Type': 'application/x-www-form-urlencoded'},
                     timeout=120)
    return parse(body)


def _quote(text: str) -> str:
    from urllib.parse import quote
    return quote(text, safe='')
