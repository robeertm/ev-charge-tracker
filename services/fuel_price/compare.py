"""What the comparison fuel car would have cost - from the price per charge.

``weighted(charges, model)`` forms the fuel price of a set of charges: the
price stored for each charge (``charge_fuel_ref``) weighted by its kWh. A
charge without a usable stored price counts with the fixed value and is
named (``fixed_n`` of ``n``). Report and live view use the same rule:

    fuel-car cost = km × L/100 km × kWh-weighted price of the charges
                    of THE SAME window (counter and denominator from one span)

A stored row is not usable when it is the fixed value itself (stage 5), was
worked out for another fuel than the comparison car's current one, or in
another currency than the app's (the background run renews those).

An estimated price (level ``estimate``, no measured figure for that country)
is never passed off as a measured one: ``estimated_n`` counts those charges
and the report marks the price with "≈".

For an install with an old explicit per-100-km cost (``legacy``), the share
of the fixed charges keeps that cost per 100 km exactly as before; only the
charges with a real price use litres × price.
"""
from __future__ import annotations

from typing import Iterable, Optional

LEVEL_KEYS = ('station', 'area', 'region', 'country', 'world', 'estimate', 'fixed')


def _refs(ids: list) -> dict:
    from models.database import ChargeFuelRef
    out = {}
    for i in range(0, len(ids), 400):
        for r in ChargeFuelRef.query.filter(ChargeFuelRef.charge_id.in_(ids[i:i + 400])).all():
            out[r.charge_id] = r
    return out


def usable(r, fuel: str, currency: str) -> bool:
    """A stored row counts with its own price (else the fixed value does)."""
    return (r is not None and r.level != 'fixed' and r.price_app is not None
            and r.price_app > 0 and r.fuel == fuel
            and (r.app_currency or currency) == currency)


def weighted(charges: Iterable, model: dict, fuel: Optional[str] = None,
             currency: Optional[str] = None) -> dict:
    """``model`` = ``vehicle_figures.ice_cost_model``: litres, fixed price,
    source. Returns the price figures and ``cost_per_100km``."""
    from . import bridge, core
    bridge.ensure_registered()      # the sources' credits, not their short names
    charges = list(charges)
    fixed_price = float(model.get('price') or 0.0)
    litres = float(model.get('l_per_100km') or 0.0)
    fuel = fuel or model.get('fuel') or 'petrol'
    currency = currency or core.app_currency()
    refs = _refs([c.id for c in charges if getattr(c, 'id', None) is not None])
    levels = {k: 0 for k in LEVEL_KEYS}
    sources: dict = {}
    grades: dict = {}
    kwh_all = kwh_real = acc_real = 0.0
    n_fixed = n_missing = n_est = 0
    for c in charges:
        kwh = float(getattr(c, 'kwh_loaded', None) or 0.0)
        r = refs.get(getattr(c, 'id', None))
        if usable(r, fuel, currency):
            if r.grade:
                grades[r.grade] = grades.get(r.grade, 0.0) + max(kwh, 0.0)
            levels[r.level if r.level in levels else 'country'] += 1
            if r.level == 'estimate':
                n_est += 1
            s = sources.setdefault(r.source, {'n': 0, 'kwh': 0.0})
            s['n'] += 1
            s['kwh'] += kwh
            if kwh > 0:
                kwh_real += kwh
                acc_real += kwh * r.price_app
        else:
            levels['fixed'] += 1
            n_fixed += 1
            if r is None:
                n_missing += 1
        kwh_all += max(kwh, 0.0)
    share_real = kwh_real / kwh_all if kwh_all > 0 else 0.0
    p_real = acc_real / kwh_real if kwh_real > 0 else None
    if p_real is None:
        price_avg = fixed_price
    else:
        price_avg = share_real * p_real + (1 - share_real) * fixed_price
    if model.get('source') == 'legacy':
        fixed_per100 = float(model.get('cost_per_100km') or 0.0)
    else:
        fixed_per100 = litres * fixed_price
    real_per100 = litres * p_real if p_real is not None else 0.0
    cost_per_100km = share_real * real_per100 + (1 - share_real) * fixed_per100
    out_sources = []
    for name, v in sorted(sources.items(), key=lambda kv: (-kv[1]['kwh'], kv[0])):
        m = core.source_meta(name)
        out_sources.append({'name': name, 'charges': v['n'],
                            'title': core.plain_credit(m.get('attribution')) or name,
                            'link': m.get('link'), 'licence': m.get('licence')})
    return {'price_avg': price_avg, 'price_real': p_real, 'fixed_price': fixed_price,
            'cost_per_100km': cost_per_100km, 'share_real': share_real,
            'levels': levels, 'sources': out_sources, 'n': len(charges),
            'fixed_n': n_fixed, 'missing_n': n_missing, 'estimated_n': n_est,
            'grade': max(sorted(grades), key=grades.get) if grades else None,
            'currency': currency}


def ev_kwh_per_100km(vehicle_id) -> Optional[float]:
    """The car's own energy per 100 km over its tracked span (kWh from the
    wall, like the report's kWh/100 km); None when not known."""
    try:
        from services.stats_service import tracked_basis
        b = tracked_basis(vehicle_id)
    except Exception:  # noqa: BLE001
        return None
    if not b.get('ok') or not b.get('km'):
        return None
    v = b['kwh'] / b['km'] * 100.0
    return v if 5.0 <= v <= 60.0 else None


def ice_cost_of_kwh(kwh: float, kwh_per_100km: float, litres: float, price: float) -> dict:
    """The same energy as distance in the comparison car: km, litres, cost."""
    if not kwh or not kwh_per_100km or kwh_per_100km <= 0:
        return {'km': 0.0, 'litres': 0.0, 'cost': 0.0}
    km = kwh / kwh_per_100km * 100.0
    lit = km * litres / 100.0
    return {'km': km, 'litres': lit, 'cost': lit * price}
