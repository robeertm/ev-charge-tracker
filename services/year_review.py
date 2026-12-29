# -*- coding: utf-8 -*-
"""Year in review: one page of figures for a calendar year.

No sum is worked out here. Every total comes from ``report_range.build_report``
over the calendar year, the same call the report page makes for "Year", so the
two cannot disagree; the dashboard's row of that year holds the same energy,
cost, estimated part and number of charges (tests/test_year_review.py).

The change against the year before is formed over the same days: a running
year up to today against the year before up to the same day. It is left out
when the year before was not recorded from its start.
"""
from datetime import date
from typing import Optional

from sqlalchemy import extract, func

from models.database import Charge, db

#: The year before counts as recorded from its start when the first charge is
#: not later than this day of January; the same for its kilometres.
START_BY = 31


def default_year(years, today=None) -> Optional[int]:
    """The finished year from 1 January on, the running year in December.
    Falls back to the newest year that has charges."""
    today = today or date.today()
    if not years:
        return None
    want = today.year if today.month == 12 else today.year - 1
    if want in years:
        return want
    older = [y for y in years if y < want]
    return max(older) if older else max(years)


def _of_car(q, vehicle_id):
    return q if vehicle_id is None else q.filter(Charge.vehicle_id == vehicle_id)


def recorded_years(vehicle_id=None, today=None) -> list:
    """The years with charges, up to the running one."""
    today = today or date.today()
    q = _of_car(db.session.query(extract('year', Charge.date)), vehicle_id).distinct()
    return sorted(int(y) for (y,) in q.all() if y and int(y) <= today.year)


def _same_day(d: date, year: int) -> date:
    return date(year, d.month, 28 if (d.month, d.day) == (2, 29) else d.day)


def _delta(cur, prev):
    """Change against the year before in percent (None when it cannot be told)."""
    if cur is None or not prev:
        return None
    return round((cur - prev) / prev * 100.0, 1)


def _totals(s: dict) -> dict:
    """The report's summary, reduced to what this page shows. Kilometres
    nobody recorded are unknown (None), not zero."""
    known = s['km_source'] != 'none' and s['total_km'] > 0
    return {'km': s['total_km'] if known else None,
            'km_from': s['km_basis_from'] if known else None,
            'kwh': s['total_kwh'], 'co2': s['total_co2_kg'], 'count': s['count_charges'],
            'cost': s['total_cost'], 'fees': s['total_fees_eur'],
            'estimated_cost': s['estimated_cost_eur'],
            'cost_per_kwh': s['avg_eur_per_kwh'] or None}


def _place(c):
    return (c.location_name or '').strip() or (c.operator or '').strip() or None


def _extremes(charges) -> dict:
    """Cheapest and most expensive charge, by the report's rule: a price
    somebody knows (never an estimate), not free, in the app's currency."""
    from services.tariff_pricing import in_home_currency
    priced = [c for c in charges if c.eur_per_kwh and c.eur_per_kwh > 0
              and not c.cost_estimated and in_home_currency(c)]

    def show(c):
        return {'date': c.date.isoformat(), 'eur_per_kwh': round(c.eur_per_kwh, 4),
                'kwh': None if c.kwh_loaded is None else round(c.kwh_loaded, 1),
                'type': c.charge_type, 'place': _place(c)}
    if not priced:
        return {'cheapest': None, 'dearest': None}
    return {'cheapest': show(min(priced, key=lambda c: c.eur_per_kwh)),
            'dearest': show(max(priced, key=lambda c: c.eur_per_kwh))}


def _top_places(charges, n=5) -> list:
    places = {}
    for c in charges:
        name = _place(c)
        if name:
            e = places.setdefault(name, {'place': name, 'count': 0, 'kwh': 0.0})
            e['count'] += 1
            e['kwh'] += c.kwh_loaded or 0
    top = sorted(places.values(), key=lambda e: (-e['count'], -e['kwh'], e['place']))[:n]
    return [dict(e, kwh=round(e['kwh'], 1)) for e in top]


def _other_currencies(charges) -> dict:
    """What was paid in another currency: named, never added to the cost."""
    from services import tariff_pricing as P
    return {k: v for k, v in P.cost_by_currency(
        c for c in charges if not P.in_home_currency(c)).items() if v}


def build(year: Optional[int] = None, vehicle_id: Optional[int] = None) -> dict:
    """The figures of one year. ``as_of`` is today while the year runs, None
    once it is over. Reads only."""
    from services.i18n import get_language
    from services.report_range import build_report
    today = date.today()
    years = recorded_years(vehicle_id, today)
    if year is None:
        year = default_year(years, today)
    out = {'years': years, 'year': year, 'empty': year not in years}
    if out['empty']:
        return out

    start, end = date(year, 1, 1), date(year, 12, 31)
    running = year == today.year
    out['as_of'] = today.isoformat() if running else None
    lang = get_language()
    report = build_report(start, end, lang=lang, vehicle_id=vehicle_id)
    cur = out['totals'] = _totals(report['summary'])
    out['months'] = report['series']['kwh']

    charges = _of_car(Charge.query.filter(Charge.date >= start, Charge.date <= end),
                      vehicle_id).order_by(Charge.date, Charge.id).all()
    out['cost_other_currencies'] = _other_currencies(charges)
    out['places'] = _top_places(charges)
    out.update(_extremes(charges))

    # ── the year before, over the same days ──
    out['previous'] = out['delta'] = out['previous_from'] = None
    if year - 1 not in years:
        return out
    p_start = date(year - 1, 1, 1)
    p_end = _same_day(today, year - 1) if running else date(year - 1, 12, 31)
    first = _of_car(db.session.query(func.min(Charge.date)), vehicle_id).scalar()
    if first > date(year - 1, 1, START_BY):
        out['previous_from'] = first.isoformat()        # recorded only from this day on
        return out
    prev = _totals(build_report(p_start, p_end, lang=lang, vehicle_id=vehicle_id)['summary'])
    if not prev['count']:
        return out
    out['previous'] = dict(prev, year=year - 1, start=p_start.isoformat(), end=p_end.isoformat())
    d = out['delta'] = {k: _delta(cur[k], prev[k]) for k in ('km', 'kwh', 'cost', 'co2', 'count')}
    if d['km'] is not None and (prev['km_from'] > date(year - 1, 1, START_BY).isoformat()
                                or cur['km_from'] > date(year, 1, START_BY).isoformat()):
        d['km'] = None                                  # kilometres of fewer days
    return out
