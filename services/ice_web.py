# -*- coding: utf-8 -*-
"""Routes and page helpers of the comparison fuel car.

* ``GET  /api/ice/suggest``         profile of the electric car + 3 suggestions
                                    (starts the first fetch when there is no table)
* ``GET  /api/ice/search?q=``       free search in the downloaded catalogue
* ``POST /api/ice/choose``          take a suggestion for a car (dashboard hint)
* ``POST /api/ice/hint``            "no thanks" for the dashboard hint
* ``GET  /api/ice/catalog``         catalogue status (Settings)
* ``POST /api/ice/catalog/update``  check the source now (runs in the background)
* ``POST /api/ice/catalog/auto``    monthly check on/off
* ``POST /api/ice/catalog/restore`` swap the previous table back in

``ref_lines`` and ``hint`` feed the dashboard: the line under the CO2 chart
that names the comparison car, and the one-time, dismissable suggestion for
a car that never had one chosen. A value somebody set stays untouched until
they press "take it".
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime

from flask import jsonify, request

logger = logging.getLogger(__name__)

HINT_KEY = 'ice_hint_done_v%d'
_update_lock = threading.Lock()
_update_running = {'on': False}
_hint_cache = {}


def _num(v):
    try:
        x = float(str(v).replace(',', '.'))
    except (TypeError, ValueError):
        return None
    return x if x > 0 else None


def run_update_async(app) -> bool:
    """Start one update in the background; False when one is running."""
    from services import ice_catalog as IC
    with _update_lock:
        if _update_running['on']:
            return False
        _update_running['on'] = True

    def _run():
        try:
            with app.app_context():
                IC.update(force=True)
        finally:
            _update_running['on'] = False

    threading.Thread(target=_run, daemon=True, name='ice-catalog-update').start()
    return True


KICK_AFTER_S = 600   # a failed first fetch is retried from the dialog after 10 min
KICK_UNDER_TESTS = {'on': False}


def kick_if_empty(app) -> bool:
    """No table yet (first run, the background loop still waiting): start
    the first fetch now, so the dialog can show suggestions within seconds.
    Not when switched off, not twice, not right after a failed attempt."""
    import sys
    from services import ice_catalog as IC
    if 'pytest' in sys.modules and not KICK_UNDER_TESTS['on']:
        return False                      # no network from the test runner
    if _update_running['on'] or IC.rows() or not IC.auto_enabled():
        return False
    last = IC.status().get('checked_at')
    if last:
        try:
            if (datetime.now() - datetime.fromisoformat(last)).total_seconds() < KICK_AFTER_S:
                return False
        except ValueError:
            pass
    return run_update_async(app)


def suggestions_for(vehicle, **overrides):
    from services import ice_catalog as IC
    from services import ice_suggest as IS
    prof = IS.ev_profile(vehicle, **overrides)
    return prof, IS.suggest(prof, IC.rows())


def ref_lines(vehicles):
    """What each car is compared with: ``[{name, label, g_km, kind}]``.
    kind: 'catalog' (a named fuel car), 'manual' (a typed value),
    'default' (the EU mean)."""
    from services.vehicle_figures import fossil_g_per_km, FOSSIL_DEFAULT_G_PER_KM
    out = []
    for v in vehicles:
        g = fossil_g_per_km(v)
        if v.fossil_ref_source == 'catalog' and v.fossil_ref_label and v.fossil_co2_per_km:
            kind, label = 'catalog', v.fossil_ref_label
        elif v.fossil_co2_per_km or abs(g - FOSSIL_DEFAULT_G_PER_KM) > 0.5:
            kind, label = 'manual', None
        else:
            kind, label = 'default', None
        out.append({'name': v.name, 'label': label, 'g_km': g, 'kind': kind})
    return out


def hint(vehicle):
    """The one-time suggestion for the dashboard, or None.

    Only for a car whose comparison was never picked from the catalogue,
    only once (until "no thanks" or "take it"), only when the catalogue is
    there and has something to say.
    """
    from models.database import AppConfig
    from services import ice_catalog as IC
    if vehicle is None or vehicle.is_archived:
        return None
    if vehicle.fossil_ref_source == 'catalog':
        return None
    if AppConfig.get(HINT_KEY % vehicle.id):
        return None
    st = IC.paths()['file']
    try:
        import os
        mt = os.stat(st).st_mtime_ns
    except OSError:
        return None
    key = (vehicle.id, mt, vehicle.brand, vehicle.model, vehicle.power_kw,
           vehicle.curb_kg, vehicle.battery_kwh, vehicle.battery_kwh_gross)
    if key in _hint_cache:
        sugg = _hint_cache[key]
    else:
        try:
            _prof, sugg = suggestions_for(vehicle)
        except Exception:  # noqa: BLE001 - a hint must never break the dashboard
            logger.debug('ice hint failed', exc_info=True)
            sugg = []
        _hint_cache.clear()
        _hint_cache[key] = sugg
    if not sugg:
        return None
    from services.vehicle_figures import fossil_g_per_km
    return {'vehicle_id': vehicle.id, 'vehicle_name': vehicle.name,
            'current_g_km': fossil_g_per_km(vehicle),
            'suggestions': sugg[:3]}


def register(app):
    from models.database import db, AppConfig, Vehicle
    from services import ice_catalog as IC

    def _vehicle(raw):
        try:
            vid = int(raw)
        except (TypeError, ValueError):
            return None
        return db.session.get(Vehicle, vid)

    @app.route('/api/ice/suggest')
    def api_ice_suggest():
        a = request.args
        veh = _vehicle(a.get('vehicle_id'))
        over = {}
        for k in ('brand', 'model'):
            if k in a:
                over[k] = (a.get(k) or '').strip()
        if a.get('variant'):
            over['variant'] = a.get('variant')
        for k in ('power_kw', 'curb_kg', 'battery_kwh'):
            if a.get(k):
                over[k] = _num(a.get(k))
        try:
            prof, sugg = suggestions_for(veh, **over)
        except Exception as exc:  # noqa: BLE001
            logger.warning('ice suggest failed: %s', exc)
            prof, sugg = {}, []
        cur = None
        if veh is not None:
            cur = {'g_km': veh.fossil_co2_per_km, 'label': veh.fossil_ref_label,
                   'source': veh.fossil_ref_source}
        try:
            kick_if_empty(app)
        except Exception as exc:  # noqa: BLE001
            logger.debug('ice catalogue kick failed: %s', exc)
        cat = IC.status()
        cat['running'] = _update_running['on']
        return jsonify({'profile': prof, 'suggestions': sugg, 'current': cur,
                        'catalog': cat})

    @app.route('/api/ice/search')
    def api_ice_search():
        try:
            res = IC.search(request.args.get('q', ''), limit=12)
        except Exception as exc:  # noqa: BLE001
            logger.warning('ice search failed: %s', exc)
            res = []
        return jsonify({'results': res})

    @app.route('/api/ice/choose', methods=['POST'])
    def api_ice_choose():
        d = request.get_json(silent=True) or {}
        veh = _vehicle(d.get('vehicle_id'))
        g = _num(d.get('co2_g_km'))
        label = str(d.get('label') or '').strip()[:120]
        if veh is None:
            return jsonify({'ok': False, 'error': 'vehicle'}), 404
        if not g or g > 1000 or not label:
            return jsonify({'ok': False, 'error': 'value'}), 400
        veh.fossil_co2_per_km = round(g, 0)
        veh.fossil_ref_label = label
        veh.fossil_ref_source = 'catalog'
        AppConfig.set(HINT_KEY % veh.id, datetime.now().isoformat(timespec='seconds'))
        db.session.commit()
        return jsonify({'ok': True})

    @app.route('/api/ice/hint', methods=['POST'])
    def api_ice_hint():
        d = request.get_json(silent=True) or {}
        veh = _vehicle(d.get('vehicle_id'))
        if veh is None:
            return jsonify({'ok': False}), 404
        AppConfig.set(HINT_KEY % veh.id, datetime.now().isoformat(timespec='seconds'))
        return jsonify({'ok': True})

    @app.route('/api/ice/catalog')
    def api_ice_catalog():
        st = IC.status()
        st['running'] = _update_running['on']
        return jsonify(st)

    @app.route('/api/ice/catalog/update', methods=['POST'])
    def api_ice_catalog_update():
        started = run_update_async(app)
        return jsonify({'ok': True, 'started': started}), 202

    @app.route('/api/ice/catalog/auto', methods=['POST'])
    def api_ice_catalog_auto():
        d = request.get_json(silent=True) or {}
        AppConfig.set('ice_catalog_auto', 'true' if d.get('on') else 'false')
        return jsonify({'ok': True, 'auto': IC.auto_enabled()})

    @app.route('/api/ice/catalog/restore', methods=['POST'])
    def api_ice_catalog_restore():
        ok = IC.restore_backup()
        return jsonify({'ok': ok}), (200 if ok else 409)
