"""Highlights / interesting facts about the user's charging history."""
from typing import Optional

from models.database import Charge, ParkingEvent, VehicleSync
from services.price_estimate import priced_kwh
from services.trips_service import get_trips


def _of(query, model, vehicle_id):
    """One car's rows; ``None`` = every car (the fleet view)."""
    if vehicle_id is None:
        return query
    return query.filter(model.vehicle_id == vehicle_id)


def get_highlights(vehicle_id: Optional[int] = None) -> dict:
    """Compute interesting one-shot stats for the dashboard 'Highlights' card.

    v3.0.224: ``vehicle_id`` keeps them to the car on screen — the longest
    trip of an archived car is not the new car's highlight."""
    out = {}

    # Cheapest / most expensive charge per kWh (must have meaningful kWh)
    charges = _of(Charge.query
                  .filter(Charge.eur_per_kwh.isnot(None), Charge.cost_estimated.isnot(True),
                          Charge.kwh_loaded.isnot(None),
                          Charge.kwh_loaded > 1), Charge, vehicle_id).all()
    if charges:
        cheap = min(charges, key=lambda c: c.eur_per_kwh)
        expensive = max(charges, key=lambda c: c.eur_per_kwh)
        out['cheapest_charge'] = {
            'date': cheap.date.isoformat() if cheap.date else None,
            'eur_per_kwh': round(cheap.eur_per_kwh, 3),
            'kwh': round(cheap.kwh_loaded, 1),
            'type': cheap.charge_type,
        }
        out['most_expensive_charge'] = {
            'date': expensive.date.isoformat() if expensive.date else None,
            'eur_per_kwh': round(expensive.eur_per_kwh, 3),
            'kwh': round(expensive.kwh_loaded, 1),
            'type': expensive.charge_type,
        }

        # Largest single charge (kWh)
        biggest = max(charges, key=lambda c: c.kwh_loaded)
        out['biggest_charge'] = {
            'date': biggest.date.isoformat() if biggest.date else None,
            'kwh': round(biggest.kwh_loaded, 1),
            'eur': round(biggest.total_cost, 2) if biggest.total_cost else None,
            'type': biggest.charge_type,
        }

    # Trip-based highlights
    trips = get_trips(vehicle_id=vehicle_id)
    if trips:
        # Longest trip by km
        with_km = [t for t in trips if t['km']]
        if with_km:
            longest = max(with_km, key=lambda t: t['km'])
            out['longest_trip'] = {
                'km': longest['km'],
                'date': longest['from']['departed_at'],
            }

    # Longest park (closed events with longest spread)
    closed_events = _of(ParkingEvent.query
                        .filter(ParkingEvent.departed_at.isnot(None)),
                        ParkingEvent, vehicle_id).all()
    if closed_events:
        def _duration_h(e):
            return (e.departed_at - e.arrived_at).total_seconds() / 3600.0
        longest_park = max(closed_events, key=_duration_h)
        hours = _duration_h(longest_park)
        out['longest_park'] = {
            'hours': round(hours, 1),
            'days': round(hours / 24, 1),
            'arrived_at': longest_park.arrived_at.isoformat(),
            'label': longest_park.label,
            'name': longest_park.favorite_name,
        }

    return out


def get_charging_stations(limit: int = 10, vehicle_id: Optional[int] = None):
    """Group charges with location into 'stations' (rounded coords).

    Returns the cheapest / most-used stations (of one car when given).
    """
    charges = _of(Charge.query
                  .filter(Charge.location_lat.isnot(None),
                          Charge.location_lon.isnot(None)), Charge, vehicle_id).all()
    if not charges:
        return []

    stations = {}
    for c in charges:
        # 4 decimals ~= 11m bucket
        key = (round(c.location_lat, 3), round(c.location_lon, 3))
        s = stations.setdefault(key, {
            'lat': c.location_lat,
            'lon': c.location_lon,
            'name': c.location_name,
            'count': 0,
            'total_kwh': 0.0,
            'total_cost': 0.0,
            'priced_kwh': 0.0,
            'cheapest_eur_per_kwh': None,
            'fastest_kw': None,
            'last_used': None,
            'type': c.charge_type,
        })
        s['count'] += 1
        if c.kwh_loaded:
            s['total_kwh'] += c.kwh_loaded
        if c.total_cost:
            s['total_cost'] += c.total_cost
        if c.total_cost is not None:
            s['priced_kwh'] += priced_kwh([c])
        if c.eur_per_kwh is not None and not c.cost_estimated:
            if s['cheapest_eur_per_kwh'] is None or c.eur_per_kwh < s['cheapest_eur_per_kwh']:
                s['cheapest_eur_per_kwh'] = c.eur_per_kwh
        if c.date and (s['last_used'] is None or c.date > s['last_used']):
            s['last_used'] = c.date
        if c.location_name and not s['name']:
            s['name'] = c.location_name

    out = []
    for s in stations.values():
        avg_eur = (s['total_cost'] / s['priced_kwh']) if s['priced_kwh'] else None
        out.append({
            'lat': s['lat'],
            'lon': s['lon'],
            'name': s['name'] or f"{s['lat']:.4f}, {s['lon']:.4f}",
            'count': s['count'],
            'total_kwh': round(s['total_kwh'], 1),
            'total_cost': round(s['total_cost'], 2),
            'cheapest_eur_per_kwh': round(s['cheapest_eur_per_kwh'], 3) if s['cheapest_eur_per_kwh'] is not None else None,
            'avg_eur_per_kwh': round(avg_eur, 3) if avg_eur is not None else None,
            'last_used': s['last_used'].isoformat() if s['last_used'] else None,
            'type': s['type'],
        })
    out.sort(key=lambda s: -s['count'])
    return out[:limit]


def _temp_factor(temp_c: float) -> float:
    """What a day of this temperature takes compared with a mild one, without
    steps: two days half a degree apart differ by next to nothing."""
    points = ((-10, 1.38), (0, 1.24), (10, 1.12), (20, 1.0), (27, 1.0), (35, 1.10))
    if temp_c <= points[0][0]:
        return points[0][1]
    for (t0, f0), (t1, f1) in zip(points, points[1:]):
        if temp_c <= t1:
            return f0 + (f1 - f0) * (temp_c - t0) / (t1 - t0)
    return points[-1][1]


def range_consumption(vehicle_id=None, today=None) -> Optional[dict]:
    """The consumption the range is calculated with, out of the battery, and
    the mean temperature of the days it stands for: ``{'per100', 'temp_c'}``.

    The last 30 days of driving (``services.drive_cost``; standing included,
    it empties the battery as well), further back when the car hardly moved.
    The temperatures come from the weather cache, no request goes out."""
    from datetime import date, timedelta
    from services import drive_cost as dc
    today = today or date.today()
    for days in (30, 90, 365):
        start = today - timedelta(days=days)
        w = dc.window(start, today, vehicle_id, today)
        if w['km'] >= 100 and w['km_kwh'] > 0:
            break
    else:
        return None
    temps = [t for d, t in dc._cached_temps().items() if start <= d <= today and t is not None]
    return {'per100': w['km_kwh'] / w['km'] * 100, 'days': days,
            'temp_c': sum(temps) / len(temps) if len(temps) >= days / 4 else None}


def calculate_range(soc_percent: float, battery_kwh: float,
                    consumption_kwh_per_100km: float,
                    temp_c: Optional[float] = None,
                    base_temp_c: Optional[float] = None) -> Optional[dict]:
    """Realistic range estimate from current SoC, battery and recent consumption.

    A consumption measured over the last weeks already contains their weather.
    Only the difference between then (`base_temp_c`, the mean of the days it was
    measured over) and now (`temp_c`) corrects it; before, a cold December day
    raised the consumption of a cold December once more.
    """
    if not soc_percent or not battery_kwh or not consumption_kwh_per_100km:
        return None
    available_kwh = (soc_percent / 100.0) * battery_kwh

    temp_factor = 1.0
    if temp_c is not None and base_temp_c is not None:
        temp_factor = _temp_factor(temp_c) / _temp_factor(base_temp_c)

    effective_cons = consumption_kwh_per_100km * temp_factor
    if effective_cons <= 0:
        return None
    range_km = (available_kwh / effective_cons) * 100
    return {
        'range_km': round(range_km, 0),
        'effective_consumption': round(effective_cons, 1),
        'temp_factor': round(temp_factor, 2),
        'available_kwh': round(available_kwh, 1),
    }
