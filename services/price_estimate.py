# -*- coding: utf-8 -*-
"""A price for every charge: what a charge without one probably cost.

A charge nobody priced gets an estimate, clearly marked as one
(``Charge.cost_estimated``, ``price_source`` 'estimate', ``price_quality``,
``price_basis_json``). It counts in every sum, and every sum can say how much
of it is estimated (:func:`estimated_sum`). It never overwrites anything: a
typed, confirmed, tariff or invoice price ends it (see the listener in
models/database.py), and it is worked out again whenever something changed
that it rests on.

The order, first answer wins (``basis['code']``):

====================  =======  =============================================
``pv``                sure     the user's own price for solar power
``home_own``          sure     the user's price per kWh at home that was valid
                      /likely  on the day (likely: entered without a date;
                               services/home_price.py)
``place``             sure     price the user confirmed for this named place
``place_assumed``     likely   price the user assumed for it
``same_place``        likely   last confirmed price at the same spot
``home`` / ``work``   likely   household / business electricity here
``tariff``            sure     the user's tariff for this operator
``operator``          likely   last confirmed price at the same operator
``card``              likely   roaming price of the user's only card
``station``           likely   price the operator publishes for the station
``public``            rough    usual AC / DC price in the country
``home_guess``        rough    AC at an unknown place while no home is set: the
                               user's price at home on that day
``own_usual``         likely   middle of the user's own prices of that kind
``house``             rough    AC without a charger nearby: household power
====================  =======  =============================================

At home a price with a date goes before the confirmed price of the place, one
without a date after it. An estimate that already rests on the price of the
place, on the last one paid there or on the user's usual price keeps that: only what came from the usual
price of the country is replaced by the price at home. The first time that
happens a copy of the database is made and the old and new figures are kept
(:data:`SWITCHED`).

No kWh in the entry: the state of charge and the battery give the energy for
the cost, the entry itself keeps its empty field. Nothing here asks the
network; station data and borders are what the install already has.
"""
from __future__ import annotations

import json
import logging
import os
import statistics
from datetime import date, datetime, timedelta
from functools import lru_cache
from types import SimpleNamespace

from models.database import AppConfig, Charge, Tariff, db
from services import charge_places, charge_prices
from services import operator_match as _om

logger = logging.getLogger(__name__)

SOURCE = 'estimate'
QUALITIES = ('sure', 'likely', 'rough')
SWITCH = 'price_estimates'
UNDO = 'price_confirm_last'
SWITCHED = 'price_estimates_home_own'       # what the first change to the price at home did
NEAR_DAYS = 365
MIN_OWN = 3
DEFAULT_EFFICIENCY = 0.88


def mode() -> str:
    """'on' (the default), 'wait' (show what would be filled in, write nothing
    until the user says so) or 'off'. The choice made on the prices page wins;
    before there is one, ``EV_PRICE_ESTIMATES`` in the environment decides, so
    an installation can be told to wait before its first start."""
    v = (AppConfig.get(SWITCH) or os.environ.get('EV_PRICE_ESTIMATES') or '').strip().lower()
    return 'wait' if v == 'wait' else 'off' if v in ('0', 'off', 'false', 'no') else 'on'


def enabled() -> bool:
    return mode() == 'on'


def wants(c) -> bool:
    """No price from anybody: neither per kWh nor in total."""
    if c.invoice_mark:
        return False
    return bool(c.cost_estimated) or (c.eur_per_kwh is None and c.total_cost is None)


def clear(c) -> bool:
    """Take an estimate off a charge (before the real price is written)."""
    if not c.cost_estimated:
        return False
    c.eur_per_kwh = c.total_cost = c.gross_cost = None
    if c.price_source == SOURCE:
        c.price_source = None
    c.cost_estimated = False
    c.price_quality = c.price_basis_json = None
    return True


def energy(c, battery_kwh=None, efficiency=None):
    """(kWh paid for, True when worked out from the state of charge)."""
    if c.kwh_loaded:
        return float(c.kwh_loaded), False
    try:
        net = (float(c.soc_to) - float(c.soc_from)) / 100.0 * float(battery_kwh)
    except (TypeError, ValueError):
        return None, False
    if net <= 0:
        return None, False
    if c.charge_type != 'DC':
        net /= efficiency if efficiency and 0 < efficiency <= 1 else DEFAULT_EFFICIENCY
    return round(net, 2), True


def _use(kind) -> str:
    return 'dc' if kind == 'DC' else 'ac'


class Book:
    """What the estimates of one pass rest on, read once."""

    def __init__(self):
        from services import home_price, tariff_pricing, tariff_store
        self.pricing = tariff_pricing
        self.home = home_price.Own()
        self.currency = tariff_store.default_currency()
        self.places = charge_places.places()
        self.confirmed = [c for c in Charge.query.filter(
            Charge.eur_per_kwh > 0, Charge.needs_review.isnot(True),
            Charge.cost_estimated.isnot(True), Charge.charge_type.in_(('AC', 'DC'))).all()
            if c.date and not c.wallbox_charge_id and tariff_pricing.in_home_currency(c)]
        self.tariffs = Tariff.query.filter(Tariff.archived.isnot(True)).all()
        self.pv = self._pv()
        self._country = None
        self._stations, self._same = {}, {}

    def _pv(self):
        try:
            return max(float(str(AppConfig.get('pv_price_eur_per_kwh') or 0).replace(',', '.')), 0.0)
        except ValueError:
            return 0.0

    # ── where ──
    def country(self, c=None):
        from services import geo_region
        if c is not None:
            cc = geo_region.region_of(c)[0]
            if cc:
                return cc
        if self._country is None:
            seen = {}
            rows = (db.session.query(Charge.location_lat, Charge.location_lon)
                    .filter(Charge.location_lat.isnot(None))
                    .order_by(Charge.date.desc()).limit(200).all())
            for lat, lon in {(round(a, 1), round(b, 1)) for a, b in rows
                             if charge_places.valid(a, b)}:
                cc = geo_region.country_of_point(lat, lon)
                if cc:
                    seen[cc] = seen.get(cc, 0) + 1
            for p in self.places:
                cc = geo_region.country_of_point(p['lat'], p['lon'])
                if cc:
                    seen[cc] = seen.get(cc, 0) + 3
            from services import typical_values
            self._country = max(sorted(seen), key=seen.get) if seen else \
                typical_values.country(self.currency)
        return self._country

    def station(self, c, kind):
        """(station found, True = surely none nearby) from the local data."""
        if not charge_places.valid(c.location_lat, c.location_lon):
            return None, None
        key = (round(c.location_lat, 4), round(c.location_lon, 4), kind)
        if key not in self._stations:
            from services import operator_detect, station_data
            try:
                hit = station_data.lookup(c.location_lat, c.location_lon, kind, fetch='never',
                                          used=operator_detect.used_before)
                none = None if hit else station_data.none_nearby(c.location_lat, c.location_lon)
            except Exception:
                logger.debug('station lookup failed', exc_info=True)
                hit = none = None
            self._stations[key] = (hit, none)
        return self._stations[key]

    # ── earlier prices ──
    def _near(self, c, rows):
        """Within a year, the last one before the charge first: a price paid
        later may already belong to a new tariff."""
        rows = [r for r in rows if r.id != c.id and abs((r.date - c.date).days) <= NEAR_DAYS]
        return sorted(rows, key=lambda r: (r.date > c.date, abs((r.date - c.date).days),
                                           -(r.id or 0)))

    def same_spot(self, c, kind):
        if not charge_places.valid(c.location_lat, c.location_lon):
            return None
        rows = [r for r in self.confirmed if r.charge_type == kind
                and charge_places.valid(r.location_lat, r.location_lon)
                and abs(r.location_lat - c.location_lat) < 0.002
                and charge_places.distance_m(c.location_lat, c.location_lon,
                                             r.location_lat, r.location_lon)
                <= charge_places.SAME_SPOT_M]
        return next(iter(self._near(c, rows)), None)

    def at_operator(self, c, kind, operator):
        if not operator:
            return None
        rows = [r for r in self.confirmed if r.charge_type == kind and r.operator
                and self.same_name(r.operator, operator)]
        return next(iter(self._near(c, rows)), None)

    def same_name(self, a, b):
        key = (a, b)
        if key not in self._same:
            self._same[key] = _om.same(a, b)
        return self._same[key]

    def own_usual(self, c, kind):
        prices = [r.eur_per_kwh for r in self._near(c, [r for r in self.confirmed
                                                        if r.charge_type == kind])]
        return round(statistics.median(prices), 2) if len(prices) >= MIN_OWN else None


def _per_kwh(res, kwh):
    """What a priced tariff result comes to per kWh, fees included."""
    if res['status'] != 'priced':
        return None
    if res['total'] is not None and kwh:
        return round(res['total'] / kwh, 4)
    return res['per_kwh']


def _private_word(c):
    """'home' / 'work' when the entry says so itself."""
    from services import geo_region
    from services.i18n import t
    src = c.operator_source or ''
    if src in ('home', 'work'):
        return src
    if c.wallbox_charge_id:
        return 'home'
    words = {(c.operator or '').strip().lower(), (c.location_name or '').strip().lower()} - {''}
    if not words:
        return None
    for kind, key in (('home', 'set.op_home_private'), ('work', 'set.op_work')):
        names = {(AppConfig.get(f'{kind}_label') or kind).strip().lower(), kind,
                 t(key).strip().lower(), t(f'pest.kind_{kind}').strip().lower()}
        if words & names or words & geo_region.place_words(kind):
            return kind
    return None


def estimate(c, book, battery_kwh=None, efficiency=None):
    """``{'eur', 'quality', 'basis'}`` for a charge, None when there is
    nothing to go on (no day)."""
    if c.date is None:
        return None
    kind = c.charge_type if c.charge_type in ('AC', 'DC', 'PV') else 'AC'
    kwh, _ = energy(c, battery_kwh, efficiency)

    def out(eur, quality, code, **basis):
        if eur is None:
            return None
        return {'eur': round(float(eur), 4), 'quality': quality,
                'basis': dict({k: v for k, v in basis.items() if v not in (None, '')}, code=code)}

    def usual(use, quality, code, **basis):
        eur, cc = charge_prices.usual_in(book.currency, book.country(c), use, c.date)
        return out(eur, quality, code, use=use, country=cc, **basis)

    if kind == 'PV':
        return out(book.pv, 'sure', 'pv') if book.pv else out(0, 'rough', 'pv_free')
    private = _private_word(c) if kind == 'AC' else None
    place = charge_places.place_at(c.location_lat, c.location_lon, label=private,
                                   known=book.places)
    priced = charge_places.price_at(c.location_lat, c.location_lon, kind, label=private,
                                    known=book.places)
    name = place['name'] if place else None
    was = basis_of(c).get('code') if c.cost_estimated else None
    own = None
    if kind == 'AC' and (private == 'home' or (place and place['kind'] == 'home')):
        there = charge_places.place_at(c.location_lat, c.location_lon, known=book.places)
        if there is None or there['kind'] == 'home':        # another named place has another meter
            own = book.home.on(_start(c), kwh, book.pricing.duration_minutes(c))
    if priced and not (own and was not in ('place', 'place_assumed')
                       and (own['dated'] or priced['estimated'])):
        return out(priced['eur'], 'likely' if priced['estimated'] else 'sure',
                   'place_assumed' if priced['estimated'] else 'place', place=priced['name'])
    before = book.same_spot(c, kind)
    if before is not None and not (own and was != 'same_place'):
        return out(before.eur_per_kwh, 'likely', 'same_place', day=before.date.isoformat(),
                   place=name)
    if own:
        return out(own['eur'], 'sure' if own['dated'] else 'likely', 'home_own',
                   place=name or charge_places.name_of('home'), since=own['since'])
    if place and place['kind'] in ('home', 'work') and kind == 'AC':
        private = place['kind']
    if private == 'home':
        other = charge_places.price_at(c.location_lat, c.location_lon, kind, known=book.places)
        if other:                               # called "home", but it is a second one with its own price
            return out(other['eur'], 'likely' if other['estimated'] else 'sure',
                       'place_assumed' if other['estimated'] else 'place', place=other['name'])
    if private:
        return usual(private, 'likely', private,
                     place=name or charge_places.name_of(private))

    # ── a public charger ──
    station, none_near = book.station(c, kind)
    operator = (c.operator or '').strip() or (station or {}).get('operator')
    if operator:
        res = book.pricing.price_charge(None, day=_start(c), operator=operator, kind=kind,
                                        kwh=kwh, duration_min=book.pricing.duration_minutes(c),
                                        idle_min=0)
        hit = out(_per_kwh(res, kwh), 'sure', 'tariff', operator=operator) if res['status'] == 'priced' else None
        if hit:
            return hit
        last = book.at_operator(c, kind, operator)
        if last is not None:
            return out(last.eur_per_kwh, 'likely', 'operator', operator=operator,
                       day=last.date.isoformat())
        cards = []
        for tariff in book.tariffs:
            r = book.pricing.price_charge(None, tariff=tariff, day=_start(c), operator=operator,
                                          kind=kind, kwh=kwh, idle_min=0,
                                          duration_min=book.pricing.duration_minutes(c))
            if r['status'] == 'priced' and _per_kwh(r, kwh) and r['currency'] == book.currency:
                cards.append((_per_kwh(r, kwh), tariff.name))
        if len(cards) == 1:
            return out(cards[0][0], 'likely', 'card', operator=operator, card=cards[0][1])
        published = (station or {}).get('price')
        if published and (not c.operator or book.same_name(c.operator, station['operator'])):
            eur = charge_prices.convert(published['per_kwh'], published['currency'],
                                        book.currency, c.date)
            if eur:
                return out(eur, 'likely', 'station', operator=operator)
        return usual(_use(kind), 'rough', 'public', operator=operator)

    # ── nobody knows where ──
    own = book.own_usual(c, kind)
    if kind == 'DC':
        return out(own, 'likely', 'own_usual', use='dc') or usual('dc', 'rough', 'public')
    if place is None and station is None and none_near is not False \
            and not any(p['kind'] == 'home' for p in book.places) \
            and not (was == 'own_usual' and own is not None and not none_near):
        # nobody said where home is, and nothing speaks for a public charger
        mine = book.home.on(_start(c), kwh, book.pricing.duration_minutes(c))
        if mine:
            return out(mine['eur'], 'rough', 'home_guess', since=mine['since'])
    if none_near:
        return usual('home', 'rough', 'house')
    return out(own, 'likely', 'own_usual', use='ac') or usual('home', 'rough', 'house')


def _start(c):
    if c.charge_hour is None:
        return c.date
    return datetime(c.date.year, c.date.month, c.date.day, int(c.charge_hour) % 24,
                    int(c.charge_start_min or 0) % 60)


def apply(c, est, battery_kwh=None, efficiency=None) -> bool:
    """Write an estimate onto a charge that :func:`wants` one."""
    kwh, derived = energy(c, battery_kwh, efficiency)
    basis = dict(est['basis'])
    if derived:
        basis['kwh'] = kwh
    text = json.dumps(basis, ensure_ascii=False, sort_keys=True)
    gross = None if kwh is None else est['eur'] * kwh + (c.start_fee_eur or 0) + (c.blocking_fee_eur or 0)
    total = None if gross is None else round(max(gross - (c.discount_eur or 0), 0.0), 2)
    if (c.cost_estimated and c.price_source == SOURCE and c.price_basis_json == text
            and c.price_quality == est['quality'] and c.eur_per_kwh == est['eur']
            and c.total_cost == total):
        return False
    c.__dict__['_estimate_write'] = True
    c.eur_per_kwh = est['eur']
    c.total_cost = total
    c.gross_cost = round(gross, 2) if gross is not None and c.discount_eur else None
    c.price_source = SOURCE
    c.cost_estimated = True
    c.price_quality = est['quality']
    c.price_basis_json = text
    return True


def _figures(fn, vid, default=None):
    try:
        return fn(vid) if fn else default
    except Exception:
        logger.debug('vehicle figure unavailable', exc_info=True)
        return default


def _open():
    """The charges nobody priced (with an estimate or empty)."""
    return Charge.query.filter(Charge.invoice_mark.is_(None) | (Charge.invoice_mark == ''),
                               db.or_(Charge.cost_estimated.is_(True),
                                      db.and_(Charge.eur_per_kwh.is_(None),
                                              Charge.total_cost.is_(None))))


_READ = ('id', 'vehicle_id', 'date', 'charge_hour', 'charge_start_min', 'charge_end_hour',
         'charge_end_min', 'charge_type', 'kwh_loaded', 'soc_from', 'soc_to', 'start_fee_eur',
         'blocking_fee_eur', 'discount_eur', 'location_lat', 'location_lon', 'location_name',
         'operator', 'operator_source', 'wallbox_charge_id', 'odometer')


def preview(battery_kwh_fn=None, efficiency_fn=None) -> list:
    """The estimates as :func:`refresh` would write them, on copies of the
    charges: nothing is stored. For :func:`summary`."""
    book, cars, out = Book(), {}, []
    for c in _open().all():
        vid = c.vehicle_id
        if vid not in cars:
            cars[vid] = (_figures(battery_kwh_fn, vid), _figures(efficiency_fn, vid))
        est = estimate(c, book, *cars[vid])
        if est is None:
            continue
        copy = SimpleNamespace(cost_estimated=False, price_source=None, **{k: getattr(c, k) for k in _READ})
        apply(copy, est, *cars[vid])
        out.append(copy)
    return out


def refresh(battery_kwh_fn=None, efficiency_fn=None, *, days=None, ids=None) -> int:
    """Estimate every charge without a price, renew the estimates that are
    there. ``days`` / ``ids`` limit it. Idempotent; returns how many changed."""
    now = mode()
    if now == 'wait':
        return 0
    q = _open()
    if days is not None:
        q = q.filter(Charge.date >= date.today() - timedelta(days=int(days)))
    if ids is not None:
        q = q.filter(Charge.id.in_(list(ids)))
    rows = q.all()
    if not rows:
        return 0
    n = 0
    if now == 'off':
        n = sum(clear(c) for c in rows)
    else:
        book, cars, todo = Book(), {}, []
        for c in rows:
            vid = c.vehicle_id
            if vid not in cars:
                cars[vid] = (_figures(battery_kwh_fn, vid), _figures(efficiency_fn, vid))
            todo.append((c, estimate(c, book, *cars[vid])))
        log = _before_switch(todo)
        for c, est in todo:
            if est is None:
                n += clear(c)
            else:
                n += apply(c, est, *cars[c.vehicle_id])
        if log:
            _after_switch(log)
    if n:
        db.session.commit()
    return n


def _before_switch(todo):
    """The first time estimates change from the usual price of the country to
    the user's price at home: a copy of the database, and what they were."""
    if AppConfig.get(SWITCHED):
        return None
    rows = [c for c, est in todo if est and est['basis']['code'] in ('home_own', 'home_guess')
            and c.cost_estimated and basis_of(c).get('code') in ('home', 'house')]
    if not rows:
        return None
    from services import tariff_store
    return {'at': datetime.now().isoformat(timespec='seconds'), 'backup': tariff_store.backup_db('home-price'),
            'charges': rows, 'rows': [{'id': c.id, 'old': [c.eur_per_kwh, c.total_cost]} for c in rows]}


def _after_switch(log):
    for c, row in zip(log.pop('charges'), log['rows']):
        row['new'] = [c.eur_per_kwh, c.total_cost]
    before, after = (round(sum(r[k][1] or 0 for r in log['rows']), 2) for k in ('old', 'new'))
    logger.info('price estimates: %d charge(s) now with the own price at home instead of the usual one '
                '(%.2f -> %.2f); backup %s', len(log['rows']), before, after, log['backup'] or '-')
    AppConfig.set(SWITCHED, json.dumps(dict(log, before=before, after=after)))    # commits, together with the prices


def daily(battery_kwh_fn=None, efficiency_fn=None, *, days=3) -> int:
    """After a reading of the car: the last days, once a day everything
    (borders, station data and rates of the day may have arrived since)."""
    today = date.today().isoformat()
    full = AppConfig.get('price_estimates_day') != today
    n = refresh(battery_kwh_fn, efficiency_fn, days=None if full else days)
    if full:
        AppConfig.set('price_estimates_day', today)
    return n


# ── telling ───────────────────────────────────────────────────────────
def basis_of(c) -> dict:
    try:
        d = json.loads(c.price_basis_json or '{}')
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


@lru_cache(maxsize=1)
def _names() -> dict:
    path = os.path.join(os.path.dirname(charge_prices.FILE), 'country_names.json')
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def country_name(cc) -> str:
    from services.i18n import get_language, t
    if cc in (None, '', 'WORLD', 'EU'):
        return t('pest.country_eu' if cc == 'EU' else 'pest.country_world')
    names = _names()
    return names.get(get_language(), names['en']).get(cc, cc)


def why(c) -> str:
    """One sentence for a charge: "Estimated: …" in the active language."""
    from services.i18n import t
    text = reason(c)
    return t('pest.why', why=text) if text else ''


def reason(c) -> str:
    """What the estimate rests on, in the active language."""
    from services.i18n import t
    b = basis_of(c)
    code = b.get('code')
    if not code:
        return ''
    return t(f'pest.why_{code}', place=b.get('place') or t('pest.this_place'),
             operator=b.get('operator') or '', card=b.get('card') or '',
             country=country_name(b.get('country')),
             kind=t('pest.dc' if b.get('use') == 'dc' or c.charge_type == 'DC' else 'pest.ac'))


def estimated_sum(charges) -> float:
    """The part of the charges' cost that is only estimated."""
    return round(sum(float(c.total_cost or 0) for c in charges
                     if getattr(c, 'cost_estimated', False)), 2)


def priced_kwh(charges) -> float:
    """The energy the cost of these charges was worked out with, for a price
    per kWh. An estimated charge without kWh in its entry has it from the
    state of charge: its cost must not be divided by the others' energy."""
    return sum(float(c.kwh_loaded or (basis_of(c).get('kwh') if getattr(c, 'cost_estimated', False) else 0) or 0)
               for c in charges)


# ── confirming ────────────────────────────────────────────────────────
_STATE = ('eur_per_kwh', 'total_cost', 'gross_cost', 'kwh_loaded', 'price_source', 'needs_review',
          'review_reason', 'notes', 'operator', 'operator_source', 'operator_confidence',
          'start_fee_eur', 'blocking_fee_eur', 'tariff_id', 'tariff_price_id',
          'price_snapshot_json')
PLACE_REASONS = ('operator_guess', 'price_unknown', 'duration_unknown', 'kwh_unknown',
                 'place_unknown')


def _settle(c, eur, battery_kwh=None, efficiency=None):
    """A price a person stands behind."""
    from services import tariff_store
    from services.charge_kind import _drop_tariff_fees
    kwh, derived = energy(c, battery_kwh, efficiency)
    clear(c)
    _drop_tariff_fees(c)
    tariff_store.stamp_charge(c, None, None)
    if derived:
        c.kwh_loaded = kwh
    c.eur_per_kwh = float(eur)
    c.price_source = 'manual'
    c.calculate_cost()
    left = [r for r in (c.review_reason or '').split(',')
            if r and r != 'ok' and r not in PLACE_REASONS]
    c.review_reason = ','.join(left) or 'ok'


def neighbours(c) -> list:
    """The other charges at the same place that wait for a price."""
    kind = c.charge_type if c.charge_type in ('AC', 'DC') else 'AC'
    place = charge_places.place_at(c.location_lat, c.location_lon)
    if not charge_places.valid(c.location_lat, c.location_lon):
        return []
    out = []
    for r in Charge.query.filter(Charge.id != c.id, Charge.location_lat.isnot(None),
                                 Charge.location_lon.isnot(None),
                                 db.or_(Charge.cost_estimated.is_(True),
                                        db.and_(Charge.eur_per_kwh.is_(None),
                                                Charge.total_cost.is_(None)))).all():
        if not wants(r) or (r.charge_type or 'AC') != kind \
                or not charge_places.valid(r.location_lat, r.location_lon):
            continue
        spot = (place['lat'], place['lon'], 200.0) if place else \
            (c.location_lat, c.location_lon, charge_places.SAME_SPOT_M)
        if charge_places.distance_m(spot[0], spot[1], r.location_lat, r.location_lon) <= spot[2]:
            out.append(r)
    return out


def confirm(c, eur, also=(), battery_kwh_fn=None, efficiency_fn=None) -> int:
    """The user's price for a charge, on request for others at its place too
    (only those nobody priced). One step can be taken back (:func:`undo`).
    Returns how many were set."""
    from services.charge_kind import confirm_entry
    done = []
    for r in [c, *also]:
        if r is not c and not wants(r):
            continue
        done.append({'id': r.id, 'old': {k: getattr(r, k) for k in _STATE},
                     'estimated': bool(r.cost_estimated)})
        _settle(r, eur, _figures(battery_kwh_fn, r.vehicle_id),
                _figures(efficiency_fn, r.vehicle_id))
        done[-1]['eur'] = r.eur_per_kwh
    if c.needs_review and c.review_reason in (None, '', 'ok'):
        confirm_entry(c)
    db.session.commit()
    AppConfig.set(UNDO, json.dumps({'at': datetime.now().isoformat(timespec='seconds'),
                                    'eur': float(eur), 'rows': done}))
    return len(done)


def last_step():
    try:
        d = json.loads(AppConfig.get(UNDO, '') or '')
        return d if isinstance(d, dict) and d.get('rows') else None
    except (TypeError, ValueError):
        return None


def undo() -> int:
    """Take back the last :func:`confirm`; charges changed since stay."""
    step, n = last_step(), 0
    for row in (step or {}).get('rows', ()):
        c = db.session.get(Charge, row.get('id'))
        if c is None or c.cost_estimated or c.invoice_mark or c.eur_per_kwh != row.get('eur') \
                or c.price_source != 'manual':
            continue
        for k in _STATE:
            setattr(c, k, row['old'].get(k))
        if row.get('estimated'):
            c.eur_per_kwh = c.total_cost = c.gross_cost = c.price_source = None
        n += 1
    db.session.commit()
    AppConfig.set(UNDO, '')
    return n


# ── the overview ──────────────────────────────────────────────────────
def summary(charges=None) -> dict:
    """What is estimated right now, grouped by what it rests on."""
    rows = [c for c in (charges if charges is not None else
                        Charge.query.filter(Charge.cost_estimated.is_(True)).all())
            if c.cost_estimated]
    groups = {}
    for c in rows:
        b = basis_of(c)
        key = (reason(c), c.price_quality, c.charge_type or 'AC')
        g = groups.setdefault(key, {'why': key[0][:1].upper() + key[0][1:], 'quality': key[1], 'type': key[2], 'n': 0,
                                    'kwh': 0.0, 'eur': 0.0, 'lo': c.eur_per_kwh,
                                    'hi': c.eur_per_kwh, 'code': b.get('code'), 'charge_id': c.id,
                                    'last': c.date})
        g['n'] += 1
        g['kwh'] += float(c.kwh_loaded or b.get('kwh') or 0)
        g['eur'] += float(c.total_cost or 0)
        g['lo'], g['hi'] = min(g['lo'], c.eur_per_kwh), max(g['hi'], c.eur_per_kwh)
        if c.date and (g['last'] is None or c.date >= g['last']):
            g['last'], g['charge_id'] = c.date, c.id
    out = sorted(groups.values(), key=lambda g: (-g['eur'], -g['n']))
    return {'n': len(rows), 'eur': round(sum(g['eur'] for g in out), 2),
            'kwh': round(sum(g['kwh'] for g in out), 1), 'groups': out}
