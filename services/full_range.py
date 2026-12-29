# -*- coding: utf-8 -*-
"""How far a full battery would go, week by week.

A car states its range at the charge it has; divided by the state of charge
that is the range at 100 %. The median of a week leaves out odd readings. A
car that states no range gets it from its own consumption (usable capacity
divided by what a kilometre took, ``services.drive_cost``), marked as an
estimate. Cold weeks go less far, so the comparison that says something about
the battery is the one with the same season a year before."""
from __future__ import annotations

from datetime import date, timedelta
from statistics import median

MIN_SOC = 20                # below, one point of the display moves the figure by 5 %
MIN_READINGS = 3            # of a week
MIN_KM = 60                 # driven in a week, for the figure from the consumption
PLAUSIBLE = (40, 1200)
WEEKS = 106                 # two years and the week to compare with


def _monday(d):
    return d - timedelta(days=d.weekday())


def from_readings(rows) -> dict:
    """{Monday: km at 100 %} of ``[(time, state of charge, range)]``."""
    per = {}
    for t, soc, km in rows:
        if soc and km and soc >= MIN_SOC and PLAUSIBLE[0] <= km / soc * 100.0 <= PLAUSIBLE[1]:
            per.setdefault(_monday(t.date()), []).append(km / soc * 100.0)
    return {w: median(v) for w, v in per.items() if len(v) >= MIN_READINGS}


def from_books(led, cap) -> dict:
    """{Monday: km at 100 %} from what driving took."""
    per = {}
    for d, x in led.days.items():
        if x.km > 0 and x.kwh > 0 and led.km_from and d >= led.km_from:
            w = per.setdefault(_monday(d), [0.0, 0.0])
            w[0] += x.km
            w[1] += x.kwh
    out = {w: cap / (kwh / km) for w, (km, kwh) in per.items() if km >= MIN_KM}
    return {w: v for w, v in out.items() if PLAUSIBLE[0] <= v <= PLAUSIBLE[1]}


def _near(weeks, w):
    """Mean of the weeks around ``w`` (two before to two after), None without two."""
    v = [weeks[k] for k in (w + timedelta(weeks=n) for n in range(-2, 3)) if k in weeks]
    return sum(v) / len(v) if len(v) >= 2 else None


def card(vehicle_id, today=None) -> dict | None:
    """The range at 100 % of one car over time; ``None`` below three weeks."""
    from models.database import VehicleSync
    from services import drive_cost as dc
    from services.vehicle_figures import battery_basis, vehicle_row
    today = today or date.today()
    first = _monday(today) - timedelta(weeks=WEEKS)
    rows = (VehicleSync.query.with_entities(VehicleSync.timestamp, VehicleSync.soc_percent,
                                            VehicleSync.estimated_range_km)
            .filter(VehicleSync.vehicle_id == vehicle_id, VehicleSync.timestamp >= first,
                    VehicleSync.estimated_range_km.isnot(None), VehicleSync.soc_percent >= MIN_SOC).all())
    weeks, source = from_readings(rows), 'car'
    if len(weeks) < 3:
        cap = battery_basis(vehicle_row(vehicle_id))[0]
        weeks, source = from_books(dc.ledger(vehicle_id, today), cap), 'books'
        weeks = {w: v for w, v in weeks.items() if w >= first}
    if len(weeks) < 3:
        return None
    temps = {}
    for d, c in {**dc._cached_temps(), **dc._report_days(vehicle_id)[1]}.items():
        temps.setdefault(_monday(d), []).append(c)
    temps = {w: sum(v) / len(v) for w, v in temps.items() if w in weeks and len(v) >= 3}
    last, best, least = max(weeks), max(weeks, key=weeks.get), min(weeks, key=weeks.get)
    ago = _near(weeks, last - timedelta(weeks=52))
    here = _near({w: v for w, v in weeks.items() if w > last - timedelta(weeks=5)}, last - timedelta(weeks=1))
    return {
        'source': source, 'last': last.isoformat(), 'km': round(weeks[last]),
        'best': {'week': best.isoformat(), 'km': round(weeks[best])},
        'least': {'week': least.isoformat(), 'km': round(weeks[least])},
        'year_ago': round(ago) if ago and here else None,
        'change_pct': round((here / ago - 1) * 100, 1) if ago and here else None,
        'weeks': [{'week': w.isoformat(), 'km': round(v), 'temp': round(temps[w], 1) if w in temps else None}
                  for w, v in sorted(weeks.items())],
    }
