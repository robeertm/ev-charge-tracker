# -*- coding: utf-8 -*-
"""The price calculator: what a charge costs under a tariff.

One function, :func:`price_charge`, answers "what does this charge cost under
this tariff on that day". Everything that prices a charge from a tariff goes
through it (the open-charge fill in services/operator_tariffs.py, the place
and price of an auto-detected charge in services/charge_kind.py).

Choosing the rule (a row of ``tariff_prices``) for a charge:

* only prices valid on the day of the charge (``valid_from`` … ``valid_to``,
  both days included); an undated price (the old flat provider list, carried
  over) is used only when no dated price matches, and is marked ``flat``;
* scope: ``place:<id>`` of the charging spot wins, then ``operator:<name>`` of
  the station's provider, then ``home`` / ``work`` at home / work, then
  ``own`` when the station belongs to the tariff's network (the station's
  provider is the issuer of the tariff or named in one of its
  ``operator:<name>`` prices), else ``roaming``;
* names are compared by services/operator_match (a register writes "Brand AG
  & Co. KG" where the tariff says "Brand");
* kind: a price for exactly AC or DC wins over one for ``any``; a price for the
  other kind never applies;
* time of day: a price limited to hours applies when the charge began inside
  them and then wins over the all-day price; it never applies to a charge
  whose clock time is not known;
* ties: the later ``valid_from``, then the newer row.

The cost: kWh × ``per_kwh`` + minutes × ``per_min`` + ``per_session`` +
blocking (minutes the car stayed plugged in after charging ended, beyond
``idle_after_min``, × ``idle_per_min``, at most ``idle_cap``). The result:

    {'status': 'priced' | 'open' | 'none' | 'skip',
     'total', 'parts': [{'part', 'qty', 'unit', 'rate', 'amount'}],
     'rule_id', 'tariff_id', 'currency', 'source': 'tariff' | 'flat',
     'per_kwh', 'review_reason', 'notes'}

* ``open``: the rule has a price per minute but the duration of the charge is
  not known (start and end minute are needed), or there is a fixed part but no
  kWh to price the energy — the price stays open and ``review_reason`` says
  why, nobody gets a made-up number;
* ``none``: no tariff, or no rule of it applies;
* ``skip``: the price was typed in or comes from an invoice — never touched.

Currency: the cost is in the tariff's currency (``Tariff.currency``) and is
stored like that on the charge (``Charge.currency``). Nothing is converted;
sums over several currencies are kept apart (:func:`cost_by_currency`).
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime

from models.database import Charge, Tariff, TariffPrice, db
from services import operator_match as _om
from services import tariff_store as _store

logger = logging.getLogger(__name__)

SKIP_SOURCES = ('manual', 'invoice')
REASON_DURATION = 'duration_unknown'
REASON_KWH = 'kwh_unknown'
PRICE_REASONS = ('price_unknown', REASON_DURATION, REASON_KWH)


# ── small helpers ─────────────────────────────────────────────────────
def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _day(v):
    if isinstance(v, datetime):
        return v.date()
    return _store.parse_date(v)


def _scope_name(scope, prefix):
    s = scope or ''
    return s[len(prefix):].strip() if s.startswith(prefix) else None


def charge_currency(c):
    """The currency a charge's cost is in (the app's currency when unset)."""
    code = (getattr(c, 'currency', None) or '').strip().upper()
    return code or _store.default_currency()


def is_locked(c):
    """A price a person typed or an invoice set: never re-priced."""
    return (getattr(c, 'price_source', None) in SKIP_SOURCES
            or bool(getattr(c, 'invoice_mark', None)))


def duration_minutes(c):
    """Minutes from start to end of a charge, from its hours and minutes.

    Both minutes have to be known (a missing minute is only "read as :00",
    that is not good enough for a price per minute). Over midnight counts on.
    None when not known or zero."""
    sh, eh = getattr(c, 'charge_hour', None), getattr(c, 'charge_end_hour', None)
    sm, em = getattr(c, 'charge_start_min', None), getattr(c, 'charge_end_min', None)
    if None in (sh, eh, sm, em):
        return None
    start, end = int(sh) * 60 + int(sm), int(eh) * 60 + int(em)
    if end < start:
        end += 24 * 60
    return (end - start) or None


def idle_minutes(c):
    """Minutes the car still stood at the charging stop after the charge
    ended (departure from the stop minus end of charging). None when unknown:
    start and end minute and a departure are needed."""
    if c is None or getattr(c, 'vehicle_id', None) is None:
        return None
    if getattr(c, 'charge_start_min', None) is None or getattr(c, 'charge_end_min', None) is None:
        return None
    try:
        from services.charge_kind import charge_window, charging_stop
        start, end = charge_window(c)
        if start is None or end is None:
            return None
        stop = charging_stop(c.vehicle_id, start, end)
        dep = getattr(stop, 'departed_at', None) if stop is not None else None
        if dep is None:
            return None
        return max((dep - end).total_seconds() / 60.0, 0.0)
    except Exception as exc:   # a stop lookup never breaks a price
        logger.debug('idle minutes unknown: %s', exc)
        return None


# ── the rule ──────────────────────────────────────────────────────────
def network_of(tariff):
    """Provider names that count as the tariff's own network: the issuer,
    every ``operator:<name>`` scope of its prices and every name of the
    tariff's network list (``Tariff.network``: one per line, comma or
    semicolon separated, or a JSON list)."""
    names = [_store.provider_of(tariff)] if tariff is not None else []
    if tariff is not None:
        for p in TariffPrice.query.filter(TariffPrice.tariff_id == tariff.id,
                                          TariffPrice.scope.like('operator:%')).all():
            n = _scope_name(p.scope, 'operator:')
            if n:
                names.append(n)
        names.extend(network_list(getattr(tariff, 'network', None)))
    out = []
    for n in names:
        if n and not any(_store.same(n, x) for x in out):
            out.append(n)
    return out


def network_list(raw):
    """The names of a stored network list (see :func:`network_of`)."""
    raw = (raw or '').strip()
    if not raw:
        return []
    items = None
    if raw.startswith('['):
        try:
            items = [str(x) for x in json.loads(raw)]
        except (TypeError, ValueError):
            items = None
    if items is None:
        items = raw.replace(';', '\n').replace(',', '\n').splitlines()
    return [n.strip() for n in items if n and n.strip()]


def is_own_network(tariff, operator):
    return bool(operator) and any(_om.same(n, operator) for n in network_of(tariff))


def _scope_score(scope, *, operator, own, label, place_id):
    scope = (scope or 'own').strip()
    pid = _scope_name(scope, 'place:')
    if pid is not None:
        return 50 if place_id is not None and pid == str(place_id) else None
    op = _scope_name(scope, 'operator:')
    if op is not None:
        return 40 if operator and _om.same(op, operator) else None
    if scope in ('home', 'work'):
        return 30 if label == scope else None
    if scope == 'own':
        return 20 if own else None
    if scope == 'roaming':
        return 20 if operator and not own else None
    return None


def _kind_score(price_kind, kind):
    pk = (price_kind or 'any').lower()
    if pk == 'any':
        return 1
    return 2 if kind and pk == kind.lower() else None


def _time_score(p, minute):
    """1 = all day, 2 = limited to hours the charge began in, None = not now."""
    lo, hi = getattr(p, 'time_from', None), getattr(p, 'time_to', None)
    if lo is None or hi is None or lo == hi:
        return 1
    if minute is None:
        return None
    inside = lo <= minute < hi if lo < hi else (minute >= lo or minute < hi)
    return 2 if inside else None


def start_minute(charge, day=None):
    """Minutes after midnight the charge began, None when not known."""
    if charge is not None and getattr(charge, 'charge_hour', None) is not None:
        return int(charge.charge_hour) % 24 * 60 + int(charge.charge_start_min or 0)
    if isinstance(day, datetime):
        return day.hour * 60 + day.minute
    return None


def _valid_on(p, day):
    if p.valid_from is None:
        return False
    return p.valid_from <= day and (p.valid_to is None or p.valid_to >= day)


def select_rule(tariff, day, *, operator=None, kind=None, label=None, place_id=None,
                dated=True, minute=None):
    """(TariffPrice, source) of the rule that applies, else (None, None).
    ``source`` is ``'tariff'`` for a dated price, ``'flat'`` for an undated one.
    ``dated=False``: only undated prices (the switch for dated tariffs is off)."""
    day = _day(day)
    if tariff is None or day is None:
        return None, None
    own = is_own_network(tariff, operator)
    rows = TariffPrice.query.filter(TariffPrice.tariff_id == tariff.id).all()

    def best(cands):
        scored = []
        for p in cands:
            s = _scope_score(p.scope, operator=operator, own=own, label=label,
                             place_id=place_id)
            k = _kind_score(p.kind, kind)
            h = _time_score(p, minute)
            if s is None or k is None or h is None:
                continue
            if not any(_num(v) for v in (p.per_kwh, p.per_min, p.per_session)):
                continue        # a network entry without a price of its own
            scored.append(((s, k, h, p.valid_from or date.min, p.id), p))
        return max(scored, key=lambda x: x[0])[1] if scored else None

    hit = best([p for p in rows if _valid_on(p, day)]) if dated else None
    if hit is not None:
        return hit, 'tariff'
    hit = best([p for p in rows if p.valid_from is None])
    if hit is not None:
        return hit, 'flat'
    return None, None


def tariff_of(c, operator=None):
    """The tariff a charge is priced under: the one stored on it, else the
    tariff issued by the station's provider (the old per-provider view)."""
    tid = getattr(c, 'tariff_id', None) if c is not None else None
    if tid:
        t = db.session.get(Tariff, tid)
        if t is not None:
            return t
    operator = operator or (getattr(c, 'operator', None) if c is not None else None)
    if not operator:
        return None
    rows = Tariff.query.order_by(Tariff.archived.asc(), Tariff.id.asc()).all()
    for t in rows:
        if _store.same(_store.provider_of(t), operator):
            return t
    # the provider's name as a register writes it, then the tariffs that name
    # it as their network; two tariffs that fit equally = nobody knows
    name, _how = _om.best(operator, [_store.provider_of(t) for t in rows])
    if name:
        return next(t for t in rows if _store.provider_of(t) == name)
    fits = [t for t in rows if not t.archived and is_own_network(t, operator)]
    return fits[0] if len(fits) == 1 else None


def provider_name(operator):
    """The spelling the user knows: the provider of the tariff this operator
    belongs to, else the name as it is."""
    t = tariff_of(None, operator)
    if t is not None:
        own = _store.provider_of(t)
        if own and _om.same(own, operator):
            return own
    return operator


# ── the calculation ───────────────────────────────────────────────────
def _empty(status, **kw):
    out = {'status': status, 'total': None, 'parts': [], 'rule_id': None,
           'tariff_id': None, 'currency': None, 'source': None, 'per_kwh': None,
           'review_reason': None, 'notes': []}
    out.update(kw)
    return out


def price_charge(charge, tariff=None, day=None, *, operator=None, kind=None,
                 label=None, place_id=None, kwh=None, duration_min=None,
                 idle_min=None, dated=None):
    """What ``charge`` costs under ``tariff`` on ``day`` (see module doc).

    ``charge`` may be a Charge or None (then everything comes from the
    keywords). Keywords override what the charge says: ``operator`` (station's
    provider), ``kind`` ('AC'/'DC'), ``label`` ('home'/'work'), ``place_id``,
    ``kwh``, ``duration_min`` and ``idle_min`` (minutes still plugged in after
    charging ended; default: from the charging stop's departure, unknown = no
    blocking fee, noted in ``notes``).
    ``dated``: use dated prices (default: the tariff switch in Settings)."""
    if charge is not None and is_locked(charge):
        return _empty('skip')
    g = (lambda a: getattr(charge, a, None)) if charge is not None else (lambda a: None)
    operator = operator if operator is not None else g('operator')
    kind = kind if kind is not None else g('charge_type')
    minute = start_minute(charge, day)
    day = _day(day if day is not None else g('date'))
    kwh = _num(kwh if kwh is not None else g('kwh_loaded'))
    tariff = tariff if tariff is not None else tariff_of(charge, operator)
    if tariff is None or day is None:
        return _empty('none')
    if dated is None:
        from services import operator_tariffs as _tar
        dated = _tar.enabled()
    rule, source = select_rule(tariff, day, operator=operator, kind=kind,
                               label=label, place_id=place_id, dated=dated,
                               minute=minute)
    if rule is None:
        return _empty('none', tariff_id=tariff.id)
    currency = (tariff.currency or '').strip().upper() or _store.default_currency()
    out = _empty('priced', rule_id=rule.id, tariff_id=tariff.id, currency=currency,
                 source=source, per_kwh=_num(rule.per_kwh))
    per_kwh, per_min = _num(rule.per_kwh), _num(rule.per_min)
    per_session = _num(rule.per_session)
    parts = out['parts']
    open_reason = None

    if per_kwh:
        if kwh is not None:
            parts.append({'part': 'energy', 'qty': round(kwh, 3), 'unit': 'kwh',
                          'rate': per_kwh, 'amount': round(kwh * per_kwh, 4)})
        elif per_min or per_session:
            open_reason = REASON_KWH
    if per_min:
        minutes = duration_min if duration_min is not None else duration_minutes(charge)
        if not minutes or minutes <= 0:
            open_reason = REASON_DURATION
        else:
            parts.append({'part': 'time', 'qty': round(float(minutes), 1), 'unit': 'min',
                          'rate': per_min, 'amount': round(minutes * per_min, 4)})
    if per_session:
        parts.append({'part': 'session', 'qty': 1, 'unit': 'session',
                      'rate': per_session, 'amount': round(per_session, 4)})
    idle_rate = _num(rule.idle_per_min)
    if idle_rate:
        if idle_min is None:
            idle_min = idle_minutes(charge)
        if idle_min is None:
            out['notes'].append('idle_unknown')
        else:
            billable = max(float(idle_min) - float(rule.idle_after_min or 0), 0.0)
            amount = billable * idle_rate
            cap = _num(rule.idle_cap)
            if cap is not None and cap >= 0 and amount > cap:
                amount = cap
                out['notes'].append('idle_capped')
            if billable > 0:
                parts.append({'part': 'idle', 'qty': round(billable, 1), 'unit': 'min',
                              'rate': idle_rate, 'amount': round(amount, 4)})

    if open_reason:
        out.update(status='open', review_reason=open_reason, total=None)
        return out
    if per_kwh and kwh is None:
        # energy only, kWh still to come: the price per kWh is known, the sum not
        return out
    out['total'] = round(sum(p['amount'] for p in parts), 2)
    return out


# ── writing onto a charge ─────────────────────────────────────────────
def _part(result, name):
    return sum(p['amount'] for p in result['parts'] if p['part'] == name)


def _strip_reasons(c, add=None):
    reasons = [r for r in (c.review_reason or '').split(',')
               if r and r != 'ok' and r not in PRICE_REASONS]
    if add and add not in reasons:
        reasons.append(add)
    c.review_reason = ','.join(reasons) if reasons else 'ok'


def apply_price(c, result, battery_kwh=None, efficiency=None, *, recalc=True):
    """Write a ``priced`` result onto a charge (price per kWh, session and
    time as start fee, blocking fee, currency, tariff reference + snapshot)
    or mark an ``open`` one. Returns True when the charge was priced."""
    if result['status'] == 'open':
        _strip_reasons(c, result['review_reason'])
        return False
    if result['status'] != 'priced':
        return False
    tariff = db.session.get(Tariff, result['tariff_id'])
    rule = db.session.get(TariffPrice, result['rule_id'])
    c.cost_estimated = False
    c.price_quality = None
    c.price_basis_json = None
    c.eur_per_kwh = result['per_kwh'] if result['per_kwh'] else 0.0
    fixed = _part(result, 'session') + _part(result, 'time')
    if fixed:
        c.start_fee_eur = round(fixed, 2)
    if any(p['part'] == 'idle' for p in result['parts']):
        c.blocking_fee_eur = round(_part(result, 'idle'), 2)
    c.price_source = result['source']
    c.currency = result['currency']
    c.tariff_id = tariff.id if tariff else result['tariff_id']
    c.tariff_price_id = rule.id if rule else None
    snap = _store.snapshot(tariff, rule, per_kwh=c.eur_per_kwh)
    snap['parts'] = result['parts']
    snap['total'] = result['total']
    snap['source'] = result['source']
    c.price_snapshot_json = json.dumps(snap, ensure_ascii=False, sort_keys=True)
    if recalc:
        c.calculate_fields(battery_kwh, efficiency)
    _strip_reasons(c)
    return True


def fill_open_charges(battery_kwh_fn=None, efficiency_fn=None):
    """Price open charges (waiting for review, provider known, no price yet)
    from their tariff of the day. A price somebody typed, confirmed or an
    invoice set is never changed; charges before the first dated price get
    nothing. Idempotent. Returns the number of charges priced (committed)."""
    from services import operator_tariffs as _tar
    if not _tar.enabled():
        return 0
    if Tariff.query.first() is None:
        return 0
    n = 0
    q = Charge.query.filter(Charge.needs_review.is_(True),
                            Charge.operator.isnot(None),
                            db.or_(Charge.eur_per_kwh.is_(None),
                                   Charge.cost_estimated.is_(True)))
    for c in q.all():
        res = price_charge(c)
        # only a dated tariff fills a charge here (the flat price was the
        # suggestion of the moment the charge was found, not a tariff)
        if res['status'] == 'priced' and res['source'] == 'tariff':
            bk = battery_kwh_fn(c.vehicle_id) if battery_kwh_fn else None
            eff = efficiency_fn(c.vehicle_id) if efficiency_fn else None
            if apply_price(c, res, bk, eff):
                n += 1
        elif res['status'] == 'open' and res['source'] == 'tariff':
            before = c.review_reason
            if c.cost_estimated:
                continue            # already asked for; the estimate stays
            apply_price(c, res)
            if c.review_reason != before:
                db.session.flush()
    if n:
        db.session.commit()
        logger.info('tariff pricing: priced %d open charge(s)', n)
    elif db.session.dirty:
        db.session.commit()
    return n


# ── sums ──────────────────────────────────────────────────────────────
def cost_by_currency(charges, attr='total_cost'):
    """{currency: sum} over charges, each in its own currency (no conversion).
    The app's currency is always present (0.0 when nothing is in it)."""
    out = {_store.default_currency(): 0.0}
    for c in charges:
        v = _num(getattr(c, attr, None))
        if v is None:
            continue
        cur = charge_currency(c)
        out[cur] = round(out.get(cur, 0.0) + v, 2)
    return out


def in_home_currency(c):
    """True when the charge's cost is in the app's currency (or unset)."""
    code = (getattr(c, 'currency', None) or '').strip().upper()
    return not code or code == _store.default_currency()
