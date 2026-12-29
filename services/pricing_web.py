# -*- coding: utf-8 -*-
"""The page "Charging & prices" (``/pricing``): one place for where you charge,
at which price, and what a month costs including the base fee.

Tabs (``?tab=``): ``month`` · ``tariffs`` · ``places`` · ``discounts`` ·
``invoices``. The tabs "discounts" and "invoices" embed what used to be the
page ``/discounts`` and the Settings card "Charging invoices" (their routes
stay and lead here). The Settings sections "Charging station providers",
"Price per kWh by period" and "Base fees" are one line with a link to this
page.

The data lives in the tariff tables (services/tariff_store.py): this module
only reads them for the page and changes them through a few form posts:

* tariff: new, edit, archive / restore;
* price: "new price from …" (ends the running price of the same scope and
  kind the day before), edit, delete;
* base fee: "new base fee from …" (ends the running one the day before),
  delete.

Charges that were priced earlier keep their price (their own €/kWh and the
snapshot of the rule); only open charges are priced again after a change.
"""
from __future__ import annotations

import calendar
import logging
import re
from datetime import date, timedelta

from flask import (flash, redirect, render_template, request, url_for)

from models.database import Charge, Tariff, TariffFee, TariffPrice, db

logger = logging.getLogger(__name__)

TABS = ('month', 'tariffs', 'places', 'discounts', 'invoices')
SCOPES = ('own', 'roaming', 'home', 'work')
KINDS = ('any', 'ac', 'dc')
INTERVALS = ('month', 'year')
MAX_NOTE = 120


# ── small helpers ─────────────────────────────────────────────────────
def _num(v):
    try:
        f = float(str(v).replace(',', '.').strip())
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float('inf') else None


def _pos(v, hi=100000.0):
    """A positive number or None (blank, zero, negative and absurd → None)."""
    f = _num(v)
    return f if f is not None and 0 < f <= hi else None


def _date(v):
    s = str(v or '').strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def money_in(value, code, nd=2):
    """An amount in the currency of its tariff: the app's currency as the
    usual money text, any other one with its sign."""
    from services import units, tariff_store
    code = (code or '').strip().upper() or tariff_store.default_currency()
    if code == tariff_store.default_currency():
        return units.money(value, nd)
    sym = units.CURRENCIES.get(code, code)
    return units.num(value, nd) + '\u00a0' + sym


def rate(value, code):
    """A price rate with as many decimals as it needs (2 to 4): 0,37 · 0,379."""
    v = _num(value)
    if v is None:
        return '\u2013'
    nd = 4
    for n in (2, 3, 4):
        if abs(round(v, n) - v) < 1e-9:
            nd = n
            break
    return money_in(v, code, nd)


def parse_month(raw, today=None):
    """(year, month) of ``YYYY-MM``, the current month when unusable."""
    today = today or date.today()
    try:
        y, m = str(raw or '').split('-')[:2]
        y, m = int(y), int(m)
        if 2000 <= y <= 2100 and 1 <= m <= 12:
            return y, m
    except (TypeError, ValueError):
        pass
    return today.year, today.month


def _month_bounds(y, m):
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def _shift(y, m, delta):
    n = y * 12 + (m - 1) + delta
    return n // 12, n % 12 + 1


# ── tariff list ───────────────────────────────────────────────────────
def _status(valid_from, valid_to, today):
    if valid_from is not None and valid_from > today:
        return 'upcoming'
    if valid_to is not None and valid_to < today:
        return 'ended'
    return 'running'


def tariff_cards(today=None):
    """[{tariff, prices:[{row, status}], fees:[{row, status, month_eur}],
    running_fee}] — running tariffs first, archived ones last. Prices newest
    first, dated before undated."""
    from services import operator_fees, tariff_store as store
    store.ensure()
    operator_fees.migrate()          # idempotent; carries an old flat fee over for review
    today = today or date.today()
    out = []
    for t in Tariff.query.order_by(Tariff.archived.asc(), Tariff.id.asc()).all():
        prices = (TariffPrice.query.filter_by(tariff_id=t.id).all())
        prices.sort(key=lambda p: (p.valid_from is not None,
                                   p.valid_from or date.min, p.id), reverse=True)
        fees = (TariffFee.query.filter_by(tariff_id=t.id)
                .order_by(TariffFee.valid_from.desc(), TariffFee.id.desc()).all())
        cards_fees = []
        running = None
        for f in fees:
            st = _status(f.valid_from, f.valid_to, today)
            eur_m = f.amount / 12.0 if f.interval == 'year' else f.amount
            cards_fees.append({'row': f, 'status': st, 'month_eur': eur_m})
            if st == 'running' and not f.check and running is None:
                running = cards_fees[-1]
        out.append({
            'tariff': t,
            'prices': [{'row': p, 'status': _status(p.valid_from, p.valid_to, today)}
                       for p in prices],
            'fees': cards_fees,
            'running_fee': running,
        })
    return out


# ── mutations (tariffs) ───────────────────────────────────────────────
def _tariff_fields(f):
    """(values, error key) from a tariff form."""
    from services import units, tariff_store
    name = (f.get('name') or '').strip()[:120]
    if not name:
        return None, 'pr.err_name'
    issuer = (f.get('issuer') or '').strip()[:64]
    cur = (f.get('currency') or '').strip().upper()
    if cur not in units.CURRENCIES:
        cur = tariff_store.default_currency()
    return {'name': name, 'issuer': issuer or None, 'currency': cur,
            'tax_note': (f.get('tax_note') or '').strip()[:200] or None}, None


def create_tariff(form):
    vals, err = _tariff_fields(form)
    if err:
        return None, err
    t = Tariff(archived=False, **vals)
    db.session.add(t)
    db.session.commit()
    return t, None


def edit_tariff(tid, form):
    t = db.session.get(Tariff, tid)
    if t is None:
        return None, 'pr.err_missing'
    vals, err = _tariff_fields(form)
    if err:
        return None, err
    for k, v in vals.items():
        setattr(t, k, v)
    db.session.commit()
    return t, None


def toggle_archive(tid):
    t = db.session.get(Tariff, tid)
    if t is None:
        return None
    t.archived = not bool(t.archived)
    db.session.commit()
    return t


def _clock(text):
    """'22:00' -> minutes after midnight; None for anything else."""
    m = re.fullmatch(r'(\d{1,2}):(\d{2})(?::\d{2})?', str(text or '').strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def clock_text(minutes):
    return '' if minutes is None else '%02d:%02d' % divmod(int(minutes), 60)


# ── mutations (prices) ────────────────────────────────────────────────
def _price_fields(f):
    """(values, error key) from a price form."""
    vf = _date(f.get('valid_from'))
    if vf is None:
        return None, 'pr.err_date'
    vt = _date(f.get('valid_to'))
    if vt is not None and vt < vf:
        return None, 'pr.err_range'
    scope = (f.get('scope') or 'own').strip()
    if scope not in SCOPES:
        scope = 'own'
    kind = (f.get('kind') or 'any').strip().lower()
    if kind not in KINDS:
        kind = 'any'
    vals = {
        'scope': scope, 'kind': kind,
        'per_kwh': _pos(f.get('per_kwh'), 1000),
        'per_min': _pos(f.get('per_min'), 1000),
        'per_session': _pos(f.get('per_session'), 10000),
        'idle_per_min': _pos(f.get('idle_per_min'), 1000),
        'idle_after_min': None, 'idle_cap': _pos(f.get('idle_cap'), 10000),
        'valid_from': vf, 'valid_to': vt,
        'time_from': _clock(f.get('time_from')), 'time_to': _clock(f.get('time_to')),
        'note': (f.get('note') or '').strip()[:MAX_NOTE] or None,
    }
    try:
        n = int(str(f.get('idle_after_min') or '').strip())
        vals['idle_after_min'] = n if 0 <= n <= 1440 else None
    except ValueError:
        pass
    if not (vals['per_kwh'] or vals['per_min'] or vals['per_session']):
        return None, 'pr.err_amount'
    if vals['time_from'] is None or vals['time_to'] is None \
            or vals['time_from'] == vals['time_to']:
        vals['time_from'] = vals['time_to'] = None
    if vals['idle_per_min'] is None:
        vals['idle_after_min'] = None
        vals['idle_cap'] = None
    return vals, None


def _same_rule(tid, scope, kind, exclude_id=None, hours=(None, None)):
    q = TariffPrice.query.filter(TariffPrice.tariff_id == tid,
                                 TariffPrice.scope == scope,
                                 TariffPrice.kind == kind,
                                 TariffPrice.time_from.is_(hours[0]) if hours[0] is None
                                 else TariffPrice.time_from == hours[0],
                                 TariffPrice.time_to.is_(hours[1]) if hours[1] is None
                                 else TariffPrice.time_to == hours[1],
                                 TariffPrice.valid_from.isnot(None))
    if exclude_id is not None:
        q = q.filter(TariffPrice.id != exclude_id)
    return q.order_by(TariffPrice.valid_from.asc()).all()


def add_price(tid, form):
    """"New price from …": the running price of the same scope and kind ends
    the day before; a later one of the same kind bounds the new one."""
    t = db.session.get(Tariff, tid)
    if t is None:
        return None, 'pr.err_missing'
    vals, err = _price_fields(form)
    if err:
        return None, err
    vf = vals['valid_from']
    same = _same_rule(tid, vals['scope'], vals['kind'],
                      hours=(vals['time_from'], vals['time_to']))
    if any(p.valid_from == vf for p in same):
        return None, 'pr.err_same_day'
    for p in same:
        if p.valid_from < vf and (p.valid_to is None or p.valid_to >= vf):
            p.valid_to = vf - timedelta(days=1)
    later = [p.valid_from for p in same if p.valid_from > vf]
    if later:
        bound = min(later) - timedelta(days=1)
        if vals['valid_to'] is None or vals['valid_to'] > bound:
            vals['valid_to'] = bound
    # a flat price from the old list only stands in when no dated price applies
    row = TariffPrice(tariff_id=tid, **vals)
    db.session.add(row)
    db.session.commit()
    return row, None


def edit_price(pid, form):
    row = db.session.get(TariffPrice, pid)
    if row is None:
        return None, 'pr.err_missing'
    vals, err = _price_fields(form)
    if err:
        return None, err
    lo = vals['valid_from']
    hi = vals['valid_to'] or date.max
    for p in _same_rule(row.tariff_id, vals['scope'], vals['kind'], exclude_id=row.id,
                        hours=(vals['time_from'], vals['time_to'])):
        if lo <= (p.valid_to or date.max) and p.valid_from <= hi:
            return None, 'pr.err_overlap'
    for k, v in vals.items():
        setattr(row, k, v)
    # the flat-list marker no longer applies once it has a date
    db.session.commit()
    return row, None


def delete_price(pid):
    row = db.session.get(TariffPrice, pid)
    if row is None:
        return False
    db.session.delete(row)
    db.session.commit()
    return True


# ── mutations (base fees) ─────────────────────────────────────────────
def add_fee(tid, form):
    """"New base fee from …": a running fee ends the day before."""
    t = db.session.get(Tariff, tid)
    if t is None:
        return None, 'pr.err_missing'
    amount = _pos(form.get('amount'), 100000)
    if amount is None:
        return None, 'pr.err_amount'
    vf = _date(form.get('valid_from'))
    if vf is None:
        return None, 'pr.err_date'
    interval = (form.get('interval') or 'month').strip()
    if interval not in INTERVALS:
        interval = 'month'
    rows = TariffFee.query.filter_by(tariff_id=tid).all()
    if any(r.valid_from == vf for r in rows):
        return None, 'pr.err_same_day'
    later = [r.valid_from for r in rows if r.valid_from > vf]
    for r in rows:
        if r.valid_from < vf and (r.valid_to is None or r.valid_to >= vf):
            r.valid_to = vf - timedelta(days=1)
    row = TariffFee(tariff_id=tid, amount=amount, interval=interval, valid_from=vf,
                    valid_to=(min(later) - timedelta(days=1)) if later else None,
                    note=(form.get('note') or '').strip()[:MAX_NOTE] or None,
                    check=False)
    db.session.add(row)
    db.session.commit()
    return row, None


def delete_fee(fid):
    row = db.session.get(TariffFee, fid)
    if row is None:
        return False
    db.session.delete(row)
    db.session.commit()
    return True


# ── tab "month" ───────────────────────────────────────────────────────
def _price_on(tariff_id, scope, day):
    """The €/kWh of the dated price of ``scope`` valid on ``day`` (latest
    start wins), or None."""
    best = None
    for p in TariffPrice.query.filter(TariffPrice.tariff_id == tariff_id,
                                      TariffPrice.scope == scope,
                                      TariffPrice.time_from.is_(None),
                                      TariffPrice.valid_from.isnot(None),
                                      TariffPrice.valid_from <= day,
                                      TariffPrice.per_kwh.isnot(None)).all():
        if p.valid_to is not None and p.valid_to < day:
            continue
        if best is None or p.valid_from > best.valid_from:
            best = p
    return best.per_kwh if best else None


def worth_it(tariff, fee_month_eur, day):
    """"Is the base fee worth it?": fee ÷ (roaming price − own price) = the
    kWh per month from which the fee pays off. Only when both prices exist
    and roaming is dearer; else None."""
    own = _price_on(tariff.id, 'own', day)
    roam = _price_on(tariff.id, 'roaming', day)
    if own is None or roam is None or roam <= own or not fee_month_eur:
        return None
    return {'own': own, 'roaming': roam, 'kwh': fee_month_eur / (roam - own)}


def month_overview(y, m, vehicle_id=None, today=None):
    """Everything the tab "month" shows for one calendar month (up to today
    for the running one)."""
    from services import operator_fees as fees
    from services import tariff_pricing, tariff_store
    today = today or date.today()
    first, last = _month_bounds(y, m)
    upto = min(last, today)
    q = Charge.query.filter(Charge.date >= first, Charge.date <= last)
    if isinstance(vehicle_id, int):
        q = q.filter(Charge.vehicle_id == vehicle_id)
    charges = q.all()
    home = [c for c in charges if tariff_pricing.in_home_currency(c)]
    other = {k: v for k, v in tariff_pricing.cost_by_currency(
        [c for c in charges if not tariff_pricing.in_home_currency(c)]).items()
        if k != tariff_store.default_currency() and v}
    kwh = sum(c.kwh_loaded or 0 for c in home)
    cost = round(sum(c.total_cost or 0 for c in home), 2)
    from services import price_estimate
    estimated = price_estimate.estimated_sum(home)
    priced_kwh = price_estimate.priced_kwh(c for c in home if c.total_cost is not None)
    discount = round(sum(c.discount_eur or 0 for c in home), 2)

    fee_rows = fees.rows(first, upto, vehicle_id if isinstance(vehicle_id, int) else None,
                         today) if upto >= first else []
    fee_by_prov = {}
    for prov, _y, _m, eur in fee_rows:
        fee_by_prov[prov] = round(fee_by_prov.get(prov, 0.0) + eur, 2)
    fee_total = round(sum(fee_by_prov.values()), 2)
    # days of the month each provider's fee counted
    dim = calendar.monthrange(y, m)[1]
    fee_days = {}
    for prov, periods in fees.load().items():
        n = 0
        for p in periods:
            if p['check']:
                continue
            a = date.fromisoformat(p['ab'])
            b = date.fromisoformat(p['bis']) if p['bis'] else upto
            lo, hi = max(first, a), min(upto, b)
            if hi >= lo:
                n += (hi - lo).days + 1
        if n:
            fee_days[prov] = min(n, dim)

    tariffs = {t.id: t for t in Tariff.query.all()}
    groups = {}

    def group(key, label, tariff=None):
        g = groups.setdefault(key, {'label': label, 'tariff': tariff, 'kwh': 0.0,
                                    'cost': 0.0, 'fee': 0.0, 'n': 0, 'priced': 0.0})
        return g

    for c in home:
        tr = tariffs.get(c.tariff_id) if c.tariff_id else None
        if tr is None and c.operator:
            tr = next((x for x in tariffs.values()
                       if tariff_store.same(tariff_store.provider_of(x), c.operator)), None)
        if tr is not None:
            g = group(('t', tr.id), tr.name, tr)
        else:
            label = (c.operator or '').strip()
            g = group(('o', label.casefold()), label)   # '' = no tariff, named in the page
        g['kwh'] += c.kwh_loaded or 0
        g['cost'] += c.total_cost or 0
        if c.total_cost is not None:
            g['priced'] += price_estimate.priced_kwh([c])
        g['n'] += 1
    for prov, eur in fee_by_prov.items():
        tr = next((x for x in tariffs.values()
                   if tariff_store.same(tariff_store.provider_of(x), prov)), None)
        g = group(('t', tr.id) if tr else ('o', prov.casefold()),
                  tr.name if tr else prov, tr)
        g['fee'] += eur
        g['prov'] = prov
    rows = []
    for g in groups.values():
        total = g['cost'] + g['fee']
        g['eff'] = (total / g['priced']) if g['priced'] else None
        g['cost'] = round(g['cost'], 2)
        g['fee'] = round(g['fee'], 2)
        g['kwh'] = round(g['kwh'], 1)
        rows.append(g)
    rows.sort(key=lambda g: (-(g['cost'] + g['fee']), g['label']))

    worth = []
    for g in rows:
        tr = g['tariff']
        prov = g.get('prov')
        if tr is None or not g['fee'] or not prov:
            continue
        # the fee of a whole month, not the part counted so far
        month_eur = 0.0
        for p in fees.load().get(prov, []):
            if p['check']:
                continue
            a = date.fromisoformat(p['ab'])
            b = date.fromisoformat(p['bis']) if p['bis'] else date.max
            if a <= upto and b >= first:
                month_eur = p['eur']
        w = worth_it(tr, month_eur, upto)
        if w:
            w.update(tariff=tr, fee=month_eur, label=g['label'], used=g['kwh'])
            worth.append(w)

    total = round(cost + fee_total, 2)
    return {
        'estimated': estimated,
        'year': y, 'month': m, 'first': first, 'last': last, 'upto': upto,
        'partial': upto < last, 'n': len(home), 'kwh': round(kwh, 1),
        'cost': cost, 'fee_total': fee_total, 'discount': discount, 'total': total,
        'eff': (total / priced_kwh) if priced_kwh else None,
        'fee_lines': [{'provider': p, 'eur': e, 'days': fee_days.get(p), 'dim': dim}
                      for p, e in sorted(fee_by_prov.items())],
        'rows': rows, 'worth': worth, 'other': other,
        'prev': _shift(y, m, -1), 'next': _shift(y, m, 1),
        'has_next': (y, m) < (today.year, today.month),
    }


def month_choices(vehicle_id=None, today=None):
    """['YYYY-MM', …] newest first, from the first charge to this month."""
    from sqlalchemy import func
    today = today or date.today()
    q = db.session.query(func.min(Charge.date))
    if isinstance(vehicle_id, int):
        q = q.filter(Charge.vehicle_id == vehicle_id)
    first = q.scalar()
    if first is None:
        return ['%04d-%02d' % (today.year, today.month)]
    out, (y, m) = [], (first.year, first.month)
    while (y, m) <= (today.year, today.month):
        out.append('%04d-%02d' % (y, m))
        y, m = _shift(y, m, 1)
    return out[::-1][:120]


# ── tab "places" ──────────────────────────────────────────────────────
def places_overview(vehicle_id=None, limit=200):
    """[{place, operator, source, confidence, n}] from the charges: where you
    charge, which provider is named there and where that came from."""
    q = Charge.query
    if isinstance(vehicle_id, int):
        q = q.filter(Charge.vehicle_id == vehicle_id)
    groups = {}
    for c in q.order_by(Charge.date.desc(), Charge.id.desc()).all():
        place = (c.location_name or '').strip()
        op = (c.operator or '').strip()
        if not place and not op:
            continue
        key = (place.casefold(), op.casefold())
        g = groups.get(key)
        if g is None:
            g = groups[key] = {'place': place, 'operator': op,
                               'source': c.operator_source or '',
                               'confidence': c.operator_confidence or '', 'n': 0,
                               'last': c.date}
        g['n'] += 1
    rows = sorted(groups.values(), key=lambda g: (-g['n'], g['place'].casefold()))
    return rows[:limit]


def estimates_ctx(battery_kwh_fn=None, efficiency_fn=None) -> dict:
    """The estimated prices, the named places and what is assumed here."""
    from services import charge_places, charge_prices, price_estimate, tariff_store
    known = charge_places.places()
    for p in known:
        p['open'], p['charge_id'] = 0, None
    for c in Charge.query.filter(Charge.cost_estimated.is_(True),
                                 Charge.location_lat.isnot(None)).order_by(Charge.date.asc()):
        p = charge_places.place_at(c.location_lat, c.location_lon, known=known)
        if p is not None and not (c.charge_type == 'DC' and p['kind'] != 'favorite') \
                and c.charge_type != 'PV':
            p['open'] += 1
            p['charge_id'] = c.id
    cc = price_estimate.Book().country()
    cur = tariff_store.default_currency()
    usual = [(use, charge_prices.usual_in(cur, cc, use, date.today())[0])
             for use in charge_prices.USES]
    est_mode = price_estimate.mode()
    waiting = price_estimate.preview(battery_kwh_fn, efficiency_fn) if est_mode == 'wait' else None
    return {'est': price_estimate.summary(waiting), 'est_mode': est_mode,
            'est_undo': price_estimate.last_step(), 'est_places': known,
            'est_suggest': charge_places.suggestions(), 'est_usual': usual,
            'est_country': price_estimate.country_name(cc)}


# ── registration ──────────────────────────────────────────────────────
def register(app, *, active_vehicle_id, t, invoice_ctx, discounts_ctx,
             operators_ctx, fill_fn, battery_kwh_fn=None, efficiency_fn=None):
    """``invoice_ctx()`` / ``discounts_ctx()`` / ``operators_ctx()`` return the
    template variables of the embedded tabs, ``fill_fn()`` prices open
    charges again and returns how many it changed."""
    from services import units, tariff_store

    def _vid():
        v = active_vehicle_id()
        return v if isinstance(v, int) else None

    def _back(tab, anchor=''):
        return redirect(url_for('pricing_page', tab=tab) + anchor)

    def _flash_err(key):
        flash(t(key), 'danger')

    def _after_price_change():
        try:
            n = fill_fn()
        except Exception:      # noqa: BLE001 - the change itself is saved
            db.session.rollback()
            logger.warning('open charges could not be priced again', exc_info=True)
            n = 0
        flash(t('pr.saved') + (' ' + t('tar.filled', n=n) if n else ''), 'success')

    @app.route('/pricing')
    def pricing_page():
        tab = request.args.get('tab', 'month')
        if tab not in TABS:
            tab = 'month'
        today = date.today()
        ctx = {'tab': tab, 'tabs': TABS, 'today': today,
               'today_iso': today.isoformat(),
               'currencies': sorted(units.CURRENCIES),
               'default_currency': tariff_store.default_currency(),
               'money_in': money_in, 'rate': rate, 'clock_text': clock_text}
        if tab == 'month':
            y, m = parse_month(request.args.get('m'), today)
            ctx['mo'] = month_overview(y, m, _vid(), today)
            ctx['month_options'] = month_choices(_vid(), today)
            ctx['month_key'] = '%04d-%02d' % (y, m)
        elif tab == 'tariffs':
            from services import operator_tariffs
            ctx['cards'] = tariff_cards(today)
            ctx['tariff_auto'] = operator_tariffs.enabled()
            ctx['scopes'] = SCOPES
        elif tab == 'places':
            ctx['places'] = places_overview(_vid())
            ctx.update(estimates_ctx(battery_kwh_fn, efficiency_fn))
            ctx.update(operators_ctx())
        elif tab == 'discounts':
            ctx.update(discounts_ctx())
        elif tab == 'invoices':
            ctx['invoice_import'] = invoice_ctx()
        return render_template('pricing.html', **ctx)

    # ── tariff ────────────────────────────────────────────────────────
    @app.route('/pricing/tariff/new', methods=['POST'])
    def pricing_tariff_new():
        tr, err = create_tariff(request.form)
        if err:
            _flash_err(err)
        else:
            flash(t('pr.saved'), 'success')
        return _back('tariffs', '#t%s' % tr.id if tr else '')

    @app.route('/pricing/tariff/<int:tid>/edit', methods=['POST'])
    def pricing_tariff_edit(tid):
        _tr, err = edit_tariff(tid, request.form)
        if err:
            _flash_err(err)
        else:
            flash(t('pr.saved'), 'success')
        return _back('tariffs', '#t%d' % tid)

    @app.route('/pricing/tariff/<int:tid>/archive', methods=['POST'])
    def pricing_tariff_archive(tid):
        tr = toggle_archive(tid)
        if tr is None:
            _flash_err('pr.err_missing')
        else:
            flash(t('pr.archived' if tr.archived else 'pr.restored'), 'success')
        return _back('tariffs', '#t%d' % tid)

    # ── price ─────────────────────────────────────────────────────────
    @app.route('/pricing/tariff/<int:tid>/price/new', methods=['POST'])
    def pricing_price_new(tid):
        _row, err = add_price(tid, request.form)
        if err:
            _flash_err(err)
        else:
            _after_price_change()
        return _back('tariffs', '#t%d' % tid)

    @app.route('/pricing/price/<int:pid>/edit', methods=['POST'])
    def pricing_price_edit(pid):
        row = db.session.get(TariffPrice, pid)
        tid = row.tariff_id if row else 0
        _row, err = edit_price(pid, request.form)
        if err:
            _flash_err(err)
        else:
            _after_price_change()
        return _back('tariffs', '#t%d' % tid)

    @app.route('/pricing/price/<int:pid>/delete', methods=['POST'])
    def pricing_price_delete(pid):
        row = db.session.get(TariffPrice, pid)
        tid = row.tariff_id if row else 0
        if delete_price(pid):
            flash(t('pr.saved'), 'success')
        else:
            _flash_err('pr.err_missing')
        return _back('tariffs', '#t%d' % tid)

    # ── base fee ──────────────────────────────────────────────────────
    @app.route('/pricing/tariff/<int:tid>/fee/new', methods=['POST'])
    def pricing_fee_new(tid):
        _row, err = add_fee(tid, request.form)
        if err:
            _flash_err(err)
        else:
            flash(t('pr.saved'), 'success')
        return _back('tariffs', '#t%d' % tid)

    @app.route('/pricing/fee/<int:fid>/delete', methods=['POST'])
    def pricing_fee_delete(fid):
        row = db.session.get(TariffFee, fid)
        tid = row.tariff_id if row else 0
        if delete_fee(fid):
            flash(t('pr.saved'), 'success')
        else:
            _flash_err('pr.err_missing')
        return _back('tariffs', '#t%d' % tid)
