# -*- coding: utf-8 -*-
"""Routes of the estimated prices and the named charging places.

* ``GET  /api/charges/<id>/price``      what the price dialog shows
* ``POST /api/charges/<id>/price``      the user's price, on request for the
                                        place and every open charge there
* ``POST /api/charges/<id>/accept``     an entry filled in by the app is right
* ``POST /api/charges/<id>/operator``   which of the stations nearby it was
* ``POST /api/places``                  name a place / give it a price
* ``POST /api/places/forget``           drop the price of a place
* ``POST /api/price-estimates``         switch the estimates on or off
* ``POST /api/price-estimates/undo``    take the last confirmation back

After every change that a price can rest on (charges, tariffs, places,
settings, imports) the estimates are worked out again, in the same request.
"""
from __future__ import annotations

import logging

from flask import g, jsonify, request

from models.database import AppConfig, Charge, db
from services import charge_places, price_estimate

logger = logging.getLogger(__name__)

# Requests that change something an estimate rests on.
_TOUCHES = ('/input', '/edit', '/delete', '/settings', '/pricing', '/import', '/api/import',
            '/api/charge', '/api/locations', '/api/places', '/api/price-estimates', '/api/invoice',
            '/invoices', '/discounts', '/api/operator', '/api/tariff', '/api/trips',
            '/api/wallbox', '/api/data-act', '/api/discounts', '/vehicles', '/api/vehicles',
            '/start')


def _num(v):
    try:
        f = float(str(v).strip().replace(',', '.'))
    except (TypeError, ValueError):
        return None
    return f if f == f and 0 <= f < charge_places.MAX_PRICE else None


def free_kinds(c, known=None) -> list:
    """What this spot can be called: home and work only when they are not
    already somewhere else (naming one must never move the other)."""
    if not charge_places.valid(c.location_lat, c.location_lon):
        return []
    known = charge_places.places() if known is None else known
    here = charge_places.place_at(c.location_lat, c.location_lon, known=known)
    if here:
        return [here['kind']]
    taken = {p['kind'] for p in known}
    return [k for k in charge_places.KINDS
            if k == 'favorite' or (k not in taken and c.charge_type != 'DC')]


def register(app, *, battery_kwh_fn, efficiency_fn):
    @app.route('/api/charges/<int:charge_id>/price', methods=['GET'])
    def api_charge_price(charge_id):
        c = db.get_or_404(Charge, charge_id)
        kwh, derived = price_estimate.energy(c, battery_kwh_fn(c.vehicle_id),
                                             efficiency_fn(c.vehicle_id))
        known = charge_places.places()
        here = charge_places.place_at(c.location_lat, c.location_lon, known=known)
        others = price_estimate.neighbours(c)
        kinds = free_kinds(c, known)
        guess = here['kind'] if here else None
        if guess is None and kinds and c.charge_type != 'DC':
            guess = charge_places.looks_like([c, *others])
            guess = guess if guess in kinds else None
        candidates = []
        if c.needs_review and c.operator_confidence == 'guess' \
                and charge_places.valid(c.location_lat, c.location_lon):
            from services import operator_detect, station_data
            hit = station_data.lookup(c.location_lat, c.location_lon,
                                      c.charge_type if c.charge_type in ('AC', 'DC') else None,
                                      fetch='never', used=operator_detect.used_before)
            candidates = (hit or {}).get('candidates') or []
        return jsonify({
            'id': c.id, 'date': c.date.isoformat() if c.date else None, 'type': c.charge_type,
            'estimated': bool(c.cost_estimated), 'eur': c.eur_per_kwh, 'total': c.total_cost,
            'kwh': kwh, 'kwh_derived': derived, 'why': price_estimate.why(c),
            'quality': c.price_quality if c.cost_estimated else None,
            'name': c.location_name, 'operator': c.operator, 'candidates': candidates[:6],
            'place': {'kind': here['kind'], 'name': here['name']} if here else None,
            'kinds': kinds, 'guess': guess, 'others': len(others),
            'others_kwh': round(sum(price_estimate.energy(
                r, battery_kwh_fn(r.vehicle_id), efficiency_fn(r.vehicle_id))[0] or 0
                for r in others), 1),
        })

    @app.route('/api/charges/<int:charge_id>/price', methods=['POST'])
    def api_charge_price_set(charge_id):
        c = db.get_or_404(Charge, charge_id)
        data = request.get_json(silent=True) or {}
        eur = _num(data.get('eur'))
        if eur is None:
            return jsonify({'error': 'invalid_price'}), 400
        kind = data.get('place') or ''
        if kind and kind not in free_kinds(c):
            return jsonify({'error': 'place_taken'}), 409
        if kind:
            here = charge_places.place_at(c.location_lat, c.location_lon)
            charge_places.save(kind, here['lat'] if here else c.location_lat,
                               here['lon'] if here else c.location_lon,
                               name=data.get('name'), eur=eur,
                               charge_type=c.charge_type or '')
        also = price_estimate.neighbours(c) if data.get('all') else ()
        n = price_estimate.confirm(c, eur, also, battery_kwh_fn, efficiency_fn)
        return jsonify({'ok': True, 'set': n, 'total': c.total_cost})

    @app.route('/api/charges/<int:charge_id>/accept', methods=['POST'])
    def api_charge_accept(charge_id):
        c = db.get_or_404(Charge, charge_id)
        if c.cost_estimated or c.eur_per_kwh is None:
            return jsonify({'error': 'no_price'}), 409
        from services.charge_kind import confirm_entry
        confirm_entry(c)
        db.session.commit()
        return jsonify({'ok': True})

    @app.route('/api/charges/<int:charge_id>/operator', methods=['POST'])
    def api_charge_operator(charge_id):
        c = db.get_or_404(Charge, charge_id)
        name = str((request.get_json(silent=True) or {}).get('operator') or '').strip()[:64]
        if not name:
            return jsonify({'error': 'invalid_operator'}), 400
        from services import tariff_pricing
        from services.charge_kind import CONFIRMED_SOURCE
        c.operator = tariff_pricing.provider_name(name)[:64]
        c.operator_source, c.operator_confidence = CONFIRMED_SOURCE, 'sure'
        c.review_reason = ','.join(r for r in (c.review_reason or '').split(',')
                                   if r and r != 'operator_guess') or 'ok'
        if c.price_source not in tariff_pricing.SKIP_SOURCES:
            price_estimate.clear(c)
            c.tariff_id = None
            res = tariff_pricing.price_charge(c)
            if res['status'] == 'priced':
                tariff_pricing.apply_price(c, res, battery_kwh_fn(c.vehicle_id),
                                           efficiency_fn(c.vehicle_id))
            elif c.price_source in ('tariff', 'flat', 'place'):
                # the price of the station it was not
                c.eur_per_kwh = c.total_cost = c.gross_cost = c.price_source = None
        db.session.commit()
        price_estimate.refresh(battery_kwh_fn, efficiency_fn, ids=[c.id])
        return jsonify({'ok': True, 'operator': c.operator, 'eur': c.eur_per_kwh,
                        'estimated': bool(c.cost_estimated)})

    @app.route('/api/places', methods=['GET', 'POST'])
    def api_places():
        if request.method == 'GET':
            return jsonify({'places': charge_places.places()})
        data = request.get_json(silent=True) or {}
        lat, lon = data.get('lat'), data.get('lon')
        c = None
        if data.get('charge_id') is not None:
            c = db.get_or_404(Charge, int(data['charge_id']))
            lat, lon = c.location_lat, c.location_lon
            if data.get('kind') not in free_kinds(c):
                return jsonify({'error': 'place_taken'}), 409
        eur = data.get('eur')
        if eur not in (None, ''):
            eur = _num(eur)
            if eur is None:
                return jsonify({'error': 'invalid_price'}), 400
        else:
            eur = None
        try:
            place = charge_places.save(data.get('kind'), lat, lon, name=data.get('name'), eur=eur,
                                       estimated=bool(data.get('estimated')),
                                       charge_type=data.get('type') or '')
        except ValueError as e:
            return jsonify({'error': f'invalid_{e}'}), 400
        return jsonify({'ok': True, 'place': place})

    @app.route('/api/places/forget', methods=['POST'])
    def api_places_forget():
        data = request.get_json(silent=True) or {}
        ok = charge_places.forget_price(data.get('kind'), data.get('index'))
        return (jsonify({'ok': True}), 200) if ok else (jsonify({'error': 'not_found'}), 404)

    @app.route('/api/price-estimates', methods=['POST'])
    def api_price_estimates():
        on = bool((request.get_json(silent=True) or {}).get('on'))
        AppConfig.set(price_estimate.SWITCH, '1' if on else '0')
        n = price_estimate.refresh(battery_kwh_fn, efficiency_fn)
        return jsonify({'ok': True, 'on': on, 'changed': n})

    @app.route('/api/price-estimates/undo', methods=['POST'])
    def api_price_estimates_undo():
        return jsonify({'ok': True, 'restored': price_estimate.undo()})

    @app.before_request
    def _estimates_learn_country():
        # The very first browser says which country and currency this is; the
        # charges read before it (first start) were estimated without either.
        if g.get('region_learned'):
            try:
                price_estimate.refresh(battery_kwh_fn, efficiency_fn)
            except Exception as e:
                db.session.rollback()
                logger.warning('price estimates not renewed: %s', e)

    @app.after_request
    def _estimates_follow(response):
        if request.method not in ('POST', 'PUT', 'PATCH', 'DELETE') or response.status_code >= 400 \
                or not request.path.startswith(_TOUCHES):
            return response
        try:
            db.session.rollback()       # never commit what the route gave up on
            price_estimate.refresh(battery_kwh_fn, efficiency_fn)
        except Exception as e:
            db.session.rollback()
            logger.warning('price estimates not renewed: %s', e)
        return response

    app.jinja_env.globals['price_why'] = price_estimate.why
    app.jinja_env.globals['price_estimates_on'] = price_estimate.enabled
