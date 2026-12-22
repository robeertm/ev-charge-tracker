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

Storage: the tariff tables (``tariffs`` / ``tariff_prices``, see
services/tariff_store.py): a period is a dated price of scope ``own`` and kind
``any`` of the provider's tariff. Until 3.0.284 it was
``AppConfig['operator_tariffs']``; that key is kept untouched as the way back.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from models.database import AppConfig, Charge, Tariff, TariffPrice, db
from services import tariff_store as _store
from services.operator_fees import parse_date

logger = logging.getLogger(__name__)

KEY = 'operator_tariffs'          # the old JSON store, kept as the way back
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


# ── storage (tables tariffs / tariff_prices, see services/tariff_store.py) ──
def _row_dict(r):
    ab = r.valid_from
    bis = r.valid_to
    if bis is not None and bis < ab:
        bis = ab
    return {'id': str(r.id), 'ab': ab.isoformat(),
            'bis': bis.isoformat() if bis else None,
            'eur_kwh': round(r.per_kwh, 4), 'note': r.note or ''}


def _rows_query():
    """The prices this module manages: dated, own network, AC and DC alike,
    with a price per kWh (what the old per-provider list could express)."""
    return TariffPrice.query.filter(TariffPrice.scope == 'own',
                                    TariffPrice.kind == 'any',
                                    TariffPrice.valid_from.isnot(None),
                                    TariffPrice.per_kwh.isnot(None))


def load():
    """{provider: [period, ...]} sorted by start, from the tariff tables."""
    _store.ensure()
    names = {t.id: _store.provider_of(t) for t in Tariff.query.all()}
    out = {}
    for r in _rows_query().order_by(TariffPrice.valid_from.asc(), TariffPrice.id.asc()).all():
        name = names.get(r.tariff_id)
        if not name or parse_price(r.per_kwh) is None:
            continue
        out.setdefault(name, []).append(_row_dict(r))
    for rows in out.values():
        rows.sort(key=lambda r: r['ab'])
    return out


def _row(pid):
    try:
        r = db.session.get(TariffPrice, int(str(pid).strip()))
    except (TypeError, ValueError):
        return None
    if r is None or r.valid_from is None or r.scope != 'own' or r.kind != 'any':
        return None
    return r


def _row_of(operator, pid):
    """The period ``pid`` of this provider (None when it belongs elsewhere)."""
    r = _row(pid)
    if r is None:
        return None
    t = db.session.get(Tariff, r.tariff_id)
    return r if t is not None and _same(_store.provider_of(t), operator) else None


def save(data):
    """Make the stored periods equal to ``data`` ({provider: [period]}):
    periods with a known id are updated, the others added, stored periods
    missing from ``data`` removed (a provider missing from ``data`` loses
    all its periods, as with the old whole-list storage). Tariffs, undated
    prices and fees are never touched here."""
    _store.ensure()
    clean = {}
    for op, lst in (data or {}).items():
        rows = [r for r in (_clean_period(p) for p in lst) if r]
        rows.sort(key=lambda r: r['ab'])
        if rows:
            clean[str(op).strip()] = rows
    current = load()
    for op, rows in current.items():
        keep = {r['id'] for r in clean.get(op, [])}
        for r in rows:
            if r['id'] not in keep:
                db.session.delete(db.session.get(TariffPrice, int(r['id'])))
    for op, rows in clean.items():
        t = _store.tariff_for(op, create=True)
        for p in rows:
            r = _row_of(op, p['id'])
            if r is None:
                r = TariffPrice(tariff_id=t.id, scope='own', kind='any')
                db.session.add(r)
            r.valid_from = date.fromisoformat(p['ab'])
            r.valid_to = date.fromisoformat(p['bis']) if p['bis'] else None
            r.per_kwh = p['eur_kwh']
            r.note = p['note'] or None
    db.session.commit()
    return load()


def _clean_period(p):
    ab = parse_date(p.get('ab'))
    eur = parse_price(p.get('eur_kwh'))
    if ab is None or eur is None:
        return None
    bis = parse_date(p.get('bis'))
    if bis is not None and bis < ab:
        bis = ab
    return {
        'id': str(p.get('id') or ''),
        'ab': ab.isoformat(),
        'bis': bis.isoformat() if bis else None,
        'eur_kwh': eur,
        'note': str(p.get('note') or '').strip()[:120],
    }


def has_tariffs():
    return bool(load())


def enabled():
    """The switch. Default on; a person turns it off with ``0``."""
    return (AppConfig.get(SWITCH_KEY, '1') or '1').strip() != '0'


def set_enabled(on):
    AppConfig.set(SWITCH_KEY, '1' if on else '0')


# ── editing ───────────────────────────────────────────────────────────
def _name(data, operator):
    """The provider's stored spelling when it exists (case-insensitive):
    from its price periods first, else from a tariff it already has."""
    operator = (operator or '').strip()
    for k in list(data) + list(_store.tariffs_by_provider()):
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
    t = _store.tariff_for(operator, create=True)
    r = TariffPrice(tariff_id=t.id, scope='own', kind='any', valid_from=ab, valid_to=bis,
                    per_kwh=parse_price(eur_kwh), note=str(note or '').strip()[:120] or None)
    db.session.add(r)
    db.session.commit()
    return _row_dict(r), None


def _find(data, operator, pid):
    operator = _name(data, operator)
    pid = str(pid or '').strip()
    r = next((x for x in data.get(operator, []) if x['id'] == pid), None)
    return operator, pid, r


def edit(operator, pid, ab, eur_kwh, bis=None, note=''):
    data = load()
    operator, pid, r = _find(data, operator, pid)
    if r is None:
        return None, ('tar.err_missing', {})
    ab, bis = parse_date(ab), parse_date(bis)
    err = check_period(data[operator], ab, bis, eur_kwh, exclude_id=pid)
    if err:
        return None, err
    row = _row(pid)
    row.valid_from, row.valid_to = ab, bis
    row.per_kwh = parse_price(eur_kwh)
    row.note = str(note or '').strip()[:120] or None
    db.session.commit()
    return _row_dict(row), None


def end(operator, pid, first_free_day):
    """The tariff no longer applies from this day on (``bis`` = day before)."""
    data = load()
    operator, pid, r = _find(data, operator, pid)
    first_free_day = parse_date(first_free_day)
    if r is None:
        return None, ('tar.err_missing', {})
    if first_free_day is None:
        return None, ('tar.err_ab_required', {})
    if first_free_day <= date.fromisoformat(r['ab']):
        return None, ('tar.err_end_before_start', {})
    row = _row(pid)
    row.valid_to = first_free_day - timedelta(days=1)
    db.session.commit()
    return _row_dict(row), None


def delete(operator, pid):
    data = load()
    operator, pid, r = _find(data, operator, pid)
    if r is None:
        return False
    db.session.delete(_row(pid))
    db.session.commit()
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


def stamp_charge(c):
    """Keep the tariff reference of a charge in step with its price.

    ``price_source == 'tariff'``: the tariff, the dated price and a snapshot
    of the rule as applied are written onto it (its €/kWh stays what it is).
    Any other price: the rule reference and snapshot are dropped."""
    if c.price_source == SOURCE and c.operator and c.date is not None:
        hit = _store.dated_price_for(c.operator, c.date)
        if hit is not None:
            _store.stamp_charge(c, hit[0], hit[1])
            return
    _store.stamp_charge(c, None, None)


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
        stamp_charge(c)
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
