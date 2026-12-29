# -*- coding: utf-8 -*-
"""What a single trip used and what it cost.

``services.drive_cost`` knows the energy and the money of every day; here a day
is shared out over the trips of the driving log. So the parts always add up:

    trips + drives the log does not know + standing + base fee = the day

and the day is the same figure as in the report. How much of the driving a
trip gets, best source first:

  1. its own consumption, where the source of the trip states one,
  2. its drop of the state of charge, where that is more than display noise
     (``COARSE_POINTS``: the display knows whole percent only),
  3. its kilometres.

A trip is an estimate (``≈``) unless it was the only one of a day the maker
measured. ``share`` is pure, ``for_trips`` loads what it needs."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from services import drive_cost as dc

#: Kilometres of a day the log may miss without being named: rounding of the
#: odometer (whole kilometres at both ends of a trip).
SLACK_KM = 2.0


def split_round(total: float, parts, nd: int = 2) -> list:
    """``parts`` scaled to ``total`` and rounded so that the printed figures
    add up to the printed total (largest remainder)."""
    unit = 10 ** nd
    goal, whole = round(total * unit), sum(parts)
    if whole <= 0:
        return [0.0] * len(parts)
    raw = [p / whole * goal for p in parts]
    low = [int(r) for r in raw]
    rest = goal - sum(low)
    for i in sorted(range(len(raw)), key=lambda i: low[i] - raw[i])[:max(rest, 0)]:
        low[i] += 1
    return [v / unit for v in low]


def _moment(iso):
    try:
        return datetime.fromisoformat(iso) if iso else None
    except ValueError:
        return None


def _span(trip):
    """(first day, last day) of a trip, None without any time."""
    a, b = _moment(trip['from'].get('departed_at')), _moment(trip['to'].get('arrived_at'))
    a, b = a or b, b or a
    if a is None:
        return None
    return a.date(), max(a, b).date()


def _place_km(trips, days):
    """[(trip index, day, km)]. A trip belongs to the day it was driven. Over
    midnight, or when nothing was heard of the car for days, its kilometres go
    where the books have them."""
    free = {d: x.km for d, x in days.items()}
    out, later = [], []
    for i, t in enumerate(trips):
        span = _span(t)
        if not span or not t.get('km') or t['km'] <= 0:
            continue
        a, b = span
        if a == b and free.get(a, 0.0) >= 0.5 * t['km']:
            out.append((i, a, t['km']))
            free[a] -= t['km']
        else:
            later.append((i, a, b, t['km']))
    for i, a, b, km in later:
        # the reading that told of it may have come just after midnight
        for extra in (1, 2):
            near = [a + timedelta(days=n) for n in range((b - a).days + extra)]
            room = [(d, free.get(d, 0.0)) for d in near if free.get(d, 0.0) > 0]
            total = sum(r for _d, r in room)
            if total >= 0.5 * km:
                break
        else:
            out.append((i, a, km))
            continue
        for d, r in room:
            part = km * r / total
            out.append((i, d, part))
            free[d] = max(0.0, r - part)
    return out


def _by_soc(trip, cap, rate):
    """kWh the state of charge fell by during the trip, None where that says
    nothing: too few points, a guess, or a charge or a gap is in it."""
    used = trip.get('soc_used') or 0
    if used < dc.COARSE_POINTS or trip.get('soc_estimated'):
        return None
    kwh, guess = used / 100.0 * cap, trip['km'] * rate
    return kwh if 0.4 * guess <= kwh <= 2.5 * guess else None


def _wants(trips, rows, day, cap, rate, own):
    """[(trip index, km, kWh it should have taken, True when a source said so)]
    of the trips ``rows`` = [(index, km)] of one day."""
    out, seen = [], []
    for i, km in rows:
        soc = None if own.get(i) else _by_soc(trips[i], cap, rate)
        if own.get(i):
            out.append([i, km, km * own[i] / 100.0, True])
        elif soc is not None:
            out.append([i, km, soc * km / trips[i]['km'], False])
            seen.append(out[-1])
        else:
            out.append([i, km, km * rate, False])
    if seen and day.source != 'soc':
        # the day was not measured by the state of charge: it only says how the
        # trips compare with each other, not how much they took
        scale = sum(r[1] for r in seen) * rate / sum(r[2] for r in seen)
        for r in seen:
            r[2] *= scale
    return out


def share(trips, led, cap, own=None) -> list:
    """The driving of the days of ``led`` in pieces, one per trip and day (one
    car, ``trips`` as the driving log lists them). ``own`` is ``{trip index:
    kWh per 100 km}`` where the source stated it. A piece without a trip is
    driving the log knows nothing about. Unrounded."""
    own, per, out = own or {}, {}, []
    for i, d, km in _place_km(trips, led.days):
        per.setdefault(d, []).append((i, km))
    for d, x in sorted(led.days.items()):
        road = x.kwh - x.park
        if road <= 0:
            continue
        rows = per.get(d, [])
        known = sum(km for _i, km in rows)
        missing = x.km - known
        if rows and missing <= max(SLACK_KM, 0.02 * x.km):
            missing = 0.0
        km_day = known + missing
        rate = road / km_day if km_day > 0 else 0.0
        want = _wants(trips, rows, x, cap, rate, own)
        if missing > 0 or not rows:
            want.append([None, missing, missing * rate or 1.0, False])
        total = sum(w[2] for w in want)
        if total <= 0:
            continue
        for i, km, need, said in want:
            part = need / total
            out.append({'trip': i, 'day': d, 'km': km, 'kwh': road * part,
                        'plug': x.plug * road / x.kwh * part,
                        'cost': (x.cost - x.cost_park) * part,
                        'cost_est': x.cost_est * road / x.kwh * part,
                        'sure': x.source == 'report' and (said or len(want) == 1)})
    return out


def _own_figures(trips):
    """{index: kWh/100 km} of trips whose source states their consumption."""
    from models.database import VehicleTrip
    if not any(t.get('sdk_trip_id') for t in trips):
        return {}
    said = dict(VehicleTrip.query.with_entities(VehicleTrip.id, VehicleTrip.consumption_kwh_per_100km)
                .filter(VehicleTrip.consumption_kwh_per_100km.between(5, 60)).all())
    return {i: said[t['sdk_trip_id']] for i, t in enumerate(trips) if t.get('sdk_trip_id') in said}


def _key(t):
    return (t.get('vehicle_id'), t['from'].get('id'), t['to'].get('id'), t.get('sdk_trip_id'),
            t['from'].get('departed_at'))


def for_trips(trips, vehicle_id=None, today=None) -> dict:
    """What the listed trips used and cost, and the days they belong to.

    ``trips`` as ``trips_service.get_trips`` returns them; every trip gets a
    key ``use`` (``None`` where nothing is known). Returned is ``{day: sums}``.
    The figures are the printed ones: the trips, the drives outside the log,
    the standing and the base fee of a day add up to its total to the cent."""
    from services import operator_fees
    from services.trips_service import get_trips
    from services.vehicle_figures import battery_basis, primary_vehicle_id, vehicle_row
    today = today or date.today()
    for t in trips:
        t['use'] = None
    spans = [s for s in map(_span, trips) if s]
    if not spans:
        return {}
    first, last = min(a for a, _b in spans), max(b for _a, b in spans)
    # the page shows a part of the log, a day needs all its trips
    shown, first_car = {_key(t): t for t in trips}, primary_vehicle_id()
    pad = timedelta(days=1)
    every = [t for t in get_trips(vehicle_id=vehicle_id)
             if (s := _span(t)) and s[1] >= first - pad and s[0] <= last + pad]
    days = {}
    for vid in dc.car_ids(vehicle_id):
        mine = [t for t in every if t.get('vehicle_id') == vid
                or (t.get('vehicle_id') is None and vid == first_car)]
        for p in share(mine, dc.ledger(vid, today), battery_basis(vehicle_row(vid))[0],
                       _own_figures(mine)):
            if first <= p['day'] <= last + pad:     # over midnight
                p['trip'] = None if p['trip'] is None else mine[p['trip']]
                days.setdefault(p['day'], []).append(p)
    wanted = sorted(d for d, ps in days.items() if any(p['trip'] is not None for p in ps))
    if not wanted:
        return {}
    ranges = [(d, d) for d in wanted]
    fees = operator_fees.in_buckets(ranges, first, last + pad, vehicle_id)
    out, raw = {}, {}
    for d, fee, w in zip(wanted, fees, dc.windows(ranges, vehicle_id, today)):
        f, pieces = dc.figures(w, fee), days[d]
        money, at = bool(w['priced']), 'plug' if f['at'] == 'plug' else 'kwh'
        rest = {'km': 0.0, 'kwh': 0.0, 'eur': 0.0}
        for p, kwh, eur in zip(pieces, split_round(f['kwh'] - f['park_kwh'], [p[at] for p in pieces], 1),
                               split_round(f['drive_eur'], [p['cost'] for p in pieces], 2)):
            if p['trip'] is None:
                rest = {'km': rest['km'] + p['km'], 'kwh': round(rest['kwh'] + kwh, 1),
                        'eur': round(rest['eur'] + eur, 2)}
                continue
            hit = shown.get(_key(p['trip']))
            if hit is None:
                continue
            u = hit['use'] = hit['use'] or {'kwh': 0.0, 'eur': 0.0, 'est_kwh': False, 'est': False,
                                            'at': f['at'], 'money': money}
            r = raw.setdefault(id(hit), [0.0, 0.0, 0.0])
            for n, k in enumerate((at, 'cost', 'cost_est')):
                r[n] += p[k]
            u['kwh'], u['eur'] = round(u['kwh'] + kwh, 1), round(u['eur'] + eur, 2)
            u['est_kwh'] = u['est_kwh'] or not p['sure']
            u['est'] = u['est_kwh'] or r[2] > 0.005 * max(r[1], 0.01)
            km = hit['km'] if hit['km'] >= 1 else None
            u['per100'] = round(r[0] / km * 100, 1) if km else None
            u['eur100'] = round(r[1] / km * 100, 2) if km and money else None
        if rest['km'] <= 0 and not rest['kwh'] and not rest['eur']:
            rest = None
        parts = [{'key': 'trips', 'kwh': round(f['kwh'] - f['park_kwh'] - (rest['kwh'] if rest else 0.0), 1),
                  'eur': round(f['drive_eur'] - (rest['eur'] if rest else 0.0), 2)}]
        if rest:
            parts.append({'key': 'rest', **rest})
        if f['park_eur'] or f['park_kwh']:
            parts.append({'key': 'park', 'kwh': f['park_kwh'], 'eur': f['park_eur']})
        if f['fees_eur'] and money:
            parts.append({'key': 'fees', 'kwh': 0.0, 'eur': f['fees_eur']})
        out[d.isoformat()] = {'km': round(w['km'], 1), 'kwh': f['kwh'], 'eur': f['total_eur'],
                              'est': f['estimated'], 'money': money, 'at': f['at'], 'parts': parts}
    return out


def _day_of(row):
    if row['gap']:
        return row['gap']['sort'][:10]
    t = row['trip']
    return (t['from'].get('departed_at') or t['to'].get('arrived_at') or '')[:10]


def rows_by_day(rows, days) -> list:
    """The rows of the driving log (newest first) with a line for every day
    a trip was driven on, holding the sums of that day."""
    out, at = [], None
    for row in rows:
        d = _day_of(row)
        if row['trip'] and d and d != at:
            out.append({'day': {'day': d, 'sums': days.get(d)}, 'gap': None, 'trip': None})
            at = d
        out.append(row)
    return out


def text_of(trip) -> str:
    """One trip in a line: "27 km \u00b7 7,2 kWh \u00b7 \u2248 3,12 \u20ac"."""
    from services import units as U
    km, u = trip.get('km'), trip.get('use')
    parts = []
    if km:
        v = U.dist(km, mi_nd=1)
        parts.append(f"{U.num(v, 1 if v % 1 else 0)} {U.dist_label()}")
    if u:
        parts.append(('\u2248 ' if u['est_kwh'] else '') + U.num(u['kwh'], 1) + ' kWh')
        if u['money']:
            parts.append(('\u2248 ' if u['est'] else '') + U.money(u['eur'], 2))
    return ' \u00b7 '.join(parts)
