# -*- coding: utf-8 -*-
"""Price per kWh per charging provider, with periods (v3.0.245).

A provider's price changes now and then. Until 3.0.244 only one flat price per
provider could be stored (Settings -> Providers) and it knew no dates. Here
every provider has a list of *periods* like the base fee periods
(``operator_fees``): from which day a price applies, until which day (or
open), how much per kWh, an optional note. Periods of one provider must not
overlap.

What the tariff does, and what it never does:

* A charge that is still waiting for review (``needs_review``), has a known
  provider and **no price yet** gets the price of the tariff valid on its day.
  It is marked ``price_source = 'tariff'`` ("price from tariff") so it can be
  told apart from a price somebody typed.
* A price that exists is never overwritten: hand entries, confirmed charges and
  charges that already carry a price stay as they are. Charges before the
  first period get nothing (nothing is re-priced backwards).
* The tariff of the day wins over the flat price of the provider list and over
  the price of an older charge at the same spot (both are older knowledge than
  a dated tariff).
* Switch ``operator_tariff_auto`` (Settings): on unless set to ``0``. Without
  any stored tariff it does nothing, so the default can be "on".

Storage: ``AppConfig['operator_tariffs']`` (JSON ``{provider: [period]}``).
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import date, timedelta

from models.database import AppConfig, Charge, db
from services.operator_fees import parse_date

logger = logging.getLogger(__name__)

KEY = 'operator_tariffs'
SWITCH_KEY = 'operator_tariff_auto'
SOURCE = 'tariff'

MAX_EUR_KWH = 10.0


# ── parsing ───────────────────────────────────────────────────────────
def parse_price(v):
    """'0,39' | 0.39 -> float in (0, MAX_EUR_KWH], else None (4 decimals)."""
    try:
        f = float(str(v).replace(',', '.').strip())
    except (TypeError, ValueError):
        return None
    if f != f or f <= 0 or f > MAX_EUR_KWH:
        return None
    return round(f, 4)


def _same(a, b):
    return (a or '').strip().casefold() == (b or '').strip().casefold()


# ── storage ───────────────────────────────────────────────────────────
def _clean_period(p):
    ab = parse_date(p.get('ab'))
    eur = parse_price(p.get('eur_kwh'))
    if ab is None or eur is None:
        return None
    bis = parse_date(p.get('bis'))
    if bis is not None and bis < ab:
        bis = ab
    return {
        'id': str(p.get('id') or uuid.uuid4().hex[:8]),
        'ab': ab.isoformat(),
        'bis': bis.isoformat() if bis else None,
        'eur_kwh': eur,
        'note': str(p.get('note') or '').strip()[:120],
    }


def load():
    """{provider: [period, ...]} sorted by start."""
    try:
        data = json.loads(AppConfig.get(KEY, '{}') or '{}')
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for op, lst in data.items():
        name = str(op).strip()
        if not name or not isinstance(lst, list):
            continue
        rows = [r for r in (_clean_period(p) for p in lst if isinstance(p, dict)) if r]
        rows.sort(key=lambda r: r['ab'])
        if rows:
            out[name] = rows
    return out


def save(data):
    clean = {}
    for op, lst in (data or {}).items():
        rows = [r for r in (_clean_period(p) for p in lst) if r]
        rows.sort(key=lambda r: r['ab'])
        if rows:
            clean[str(op).strip()] = rows
    AppConfig.set(KEY, json.dumps(clean, ensure_ascii=False, sort_keys=True))
    return clean


def has_tariffs():
    return bool(load())


def enabled():
    """The switch. Default on; a person turns it off with ``0``."""
    return (AppConfig.get(SWITCH_KEY, '1') or '1').strip() != '0'


def set_enabled(on):
    AppConfig.set(SWITCH_KEY, '1' if on else '0')


# ── editing ───────────────────────────────────────────────────────────
def _name(data, operator):
    """The provider's stored spelling when it exists (case-insensitive)."""
    operator = (operator or '').strip()
    for k in data:
        if _same(k, operator):
            return k
    return operator


def _overlap(rows, ab, bis, exclude_id=None):
    for r in rows:
        if r['id'] == exclude_id:
            continue
        r_ab = date.fromisoformat(r['ab'])
        r_bis = date.fromisoformat(r['bis']) if r['bis'] else date.max
        if ab <= r_bis and (bis or date.max) >= r_ab:
            return r
    return None


def check_period(rows, ab, bis, eur, exclude_id=None):
    """None when fine, else (message key, params)."""
    if ab is None:
        return ('tar.err_ab_required', {})
    if parse_price(eur) is None:
        return ('tar.err_amount', {})
    if bis is not None and bis < ab:
        return ('tar.err_bis_before_ab', {})
    clash = _overlap(rows, ab, bis, exclude_id)
    if clash:
        return ('tar.err_overlap', {'ab': clash['ab'], 'bis': clash['bis'] or ''})
    return None


def add(operator, ab, eur_kwh, bis=None, note=''):
    """-> (period | None, error | None)"""
    operator = (operator or '').strip()
    if not operator:
        return None, ('tar.err_operator', {})
    data = load()
    operator = _name(data, operator)
    ab, bis = parse_date(ab), parse_date(bis)
    err = check_period(data.get(operator, []), ab, bis, eur_kwh)
    if err:
        return None, err
    p = {'id': uuid.uuid4().hex[:8], 'ab': ab.isoformat(),
         'bis': bis.isoformat() if bis else None,
         'eur_kwh': parse_price(eur_kwh), 'note': str(note or '').strip()[:120]}
    data.setdefault(operator, []).append(p)
    save(data)
    return p, None


def edit(operator, pid, ab, eur_kwh, bis=None, note=''):
    data = load()
    operator = _name(data, operator)
    r = next((x for x in data.get(operator, []) if x['id'] == pid), None)
    if r is None:
        return None, ('tar.err_missing', {})
    ab, bis = parse_date(ab), parse_date(bis)
    err = check_period(data[operator], ab, bis, eur_kwh, exclude_id=pid)
    if err:
        return None, err
    r.update(ab=ab.isoformat(), bis=bis.isoformat() if bis else None,
             eur_kwh=parse_price(eur_kwh), note=str(note or '').strip()[:120])
    save(data)
    return r, None


def end(operator, pid, first_free_day):
    """The tariff no longer applies from this day on (``bis`` = day before)."""
    data = load()
    operator = _name(data, operator)
    r = next((x for x in data.get(operator, []) if x['id'] == pid), None)
    first_free_day = parse_date(first_free_day)
    if r is None:
        return None, ('tar.err_missing', {})
    if first_free_day is None:
        return None, ('tar.err_ab_required', {})
    if first_free_day <= date.fromisoformat(r['ab']):
        return None, ('tar.err_end_before_start', {})
    r['bis'] = (first_free_day - timedelta(days=1)).isoformat()
    save(data)
    return r, None


def delete(operator, pid):
    data = load()
    operator = _name(data, operator)
    rows = data.get(operator, [])
    keep = [r for r in rows if r['id'] != pid]
    if len(keep) == len(rows):
        return False
    data[operator] = keep
    save(data)
    return True


def status(period, today=None):
    """'upcoming' | 'running' | 'ended'."""
    today = today or date.today()
    if date.fromisoformat(period['ab']) > today:
        return 'upcoming'
    if period['bis'] and date.fromisoformat(period['bis']) < today:
        return 'ended'
    return 'running'


# ── the lookup (the only one) ─────────────────────────────────────────
def price_for(operator, day, data=None):
    """€/kWh of the tariff valid for ``operator`` on ``day``; None when the
    switch is off, no period covers the day or the provider is unknown."""
    if not operator or not enabled():
        return None
    day = parse_date(day.date() if hasattr(day, 'date') and callable(day.date) else day)
    if day is None:
        return None
    data = load() if data is None else data
    for op, rows in data.items():
        if not _same(op, operator):
            continue
        for r in rows:
            r_to = date.fromisoformat(r['bis']) if r['bis'] else date.max
            if date.fromisoformat(r['ab']) <= day <= r_to:
                return r['eur_kwh']
    return None


def fill_open_charges(battery_kwh_fn=None, efficiency_fn=None):
    """Give the tariff price to open charges that have none yet.

    Only charges waiting for review, with a provider and without a price are
    touched, so a price somebody typed or confirmed is never changed.
    Idempotent. Returns the number of charges priced (committed here)."""
    if not enabled():
        return 0
    data = load()
    if not data:
        return 0
    n = 0
    q = Charge.query.filter(Charge.needs_review.is_(True),
                            Charge.operator.isnot(None),
                            Charge.eur_per_kwh.is_(None))
    for c in q.all():
        p = price_for(c.operator, c.date, data=data)
        if p is None:
            continue
        c.eur_per_kwh = p
        c.price_source = SOURCE
        bk = battery_kwh_fn(c.vehicle_id) if battery_kwh_fn else None
        eff = efficiency_fn(c.vehicle_id) if efficiency_fn else None
        c.calculate_fields(bk, eff)
        reasons = [r for r in (c.review_reason or '').split(',')
                   if r and r not in ('price_unknown', 'ok')]
        c.review_reason = ','.join(reasons) if reasons else 'ok'
        n += 1
    if n:
        db.session.commit()
        logger.info('operator tariffs: priced %d open charge(s)', n)
    return n
