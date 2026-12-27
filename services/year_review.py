"""Year in review: one page of figures for a calendar year.

Every sum comes from the same functions as the statistics page
(``get_yearly_stats`` / ``get_monthly_stats``), so the two never disagree.
Only the list of places and the cheapest / dearest charge are read here.
"""
from datetime import date
from typing import Optional

from models.database import Charge
from services import stats_service as S


def default_year(years, today=None) -> Optional[int]:
    """Previous year from 1 January on, the running year in December.
    Falls back to the newest year that has data."""
    today = today or date.today()
    want = today.year if today.month == 12 else today.year - 1
    if not years:
        return None
    if want in years:
        return want
    older = [y for y in years if y <= want]
    return max(older) if older else max(years)


def _delta(cur, prev):
    """Change against the year before in percent (None when it cannot be told)."""
    if prev is None or not prev:
        return None
    return round((cur - prev) / prev * 100.0, 1)


def year_km(year, vehicle_id=None) -> int:
    """Kilometres driven in a year, per car from its odometer: last reading of
    the year minus the last reading before it (the first of the year when the
    car had none before). Summed over the cars in the fleet view."""
    from sqlalchemy import func
    from models.database import db
    q = db.session.query(Charge.vehicle_id, func.min(Charge.odometer), func.max(Charge.odometer)) \
        .filter(Charge.odometer.isnot(None), Charge.date >= date(year, 1, 1),
                Charge.date <= date(year, 12, 31))
    pq = db.session.query(Charge.vehicle_id, func.max(Charge.odometer)) \
        .filter(Charge.odometer.isnot(None), Charge.date < date(year, 1, 1))
    if vehicle_id is not None:
        q = q.filter(Charge.vehicle_id == vehicle_id)
        pq = pq.filter(Charge.vehicle_id == vehicle_id)
    before = {v: m for v, m in pq.group_by(Charge.vehicle_id).all()}
    total = 0
    for vid, lo, hi in q.group_by(Charge.vehicle_id).all():
        start = before.get(vid, lo)
        if start is not None and hi is not None and hi > start:
            total += hi - start
    return int(total)


def _place(c):
    name = (c.location_name or '').strip()
    return name or (c.operator or '').strip() or None


def build(year: Optional[int] = None, vehicle_id: Optional[int] = None, today=None) -> dict:
    yearly = {r['year']: r for r in S.get_yearly_stats(vehicle_id)
              if r['count'] or r['cost'] or r['kwh']}
    years = sorted(yearly)
    if year is None or year not in yearly:
        year = default_year(years, today) if year is None else year
    out = {'years': years, 'year': year, 'empty': year is None or year not in yearly}
    if out['empty']:
        return out

    cur = yearly[year]
    months = [m for m in S.get_monthly_stats(vehicle_id) if m['year'] == year]
    km = year_km(year, vehicle_id)
    out['totals'] = {'km': km, 'kwh': cur['kwh'], 'cost': cur['cost'], 'co2': cur['co2'],
                     'count': cur['count'], 'fees': cur['fees'],
                     'cost_per_kwh': round(cur['cost'] / cur['kwh'], 3) if cur['kwh'] else None,
                     'cost_per_100km': round(cur['cost'] / km * 100, 2) if km else None}
    out['months'] = [{'month': m['month'], 'kwh': m['kwh'], 'cost': m['cost'], 'km': m['km']}
                     for m in months]

    prev = yearly.get(year - 1)
    if prev and prev['count']:
        pkm = year_km(year - 1, vehicle_id)
        out['previous'] = {'year': year - 1,
                           'km': pkm, 'kwh': prev['kwh'], 'cost': prev['cost'], 'co2': prev['co2'],
                           'count': prev['count']}
        out['delta'] = {'km': _delta(km, pkm), 'kwh': _delta(cur['kwh'], prev['kwh']),
                        'cost': _delta(cur['cost'], prev['cost']),
                        'co2': _delta(cur['co2'], prev['co2']),
                        'count': _delta(cur['count'], prev['count'])}

    q = Charge.query.filter(Charge.date >= date(year, 1, 1), Charge.date <= date(year, 12, 31))
    if vehicle_id is not None:
        q = q.filter(Charge.vehicle_id == vehicle_id)
    charges = q.all()

    priced = [c for c in charges if c.eur_per_kwh is not None and (c.kwh_loaded or 0) > 1]

    def pick(c):
        return {'date': c.date.isoformat(), 'eur_per_kwh': round(c.eur_per_kwh, 3),
                'kwh': round(c.kwh_loaded, 1), 'type': c.charge_type, 'place': _place(c)}
    if priced:
        out['cheapest'] = pick(min(priced, key=lambda c: c.eur_per_kwh))
        out['dearest'] = pick(max(priced, key=lambda c: c.eur_per_kwh))

    places = {}
    for c in charges:
        p = _place(c)
        if not p:
            continue
        e = places.setdefault(p, {'place': p, 'count': 0, 'kwh': 0.0})
        e['count'] += 1
        e['kwh'] += c.kwh_loaded or 0
    top = sorted(places.values(), key=lambda e: (-e['count'], -e['kwh'], e['place']))[:5]
    out['places'] = [{'place': e['place'], 'count': e['count'], 'kwh': round(e['kwh'], 1)}
                     for e in top]
    out['place_total'] = len(places)
    return out
