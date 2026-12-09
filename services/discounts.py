# -*- coding: utf-8 -*-
"""Discounts: vouchers, credit, free kWh, percentage coupons and points.

Many charging providers hand out something that is used on a *later* charge.
This module keeps those accounts and works out what redeeming one on a charge
is worth. The rules, in one place:

* The balance of a discount is the **sum of its ledger** (``DiscountEntry``),
  never a stored number. Granting, crediting and redeeming each add a line, so
  the balance cannot drift and every euro is traceable to a charge.
* A charge keeps its price before the discount (``gross_cost``), the amount
  taken off (``discount_eur``) and the price it really cost (``total_cost``,
  net). ``Charge.calculate_fields`` does that arithmetic; everything else in
  the app already reads ``total_cost``, so it is net everywhere.
* Redeeming is always an explicit choice. Nothing is booked on its own: the
  form offers the open discounts of the charge's provider and preselects one
  only when exactly one fits.
* One charge carries at most one redemption. Saving the charge again with a
  different choice (or none) first gives the old redemption back.
* An expired discount cannot be picked; one that expires after the charge
  date still can (the date of the *charge* counts, not today).

Nothing in here talks to Flask; routes pass in what they need.
"""
from __future__ import annotations

import math
import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func

from models.database import db, Charge, Discount, DiscountEntry

KINDS = ('voucher', 'kwh', 'percent', 'points')
ENTRY_TYPES = ('grant', 'credit', 'redeem', 'adjust')

#: Days before the end of validity at which a discount is flagged.
EXPIRY_WARN_DAYS = 14


class DiscountError(Exception):
    """Refused for a reason the person can fix. ``code`` is an i18n suffix
    (``disc.err.<code>``)."""

    def __init__(self, code, **params):
        super().__init__(code)
        self.code = code
        self.params = params


def new_uid() -> str:
    return uuid.uuid4().hex[:12]


def norm_operator(name) -> str:
    return (name or '').strip().casefold()


# ── balances ─────────────────────────────────────────────────────────
def balance(d: Discount, ignoring_charge_id: int | None = None) -> float:
    """What is left on ``d``, in its own unit (€, kWh, uses or points).

    ``ignoring_charge_id`` leaves out the redemption of that charge, i.e. what
    would be available if the charge gave its redemption back first.
    """
    q = db.session.query(func.coalesce(func.sum(DiscountEntry.delta), 0.0)) \
        .filter(DiscountEntry.discount_id == d.id)
    if ignoring_charge_id is not None:
        q = q.filter(~((DiscountEntry.charge_id == ignoring_charge_id)
                       & (DiscountEntry.entry_type == 'redeem')))
    return round(float(q.scalar() or 0.0), 4)


def is_expired(d: Discount, on: date | None = None) -> bool:
    return bool(d.valid_until and d.valid_until < (on or date.today()))


def status(d: Discount, today: date | None = None) -> str:
    """``open`` | ``used`` | ``expired`` (expired wins over a left-over)."""
    today = today or date.today()
    left = balance(d)
    if is_expired(d, today):
        return 'expired'
    if left <= 1e-9:
        return 'used'
    return 'open'


def expiring_in(d: Discount, today: date | None = None) -> int | None:
    """Days until the end of validity (0 = today), None when unlimited or
    already over."""
    if not d.valid_until:
        return None
    n = (d.valid_until - (today or date.today())).days
    return n if n >= 0 else None


# ── what redeeming is worth ──────────────────────────────────────────
def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def worth(d: Discount, left: float, gross: float, kwh=None, eur_per_kwh=None,
          points=None) -> tuple[float, float]:
    """``(euros, units)``: what redeeming ``d`` takes off a charge priced
    ``gross`` and how much of the balance that uses. ``(0, 0)`` when nothing
    can be taken off."""
    gross = max(_num(gross), 0.0)
    if gross <= 0 or left <= 0:
        return 0.0, 0.0
    if d.kind == 'voucher':
        eur = round(min(left, gross), 2)
        return eur, eur
    if d.kind == 'kwh':
        price, loaded = _num(eur_per_kwh), _num(kwh)
        if price <= 0 or loaded <= 0:
            return 0.0, 0.0
        used = min(left, loaded)
        if used * price > gross:
            return round(gross, 2), round(gross / price, 4)
        return round(used * price, 2), round(used, 4)
    if d.kind == 'percent':
        pct = min(max(_num(d.percent), 0.0), 100.0)
        eur = gross * pct / 100.0
        if d.max_eur:
            eur = min(eur, _num(d.max_eur))
        return round(min(eur, gross), 2), 1.0
    if d.kind == 'points':
        rate = _num(d.points_eur)
        if rate <= 0:
            return 0.0, 0.0
        want = left if points in (None, '') else min(left, max(_num(points), 0.0))
        pts = min(want, gross / rate)
        pts = math.floor(pts * 100 + 1e-9) / 100.0
        eur = round(pts * rate, 2)
        if eur > gross:
            eur = round(gross, 2)
        return eur, pts
    return 0.0, 0.0


def _charge_gross(charge: Charge) -> float:
    return _num(charge.gross_total)


# ── choosing a discount for a charge ─────────────────────────────────
def open_for(operator, on: date | None = None,
             charge: Charge | None = None) -> list[dict[str, Any]]:
    """The discounts a charge at ``operator`` on ``on`` may redeem, with the
    balance as it would be if ``charge`` gave its own redemption back.

    A discount that expired before ``on`` is not offered. When the charge
    already carries a redemption, that discount stays in the list even if it
    has since been used up (it is the current choice).
    """
    on = on or date.today()
    key = norm_operator(operator)
    if not key:
        return []
    cid = charge.id if charge is not None and charge.id else None
    own = _own_redemption(cid)
    out = []
    for d in Discount.query.order_by(Discount.valid_until.is_(None),
                                     Discount.valid_until, Discount.id).all():
        if norm_operator(d.operator) != key:
            continue
        if is_expired(d, on) and (own is None or own.discount_id != d.id):
            continue
        left = balance(d, ignoring_charge_id=cid)
        if left <= 1e-9:
            continue
        out.append({'id': d.id, 'kind': d.kind, 'label': d.label or '',
                    'operator': d.operator, 'left': left,
                    'percent': d.percent, 'max_eur': d.max_eur,
                    'points_eur': d.points_eur,
                    'valid_until': d.valid_until.isoformat() if d.valid_until else None,
                    'current': bool(own is not None and own.discount_id == d.id)})
    return out


def preselect(options: list[dict[str, Any]]) -> int | None:
    """Preselect only an unambiguous fit: exactly one discount is open."""
    if len(options) == 1:
        return options[0]['id']
    cur = [o for o in options if o.get('current')]
    return cur[0]['id'] if len(cur) == 1 else None


def _own_redemption(charge_id) -> DiscountEntry | None:
    if not charge_id:
        return None
    return DiscountEntry.query.filter_by(
        charge_id=charge_id, entry_type='redeem').first()


def current_redemption(charge: Charge) -> dict[str, Any] | None:
    """The redemption a charge carries (for the edit dialog), or None."""
    e = _own_redemption(charge.id)
    if e is None:
        return None
    d = db.session.get(Discount, e.discount_id)
    return {'discount_id': e.discount_id, 'eur': e.eur or 0.0,
            'units': -e.delta, 'kind': d.kind if d else None,
            'label': (d.label if d else '') or ''}


# ── booking on a charge ──────────────────────────────────────────────
def release(charge: Charge) -> bool:
    """Give back what ``charge`` redeemed. Returns True if something was
    returned. Credits the charge earned stay (unlinked on deletion only)."""
    n = 0
    if charge.id:
        n = DiscountEntry.query.filter_by(
            charge_id=charge.id, entry_type='redeem').delete()
    had = bool(n) or bool(charge.discount_eur)
    charge.discount_eur = None
    return had


def redeem(charge: Charge, discount_id, points=None) -> dict[str, Any]:
    """Redeem one discount on a charge (explicit choice, never automatic).

    The charge must be saved (``id``) and have its price set. Gives a
    previous redemption of the same charge back first. Returns
    ``{'eur': .., 'units': ..}``. Raises :class:`DiscountError`.
    """
    if not charge.id:
        raise DiscountError('charge_unsaved')
    release(charge)
    charge.calculate_fields()
    d = db.session.get(Discount, _int(discount_id)) if discount_id else None
    if d is None:
        raise DiscountError('unknown')
    if norm_operator(d.operator) != norm_operator(charge.operator):
        raise DiscountError('operator_mismatch')
    on = charge.date or date.today()
    if is_expired(d, on):
        raise DiscountError('expired')
    left = balance(d)
    if left <= 1e-9:
        raise DiscountError('used_up')
    gross = _charge_gross(charge)
    eur, units = worth(d, left, gross, charge.kwh_loaded, charge.eur_per_kwh,
                       points)
    if eur <= 0 or units <= 0:
        raise DiscountError('nothing_to_take_off')
    db.session.add(DiscountEntry(
        uid=new_uid(), discount_id=d.id, entry_type='redeem', date=on,
        delta=-units, eur=eur, charge_id=charge.id,
        note=(d.label or '')[:200] or None))
    charge.gross_cost = gross
    charge.discount_eur = eur
    charge.calculate_fields()
    return {'eur': eur, 'units': units}


def on_charge_deleted(charge: Charge) -> None:
    """A charge goes away: its redemption is given back, credits it earned
    stay on the account (unlinked)."""
    if not charge.id:
        return
    DiscountEntry.query.filter_by(
        charge_id=charge.id, entry_type='redeem').delete()
    DiscountEntry.query.filter_by(charge_id=charge.id).update(
        {'charge_id': None})


def credit(discount_id, amount, on: date | None = None,
           charge: Charge | None = None, note=None,
           entry_type: str = 'credit') -> DiscountEntry:
    """Add to an account (points earned, a top-up) — by hand or for a charge."""
    d = db.session.get(Discount, _int(discount_id)) if discount_id else None
    if d is None:
        raise DiscountError('unknown')
    amt = _num(amount)
    if amt <= 0:
        raise DiscountError('amount_positive')
    e = DiscountEntry(uid=new_uid(), discount_id=d.id, entry_type=entry_type,
                      date=on or date.today(), delta=amt,
                      charge_id=charge.id if charge is not None and charge.id else None,
                      note=(note or '').strip()[:200] or None)
    db.session.add(e)
    return e


def redeem_by_hand(discount_id, amount, on: date | None = None,
                   note=None) -> DiscountEntry:
    """Take from an account without a charge (a points payout elsewhere)."""
    d = db.session.get(Discount, _int(discount_id)) if discount_id else None
    if d is None:
        raise DiscountError('unknown')
    amt = _num(amount)
    if amt <= 0:
        raise DiscountError('amount_positive')
    if amt > balance(d) + 1e-9:
        raise DiscountError('more_than_left')
    e = DiscountEntry(uid=new_uid(), discount_id=d.id, entry_type='adjust',
                      date=on or date.today(), delta=-amt,
                      eur=round(amt * _num(d.points_eur), 2)
                      if d.kind == 'points' else None,
                      note=(note or '').strip()[:200] or None)
    db.session.add(e)
    return e


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ── accounts ─────────────────────────────────────────────────────────
def _clean_float(v, lo=0.0, hi=None):
    if v in (None, ''):
        return None
    try:
        x = float(str(v).replace(',', '.'))
    except ValueError:
        raise DiscountError('bad_number')
    if x < lo or (hi is not None and x > hi):
        raise DiscountError('out_of_range')
    return x


def create(operator, kind, value=None, label=None, note=None, percent=None,
           max_eur=None, points_eur=None, valid_until=None,
           on: date | None = None) -> Discount:
    """New voucher/coupon/account. ``value`` is the opening balance in the
    kind's unit (€, kWh, points; percent coupons: number of uses, default 1)."""
    operator = (operator or '').strip()
    if not operator:
        raise DiscountError('operator_required')
    if len(operator) > 64:
        raise DiscountError('too_long')
    if kind not in KINDS:
        raise DiscountError('bad_kind')
    value_f = _clean_float(value)
    pct = _clean_float(percent, hi=100.0)
    rate = _clean_float(points_eur)
    cap = _clean_float(max_eur)
    if kind == 'percent':
        if not pct:
            raise DiscountError('percent_required')
        value_f = value_f or 1.0
    elif kind == 'points':
        if not rate:
            raise DiscountError('rate_required')
        value_f = value_f or 0.0
    else:
        if not value_f:
            raise DiscountError('value_required')
    d = Discount(uid=new_uid(), operator=operator, kind=kind,
                 label=(label or '').strip()[:120] or None,
                 note=(note or '').strip() or None,
                 percent=pct if kind == 'percent' else None,
                 max_eur=cap if kind == 'percent' else None,
                 points_eur=rate if kind == 'points' else None,
                 valid_until=valid_until)
    db.session.add(d)
    db.session.flush()
    if value_f:
        db.session.add(DiscountEntry(
            uid=new_uid(), discount_id=d.id, entry_type='grant',
            date=on or date.today(), delta=value_f, note=None))
    return d


def delete(d: Discount) -> None:
    """Remove an account and its ledger. Charges that redeemed it keep their
    discount: what they cost is history."""
    DiscountEntry.query.filter_by(discount_id=d.id).delete()
    db.session.delete(d)


def overview(today: date | None = None) -> list[dict[str, Any]]:
    """Every account with balance and state, open ones first."""
    today = today or date.today()
    rows = []
    for d in Discount.query.order_by(Discount.id).all():
        left = balance(d)
        st = status(d, today)
        rows.append({'d': d, 'left': left, 'status': st,
                     'days_left': expiring_in(d, today),
                     'expiring': (st == 'open' and expiring_in(d, today) is not None
                                  and expiring_in(d, today) <= EXPIRY_WARN_DAYS)})
    order = {'open': 0, 'used': 1, 'expired': 2}
    rows.sort(key=lambda r: (order[r['status']],
                             r['d'].valid_until or date.max, r['d'].id))
    return rows


def expiring(today: date | None = None,
             days: int = EXPIRY_WARN_DAYS) -> list[dict[str, Any]]:
    """Open discounts that end within ``days`` — shown on the dashboard.
    No push: it is a line on a page the person opens anyway."""
    return [r for r in overview(today) if r['expiring']
            and (r['days_left'] or 0) <= days]


def ledger(d: Discount) -> list[DiscountEntry]:
    return DiscountEntry.query.filter_by(discount_id=d.id).order_by(
        DiscountEntry.date.desc(), DiscountEntry.id.desc()).all()


# ── savings figures ──────────────────────────────────────────────────
def savings(vehicle_id=None, today: date | None = None) -> dict[str, Any]:
    """What discounts saved: total, this month, this year, per month and per
    provider. Read from the charges themselves (``discount_eur``), so they
    stay right for imported rows and survive a deleted account."""
    today = today or date.today()
    q = Charge.query.filter(Charge.discount_eur.isnot(None),
                            Charge.discount_eur > 0)
    if vehicle_id:
        q = q.filter(Charge.vehicle_id == vehicle_id)
    total = month = year = 0.0
    by_month: dict[str, float] = {}
    by_year: dict[int, float] = {}
    by_op: dict[str, dict[str, Any]] = {}
    n = 0
    for c in q.all():
        if not c.date:
            continue
        v = float(c.discount_eur or 0)
        n += 1
        total += v
        if c.date.year == today.year:
            year += v
            if c.date.month == today.month:
                month += v
        by_month[c.date.strftime('%Y-%m')] = by_month.get(c.date.strftime('%Y-%m'), 0) + v
        by_year[c.date.year] = by_year.get(c.date.year, 0) + v
        key = norm_operator(c.operator) or '-'
        o = by_op.setdefault(key, {'operator': (c.operator or '').strip(),
                                   'eur': 0.0, 'count': 0})
        o['eur'] += v
        o['count'] += 1
    return {
        'count': n,
        'total': round(total, 2),
        'month': round(month, 2),
        'year': round(year, 2),
        'by_month': [{'month': k, 'eur': round(v, 2)}
                     for k, v in sorted(by_month.items())],
        'by_year': [{'year': k, 'eur': round(v, 2)}
                    for k, v in sorted(by_year.items())],
        'by_operator': sorted(
            ({'operator': o['operator'], 'eur': round(o['eur'], 2),
              'count': o['count']} for o in by_op.values()),
            key=lambda o: -o['eur']),
    }


# ── export / import of the accounts (CSV) ────────────────────────────
CSV_COLUMNS = ('record', 'uid', 'discount_uid', 'operator', 'kind', 'label',
               'percent', 'max_eur', 'points_eur', 'valid_until', 'note',
               'entry_type', 'date', 'delta', 'eur', 'charge_id')


def _fmt(v):
    if v is None:
        return ''
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        return ('%.6f' % v).rstrip('0').rstrip('.')
    return str(v)


def export_rows() -> list[list[str]]:
    """Header + one ``discount`` row per account, each followed by its
    ``entry`` rows (oldest first). Dot decimals, ISO dates: this file is for
    moving accounts between installs, not for reading in a spreadsheet."""
    rows = [list(CSV_COLUMNS)]
    for d in Discount.query.order_by(Discount.id).all():
        rows.append([_fmt(x) for x in (
            'discount', d.uid, '', d.operator, d.kind, d.label, d.percent,
            d.max_eur, d.points_eur, d.valid_until, d.note, '', '', '', '', '')])
        for e in DiscountEntry.query.filter_by(discount_id=d.id).order_by(
                DiscountEntry.date, DiscountEntry.id).all():
            rows.append([_fmt(x) for x in (
                'entry', e.uid, d.uid, '', '', '', '', '', '', '', e.note,
                e.entry_type, e.date, e.delta, e.eur, e.charge_id)])
    return rows


def _d(v):
    v = (v or '').strip()
    if not v:
        return None
    try:
        return date.fromisoformat(v[:10])
    except ValueError:
        raise DiscountError('bad_date')


def import_rows(rows: list[list[str]]) -> dict[str, int]:
    """Take accounts and ledger lines over from :func:`export_rows`. Matched
    by ``uid``: what already exists is left alone, only missing accounts and
    lines are added, so importing the same file twice changes nothing.
    Raises :class:`DiscountError` before anything is written when a row is
    unusable; the caller commits."""
    if not rows or [c.strip() for c in rows[0]] != list(CSV_COLUMNS):
        raise DiscountError('bad_file')
    idx = {c: i for i, c in enumerate(CSV_COLUMNS)}

    def g(r, c):
        i = idx[c]
        return r[i].strip() if i < len(r) else ''

    known_d = {d.uid: d for d in Discount.query.all() if d.uid}
    known_e = {e.uid for e in DiscountEntry.query.all() if e.uid}
    n_d = n_e = 0
    pending = []
    for line, r in enumerate(rows[1:], start=2):
        if not any(x.strip() for x in r):
            continue
        rec = g(r, 'record')
        if rec == 'discount':
            uid = g(r, 'uid')
            kind = g(r, 'kind')
            if not uid or kind not in KINDS or not g(r, 'operator'):
                raise DiscountError('bad_row', line=line)
            if uid in known_d:
                continue
            try:
                d = Discount(
                    uid=uid, operator=g(r, 'operator')[:64], kind=kind,
                    label=g(r, 'label')[:120] or None, note=g(r, 'note') or None,
                    percent=_clean_float(g(r, 'percent'), hi=100.0),
                    max_eur=_clean_float(g(r, 'max_eur')),
                    points_eur=_clean_float(g(r, 'points_eur')),
                    valid_until=_d(g(r, 'valid_until')))
            except DiscountError as e:
                raise DiscountError(e.code, line=line)
            db.session.add(d)
            known_d[uid] = d
            n_d += 1
        elif rec == 'entry':
            pending.append((line, r))
        else:
            raise DiscountError('bad_row', line=line)
    db.session.flush()
    for line, r in pending:
        uid, duid = g(r, 'uid'), g(r, 'discount_uid')
        d = known_d.get(duid)
        etype = g(r, 'entry_type')
        if not uid or d is None or etype not in ENTRY_TYPES:
            raise DiscountError('bad_row', line=line)
        if uid in known_e:
            continue
        try:
            delta = _clean_float(g(r, 'delta'), lo=-1e12)
            on = _d(g(r, 'date'))
            eur = _clean_float(g(r, 'eur'), lo=-1e12)
        except DiscountError as e:
            raise DiscountError(e.code, line=line)
        if delta is None or on is None:
            raise DiscountError('bad_row', line=line)
        # Charge IDs are local to the install that wrote the file: linking a
        # redemption to whatever charge happens to have that number here would
        # be a guess, so the line comes over unlinked (it still counts).
        db.session.add(DiscountEntry(
            uid=uid, discount_id=d.id, entry_type=etype, date=on, delta=delta,
            eur=eur, charge_id=None, note=g(r, 'note')[:200] or None))
        known_e.add(uid)
        n_e += 1
    return {'discounts': n_d, 'entries': n_e}
