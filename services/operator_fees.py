# -*- coding: utf-8 -*-
"""Monthly base fee per charging provider, with periods (v3.0.234).

Until 3.0.233 a provider had one flat "base fee per month" with no date. It
was stored but never entered a figure. Now every provider has a list of
*periods*: from which day a fee applies, until which day (or open), how much
per month, an optional note. Several periods per provider are allowed (three
months with the fee, a pause, then again), they must not overlap.

The one rule (all figures use this module, nothing else computes a fee):

* A period ``ab`` .. ``bis`` (both days included; ``bis`` empty = still running,
  counted up to today) charges ``eur`` per calendar month.
* A month the period covers completely costs exactly ``eur``; a month it covers
  only in part costs ``eur`` x covered days / days of that month.
* A period that was carried over from the old flat fee carries ``check``: it
  is shown for review and does NOT count until the user confirmed it, so no
  existing sum changes silently.
* In a single-car view a fee is shared between the cars by their kWh at that
  provider in that month (no charge that month: equally between the cars that
  charged at all). The fleet view carries the whole fee.

Storage: the tariff tables (``tariffs`` / ``tariff_fees``, see
services/tariff_store.py), one fee row per period. Until 3.0.284 it was
``AppConfig['operator_fee_periods']`` (JSON); that key, and the older
``operator_monthly_fees``, stay untouched as the way back.
"""
from __future__ import annotations

import calendar
import json
import logging
import uuid
from datetime import date, timedelta

from sqlalchemy import extract, func

from models.database import AppConfig, Charge, Tariff, TariffFee, db
from services import tariff_store as _store

logger = logging.getLogger(__name__)

KEY = 'operator_fee_periods'
LEGACY_KEY = 'operator_monthly_fees'
BACKUP_KEY = 'operator_monthly_fees_before_periods'

MAX_EUR = 100000.0


# ── parsing ────────────────────────────────────────────────────────────
def parse_date(v):
    """date | ISO string | '' -> date or None."""
    if isinstance(v, date):
        return v
    s = (str(v or '')).strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def parse_eur(v):
    """'4,99' | 4.99 -> float > 0, else None."""
    try:
        f = float(str(v).replace(',', '.').strip())
    except (TypeError, ValueError):
        return None
    if f != f or f <= 0 or f > MAX_EUR:
        return None
    return round(f, 2)


# ── storage (table tariff_fees, see services/tariff_store.py) ─────────
def _clean_period(p):
    ab = parse_date(p.get('ab'))
    eur = parse_eur(p.get('eur'))
    if ab is None or eur is None:
        return None
    bis = parse_date(p.get('bis'))
    if bis is not None and bis < ab:
        bis = ab
    return {
        'id': str(p.get('id') or ''),
        'ab': ab.isoformat(),
        'bis': bis.isoformat() if bis else None,
        'eur': eur,
        'note': str(p.get('note') or '').strip()[:120],
        'check': bool(p.get('check')),
    }


def _row_dict(r):
    """A fee row as the period dict every caller knows. ``eur`` is the
    amount per month (a yearly fee counts a twelfth per month)."""
    ab = r.valid_from
    bis = r.valid_to
    if bis is not None and bis < ab:
        bis = ab
    interval = r.interval if r.interval in _store.INTERVALS else 'month'
    eur = r.amount / 12.0 if interval == 'year' else r.amount
    return {'id': str(r.id), 'ab': ab.isoformat(),
            'bis': bis.isoformat() if bis else None,
            'eur': eur, 'note': r.note or '', 'check': bool(r.check),
            'interval': interval, 'amount': r.amount}


def _read():
    """{provider: [period, ...]} sorted by start, from the tariff tables."""
    _store.ensure()
    names = {t.id: _store.provider_of(t) for t in Tariff.query.all()}
    out = {}
    for r in TariffFee.query.order_by(TariffFee.valid_from.asc(), TariffFee.id.asc()).all():
        name = names.get(r.tariff_id)
        if not name or r.valid_from is None or r.amount is None or r.amount <= 0:
            continue
        out.setdefault(name, []).append(_row_dict(r))
    for rows in out.values():
        rows.sort(key=lambda r: r['ab'])
    return out


def load():
    """{provider: [period, ...]} sorted by start. Runs the one-time carry-over
    of the old flat fees first when it has not happened yet."""
    if AppConfig.get(KEY, None) is None:
        migrate()
    return _read()


def _row(pid):
    try:
        return db.session.get(TariffFee, int(str(pid).strip()))
    except (TypeError, ValueError):
        return None


def _write(r, p):
    r.valid_from = date.fromisoformat(p['ab'])
    r.valid_to = date.fromisoformat(p['bis']) if p['bis'] else None
    r.amount = p['eur']
    r.interval = 'month'
    r.note = p['note'] or None
    r.check = bool(p['check'])


def save(data):
    """Make the stored periods equal to ``data`` ({provider: [period]}):
    known ids are updated, the others added, stored periods missing from
    ``data`` removed (a provider missing from ``data`` loses all its
    periods, as with the old whole-list storage). A yearly fee whose figures
    are unchanged stays yearly."""
    _store.ensure()
    clean = {}
    for op, lst in (data or {}).items():
        rows = [r for r in (_clean_period(p) for p in lst) if r]
        rows.sort(key=lambda r: r['ab'])
        if rows:
            clean[str(op).strip()] = rows
    current = _read()
    for op, rows in current.items():
        keep = {r['id'] for r in clean.get(op, [])}
        for r in rows:
            if r['id'] not in keep:
                db.session.delete(_row(r['id']))
    for op, rows in clean.items():
        t = _store.tariff_for(op, create=True)
        old = {r['id']: r for r in current.get(op, [])}
        for p in rows:
            was = old.get(p['id'])
            r = _row(p['id']) if was is not None else None
            if r is None:
                r = TariffFee(tariff_id=t.id)
                db.session.add(r)
            elif (was['interval'] == 'year' and round(was['eur'], 2) == p['eur']
                  and (was['ab'], was['bis']) == (p['ab'], p['bis'])):
                r.note = p['note'] or None
                r.check = bool(p['check'])
                continue
            _write(r, p)
    db.session.commit()
    return _read()


# ── carry-over of the old flat fees ───────────────────────────────────
def _legacy_fees():
    try:
        data = json.loads(AppConfig.get(LEGACY_KEY, '{}') or '{}')
    except (TypeError, ValueError):
        return {}
    out = {}
    if isinstance(data, dict):
        for name, fee in data.items():
            eur = parse_eur(fee)
            if eur and str(name).strip():
                out[str(name).strip()] = eur
    return out


def _backup_db():
    """Copy the database file next to the other safety backups. Best effort."""
    try:
        from pathlib import Path
        from datetime import datetime
        uri = str(db.engine.url)
        if not uri.startswith('sqlite') or ':memory:' in uri:
            return None
        path = Path(db.engine.url.database)
        if not path.is_file():
            return None
        d = path.parent / 'backups'
        d.mkdir(parents=True, exist_ok=True)
        target = d / f"ev_tracker-pre-fee-periods-{datetime.now():%Y%m%d-%H%M%S}.db"
        # backup API, not a file copy of the live database (db_guard)
        from services.db_guard import copy_live_db
        copy_live_db(path, target)
        return target
    except Exception as exc:  # a missing copy must never stop the app
        logger.warning('fee periods: safety copy failed: %s', exc)
        return None


def migrate(today=None):
    """Turn the flat per-provider fees into one open period each. Idempotent:
    once ``operator_fee_periods`` exists nothing is touched again.

    Start day = the provider's first charge, else the day of the carry-over.
    Every carried period is marked ``check`` (not counted until confirmed).
    The old key is kept and copied to ``BACKUP_KEY``. ``operator_fee_periods``
    is written as the record of this step (the tariff tables carry it over;
    when they exist already the periods go straight into them).
    """
    if AppConfig.get(KEY, None) is not None:
        return _read()
    today = today or date.today()
    legacy = _legacy_fees()
    data = {}
    if legacy:
        _backup_db()
        AppConfig.set(BACKUP_KEY, json.dumps(legacy, ensure_ascii=False, sort_keys=True))
        for name, eur in legacy.items():
            first = (db.session.query(func.min(Charge.date))
                     .filter(Charge.operator == name).scalar())
            first = parse_date(first) or today
            data[name] = [{'id': uuid.uuid4().hex[:8], 'ab': first.isoformat(),
                           'bis': None, 'eur': eur, 'note': '', 'check': True}]
        logger.info('fee periods: carried over %d flat fee(s), all marked for review', len(data))
    tables_ready = _store.is_migrated()
    AppConfig.set(KEY, json.dumps(data, ensure_ascii=False, sort_keys=True))
    if tables_ready and data:
        for name, rows in data.items():
            t = _store.tariff_for(name, create=True)
            for p in rows:
                r = TariffFee(tariff_id=t.id)
                _write(r, _clean_period(p))
                db.session.add(r)
        db.session.commit()
    return _read()


# ── validation + editing ──────────────────────────────────────────────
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
        return ('fee.err_ab_required', {})
    if parse_eur(eur) is None:
        return ('fee.err_amount', {})
    if bis is not None and bis < ab:
        return ('fee.err_bis_before_ab', {})
    clash = _overlap(rows, ab, bis, exclude_id)
    if clash:
        return ('fee.err_overlap', {'ab': clash['ab'], 'bis': clash['bis'] or ''})
    return None


def _find(data, operator, pid):
    pid = str(pid or '').strip()
    for r in data.get(operator, []):
        if r['id'] == pid:
            return r
    return None


def add(operator, ab, eur, bis=None, note='', today=None):
    """-> (period | None, error | None)"""
    operator = (operator or '').strip()
    if not operator:
        return None, ('fee.err_operator', {})
    data = load()
    ab, bis = parse_date(ab), parse_date(bis)
    err = check_period(data.get(operator, []), ab, bis, eur)
    if err:
        return None, err
    t = _store.tariff_for(operator, create=True)
    r = TariffFee(tariff_id=t.id, amount=parse_eur(eur), interval='month',
                  valid_from=ab, valid_to=bis, note=str(note or '').strip()[:120] or None,
                  check=False)
    db.session.add(r)
    db.session.commit()
    return _row_dict(r), None


def edit(operator, pid, ab, eur, bis=None, note=''):
    data = load()
    p = _find(data, operator, pid)
    if p is None:
        return None, ('fee.err_missing', {})
    ab, bis = parse_date(ab), parse_date(bis)
    err = check_period(data[operator], ab, bis, eur, exclude_id=p['id'])
    if err:
        return None, err
    r = _row(p['id'])
    r.valid_from, r.valid_to = ab, bis
    r.amount, r.interval = parse_eur(eur), 'month'
    r.note = str(note or '').strip()[:120] or None
    r.check = False
    db.session.commit()
    return _row_dict(r), None


def end(operator, pid, first_free_day):
    """Stop (or pause) a period: the fee no longer applies from this day on,
    i.e. ``bis`` becomes the day before."""
    data = load()
    p = _find(data, operator, pid)
    first_free_day = parse_date(first_free_day)
    if p is None:
        return None, ('fee.err_missing', {})
    if first_free_day is None:
        return None, ('fee.err_ab_required', {})
    ab = date.fromisoformat(p['ab'])
    if first_free_day <= ab:
        return None, ('fee.err_end_before_start', {})
    r = _row(p['id'])
    r.valid_to = first_free_day - timedelta(days=1)
    db.session.commit()
    return _row_dict(r), None


def resume(operator, from_day, eur=None, today=None):
    """Start a new period after a pause; the amount defaults to the last one."""
    data = load()
    rows = data.get(operator, [])
    if eur in (None, ''):
        eur = rows[-1]['eur'] if rows else None
    return add(operator, from_day, eur)


def delete(operator, pid):
    data = load()
    p = _find(data, operator, pid)
    if p is None:
        return False
    db.session.delete(_row(p['id']))
    db.session.commit()
    return True


def confirm(operator, pid, ab=None):
    """The user looked at a carried-over period (optionally fixing its start)."""
    data = load()
    p = _find(data, operator, pid)
    if p is None:
        return None, ('fee.err_missing', {})
    new_ab = parse_date(ab) if ab else date.fromisoformat(p['ab'])
    bis = parse_date(p['bis'])
    err = check_period(data[operator], new_ab, bis, p['eur'], exclude_id=p['id'])
    if err:
        return None, err
    r = _row(p['id'])
    r.valid_from = new_ab
    r.check = False
    db.session.commit()
    return _row_dict(r), None


def to_review():
    """[(provider, period)] still waiting for the user's look."""
    return [(op, r) for op, rows in load().items() for r in rows if r['check']]


def status(period, today=None):
    """'review' | 'upcoming' | 'running' | 'ended'."""
    today = today or date.today()
    if period.get('check'):
        return 'review'
    if date.fromisoformat(period['ab']) > today:
        return 'upcoming'
    if period['bis'] and date.fromisoformat(period['bis']) < today:
        return 'ended'
    return 'running'


# ── the calculation (the only one) ────────────────────────────────────
def _months(start, end):
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield y, m
        m += 1
        if m == 13:
            y, m = y + 1, 1


def _shares(operator_months, vehicle_id):
    """{(operator, y, m): share of one car} for the keys asked for."""
    if vehicle_id is None or not operator_months:
        return {}
    rows = (db.session.query(Charge.operator, extract('year', Charge.date),
                             extract('month', Charge.date), Charge.vehicle_id,
                             func.sum(Charge.kwh_loaded))
            .group_by(Charge.operator, extract('year', Charge.date),
                      extract('month', Charge.date), Charge.vehicle_id).all())
    kwh = {}
    for op, y, m, vid, k in rows:
        kwh.setdefault(((op or '').strip(), int(y), int(m)), {})[vid] = k or 0.0
    # A month nobody charged at that provider splits between the cars that
    # existed by then: a car whose first charge lies after the month is not
    # one of them (a car bought years later must not take half of the fee of
    # a month it did not exist in).
    first = dict(db.session.query(Charge.vehicle_id, func.min(Charge.date))
                 .group_by(Charge.vehicle_id).all())
    out = {}
    for key in operator_months:
        per = kwh.get(key, {})
        total = sum(per.values())
        if total > 0:
            out[key] = per.get(vehicle_id, 0.0) / total
        else:
            month_end = date(key[1], key[2], calendar.monthrange(key[1], key[2])[1])
            cars = {v for v, d in first.items() if (parse_date(d) or date.max) <= month_end}
            cars.add(vehicle_id)
            out[key] = 1.0 / len(cars)
    return out


def rows(start, end, vehicle_id=None, today=None, data=None, exact=False):
    """[(provider, year, month, eur)] of the fee in ``start``..``end`` (both
    included), confirmed periods only, each amount rounded to cents (``exact``:
    not rounded, for splitting a figure into the buckets of a chart)."""
    today = today or date.today()
    start, end = parse_date(start), parse_date(end)
    if start is None or end is None:
        return []
    end = min(end, today) if end > today else end
    if end < start:
        return []
    data = load() if data is None else data
    raw = []
    for op, periods in data.items():
        for p in periods:
            if p['check']:
                continue
            p_from = date.fromisoformat(p['ab'])
            p_to = date.fromisoformat(p['bis']) if p['bis'] else today
            lo, hi = max(start, p_from), min(end, p_to)
            if hi < lo:
                continue
            for y, m in _months(lo, hi):
                dim = calendar.monthrange(y, m)[1]
                m_lo, m_hi = date(y, m, 1), date(y, m, dim)
                days = (min(hi, m_hi) - max(lo, m_lo)).days + 1
                if days > 0:
                    raw.append((op, y, m, p['eur'] * days / dim))
    shares = _shares({(op, y, m) for op, y, m, _ in raw}, vehicle_id)
    out = []
    for op, y, m, eur in raw:
        v = eur * shares.get((op, y, m), 1.0)
        out.append((op, y, m, v if exact else round(v, 2)))
    return out


def total(start, end, vehicle_id=None, today=None):
    return round(sum(r[3] for r in rows(start, end, vehicle_id, today)), 2)


def by_month(start, end, vehicle_id=None, today=None):
    """{(year, month): eur}"""
    out = {}
    for _op, y, m, eur in rows(start, end, vehicle_id, today):
        out[(y, m)] = round(out.get((y, m), 0.0) + eur, 2)
    return out


def in_buckets(buckets, start, end, vehicle_id=None, today=None):
    """Fee per ``(from, to)`` bucket of a chart, unrounded."""
    data = load()
    return [sum(r[3] for r in rows(max(b0, start), min(b1, end), vehicle_id, today,
                                   data=data, exact=True))
            for b0, b1 in buckets]


def period_figures(operator, period, vehicle_id=None, today=None):
    """What one period has cost so far, from the same ``rows`` (no second
    calculation): the share of the current month and the total since its
    start. Periods that do not count (waiting for review, not started yet)
    return ``None``.

    {'month_eur', 'month_days', 'days_in_month', 'since_eur'}; ``month_days``
    is 0 when the period does not touch the current month.
    """
    today = today or date.today()
    if period.get('check'):
        return None
    ab = date.fromisoformat(period['ab'])
    if ab > today:
        return None
    one = {operator: [period]}
    since = sum(r[3] for r in rows(ab, today, vehicle_id, today, data=one))
    m_lo = today.replace(day=1)
    dim = calendar.monthrange(today.year, today.month)[1]
    month = sum(r[3] for r in rows(m_lo, today, vehicle_id, today, data=one))
    p_to = date.fromisoformat(period['bis']) if period['bis'] else today
    lo, hi = max(m_lo, ab), min(today, p_to)
    days = (hi - lo).days + 1 if hi >= lo else 0
    return {'month_eur': round(month, 2), 'month_days': days,
            'days_in_month': dim, 'since_eur': round(since, 2)}


def by_operator(start, end, vehicle_id=None, today=None):
    out = {}
    for op, _y, _m, eur in rows(start, end, vehicle_id, today):
        out[op] = round(out.get(op, 0.0) + eur, 2)
    return out


def first_charge_day(vehicle_id=None):
    """The first day any charge of this view exists (fees before that are
    outside the tracker's history)."""
    q = db.session.query(func.min(Charge.date))
    if vehicle_id is not None:
        q = q.filter(Charge.vehicle_id == vehicle_id)
    return parse_date(q.scalar())
