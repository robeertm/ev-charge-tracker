# -*- coding: utf-8 -*-
"""Open Charge Map, optional: asked for a whole tile (bounding box), never for
the charge's own position. Needs a (free) API key; without one it is off."""
from __future__ import annotations

import json
from urllib.parse import urlencode

from . import net
from .base import Adapter, kind_from, station
from .tiles import tile_bbox

OCM_URL = 'https://api.openchargemap.io/v3/poi/'

ADAPTER = Adapter(
    key='ocm',
    name='Open Charge Map',
    licence='CC BY-SA 4.0',
    licence_url='https://creativecommons.org/licenses/by-sa/4.0/',
    attribution='Open Charge Map contributors',
    url='https://openchargemap.org',
    mode='tile',
    needs_key=True,
    note='optional; used only with an API key, asked per 0.25° tile',
)


def url_for(key: str) -> str:
    s, w, n, e = tile_bbox(key)
    params = {'output': 'json', 'compact': 'true', 'verbose': 'false',
              'maxresults': 5000,
              'boundingbox': f'({n:.2f},{w:.2f}),({s:.2f},{e:.2f})'}
    return OCM_URL + '?' + urlencode(params)


def parse(data) -> list[dict]:
    from services.openchargemap_service import _max_power_kw, _operator_from_poi, _station_title
    if isinstance(data, (bytes, str)):
        data = json.loads(data)
    out = []
    for poi in data if isinstance(data, list) else ():
        ai = (poi or {}).get('AddressInfo') or {}
        power = _max_power_kw(poi)
        dc = any(isinstance(c, dict) and c.get('CurrentTypeID') == 30
                 for c in (poi.get('Connections') or ()))
        st = station(ai.get('Latitude'), ai.get('Longitude'), _operator_from_poi(poi),
                     _station_title(poi), power, kind_from(power, dc),
                     poi.get('NumberOfPoints'))
        if st:
            out.append(st)
    return out


def fetch_tile(key: str, api_key: str) -> list[dict]:
    return parse(net.fetch(url_for(key), headers={'X-API-Key': api_key}, timeout=60))
