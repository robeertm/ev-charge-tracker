# -*- coding: utf-8 -*-
"""What a car uses while it stands: per night and per place.

The books of the battery (``services.drive_cost``) know the standing of every
day: from the maker's daily report, or from a state of charge that fell
without a kilometre in between. Here it is laid over the stops of the driving
log. Over the days with a report it is their figure, shared out by where the
state of charge fell and, for what the whole percent of the display do not
show, by the hours; without a report only what the display showed.

A night belongs to the day it ends on: the stop the car stood at at 3 a.m.,
from noon to noon at most. ``lay_out`` is pure, ``card`` loads one car."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from services import drive_cost as dc

DAYS = 30                   # shown
BASE_DAYS = 90              # what is usual for this car
MIN_NIGHT_HOURS = 5
#: An outlier: this many times the usual night, and at least this many points
#: of the battery more (one to three are the display's rounding).
TIMES, POINTS, MIN_NIGHTS = 3.0, 4.0, 7
NOTE_DAYS = 7               # how long the hint stays


def _halves(a, b):
    """[(day, before noon, from, to)] of a stretch of time."""
    out = []
    while a < b:
        noon = datetime.combine(a.date(), time(12))
        end = noon if a < noon else datetime.combine(a.date() + timedelta(days=1), time())
        out.append((a.date(), a < noon, a, min(b, end)))
        a = end
    return out


def _hours(a, b):
    return max(0.0, (b - a).total_seconds() / 3600.0)


def lay_out(stops, led, start: date, end: date) -> dict:
    """``stops`` = [(arrived, departed, place)] of one car, oldest first.
    Returns ``{'stops': [{'place', 'from', 'to', 'hours', 'kwh', 'cost'}],
    'nights': {day: {...}}, 'open': {'kwh', 'cost'}}`` for the days of the
    window; ``open`` is standing no stop is known for."""
    per_day, rows = {}, []
    lo, hi = datetime.combine(start, time()), datetime.combine(end + timedelta(days=1), time())
    for a, b, place in stops:
        a, b = max(a, lo), min(b, hi)
        if a >= b:
            continue
        row = {'place': place, 'from': a, 'to': b, 'hours': _hours(a, b), 'kwh': 0.0, 'cost': 0.0, 'parts': {}}
        rows.append(row)
        for d, am, s, e in _halves(a, b):
            per_day.setdefault(d, []).append({'row': row, 'am': am, 'from': s, 'to': e,
                                              'hours': _hours(s, e), 'idle': 0.0})
    # where the state of charge fell
    for a, b, kwh in led.idle:
        if b < lo or a >= hi:
            continue
        hit = [(seg, _hours(max(a, seg['from']), min(b, seg['to'])))
               for n in range((b.date() - a.date()).days + 1)
               for seg in per_day.get(a.date() + timedelta(days=n), ())]
        total = sum(h for _s, h in hit)
        if total <= 0:
            continue
        for seg, h in hit:
            seg['idle'] += kwh * h / total
    lost = {'kwh': 0.0, 'cost': 0.0}
    for n in range((end - start).days + 1):
        d = start + timedelta(days=n)
        x, segs = led.days.get(d), per_day.get(d, [])
        seen = [max(0.0, s['idle']) for s in segs]
        shown = sum(seen)
        measured = x is not None and x.source == 'report'
        want = x.park if measured else shown
        price = 0.0
        if x is not None and x.park > 0:
            price = x.cost_park / x.park
        elif x is not None and x.kwh > 0:
            price = x.cost / x.kwh
        elif led.price:
            price = led.price
        hours, placed = sum(s['hours'] for s in segs), 0.0
        by_soc = min(want, shown)
        for s, idle in zip(segs, seen):
            kwh = (by_soc * idle / shown if shown > 0 else 0.0)
            if want > by_soc and hours > 0:
                kwh += (want - by_soc) * s['hours'] / hours
            r = s['row']
            r['kwh'] += kwh
            r['cost'] += kwh * price
            part = r['parts'].setdefault((d if s['am'] else d + timedelta(days=1)), [0.0, 0.0, 0.0])
            for i, v in enumerate((kwh, kwh * price, s['hours'])):
                part[i] += v
            placed += kwh
        if x is not None and x.park - placed > 0.005:
            lost['kwh'] += x.park - placed
            lost['cost'] += (x.park - placed) * price
    nights = {}
    for r in rows:
        for d, (kwh, cost, hours) in r.pop('parts').items():
            three = datetime.combine(d, time(3))
            if r['from'] <= three < r['to'] and hours >= MIN_NIGHT_HOURS and start < d <= end:
                nights[d] = {'place': r['place'], 'hours': hours, 'kwh': kwh, 'cost': cost}
    return {'stops': rows, 'nights': nights, 'open': lost}


def outliers(nights: dict, cap: float) -> dict:
    """{day: kWh usual for a night of that length} of the nights that lost far
    more than this car usually does. The usual is the mean of all other nights
    without the tenth that lost most; whole percent make a median 0."""
    out = {}
    if len(nights) < MIN_NIGHTS:
        return out
    for d, n in nights.items():
        rest = sorted((o['kwh'] / o['hours'], o['hours'], o['kwh']) for k, o in nights.items() if k != d)
        rest = rest[:len(rest) - max(1, len(rest) // 10)]
        usual = sum(r[2] for r in rest) / sum(r[1] for r in rest) * n['hours']
        if n['kwh'] >= TIMES * usual and n['kwh'] - usual >= POINTS / 100.0 * cap:
            out[d] = usual
    return out


def _stops(vehicle_id, now):
    """[(arrived, departed, place key)] and {place key: event}."""
    from models.database import ParkingEvent
    from services.trips_service import _place_key, _same_place_key
    out, places = [], []
    rows = (ParkingEvent.query.filter(ParkingEvent.vehicle_id == vehicle_id)
            .order_by(ParkingEvent.arrived_at.asc()).all())
    for e, nxt in zip(rows, rows[1:] + [None]):
        a, b = e.arrived_at, e.departed_at or (nxt.arrived_at if nxt else now)
        if a is None or b <= a:
            continue
        key = _place_key(e)
        n = next((i for i, (k, _e) in enumerate(places)
                  if (k is None and key is None) or (k and key and _same_place_key(k, key))), None)
        if n is None:
            n = len(places)
            places.append((key, e))
        else:
            places[n] = (places[n][0], e)       # the latest name and address
        out.append((a, b, n))
    return out, [e for _k, e in places]


def _last_heard(vehicle_id):
    """When the car last said anything (a poll without a change writes no row)."""
    from models.database import VehicleSync, db
    a, b = (db.session.query(db.func.max(VehicleSync.timestamp), db.func.max(VehicleSync.confirmed_at))
            .filter(VehicleSync.vehicle_id == vehicle_id).one())
    return max((x for x in (a, b) if x), default=None)


def _name(e):
    from services.i18n import t
    if e.label == 'home':
        return e.favorite_name or t('trips.home')
    if e.label == 'work':
        return e.favorite_name or t('trips.work')
    if e.label == 'unknown':
        return t('trips.unknown_location')
    return e.favorite_name or (e.address or '').split(',')[0].strip() or t('trips.unknown_location')


def card(vehicle_id, today=None) -> dict | None:
    """The standing of one car over the last ``DAYS`` days, ready to print;
    ``None`` while nothing is known (no stops, or no state of charge)."""
    from services.vehicle_figures import battery_basis, vehicle_row
    heard = _last_heard(vehicle_id)
    if heard is None:
        return None
    now = min(datetime.now(), heard + timedelta(days=1))    # after that nobody knows
    today = min(today or now.date(), now.date())
    if (date.today() - today).days >= DAYS:
        return None
    led = dc.ledger(vehicle_id)
    stops, places = _stops(vehicle_id, now)
    if not stops or not led.first:
        return None
    cap = battery_basis(vehicle_row(vehicle_id))[0]
    known = max(stops[0][0].date(), led.first)
    start = max(today - timedelta(days=BASE_DAYS), known)
    got = lay_out(stops, led, start, today)
    since = max(today - timedelta(days=DAYS - 1), start)
    nights = {d: n for d, n in got['nights'].items() if d >= since}
    if not nights:
        return None
    odd = outliers(got['nights'], cap)
    # the reading the owner knows: out of the battery where the maker reports it, else at the plug
    used = [x for d, x in led.days.items() if start <= d <= today and x.kwh > 0]
    at_plug = not led.reported
    f = sum(x.plug for x in used) / sum(x.kwh for x in used) if at_plug and used else 1.0

    def figures(rows):
        kwh, cost, hours = (sum(r[k] for r in rows) for k in ('kwh', 'cost', 'hours'))
        return {'kwh': round(kwh * f, 1), 'eur': round(cost, 2), 'hours': round(hours),
                'per_day': round(kwh * f / hours * 24, 2) if hours > 0 else None,
                'eur_day': round(cost / hours * 24, 2) if hours > 0 else None}
    window = lay_out(stops, led, since, today)
    # money at prices nobody confirmed says so (same limit as drive_cost.figures)
    shown = [x for d, x in led.days.items() if since <= d <= today]
    guess = sum(x.cost_est for x in shown) > 0.005 * max(sum(x.cost for x in shown), 0.01)
    by_place = {}
    for r in window['stops']:
        by_place.setdefault(r['place'], []).append(r)
    table = []
    for n, rows in by_place.items():
        table.append({'name': _name(places[n]), 'nights': sum(1 for x in nights.values() if x['place'] == n),
                      **figures(rows)})
    table.sort(key=lambda r: (-r['hours'], r['name']))
    if len(table) > 5:
        rest = [r for n, rows in sorted(by_place.items(), key=lambda p: -sum(r['hours'] for r in p[1]))[4:]
                for r in rows]
        table = table[:4] + [{'name': None, 'nights': sum(r['nights'] for r in table[4:]), **figures(rest)}]
    note = None
    late = [d for d in odd if d in nights and (today - d).days < NOTE_DAYS]
    if late:
        d = max(late)
        note = {'day': d.isoformat(), 'place': _name(places[nights[d]['place']]),
                'kwh': round(nights[d]['kwh'] * f, 1), 'usual': round(odd[d] * f, 1)}
    count = len(nights)
    kwh, cost = (sum(n[k] for n in nights.values()) for k in ('kwh', 'cost'))
    return {
        'days': (today - since).days + 1, 'at': 'plug' if at_plug else 'battery',
        'measured': led.reported, 'money': bool(led.priced), 'money_est': guess,
        'nights': [{'day': d.isoformat(), 'kwh': round(n['kwh'] * f, 2), 'eur': round(n['cost'], 2),
                    'hours': round(n['hours'], 1), 'place': _name(places[n['place']]), 'odd': d in odd}
                   for d, n in sorted(nights.items())],
        'per_night': round(kwh * f / count, 2), 'eur_night': round(cost / count, 2),
        'all': figures(window['stops']), 'places': table,
        'open_kwh': round(window['open']['kwh'] * f, 1), 'open_eur': round(window['open']['cost'], 2),
        'note': note,
    }
