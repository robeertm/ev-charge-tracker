# -*- coding: utf-8 -*-
"""The coarse grid: the only place information that ever leaves the install.

A tile is a 0.25° × 0.25° cell (about 25 km north–south), named by its
south-west corner with exactly two decimals: ``"48.25:11.50"``. Every query to
an outside source asks for a whole tile; a charge's own coordinate never
appears in a request.
"""
from __future__ import annotations

import math

TILE_DEG = 0.25


def _corner(value: float) -> float:
    return math.floor(float(value) / TILE_DEG) * TILE_DEG


def tile_key(lat: float, lon: float) -> str:
    """Key of the tile that contains (lat, lon)."""
    s = min(max(_corner(lat), -90.0), 90.0 - TILE_DEG)
    w = _corner(((float(lon) + 180.0) % 360.0) - 180.0)
    return f'{s:.2f}:{w:.2f}'


def tile_bbox(key: str) -> tuple[float, float, float, float]:
    """(south, west, north, east) of a tile key."""
    s_txt, w_txt = key.split(':')
    s, w = float(s_txt), float(w_txt)
    return s, w, s + TILE_DEG, w + TILE_DEG


def tiles_around(lat: float, lon: float, margin_m: float) -> list[str]:
    """Tiles touched by a square of ``margin_m`` around the point — a station
    50 m away may sit just across a tile edge. One to four keys."""
    dlat = margin_m / 111_320.0
    dlon = margin_m / max(1.0, 111_320.0 * math.cos(math.radians(float(lat))))
    keys = []
    for a in (float(lat) - dlat, float(lat) + dlat):
        for b in (float(lon) - dlon, float(lon) + dlon):
            k = tile_key(a, b)
            if k not in keys:
                keys.append(k)
    home = tile_key(lat, lon)
    keys.remove(home)
    return [home] + keys


def in_tile(key: str, lat: float, lon: float) -> bool:
    s, w, n, e = tile_bbox(key)
    return s <= lat < n and w <= lon < e
