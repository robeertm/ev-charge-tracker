# -*- coding: utf-8 -*-
"""The yearly reminder about the GHG quota, and the answer "applied for, amount follows".

From January to March the app asks for the quota of the year before, once per
vehicle. The amount is often known only months later, so besides an entry with
an amount (``ThgQuota``) there are two more answers, kept for good in
``AppConfig``: ``applied`` (the settings show it as open until the amount is
entered) and ``hidden`` (the reminder was closed). Nothing here counts as money:
only an entry with an amount does.
"""
import json

from models.database import AppConfig, ThgQuota

KEY = 'thg_reminder_answers'          # {"<vehicle id>": {"<year>": "applied" | "hidden"}}
APPLIED, HIDDEN = 'applied', 'hidden'
LAST_MONTH = 3


def _answers():
    try:
        d = json.loads(AppConfig.get(KEY, '') or '{}')
    except (ValueError, TypeError):
        return {}
    return {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}


def _has_amount(vehicle_id, year):
    return ThgQuota.query.filter(ThgQuota.vehicle_id == vehicle_id, ThgQuota.year_from <= year,
                                 ThgQuota.year_to >= year).first() is not None


def vehicles_in_view(active, vehicles, archived=False):
    """Ids of the cars in view: the picked one, or every car in use in the fleet view. An archived car gets no
    reminder; ``archived=True`` (the settings page) lets it be seen all the same."""
    if active != 'all' and not isinstance(active, int):
        return []
    return [v.id for v in vehicles if active in ('all', v.id) and (archived or not v.is_archived)]


def missing(vehicle_ids, year):
    """Vehicles without an amount and without an answer for ``year``."""
    a = _answers()
    return [v for v in vehicle_ids if str(year) not in a.get(str(v), {}) and not _has_amount(v, year)]


def year_to_ask(vehicle_ids, today):
    """The year the banner asks for, or None."""
    year = today.year - 1
    return year if today.month <= LAST_MONTH and missing(vehicle_ids, year) else None


def answer(vehicle_ids, year, what):
    """Keep ``applied`` or ``hidden`` for these vehicles; anything else takes the answer back."""
    a = _answers()
    for v in vehicle_ids:
        mine = a.setdefault(str(v), {})
        if what in (APPLIED, HIDDEN):
            mine[str(year)] = what
        else:
            mine.pop(str(year), None)
        if not mine:
            del a[str(v)]
    AppConfig.set(KEY, json.dumps(a, sort_keys=True))


def open_amounts(vehicle_ids):
    """[(vehicle id, year)] applied for, the amount not entered yet, newest first."""
    a = _answers()
    out = [(v, int(y)) for v in vehicle_ids for y, w in a.get(str(v), {}).items()
           if w == APPLIED and y.isdigit() and not _has_amount(v, int(y))]
    return sorted(out, key=lambda x: (-x[1], x[0]))
