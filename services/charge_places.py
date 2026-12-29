# -*- coding: utf-8 -*-
"""Named charging places and their price.

A place is what the driving log already knows: home, work (``home_lat`` …,
``work_lat`` … in the settings) and the favourites. Each of them may carry one
price per kWh, either confirmed by the user or only assumed:

* home / work: ``AppConfig['place_prices']`` = ``{"home": {"eur", "estimated"}}``
* favourite: the keys ``eur_kwh`` / ``eur_estimated`` / ``eur_type`` of its
  entry in ``favorite_locations`` (``eur_type`` 'AC' or 'DC' limits it to one
  kind of charging; empty = both).

A confirmed price fills every later charge there; an assumed one only feeds
the estimate (services/price_estimate.py). Coordinates stay in the database
and never go into a log.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

from models.database import AppConfig, Charge, db

logger = logging.getLogger(__name__)

KINDS = ('home', 'work', 'favorite')
MAX_PRICE = 100000.0
SAME_SPOT_M = 150.0
SUGGEST_MIN = 4          # charges at one spot before it is worth a question
LONG_HOURS = 4.0


def _json(key, empty):
    try:
        data = json.loads(AppConfig.get(key, '') or '')
        return data if isinstance(data, type(empty)) else empty
    except (TypeError, ValueError):
        return empty


def _price(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and 0 <= f < MAX_PRICE else None


def valid(lat, lon) -> bool:
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    return -90 <= lat <= 90 and -180 <= lon <= 180 and not (lat == 0 and lon == 0)


def distance_m(a, b, c, d) -> float:
    from services.trips_service import _haversine_m
    return _haversine_m(float(a), float(b), float(c), float(d))


# ── reading ───────────────────────────────────────────────────────────
def name_of(kind) -> str:
    from services.i18n import t
    default = {'home': 'Home', 'work': 'Work'}[kind]
    stored = (AppConfig.get(f'{kind}_label') or '').strip()
    return stored if stored and stored != default else t(f'pest.kind_{kind}')


def places() -> list:
    """All named places: ``{'kind', 'name', 'lat', 'lon', 'eur', 'estimated',
    'type', 'index'}`` (``index`` = position in the favourites)."""
    from services.trips_service import _load_locations
    loc = _load_locations()
    prices = _json('place_prices', {})
    out = []
    for kind in ('home', 'work'):
        p = loc.get(kind)
        if p:
            e = prices.get(kind) if isinstance(prices.get(kind), dict) else {}
            out.append({'kind': kind, 'name': name_of(kind), 'lat': p['lat'], 'lon': p['lon'],
                        'eur': _price(e.get('eur')), 'estimated': bool(e.get('estimated')),
                        'type': '', 'index': None})
    for i, f in enumerate(_json('favorite_locations', [])):
        if not isinstance(f, dict) or not valid(f.get('lat'), f.get('lon')):
            continue
        out.append({'kind': 'favorite', 'name': str(f.get('name') or ''), 'lat': float(f['lat']),
                    'lon': float(f['lon']), 'eur': _price(f.get('eur_kwh')),
                    'estimated': bool(f.get('eur_estimated')),
                    'type': f.get('eur_type') if f.get('eur_type') in ('AC', 'DC') else '',
                    'index': i})
    return out


def place_at(lat, lon, label=None, known=None):
    """The named place a coordinate belongs to (home and work before
    favourites, like the driving log), else None. ``label`` 'home'/'work'
    answers without a coordinate."""
    known = places() if known is None else known
    if label in ('home', 'work'):
        hit = next((p for p in known if p['kind'] == label), None)
        if hit is not None:
            return hit
    if not valid(lat, lon):
        return None
    for p in known:
        if distance_m(lat, lon, p['lat'], p['lon']) <= 200.0:
            return p
    return None


def price_at(lat, lon, kind=None, label=None, known=None):
    """The place with its price when it has one that fits AC/DC, else None.
    Home and work are never a fast charger."""
    p = place_at(lat, lon, label, known)
    if p is None or p['eur'] is None:
        return None
    if kind == 'DC' and p['kind'] in ('home', 'work'):
        return None
    if p['type'] and kind and p['type'] != kind:
        return None
    return p


# ── writing ───────────────────────────────────────────────────────────
def save(kind, lat, lon, name=None, eur=None, estimated=False, charge_type='') -> dict:
    """Name a place and/or give it a price. Home and work move to the
    coordinate only when they have none yet or ``lat``/``lon`` are given; a
    favourite within reach is updated, not doubled. ``eur`` None keeps the
    price that is there."""
    if kind not in KINDS:
        raise ValueError('kind')
    if eur is not None:
        eur = _price(eur)
        if eur is None:
            raise ValueError('price')
    if kind in ('home', 'work'):
        if valid(lat, lon):
            AppConfig.set(f'{kind}_lat', float(lat))
            AppConfig.set(f'{kind}_lon', float(lon))
        elif place_at(None, None, kind) is None:
            raise ValueError('coords')
        if name and str(name).strip():
            AppConfig.set(f'{kind}_label', str(name).strip()[:60])
        if eur is not None:
            prices = _json('place_prices', {})
            prices[kind] = {'eur': eur, 'estimated': bool(estimated)}
            AppConfig.set('place_prices', json.dumps(prices))
    else:
        if not valid(lat, lon):
            raise ValueError('coords')
        favs = _json('favorite_locations', [])
        near = [(distance_m(lat, lon, f['lat'], f['lon']), f) for f in favs
                if isinstance(f, dict) and valid(f.get('lat'), f.get('lon'))]
        near = sorted((x for x in near if x[0] <= SAME_SPOT_M), key=lambda x: x[0])
        if near:
            fav = near[0][1]
        else:
            fav = {'name': '', 'lat': float(lat), 'lon': float(lon)}
            favs.append(fav)
        if name and str(name).strip():
            fav['name'] = str(name).strip()[:60]
        if not fav.get('name'):
            from services.i18n import t
            fav['name'] = t('pest.kind_favorite')
        if eur is not None:
            fav['eur_kwh'] = eur
            fav['eur_estimated'] = bool(estimated)
            fav['eur_type'] = charge_type if charge_type in ('AC', 'DC') else ''
        AppConfig.set('favorite_locations', json.dumps(favs))
    from services.trips_service import reclassify_all_events
    reclassify_all_events()
    return place_at(lat, lon, kind if kind != 'favorite' else None) or {}


def forget_price(kind, index=None) -> bool:
    if kind in ('home', 'work'):
        prices = _json('place_prices', {})
        if prices.pop(kind, None) is None:
            return False
        AppConfig.set('place_prices', json.dumps(prices))
        return True
    favs = _json('favorite_locations', [])
    try:
        fav = favs[int(index)]
    except (TypeError, ValueError, IndexError):
        return False
    for k in ('eur_kwh', 'eur_estimated', 'eur_type'):
        fav.pop(k, None)
    AppConfig.set('favorite_locations', json.dumps(favs))
    return True


# ── a place worth a name ──────────────────────────────────────────────
def hours_of(c):
    from services.charge_kind import charge_window
    a, b = charge_window(c)
    if a is None or b is None or b <= a:
        return None
    return (b - a) / timedelta(hours=1)


def looks_like(charges) -> str:
    """'home' or 'work' from when and how long the car charged at one spot."""
    day = night = 0
    for c in charges:
        if c.charge_hour is None:
            continue
        if c.date and c.date.weekday() < 5 and 5 <= int(c.charge_hour) < 15:
            day += 1
        else:
            night += 1
    return 'work' if day > night else 'home'


def suggestions(limit=3) -> list:
    """Spots where the car charged often on AC, that have no name yet and no
    public charger next to them (as far as the local station data knows)."""
    from services import station_data
    known = places()
    spots = []
    rows = (Charge.query.filter(Charge.location_lat.isnot(None), Charge.location_lon.isnot(None),
                                db.or_(Charge.charge_type.is_(None), Charge.charge_type != 'DC'))
            .order_by(Charge.date.desc()).limit(2000).all())
    for c in rows:
        if not valid(c.location_lat, c.location_lon):
            continue
        for s in spots:
            if distance_m(c.location_lat, c.location_lon, s['lat'], s['lon']) <= SAME_SPOT_M:
                s['rows'].append(c)
                break
        else:
            spots.append({'lat': c.location_lat, 'lon': c.location_lon, 'rows': [c]})
    taken = {p['kind'] for p in known}
    out = []
    for s in sorted(spots, key=lambda x: -len(x['rows'])):
        rows = s['rows']
        if len(rows) < SUGGEST_MIN or len(out) >= limit:
            break
        if place_at(s['lat'], s['lon'], known=known) is not None:
            continue
        hours = sorted(h for h in map(hours_of, rows) if h)
        if hours and hours[len(hours) // 2] < 1.5:
            continue            # short stops: a shop, not a place to live or work
        if station_data.none_nearby(s['lat'], s['lon']) is False:
            continue
        kind = looks_like(rows)
        if kind in taken:
            kind = 'favorite'
        name = next((c.location_name for c in rows if (c.location_name or '').strip()), None)
        out.append({'kind': kind, 'lat': s['lat'], 'lon': s['lon'], 'n': len(rows),
                    'name': name, 'charge_id': rows[0].id,
                    'open': sum(1 for c in rows if c.cost_estimated or c.total_cost is None),
                    'kwh': round(sum(c.kwh_loaded or 0 for c in rows), 1)})
    return out
