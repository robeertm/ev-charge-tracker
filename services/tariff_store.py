# -*- coding: utf-8 -*-
"""Tariffs as tables: the one store behind prices and base fees.

A tariff is a charging card or contract (``tariffs``). It has dated prices
(``tariff_prices``: per kWh, per minute, per session, blocking fee, scope and
AC/DC) and dated base fees (``tariff_fees``: per month or per year). See the
models in models/database.py.

Until 3.0.284 the same knowledge lived in three JSON values of ``app_config``:

* ``operator_prices``      {provider: €/kWh}, a flat price without a date
* ``operator_tariffs``     {provider: [{ab, bis, eur_kwh, note}]}
* ``operator_fee_periods`` {provider: [{ab, bis, eur, note, check}]}

:func:`migrate` carries them over once, per provider one tariff:

* the price periods become prices with ``valid_from``/``valid_to``
  (scope ``own``, kind ``any``: "charging at this provider costs …", which is
  exactly what the old lookup did);
* the flat price becomes a price WITHOUT ``valid_from`` (note
  :data:`LEGACY_FLAT_NOTE`, "taken over from the old list"), but only when the
  provider has no dated price at all;
* the fee periods become fees per month, ``check`` kept.

Before anything is written a copy of the database is taken through SQLite's
backup API (services/db_guard.copy_live_db, never a file copy). The marker
:data:`MARKER_KEY` makes it run once; the three old keys are never touched,
they stay as the way back to an older version.

services/operator_tariffs.py and services/operator_fees.py read and write
these tables from then on; nothing reads the old keys for tariffs or fees any
more. (The flat provider list itself is still edited in Settings and read by
the charge forms; :func:`sync_flat_prices` mirrors it into the undated
prices so the tables stay complete.)
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime

from models.database import AppConfig, Charge, Tariff, TariffFee, TariffPrice, db

logger = logging.getLogger(__name__)

MARKER_KEY = 'tariff_tables_v1'
LEGACY_FLAT_NOTE = 'legacy_flat'      # shown as "taken over from the old list"

PRICE_KEY = 'operator_prices'
PERIOD_KEY = 'operator_tariffs'
FEE_KEY = 'operator_fee_periods'

SCOPES = ('own', 'roaming', 'home', 'work')        # + operator:<name>, place:<id>
KINDS = ('any', 'ac', 'dc')
INTERVALS = ('month', 'year')
PRICE_SOURCES = ('manual', 'tariff', 'invoice', 'flat')
OPERATOR_SOURCES = ('history', 'osm', 'wallbox', 'place', 'manual')  # + register:<cc>
CONFIDENCE = ('sure', 'guess')


# ── small helpers ─────────────────────────────────────────────────────
def parse_date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v or '').strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _num(v):
    try:
        f = float(str(v).replace(',', '.').strip())
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def same(a, b):
    return (a or '').strip().casefold() == (b or '').strip().casefold()


def default_currency():
    """The app's currency setting (ISO 4217), EUR when unset or unknown."""
    try:
        from services.units import CURRENCIES
    except Exception:  # pragma: no cover - units always exists
        CURRENCIES = {'EUR': '€'}
    code = (AppConfig.get('currency') or '').strip().upper()
    return code if code in CURRENCIES else 'EUR'


def provider_of(tariff):
    """The provider name a tariff stands for in the per-provider views."""
    return ((tariff.issuer or '').strip() or (tariff.name or '').strip())


def is_migrated():
    return AppConfig.get(MARKER_KEY, None) is not None


def ensure():
    """Run the one-time carry-over if it has not happened yet (normally done
    at start-up; this covers a start where it was skipped)."""
    if not is_migrated():
        migrate()


# ── lookup / creation of a provider's tariff ──────────────────────────
def tariff_for(provider, create=False):
    """The tariff a provider's prices and fees are kept in (exact spelling,
    stripped; that is how the old per-provider keys were addressed).
    ``create``: make one when there is none."""
    provider = (provider or '').strip()
    if not provider:
        return None
    rows = (Tariff.query.filter(Tariff.issuer == provider)
            .order_by(Tariff.archived.asc(), Tariff.id.asc()).all())
    if rows:
        return rows[0]
    if not create:
        return None
    t = Tariff(name=provider, issuer=provider, currency=default_currency(),
               archived=False)
    db.session.add(t)
    db.session.flush()
    return t


def tariffs_by_provider():
    """{provider: [tariff ids]} (several tariffs may share an issuer)."""
    out = {}
    for t in Tariff.query.order_by(Tariff.id.asc()).all():
        name = provider_of(t)
        if name:
            out.setdefault(name, []).append(t.id)
    return out


# ── the snapshot a priced charge keeps ────────────────────────────────
def snapshot(tariff, price, applied=None, per_kwh=None):
    """The rule as applied, as a dict (stored as JSON on the charge)."""
    return {
        'v': 1,
        'tariff_id': tariff.id if tariff else None,
        'tariff': tariff.name if tariff else None,
        'issuer': tariff.issuer if tariff else None,
        'currency': (tariff.currency if tariff else None) or default_currency(),
        'tariff_price_id': price.id if price else None,
        'scope': price.scope if price else None,
        'kind': price.kind if price else None,
        'per_kwh': per_kwh if per_kwh is not None else (price.per_kwh if price else None),
        'per_min': price.per_min if price else None,
        'per_session': price.per_session if price else None,
        'idle_per_min': price.idle_per_min if price else None,
        'idle_after_min': price.idle_after_min if price else None,
        'idle_cap': price.idle_cap if price else None,
        'time_from': price.time_from if price else None,
        'time_to': price.time_to if price else None,
        'valid_from': price.valid_from.isoformat() if price and price.valid_from else None,
        'valid_to': price.valid_to.isoformat() if price and price.valid_to else None,
        'applied_at': (applied or datetime.now()).replace(microsecond=0).isoformat(),
    }


def stamp_charge(c, tariff=None, price=None):
    """Write the tariff behind a charge's price onto it.

    With ``price``: ``tariff_id``, ``tariff_price_id`` and the snapshot of the
    rule as applied (the charge's own €/kWh is what counts). Without: the
    price no longer comes from a tariff rule (a person changed it, an invoice
    set it), so the rule reference and the snapshot are dropped; the tariff
    stays (it is still the card that was used)."""
    if price is None:
        c.tariff_price_id = None
        c.price_snapshot_json = None
        return
    tariff = tariff or db.session.get(Tariff, price.tariff_id)
    c.tariff_id = tariff.id if tariff else price.tariff_id
    c.tariff_price_id = price.id
    c.price_snapshot_json = json.dumps(
        snapshot(tariff, price, per_kwh=c.eur_per_kwh), ensure_ascii=False, sort_keys=True)


def dated_price_for(provider, day):
    """(Tariff, TariffPrice) of the dated own-network price valid for
    ``provider`` on ``day`` (provider compared without case), else None."""
    day = parse_date(day)
    if not provider or day is None:
        return None
    for t in Tariff.query.order_by(Tariff.id.asc()).all():
        if not same(provider_of(t), provider):
            continue
        q = (TariffPrice.query.filter(TariffPrice.tariff_id == t.id,
                                      TariffPrice.scope == 'own',
                                      TariffPrice.kind == 'any',
                                      TariffPrice.valid_from.isnot(None),
                                      TariffPrice.per_kwh.isnot(None),
                                      TariffPrice.time_from.is_(None),
                                      TariffPrice.valid_from <= day)
             .order_by(TariffPrice.valid_from.asc()))
        for p in q.all():
            if p.valid_to is None or p.valid_to >= day:
                return t, p
    return None


# ── the flat provider list, mirrored ──────────────────────────────────
def _flat_rows(tariff_id):
    return TariffPrice.query.filter(TariffPrice.tariff_id == tariff_id,
                                    TariffPrice.valid_from.is_(None)).all()


def _has_dated(tariff_id):
    return TariffPrice.query.filter(TariffPrice.tariff_id == tariff_id,
                                    TariffPrice.valid_from.isnot(None)).first() is not None


def sync_flat_prices(price_map, commit=True):
    """Mirror the flat provider list (Settings) into the undated prices.

    A provider with a flat price gets/updates its undated price; a new one is
    only created when the provider has no dated price (the carry-over rule).
    Undated prices of providers no longer on the list are removed. Dated
    prices and fees are never touched."""
    ensure()
    wanted = {}
    for name, price in (price_map or {}).items():
        p = _num(price)
        name = str(name).strip()
        if name and p is not None and p > 0:
            wanted[name] = round(p, 4)
    for t in Tariff.query.all():
        prov = provider_of(t)
        if prov not in wanted:
            for r in _flat_rows(t.id):
                db.session.delete(r)
    for name, p in wanted.items():
        t = tariff_for(name)
        rows = _flat_rows(t.id) if t else []
        if rows:
            for r in rows:
                r.per_kwh = p
            continue
        if t is not None and _has_dated(t.id):
            continue
        t = t or tariff_for(name, create=True)
        db.session.add(TariffPrice(tariff_id=t.id, scope='own', kind='any', per_kwh=p,
                                   valid_from=None, valid_to=None, note=LEGACY_FLAT_NOTE))
    if commit:
        db.session.commit()


def flat_price_map():
    """{provider: €/kWh} of the undated prices (the old flat list as kept in
    the tables)."""
    out = {}
    for t in Tariff.query.order_by(Tariff.id.asc()).all():
        for r in _flat_rows(t.id):
            if r.per_kwh and r.per_kwh > 0:
                out.setdefault(provider_of(t), round(r.per_kwh, 4))
    return out


# ── the one-time carry-over ───────────────────────────────────────────
def _json(key):
    try:
        data = json.loads(AppConfig.get(key, '{}') or '{}')
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _legacy_flat():
    out = {}
    for name, price in _json(PRICE_KEY).items():
        p = _num(price)
        name = str(name).strip()
        if name and p is not None and p > 0:
            out[name] = round(p, 4)
    return out


def _legacy_periods(key, amount_field, max_amount, nd):
    """{provider: [clean period]} of one old key, cleaned like the old
    modules did on read (invalid entries dropped, ``bis`` < ``ab`` → ``ab``)."""
    out = {}
    for op, lst in _json(key).items():
        name = str(op).strip()
        if not name or not isinstance(lst, list):
            continue
        rows = []
        for p in lst:
            if not isinstance(p, dict):
                continue
            ab = parse_date(p.get('ab'))
            amount = _num(p.get(amount_field))
            if ab is None or amount is None or amount <= 0 or amount > max_amount:
                continue
            bis = parse_date(p.get('bis'))
            if bis is not None and bis < ab:
                bis = ab
            rows.append({'ab': ab, 'bis': bis, 'amount': round(amount, nd),
                         'note': str(p.get('note') or '').strip()[:120],
                         'check': bool(p.get('check'))})
        rows.sort(key=lambda r: r['ab'])
        if rows:
            out.setdefault(name, []).extend(rows)
    return out


def backup_db(tag='tariff-tables'):
    """Safety copy of the database through the backup API. Returns the path,
    or None (in-memory database, or the copy failed — logged)."""
    try:
        from pathlib import Path
        uri = str(db.engine.url)
        if not uri.startswith('sqlite') or ':memory:' in uri:
            return None
        path = Path(db.engine.url.database)
        if not path.is_file():
            return None
        d = path.parent / 'backups'
        d.mkdir(parents=True, exist_ok=True)
        target = d / f"ev_tracker-pre-{tag}-{datetime.now():%Y%m%d-%H%M%S}.db"
        from services.db_guard import copy_live_db
        copy_live_db(path, target)
        return str(target)
    except Exception as exc:  # the old keys stay as the way back
        logger.warning('%s: safety copy failed: %s', tag, exc)
        return None


def _stamp_tariff_priced_charges():
    """Charges priced from a tariff before the tables existed get their
    tariff, rule and snapshot (their price is not touched)."""
    n = 0
    for c in Charge.query.filter(Charge.price_source == 'tariff',
                                 Charge.operator.isnot(None),
                                 Charge.tariff_price_id.is_(None)).all():
        hit = dated_price_for(c.operator, c.date)
        if hit is None:
            continue
        stamp_charge(c, hit[0], hit[1])
        n += 1
    return n


def migrate():
    """Carry the three old keys over into the tables, once.

    Returns a summary dict (also stored under :data:`MARKER_KEY`), or None
    when it ran before. Everything is written in one transaction together
    with the marker; on an error nothing is kept and the next start tries
    again."""
    if is_migrated():
        return None
    flat = _legacy_flat()
    periods = _legacy_periods(PERIOD_KEY, 'eur_kwh', 10.0, 4)
    fees = _legacy_periods(FEE_KEY, 'eur', 100000.0, 2)
    summary = {'at': datetime.now().replace(microsecond=0).isoformat(),
               'backup': None, 'tariffs': 0, 'prices': 0, 'flat': 0, 'fees': 0,
               'charges': 0}
    if flat or periods or fees:
        summary['backup'] = backup_db()
    try:
        names = []
        for src in (periods, fees, flat):
            for name in src:
                if name not in names:
                    names.append(name)
        currency = default_currency()
        for name in names:
            t = tariff_for(name)
            if t is None:
                t = Tariff(name=name, issuer=name, currency=currency, archived=False)
                db.session.add(t)
                db.session.flush()
                summary['tariffs'] += 1
            for p in periods.get(name, []):
                db.session.add(TariffPrice(tariff_id=t.id, scope='own', kind='any',
                                           per_kwh=p['amount'], valid_from=p['ab'],
                                           valid_to=p['bis'], note=p['note'] or None))
                summary['prices'] += 1
            if name in flat and not periods.get(name):
                db.session.add(TariffPrice(tariff_id=t.id, scope='own', kind='any',
                                           per_kwh=flat[name], valid_from=None,
                                           valid_to=None, note=LEGACY_FLAT_NOTE))
                summary['flat'] += 1
            for p in fees.get(name, []):
                db.session.add(TariffFee(tariff_id=t.id, amount=p['amount'],
                                         interval='month', valid_from=p['ab'],
                                         valid_to=p['bis'], note=p['note'] or None,
                                         check=p['check']))
                summary['fees'] += 1
        db.session.flush()
        summary['charges'] = _stamp_tariff_priced_charges()
        # AppConfig.set commits: rows and marker land together.
        AppConfig.set(MARKER_KEY, json.dumps(summary, sort_keys=True))
    except Exception:
        db.session.rollback()
        raise
    if names:
        logger.info('tariff tables: carried over %d provider(s): %d price period(s), '
                    '%d flat price(s), %d fee period(s), %d charge(s) stamped; backup %s',
                    len(names), summary['prices'], summary['flat'], summary['fees'],
                    summary['charges'], summary['backup'] or '-')
    return summary
