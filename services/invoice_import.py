# -*- coding: utf-8 -*-
"""Charging invoices in: match the billed sessions against the charges.

``POST /api/import/charging-invoice`` (see ``services/invoice_import_web.py``)
hands the JSON body to :func:`run`. The contract is
``docs/charging-invoice.schema.json`` (version 1) and
``docs/charging-invoice-import.md``; :func:`validate` is the same schema
written out, so a sender gets every broken field at once with its path.

The rules, in one place:

* An invoice is identified by provider (normalised) + hash of its number.
  Seen before → nothing is written, the answer says ``duplicate``.
* A session is identified by provider + start + end + kWh. Seen before (on
  any invoice) → ``duplicate`` for that line.
* A line whose time fits exactly one charge that also fits the energy (and
  has a clock time) → ``changed``: that charge takes price, fees and billed
  kWh, marked "price from invoice".
* No charge in the time window → ``accepted``: a new charge "from invoice".
* Anything in between → ``unmatched``, kept for the user to settle in the
  settings (assign to a candidate, create, discard). Never guessed.
* A charge that already took a price from an invoice is never matched again.
* ``dry_run`` runs the very same plan and writes nothing.
* Lines left in ``unmatched`` settle themselves where the answer is clear
  (:func:`auto_settle`, "self-healing instead of push"): exactly one free
  charge of the same day whose energy fits (±3 % or ±0.5 kWh) and whose
  operator is the provider or empty takes the invoice price. One day off only
  counts when no same-day charge fits and the price is the same. Everything
  else stays for the user, each line with its reason.

Only the hash of the token is stored (``AppConfig``), like the read-only and
the energy-report token.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import logging
import re
import secrets
import uuid
from datetime import date, datetime, timedelta

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
TOKEN_HASH_KEY = 'invoice_import_token_sha256'
TOKEN_CREATED_KEY = 'invoice_import_token_created_at'
MAX_BYTES = 1_000_000
MAX_ITEMS = 500

DEFAULT_TOLERANCE = {'minutes': 45, 'kwh_percent': 20.0, 'kwh_min': 1.5}
#: average power above which a session without a stated type counts as DC
#: (22 kW AC + 10 %, the same line services/charge_kind.py draws)
DC_AVG_KW = 24.2

STATUSES = ('accepted', 'changed', 'duplicate', 'unmatched')
REASONS = ('several_candidates', 'energy_differs', 'day_only',
           'already_invoiced', 'vehicle_unknown', 'next_day_price',
           'no_charge', 'operator_differs', 'shared_charge', 'undone')
#: what counts as "the energy fits" for the self-settling (tighter than the
#: tolerance of the import itself, which has the invoice's clock time to go by)
AUTO_TOLERANCE = {'kwh_percent': 3.0, 'kwh_min': 0.5}
#: invoices closer together than this belong to one "run" on the card
RUN_GAP = timedelta(minutes=15)
PAGE_SIZE = 20


class InvoiceError(Exception):
    """A request that cannot be processed: ``code`` (the API error), HTTP
    ``status`` and optional ``details``."""

    def __init__(self, code, status=400, details=None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.details = details or []


# ── token ─────────────────────────────────────────────────────────────
def _hash(token: str) -> str:
    return hashlib.sha256((token or '').encode('utf-8')).hexdigest()


def token_state() -> dict:
    from models.database import AppConfig
    h = (AppConfig.get(TOKEN_HASH_KEY, '') or '').strip()
    return {'on': bool(h), 'created_at': AppConfig.get(TOKEN_CREATED_KEY, '') or ''}


def new_token() -> tuple[str, str]:
    """Create (or replace) the token. Returns (token, created_at); the token
    is never stored, only its SHA-256."""
    from models.database import AppConfig
    token = secrets.token_urlsafe(32)
    created = datetime.now().isoformat(timespec='seconds')
    AppConfig.set(TOKEN_HASH_KEY, _hash(token))
    AppConfig.set(TOKEN_CREATED_KEY, created)
    return token, created


def delete_token() -> None:
    from models.database import AppConfig, db
    for key in (TOKEN_HASH_KEY, TOKEN_CREATED_KEY):
        row = db.session.get(AppConfig, key)
        if row is not None:
            db.session.delete(row)
    db.session.commit()


def stored_hash() -> str:
    from models.database import AppConfig
    return (AppConfig.get(TOKEN_HASH_KEY, '') or '').strip()


# ── validation (the schema, written out) ──────────────────────────────
_HEX64 = re.compile(r'^[0-9a-f]{64}$')
_CUR = re.compile(r'^[A-Z]{3}$')
_TOP = {'schema_version', 'provider', 'dry_run', 'vehicle_id', 'invoice',
        'items', 'base_fee', 'tolerance'}
_INVOICE = {'number_sha256', 'date', 'period', 'currency', 'total'}
_ITEM = {'ref', 'start', 'end', 'kwh', 'price', 'unit_price', 'session_fee',
         'blocking_fee', 'charge_type', 'location', 'evse_id'}
_TOL = {'minutes', 'kwh_percent', 'kwh_min'}


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v \
        and v not in (float('inf'), float('-inf'))


def parse_day(v):
    if not isinstance(v, str) or len(v) != 10:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        return None


def parse_time(v):
    """ISO 8601 date-time → naive local datetime (an offset is converted to
    the tracker's local time, never just dropped). None when not a date-time."""
    if not isinstance(v, str) or len(v) < 16 or v[10] not in 'Tt ':
        return None
    s = v.strip()
    if s[-1] in 'zZ':
        s = s[:-1] + '+00:00'
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt.replace(microsecond=0)


def validate(doc) -> list[dict]:
    """Every deviation from the schema as ``{"path", "error"}``; [] = valid.
    ``schema_version`` is checked by :func:`run` before (own error code)."""
    out = []

    def bad(path, error):
        out.append({'path': path, 'error': error})

    def unknown(obj, allowed, prefix):
        for k in obj:
            if k not in allowed:
                bad(prefix + k, 'unknown_field')

    def text(obj, key, path, maxlen, required=False, minlen=0):
        if key not in obj:
            if required:
                bad(path, 'required')
            return
        v = obj[key]
        if not isinstance(v, str):
            bad(path, 'type')
        elif len(v.strip()) < minlen:
            bad(path, 'required')
        elif len(v) > maxlen:
            bad(path, 'too_long')

    def num(obj, key, path, lo=None, hi=None, lo_excl=False, required=False,
            integer=False):
        if key not in obj:
            if required:
                bad(path, 'required')
            return
        v = obj[key]
        if integer:
            if not isinstance(v, int) or isinstance(v, bool):
                bad(path, 'type')
                return
        elif not _is_num(v):
            bad(path, 'type')
            return
        if lo is not None and (v <= lo if lo_excl else v < lo):
            bad(path, 'range')
        elif hi is not None and v > hi:
            bad(path, 'range')

    def day(obj, key, path, required=False):
        if key not in obj:
            if required:
                bad(path, 'required')
            return
        if not isinstance(obj[key], str):
            bad(path, 'type')
        elif parse_day(obj[key]) is None:
            bad(path, 'format')

    if not isinstance(doc, dict):
        return [{'path': '', 'error': 'type'}]
    unknown(doc, _TOP, '')
    text(doc, 'provider', 'provider', 64, required=True, minlen=1)
    if 'dry_run' in doc and not isinstance(doc['dry_run'], bool):
        bad('dry_run', 'type')
    num(doc, 'vehicle_id', 'vehicle_id', lo=1, integer=True)

    inv = doc.get('invoice')
    if 'invoice' not in doc:
        bad('invoice', 'required')
    elif not isinstance(inv, dict):
        bad('invoice', 'type')
    else:
        unknown(inv, _INVOICE, 'invoice.')
        if 'number_sha256' not in inv:
            bad('invoice.number_sha256', 'required')
        elif not isinstance(inv['number_sha256'], str):
            bad('invoice.number_sha256', 'type')
        elif not _HEX64.match(inv['number_sha256']):
            bad('invoice.number_sha256', 'format')
        day(inv, 'date', 'invoice.date')
        per = inv.get('period')
        if 'period' not in inv:
            bad('invoice.period', 'required')
        elif not isinstance(per, dict):
            bad('invoice.period', 'type')
        else:
            unknown(per, {'from', 'to'}, 'invoice.period.')
            day(per, 'from', 'invoice.period.from', required=True)
            day(per, 'to', 'invoice.period.to', required=True)
            f, t = parse_day(per.get('from')), parse_day(per.get('to'))
            if f and t and t < f:
                bad('invoice.period.to', 'range')
        if 'currency' in inv:
            if not isinstance(inv['currency'], str):
                bad('invoice.currency', 'type')
            elif not _CUR.match(inv['currency']):
                bad('invoice.currency', 'format')
        num(inv, 'total', 'invoice.total', lo=0)

    items = doc.get('items')
    if 'items' not in doc:
        bad('items', 'required')
    elif not isinstance(items, list):
        bad('items', 'type')
    elif len(items) > MAX_ITEMS:
        bad('items', 'too_many')
    else:
        for i, it in enumerate(items):
            p = 'items[%d].' % i
            if not isinstance(it, dict):
                bad(p[:-1], 'type')
                continue
            unknown(it, _ITEM, p)
            text(it, 'ref', p + 'ref', 64)
            for key in ('start', 'end'):
                if key not in it:
                    if key == 'start':
                        bad(p + key, 'required')
                    continue
                if not isinstance(it[key], str):
                    bad(p + key, 'type')
                elif parse_time(it[key]) is None:
                    bad(p + key, 'format')
            s, e = parse_time(it.get('start')), parse_time(it.get('end'))
            if s and e and e < s:
                bad(p + 'end', 'range')
            num(it, 'kwh', p + 'kwh', lo=0, lo_excl=True, hi=1000, required=True)
            num(it, 'price', p + 'price', lo=0, hi=10000, required=True)
            num(it, 'unit_price', p + 'unit_price', lo=0, hi=100)
            num(it, 'session_fee', p + 'session_fee', lo=0, hi=1000)
            num(it, 'blocking_fee', p + 'blocking_fee', lo=0, hi=1000)
            if 'charge_type' in it and it['charge_type'] not in ('AC', 'DC'):
                bad(p + 'charge_type', 'format')
            text(it, 'location', p + 'location', 200)
            text(it, 'evse_id', p + 'evse_id', 64)

    if 'base_fee' in doc:
        bf = doc['base_fee']
        if not isinstance(bf, dict):
            bad('base_fee', 'type')
        else:
            unknown(bf, {'amount', 'from', 'to'}, 'base_fee.')
            num(bf, 'amount', 'base_fee.amount', lo=0, lo_excl=True, hi=100000,
                required=True)
            day(bf, 'from', 'base_fee.from', required=True)
            day(bf, 'to', 'base_fee.to', required=True)
            f, t = parse_day(bf.get('from')), parse_day(bf.get('to'))
            if f and t and t < f:
                bad('base_fee.to', 'range')

    if 'tolerance' in doc:
        tol = doc['tolerance']
        if not isinstance(tol, dict):
            bad('tolerance', 'type')
        else:
            unknown(tol, _TOL, 'tolerance.')
            num(tol, 'minutes', 'tolerance.minutes', lo=1, hi=240, integer=True)
            num(tol, 'kwh_percent', 'tolerance.kwh_percent', lo=0, hi=50)
            num(tol, 'kwh_min', 'tolerance.kwh_min', lo=0, hi=10)
    return out


# ── helpers ───────────────────────────────────────────────────────────
def norm_provider(name: str) -> str:
    return re.sub(r'\s+', ' ', (name or '').strip()).casefold()


def canonical_provider(name: str, known=()) -> str:
    """The spelling the tracker already uses for this provider, if any."""
    want = norm_provider(name)
    for k in known:
        if norm_provider(k) == want:
            return k
    return re.sub(r'\s+', ' ', name.strip())[:64]


def invoice_key(provider: str, number_sha256: str) -> str:
    return _hash(norm_provider(provider) + '|' + number_sha256)


def item_key(provider, start, end, kwh) -> str:
    return _hash('|'.join([norm_provider(provider),
                           start.isoformat(timespec='minutes'),
                           end.isoformat(timespec='minutes') if end else '',
                           '%.3f' % float(kwh)]))


def charge_window(c):
    """(start, end) of a charge as datetimes; (None, None) without a clock
    time; end None when only the start is known."""
    if c.date is None or c.charge_hour is None:
        return None, None
    start = datetime.combine(c.date, datetime.min.time()).replace(
        hour=int(c.charge_hour), minute=int(c.charge_start_min or 0))
    if c.charge_end_hour is None:
        return start, None
    end = start.replace(hour=int(c.charge_end_hour), minute=int(c.charge_end_min or 0))
    if end < start:
        end += timedelta(days=1)
    return start, end


def _time_fits(c, s, e, tol_min):
    cs, ce = charge_window(c)
    if cs is None:
        return 'day' if c.date == s.date() else None
    tol = timedelta(minutes=tol_min)
    if abs(cs - s) <= tol:
        return 'clock'
    if e is not None and ce is not None and cs <= e and ce >= s:
        return 'clock'
    if e is not None and ce is None and s <= cs <= e:
        return 'clock'
    return None


def _kwh_fits(c, kwh, tol):
    if c.kwh_loaded is None:
        return False
    allowed = max(tol['kwh_min'], kwh * tol['kwh_percent'] / 100.0)
    return abs(float(c.kwh_loaded) - kwh) <= allowed + 1e-9


def _infer_type(item, s, e):
    if item.get('charge_type') in ('AC', 'DC'):
        return item['charge_type']
    if e is not None and e > s:
        hours = (e - s).total_seconds() / 3600.0
        if hours > 0 and float(item['kwh']) / hours > DC_AVG_KW:
            return 'DC'
    return 'AC'


def monthly_amount(amount, start, end):
    """Spread ``amount`` over start..end (days included) into a monthly figure:
    each month counts with the share of its days the range covers."""
    months = 0.0
    d = start.replace(day=1)
    while d <= end:
        last = calendar.monthrange(d.year, d.month)[1]
        m_start, m_end = d, d.replace(day=last)
        a, b = max(start, m_start), min(end, m_end)
        if a <= b:
            months += ((b - a).days + 1) / last
        d = m_end + timedelta(days=1)
    return round(float(amount) / months, 2) if months > 0 else None


# ── the plan ──────────────────────────────────────────────────────────
def _active_vehicle_ids():
    from models.database import Vehicle
    return [v.id for v in Vehicle.query.filter(Vehicle.is_archived.is_(False))
            .order_by(Vehicle.id).all()]


def _known_providers():
    from models.database import Charge, db
    names = [r[0] for r in db.session.query(Charge.operator).distinct() if r[0]]
    try:
        from services import operator_fees as F
        names += list(F.load().keys())
    except Exception:
        pass
    return names


def _base_fee_plan(provider, bf):
    if not bf:
        return {'status': 'none'}
    start, end = parse_day(bf['from']), parse_day(bf['to'])
    monthly = monthly_amount(bf['amount'], start, end)
    from services import operator_fees as F
    rows = F.load().get(provider, [])
    hits = []
    for r in rows:
        r_ab = date.fromisoformat(r['ab'])
        r_bis = date.fromisoformat(r['bis']) if r['bis'] else date.max
        if start <= r_bis and end >= r_ab:
            hits.append(r)
    if not hits:
        return {'status': 'added', 'monthly': monthly,
                'from': start.isoformat(), 'to': end.isoformat()}
    if all(abs(float(r['eur']) - monthly) <= 0.01 for r in hits):
        return {'status': 'known', 'monthly': monthly}
    return {'status': 'differs', 'monthly': monthly}


def plan(doc, *, known_providers=None, vehicle_ids=None) -> dict:
    """Decide every line of a validated document without writing anything."""
    from models.database import Charge, InvoiceImport, InvoiceItem

    provider = canonical_provider(
        doc['provider'], _known_providers() if known_providers is None else known_providers)
    inv = doc['invoice']
    key = invoice_key(provider, inv['number_sha256'])
    tol = dict(DEFAULT_TOLERANCE)
    tol.update(doc.get('tolerance') or {})
    out = {'provider': provider, 'invoice_key': key, 'items': [],
           'duplicate_invoice': False, 'base_fee': {'status': 'none'}}
    all_ids = _active_vehicle_ids() if vehicle_ids is None else list(vehicle_ids)
    scope = [doc['vehicle_id']] if doc.get('vehicle_id') else all_ids
    create_vid = scope[0] if len(scope) == 1 else None

    if InvoiceImport.query.filter_by(invoice_key=key).first() is not None:
        out['duplicate_invoice'] = True
        for i, it in enumerate(doc['items']):
            out['items'].append({'index': i, 'ref': it.get('ref'),
                                 'status': 'duplicate', 'charge_id': None})
        if doc.get('base_fee'):
            out['base_fee'] = {'status': 'known'}
        return out

    claimed = set()
    seen_keys = set()
    for i, it in enumerate(doc['items']):
        s, e = parse_time(it['start']), parse_time(it.get('end'))
        kwh = float(it['kwh'])
        k = item_key(provider, s, e, kwh)
        row = {'index': i, 'ref': it.get('ref'), 'item': it, 'start': s, 'end': e,
               'kwh': kwh, 'key': k, 'charge_id': None}
        out['items'].append(row)
        if k in seen_keys or InvoiceItem.query.filter_by(item_key=k).first() is not None:
            row['status'] = 'duplicate'
            continue
        seen_keys.add(k)
        lo = s.date() - timedelta(days=1)
        hi = (e or s).date() + timedelta(days=1)
        q = Charge.query.filter(Charge.date >= lo, Charge.date <= hi)
        if scope:
            q = q.filter(Charge.vehicle_id.in_(scope))
        fits = []
        for c in q.order_by(Charge.date, Charge.id).all():
            how = _time_fits(c, s, e, tol['minutes'])
            if how:
                fits.append((c, how))
        if not fits:
            if create_vid is None:
                row.update(status='unmatched', reason='vehicle_unknown', candidates=[])
            else:
                row.update(status='accepted', vehicle_id=create_vid)
            continue
        free = [(c, how) for c, how in fits
                if not c.invoice_item_id and c.id not in claimed]
        if not free:
            row.update(status='unmatched', reason='already_invoiced',
                       candidates=[c.id for c, _ in fits])
            continue
        full = [c for c, how in free if how == 'clock' and _kwh_fits(c, kwh, tol)]
        if len(full) == 1:
            row.update(status='changed', charge_id=full[0].id)
            claimed.add(full[0].id)
            continue
        cands = [c.id for c, _ in free]
        if len(full) > 1:
            reason = 'several_candidates'
            cands = [c.id for c in full]
        elif any(how == 'day' and _kwh_fits(c, kwh, tol) for c, how in free):
            reason = 'day_only'
        else:
            reason = 'energy_differs'
        row.update(status='unmatched', reason=reason, candidates=cands)

    out['base_fee'] = _base_fee_plan(provider, doc.get('base_fee'))
    return out


# ── writing ───────────────────────────────────────────────────────────
_PREV_FIELDS = ('eur_per_kwh', 'kwh_loaded', 'total_cost', 'gross_cost',
                'start_fee_eur', 'blocking_fee_eur', 'charge_type', 'operator',
                'location_name', 'review_reason', 'loss_kwh', 'loss_pct',
                'price_source', 'tariff_price_id', 'price_snapshot_json')


def _fees(it):
    return (float(it.get('session_fee') or 0), float(it.get('blocking_fee') or 0))


def _price_into(c, item, kwh, provider, battery_kwh_fn, efficiency_fn):
    """Put an invoice line's price into charge ``c`` (existing or new)."""
    price = round(float(item['price']), 2)
    sf, bf = _fees(item)
    net = max(price - sf - bf, 0.0)
    before = c.loss_basis() if c.id else None
    if c.wallbox_charge_id is None:
        c.kwh_loaded = round(kwh, 3)
    c.eur_per_kwh = round(net / kwh, 4) if kwh else None
    c.price_source = None            # the invoice is the truth, not a tariff guess
    from services import tariff_store as _tariff_store
    _tariff_store.stamp_charge(c, None, None)
    c.start_fee_eur = sf or None
    c.blocking_fee_eur = bf or None
    if item.get('charge_type') in ('AC', 'DC'):
        c.charge_type = item['charge_type']
    if not c.operator:
        c.operator = provider
    if not c.location_name and item.get('location'):
        c.location_name = item['location'][:200]
    if c.review_reason:
        codes = [x for x in c.review_reason.split(',') if x and x != 'price_unknown']
        c.review_reason = ','.join(codes) or None
    if before is not None:
        c.drop_stale_loss(before)
    try:
        bk = battery_kwh_fn(c.vehicle_id) if battery_kwh_fn else None
    except Exception:
        bk = None
    try:
        eff = efficiency_fn(c.vehicle_id) if efficiency_fn else None
    except Exception:
        eff = None
    c.calculate_fields(bk, eff)
    # The billed amount is the truth; the per-kWh price is rounded, so the
    # product may miss it by a cent.
    disc = float(c.discount_eur or 0)
    if disc > 0:
        c.gross_cost = price
        c.total_cost = round(max(price - disc, 0.0), 2)
    else:
        c.gross_cost = None
        c.total_cost = price


def _new_charge(row, provider):
    from models.database import Charge
    it, s, e = row['item'], row['start'], row['end']
    c = Charge(vehicle_id=row['vehicle_id'], date=s.date(), charge_hour=s.hour,
               charge_start_min=s.minute,
               charge_type=_infer_type(it, s, e), operator=provider,
               needs_review=False, invoice_mark='new')
    if e is not None:
        c.charge_end_hour, c.charge_end_min = e.hour, e.minute
    if it.get('location'):
        c.location_name = it['location'][:200]
    return c


def _item_row(imp_id, row, provider):
    from models.database import InvoiceItem
    it = row['item']
    return InvoiceItem(
        import_id=imp_id, idx=row['index'], item_key=row['key'],
        ref=it.get('ref'), start_at=row['start'], end_at=row['end'],
        kwh=row['kwh'], price=float(it['price']),
        session_fee=it.get('session_fee'), blocking_fee=it.get('blocking_fee'),
        unit_price=it.get('unit_price'), charge_type=it.get('charge_type'),
        location=(it.get('location') or None), evse_id=it.get('evse_id'),
        vehicle_id=row.get('vehicle_id'), status=row['status'],
        reason=row.get('reason'),
        candidates=','.join(str(x) for x in row.get('candidates') or []) or None)


def _add_fee_period(provider, bf):
    from services import operator_fees as F
    data = F.load()
    data.setdefault(provider, []).append({
        'id': uuid.uuid4().hex[:8], 'ab': bf['from'], 'bis': bf['to'],
        'eur': bf['monthly'], 'note': 'invoice', 'check': True})
    F.save(data)


def counts_of(items) -> dict:
    c = {k: 0 for k in STATUSES}
    for r in items:
        c[r['status']] += 1
    return c


def answer(p, dry_run) -> dict:
    items = []
    for r in p['items']:
        a = {'index': r['index'], 'ref': r.get('ref'), 'status': r['status'],
             'charge_id': r.get('charge_id')}
        if r['status'] == 'unmatched':
            a['reason'] = r.get('reason')
            a['candidates'] = r.get('candidates') or []
        items.append(a)
    bf = {k: v for k, v in p['base_fee'].items() if k in ('status', 'monthly')}
    return {'ok': True, 'schema_version': SCHEMA_VERSION,
            'result': 'duplicate' if p['duplicate_invoice']
            else ('dry_run' if dry_run else 'imported'),
            'dry_run': bool(dry_run), 'provider': p['provider'],
            'counts': counts_of(p['items']), 'items': items, 'base_fee': bf}


def apply(doc, p, *, battery_kwh_fn=None, efficiency_fn=None) -> None:
    """Write a plan from :func:`plan` (one transaction)."""
    from models.database import Charge, InvoiceImport, db
    inv = doc['invoice']
    imp = InvoiceImport(
        invoice_key=p['invoice_key'], provider=p['provider'],
        number_sha256=inv['number_sha256'], invoice_date=parse_day(inv.get('date')),
        period_from=parse_day(inv['period']['from']),
        period_to=parse_day(inv['period']['to']),
        currency=inv.get('currency') or 'EUR', total=inv.get('total'),
        counts_json=json.dumps(counts_of(p['items'])),
        base_fee_json=json.dumps({k: v for k, v in p['base_fee'].items()
                                  if k in ('status', 'monthly')}))
    try:
        db.session.add(imp)
        db.session.flush()
        for row in p['items']:
            if row['status'] == 'duplicate':
                continue
            ir = _item_row(imp.id, row, p['provider'])
            db.session.add(ir)
            db.session.flush()
            if row['status'] == 'changed':
                c = db.session.get(Charge, row['charge_id'])
                ir.prev_json = json.dumps({f: getattr(c, f) for f in _PREV_FIELDS})
                _price_into(c, row['item'], row['kwh'], p['provider'],
                            battery_kwh_fn, efficiency_fn)
                c.invoice_mark, c.invoice_item_id = 'price', ir.id
            elif row['status'] == 'accepted':
                c = _new_charge(row, p['provider'])
                db.session.add(c)
                _price_into(c, row['item'], row['kwh'], p['provider'],
                            battery_kwh_fn, efficiency_fn)
                db.session.flush()
                c.invoice_item_id = ir.id
                ir.charge_id = row['charge_id'] = c.id
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    if p['base_fee'].get('status') == 'added':
        try:
            _add_fee_period(p['provider'], p['base_fee'])
        except Exception:
            logger.warning('invoice import: base fee period not added', exc_info=True)


def run(doc, *, dry_run=False, currency='EUR', battery_kwh_fn=None,
        efficiency_fn=None) -> dict:
    """Validate, plan and (unless ``dry_run``) write. Raises InvoiceError."""
    if not isinstance(doc, dict):
        raise InvoiceError('invalid_json')
    if doc.get('schema_version') != SCHEMA_VERSION or isinstance(
            doc.get('schema_version'), bool):
        raise InvoiceError('unsupported_schema_version')
    details = validate(doc)
    if details:
        raise InvoiceError('invalid_payload', details=details[:50])
    if (doc['invoice'].get('currency') or 'EUR') != (currency or 'EUR'):
        raise InvoiceError('currency_mismatch', status=422)
    if doc.get('vehicle_id'):
        from models.database import Vehicle, db
        if db.session.get(Vehicle, doc['vehicle_id']) is None:
            raise InvoiceError('vehicle_unknown', status=422)
    dry_run = bool(dry_run or doc.get('dry_run'))
    p = plan(doc)
    if not dry_run and not p['duplicate_invoice']:
        apply(doc, p, battery_kwh_fn=battery_kwh_fn, efficiency_fn=efficiency_fn)
    return answer(p, dry_run)


# ── the settings card ────────────────────────────────────────────────
#: statuses of a line that ended up in the books
_TAKEN = ('accepted', 'changed', 'assigned', 'created', 'auto')


def last_import():
    """The last *run*: all invoices that came in one after the other (less than
    ``RUN_GAP`` apart) — one mail pull brings dozens of invoices, and the card
    must not show only the last one of them."""
    from models.database import InvoiceImport, InvoiceItem, db
    imps = InvoiceImport.query.order_by(InvoiceImport.id.desc()).limit(500).all()
    if not imps:
        return None
    run = [imps[0]]
    for imp in imps[1:]:
        newer = run[-1]
        if imp.created_at and newer.created_at and \
                newer.created_at - imp.created_at <= RUN_GAP:
            run.append(imp)
        else:
            break
    ids = [i.id for i in run]
    dup = 0
    for imp in run:
        try:
            dup += int(json.loads(imp.counts_json or '{}').get('duplicate', 0))
        except (ValueError, TypeError):
            pass
    st = {k: 0 for k in _TAKEN + ('unmatched', 'dismissed')}
    for status, n in (db.session.query(InvoiceItem.status, db.func.count())
                      .filter(InvoiceItem.import_id.in_(ids))
                      .group_by(InvoiceItem.status).all()):
        st[status] = st.get(status, 0) + n
    froms = [i.period_from for i in run if i.period_from]
    tos = [i.period_to for i in run if i.period_to]
    names = sorted({i.provider for i in run})
    return {
        'provider': ', '.join(names), 'when': run[0].created_at,
        'started': run[-1].created_at, 'invoices': len(run),
        'period_from': min(froms) if froms else None,
        'period_to': max(tos) if tos else None,
        'taken': sum(st[k] for k in _TAKEN), 'auto': st['auto'],
        'open': st['unmatched'], 'dismissed': st['dismissed'],
        'duplicate': dup,
        'lines': sum(st.values()) + dup,
    }


def _charge_brief(c, names):
    cs, ce = charge_window(c)
    return {'id': c.id, 'date': c.date, 'start': cs.strftime('%H:%M') if cs else None,
            'end': ce.strftime('%H:%M') if ce else None, 'kwh': c.kwh_loaded,
            'total_cost': c.total_cost, 'operator': c.operator,
            'vehicle': names.get(c.vehicle_id), 'invoiced': bool(c.invoice_item_id)}


def open_items(page=1, per_page=PAGE_SIZE):
    """Unmatched lines with their candidate charges, newest first, one page.
    Returns ``{'items', 'total', 'page', 'pages'}`` — nothing is cut off."""
    from models.database import Charge, InvoiceImport, InvoiceItem, Vehicle, db
    names = {v.id: v.name for v in Vehicle.query.all()}
    multi = len(_active_vehicle_ids()) > 1
    q = InvoiceItem.query.filter_by(status='unmatched')
    total = q.count()
    pages = max(1, -(-total // per_page))
    page = min(max(int(page or 1), 1), pages)
    rows = (q.order_by(InvoiceItem.start_at.desc(), InvoiceItem.id.desc())
            .offset((page - 1) * per_page).limit(per_page).all())
    out = []
    for r in rows:
        imp = db.session.get(InvoiceImport, r.import_id)
        cands = []
        for cid in (r.candidates or '').split(','):
            if cid.strip().isdigit():
                c = db.session.get(Charge, int(cid))
                if c is not None:
                    cands.append(_charge_brief(c, names))
        out.append({'id': r.id, 'provider': imp.provider if imp else '',
                    'start': r.start_at, 'end': r.end_at, 'kwh': r.kwh,
                    'price': r.price, 'location': r.location, 'ref': r.ref,
                    'reason': r.reason, 'candidates': cands,
                    'can_create': bool(r.vehicle_id) or not multi})
    return {'items': out, 'total': total, 'page': page, 'pages': pages}


def auto_items(limit=20):
    """The lines that settled themselves, newest first (each can be undone)."""
    from models.database import Charge, InvoiceImport, InvoiceItem, db
    rows = (InvoiceItem.query.filter_by(status='auto')
            .order_by(InvoiceItem.start_at.desc(), InvoiceItem.id.desc())
            .limit(limit).all())
    out = []
    for r in rows:
        c = db.session.get(Charge, r.charge_id) if r.charge_id else None
        imp = db.session.get(InvoiceImport, r.import_id)
        out.append({'id': r.id, 'provider': imp.provider if imp else '',
                    'start': r.start_at, 'kwh': r.kwh, 'price': r.price,
                    'charge_id': r.charge_id,
                    'charge_date': c.date if c else None})
    total = InvoiceItem.query.filter_by(status='auto').count()
    return {'items': out, 'total': total}


# ── settling by itself ────────────────────────────────────────────────
def _energy_fits(c, kwh):
    if c.kwh_loaded is None:
        return False
    allowed = max(AUTO_TOLERANCE['kwh_min'], kwh * AUTO_TOLERANCE['kwh_percent'] / 100.0)
    return abs(float(c.kwh_loaded) - kwh) <= allowed + 1e-9


def _operator_fits(c, provider):
    return not (c.operator or '').strip() or norm_provider(c.operator) == norm_provider(provider)


def _price_equal(c, price):
    # an estimate that happens to match is still no price anybody paid
    return not c.cost_estimated and any(v is not None and abs(float(v) - price) <= 0.01
               for v in (c.total_cost, c.gross_cost))


def auto_plan(scope_items=None) -> list[dict]:
    """Decide every open line: ``{'item', 'decision': 'auto'|'open', 'charge',
    'reason', 'candidates'}``. Writes nothing."""
    from models.database import Charge, InvoiceImport, InvoiceItem, db
    items = scope_items
    if items is None:
        items = (InvoiceItem.query.filter_by(status='unmatched')
                 .order_by(InvoiceItem.start_at, InvoiceItem.id).all())
    items = [r for r in items if r.reason != 'undone']
    plans = []
    providers = {}
    for r in items:
        if r.import_id not in providers:
            imp = db.session.get(InvoiceImport, r.import_id)
            providers[r.import_id] = imp.provider if imp else ''
        provider = providers[r.import_id]
        day = r.start_at.date()
        q = Charge.query.filter(Charge.date >= day - timedelta(days=1),
                                Charge.date <= day + timedelta(days=1))
        if r.vehicle_id:
            q = q.filter(Charge.vehicle_id == r.vehicle_id)
        charges = q.order_by(Charge.date, Charge.id).all()
        same = [c for c in charges if c.date == day]
        near = [c for c in charges if c.date != day]

        def free(c):
            return not c.invoice_item_id
        fit_same = [c for c in same if _energy_fits(c, r.kwh)]
        fit_near = [c for c in near if _energy_fits(c, r.kwh)]
        plan_row = {'item': r, 'decision': 'open', 'charge': None,
                    'reason': 'energy_differs', 'candidates': []}
        ok_same = [c for c in fit_same if free(c) and _operator_fits(c, provider)]
        if len(ok_same) == 1:
            plan_row.update(decision='auto', charge=ok_same[0])
        elif len(ok_same) > 1:
            plan_row.update(reason='several_candidates',
                            candidates=[c.id for c in ok_same])
        elif fit_same:
            blocked = [c for c in fit_same if not free(c)]
            plan_row.update(
                reason='already_invoiced' if blocked else 'operator_differs',
                candidates=[c.id for c in fit_same])
        else:
            ok_near = [c for c in fit_near if free(c) and _operator_fits(c, provider)]
            if len(ok_near) == 1 and _price_equal(ok_near[0], r.price):
                plan_row.update(decision='auto', charge=ok_near[0])
            elif len(ok_near) == 1:
                plan_row.update(reason='next_day_price',
                                candidates=[ok_near[0].id])
            elif len(ok_near) > 1:
                plan_row.update(reason='several_candidates',
                                candidates=[c.id for c in ok_near])
            elif fit_near:
                plan_row.update(reason='already_invoiced',
                                candidates=[c.id for c in fit_near])
            elif same:
                plan_row.update(reason='energy_differs',
                                candidates=[c.id for c in same])
            else:
                plan_row.update(reason='no_charge')
        plans.append(plan_row)
    # Two lines for one charge: neither is clear.
    taken = {}
    for p in plans:
        if p['decision'] == 'auto':
            taken.setdefault(p['charge'].id, []).append(p)
    for cid, rows in taken.items():
        if len(rows) > 1:
            for p in rows:
                p.update(decision='open', reason='shared_charge',
                         candidates=[cid], charge=None)
    return plans


def _year_sums(plans):
    years = {}
    for p in plans:
        if p['decision'] != 'auto':
            continue
        c = p['charge']
        y = str(c.date.year)
        d = years.setdefault(y, {'n': 0, 'before': 0.0, 'after': 0.0})
        d['n'] += 1
        d['before'] += float(c.total_cost or 0)
        d['after'] += float(p['item'].price)
    return {y: {'n': d['n'], 'before': round(d['before'], 2),
                'after': round(d['after'], 2)} for y, d in sorted(years.items())}


def auto_settle(*, dry_run=False, backup_fn=None, backup_from=10,
                battery_kwh_fn=None, efficiency_fn=None) -> dict:
    """Settle every clear open line by itself and label the rest with its
    reason. ``dry_run`` only reports. ``backup_fn`` runs before a bigger
    write (``backup_from`` lines or more). Idempotent."""
    from models.database import Charge, InvoiceImport, InvoiceItem, db
    plans = auto_plan()
    auto = [p for p in plans if p['decision'] == 'auto']
    rest = [p for p in plans if p['decision'] != 'auto']
    reasons = {}
    for p in rest:
        reasons[p['reason']] = reasons.get(p['reason'], 0) + 1
    out = {'dry_run': bool(dry_run), 'open_before': len(plans),
           'auto': len(auto), 'open': len(rest), 'reasons': reasons,
           'years': _year_sums(plans),
           'lines': [{'item': p['item'].id, 'charge': p['charge'].id,
                      'date': p['charge'].date.isoformat(),
                      'kwh': p['item'].kwh, 'price': p['item'].price,
                      'price_before': p['charge'].total_cost} for p in auto]}
    if dry_run or not plans:
        return out
    if backup_fn is not None and len(auto) >= backup_from:
        backup_fn()
    try:
        for p in plans:
            r = p['item']
            if p['decision'] == 'auto':
                c = p['charge']
                imp = db.session.get(InvoiceImport, r.import_id)
                item = {'price': r.price, 'kwh': r.kwh, 'session_fee': r.session_fee,
                        'blocking_fee': r.blocking_fee, 'charge_type': r.charge_type,
                        'location': r.location}
                r.prev_json = json.dumps({f: getattr(c, f) for f in _PREV_FIELDS})
                _price_into(c, item, r.kwh, imp.provider if imp else '',
                            battery_kwh_fn, efficiency_fn)
                c.invoice_mark, c.invoice_item_id = 'price', r.id
                r.status, r.charge_id, r.reason = 'auto', c.id, None
                r.candidates = None
                r.resolved_at = datetime.now()
            else:
                r.reason = p['reason']
                r.candidates = ','.join(str(x) for x in p['candidates']) or None
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    if auto:
        logger.info('invoice import: %d line(s) settled by themselves, %d open (%s)',
                    len(auto), len(rest), reasons)
    return out


def undo_auto(item_id) -> int:
    """Take back a line that settled itself: the charge gets its old values
    back, the line is open again and is not settled by itself a second time."""
    from models.database import Charge, InvoiceItem, db
    r = db.session.get(InvoiceItem, item_id)
    if r is None or r.status != 'auto':
        raise InvoiceError('not_found', status=404)
    c = db.session.get(Charge, r.charge_id) if r.charge_id else None
    try:
        if c is not None and c.invoice_item_id == r.id:
            try:
                prev = json.loads(r.prev_json or '{}')
            except ValueError:
                prev = {}
            for f in _PREV_FIELDS:
                if f in prev:
                    setattr(c, f, prev[f])
            c.invoice_mark, c.invoice_item_id = None, None
        r.status, r.reason, r.charge_id = 'unmatched', 'undone', None
        r.candidates = ','.join(str(x) for x in ([c.id] if c else [])) or None
        r.prev_json, r.resolved_at = None, None
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return c.id if c else 0


def resolve(item_id, action, charge_id=None, vehicle_id=None, *,
            battery_kwh_fn=None, efficiency_fn=None):
    """Settle an unmatched line: 'assign' to a charge, 'create' a new charge,
    or 'dismiss'. Returns the charge id (or None); raises InvoiceError."""
    from models.database import Charge, InvoiceImport, InvoiceItem, db
    r = db.session.get(InvoiceItem, item_id)
    if r is None or r.status != 'unmatched':
        raise InvoiceError('not_found', status=404)
    imp = db.session.get(InvoiceImport, r.import_id)
    provider = imp.provider if imp else ''
    item = {'price': r.price, 'kwh': r.kwh, 'session_fee': r.session_fee,
            'blocking_fee': r.blocking_fee, 'charge_type': r.charge_type,
            'location': r.location}
    try:
        if action == 'dismiss':
            r.status = 'dismissed'
        elif action == 'assign':
            c = db.session.get(Charge, int(charge_id or 0))
            if c is None:
                raise InvoiceError('charge_unknown', status=404)
            if c.invoice_item_id:
                raise InvoiceError('already_invoiced', status=409)
            r.prev_json = json.dumps({f: getattr(c, f) for f in _PREV_FIELDS})
            _price_into(c, item, r.kwh, provider, battery_kwh_fn, efficiency_fn)
            c.invoice_mark, c.invoice_item_id = 'price', r.id
            r.status, r.charge_id = 'assigned', c.id
        elif action == 'create':
            from models.database import Vehicle
            ids = _active_vehicle_ids()
            vid = r.vehicle_id or vehicle_id or (ids[0] if len(ids) == 1 else None)
            if vid is None or db.session.get(Vehicle, int(vid)) is None:
                raise InvoiceError('vehicle_unknown', status=422)
            row = {'item': item, 'start': r.start_at, 'end': r.end_at,
                   'vehicle_id': int(vid)}
            c = _new_charge(row, provider)
            db.session.add(c)
            _price_into(c, item, r.kwh, provider, battery_kwh_fn, efficiency_fn)
            db.session.flush()
            c.invoice_item_id = r.id
            r.status, r.charge_id, r.vehicle_id = 'created', c.id, vid
        else:
            raise InvoiceError('invalid_payload')
        r.resolved_at = datetime.now()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return r.charge_id


def on_charge_deleted(charge):
    """A charge that is going away lets go of its invoice line (the line is
    kept as dismissed, so the same invoice does not bring the charge back)."""
    from models.database import InvoiceItem
    for r in InvoiceItem.query.filter_by(charge_id=charge.id).all():
        r.charge_id = None
        r.status = 'dismissed'
