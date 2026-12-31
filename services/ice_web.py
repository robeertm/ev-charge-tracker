# -*- coding: utf-8 -*-
"""Routes and page helpers of the comparison fuel car.

* ``GET  /api/ice/suggest``         profile of the electric car + 3 suggestions
  (``POST`` also fetches the catalogue when there is none yet)
                                    (starts the first fetch when there is no table)
* ``GET  /api/ice/search?q=``       free search in the downloaded catalogue
* ``POST /api/ice/choose``          take a suggestion for a car (dashboard hint)
* ``POST /api/ice/hint``            "no thanks" for the dashboard hint
* ``POST /api/ice/reset``           back to the EU mean (stays that way)
* ``GET  /api/ice/catalog``         catalogue status (Settings)
* ``POST /api/ice/catalog/update``  check the source now (runs in the background)
* ``POST /api/ice/catalog/auto``    monthly check on/off
* ``POST /api/ice/catalog/restore`` swap the previous table back in

``ref_lines`` and ``hint`` feed the dashboard: the line under the CO2 chart
that names the comparison car, and the one-time, dismissable suggestion for
a car that never had one chosen. A value somebody set stays untouched until
they press "take it".

``auto_pick`` is the self-healing part: a car still on the EU mean whose owner
never chose, never said "no thanks" and never went back to the EU mean gets the
best catalogue match by itself (source ``auto``), and every figure that uses
the comparison car follows at once - the CO2 saving is computed from the car's
value when it is read, nothing is stored per charge.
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
                auto_pick_all()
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
    if _update_running['on'] or (IC.load_local() or {}).get('rows') or not IC.auto_enabled():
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
    """What each car is compared with: ``[{id, name, label, g_km, kind}]``.
    kind: 'catalog' (a named fuel car), 'auto' (named, chosen by the app),
    'manual' (a typed value), 'default' (the EU mean)."""
    from services.vehicle_figures import fossil_g_per_km, FOSSIL_DEFAULT_G_PER_KM
    from services.car_names import pretty
    out = []
    for v in vehicles:
        g = fossil_g_per_km(v)
        if v.fossil_ref_source in ('catalog', 'auto') and v.fossil_ref_label and v.fossil_co2_per_km:
            kind, label = v.fossil_ref_source, pretty(v.fossil_ref_label)
        elif v.fossil_ref_source == 'manual' or abs(g - FOSSIL_DEFAULT_G_PER_KM) > 0.5:
            kind, label = 'manual', None
        else:
            kind, label = 'default', None
        out.append({'id': v.id, 'name': v.name, 'label': label, 'g_km': g, 'kind': kind})
    return out


def _table_stamp():
    """Changes when the table in use changes (downloaded one, else shipped)."""
    import os
    from services import ice_catalog as IC
    for path in (IC.paths()['file'], IC.base_path()):
        try:
            st = os.stat(path)
            return (path, st.st_mtime_ns)
        except OSError:
            continue
    return None


# a match further from the car's power than this is not "safe" enough for the
# app to take it without being asked
AUTO_MAX_POWER_GAP = 0.30
_auto_seen = {}


def auto_enabled() -> bool:
    """``EV_ICE_AUTO=off`` switches the automatic choice off (tests, tinkerers)."""
    import os
    return os.environ.get('EV_ICE_AUTO', '').strip().lower() not in ('off', '0', 'false', 'no')


def _on_eu_mean(vehicle) -> bool:
    """Still on the EU mean: no value, or the 164 g/km that the first car of
    an install was seeded with, and nothing recorded about a choice."""
    from services.vehicle_figures import fossil_g_per_km, FOSSIL_DEFAULT_G_PER_KM
    if vehicle.fossil_ref_source:
        return False
    return abs(fossil_g_per_km(vehicle) - FOSSIL_DEFAULT_G_PER_KM) <= 0.5


def auto_pick(vehicle) -> bool:
    """Choose the comparison car for ``vehicle`` when it is still on the EU
    mean and nobody ever decided. True when a car was set (not committed).

    An archived car is chosen for as well: its old charges count in the CO2
    saving, and the comparison car applies to the whole curve, back in time.

    Nothing happens when: the car has a value of its own (any
    source), the owner pressed "no thanks" or went back to the EU mean (both
    set ``HINT_KEY``), the catalogue is empty, the car's power cannot be told
    (not entered, not in the spec table, not in the built-in table - a model
    with several versions takes the weakest one, see ``ice_suggest.auto_profile``)
    or the best match is more than ``AUTO_MAX_POWER_GAP`` away in power.
    Every car gets one log line: chosen X, because ... / no match, because ...
    The 164 g/km an install was once seeded with, without a recorded source,
    counts as "never chosen"."""
    from models.database import AppConfig
    from services import ice_catalog as IC
    if not auto_enabled() or vehicle is None or vehicle.id is None:
        return False
    if vehicle.fossil_ref_source or not _on_eu_mean(vehicle):
        return False
    if AppConfig.get(HINT_KEY % vehicle.id):
        return False
    stamp = _table_stamp()
    if stamp is None:
        return False
    key = (vehicle.id, stamp, vehicle.brand, vehicle.model, vehicle.power_kw,
           vehicle.curb_kg, vehicle.battery_kwh, vehicle.battery_kwh_gross)
    if _auto_seen.get(vehicle.id) == key:
        return False                      # tried with exactly this data
    _auto_seen[vehicle.id] = key
    from services import ice_suggest as IS
    from services import vehicle_figures as VF
    name = '%s %s' % (vehicle.brand or '', vehicle.model or '')
    name = name.strip() or str(vehicle.name or vehicle.id)
    try:
        prof, how = IS.auto_profile(vehicle)
        rows = IC.rows()
        if vehicle.fossil_ref_fuel:       # the owner said which fuel: keep to it
            rows = [r for r in rows
                    if VF.normalize_fuel(r.get('fuel')) == VF.normalize_fuel(vehicle.fossil_ref_fuel)]
        sugg = IS.suggest(prof, rows)
    except Exception:  # noqa: BLE001 - self-healing must never break a page
        logger.debug('ice auto pick failed', exc_info=True)
        return False
    kw0 = prof.get('power_kw')
    if not kw0:
        logger.info('comparison car for vehicle %s (%s): no match, because the power of the '
                    'car is unknown (not entered, not in the spec table, not in the '
                    'built-in table)', vehicle.id, name)
        return False
    if not sugg:
        logger.info('comparison car for vehicle %s (%s): no match, because the catalogue has '
                    'no fuel car near %s kW', vehicle.id, name, int(kw0))
        return False
    top = sugg[0]
    if not top.get('kw') or abs(top['kw'] / kw0 - 1) > AUTO_MAX_POWER_GAP:
        logger.info('comparison car for vehicle %s (%s): no match, because the best fuel car '
                    '(%s kW) is further than %d %% from %s kW', vehicle.id, name,
                    top.get('kw'), int(AUTO_MAX_POWER_GAP * 100), int(kw0))
        return False
    if not top.get('co2_g_km') or not top.get('label'):
        logger.info('comparison car for vehicle %s (%s): no match, because the best '
                    'catalogue row has no CO2 figure', vehicle.id, name)
        return False
    was = VF.fossil_g_per_km(vehicle)
    vehicle.fossil_co2_per_km = float(top['co2_g_km'])
    vehicle.fossil_ref_label = top['label'][:120]
    vehicle.fossil_ref_source = 'auto'
    vehicle.fossil_ref_fuel = VF.normalize_fuel(top.get('fuel'))
    logger.info('comparison car for vehicle %s (%s): chosen %s, %s g/km (was %s g/km), '
                'because the car has %s kW (%s) and this is its closest fuel car (%s kW)',
                vehicle.id, name, top['label'], top['co2_g_km'], int(was), int(kw0), how,
                top.get('kw'))
    return True


def choose_again(vehicle, fuel) -> None:
    """The owner named another fuel than the car the app had chosen itself:
    take one of that fuel, else the EU mean (not committed)."""
    vehicle.fossil_co2_per_km = None
    vehicle.fossil_ref_label = None
    vehicle.fossil_ref_source = None
    vehicle.fossil_ref_fuel = fuel
    _auto_seen.pop(vehicle.id, None)
    auto_pick(vehicle)


def _mirror(vehicle):
    """The single-car code paths still read the flat AppConfig copy."""
    try:
        import sys
        mod = sys.modules.get('app') or sys.modules.get('__main__')
        fn = getattr(mod, 'mirror_primary_vehicle_to_legacy_config', None)
        if fn:
            fn(vehicle)
    except Exception:  # noqa: BLE001
        logger.debug('ice mirror failed', exc_info=True)


def auto_pick_all() -> int:
    """``auto_pick`` for every car, archived ones included (their charges
    are part of the CO2 saving); commits once. Returns how many."""
    from models.database import db, Vehicle
    n = 0
    try:
        for v in Vehicle.query.order_by(Vehicle.id.asc()).all():
            if auto_pick(v):
                n += 1
                _mirror(v)
        if n:
            db.session.commit()
    except Exception:  # noqa: BLE001
        logger.debug('ice auto pick (all) failed', exc_info=True)
        db.session.rollback()
        return 0
    return n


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
    if vehicle.fossil_ref_source in ('catalog', 'auto'):
        return None
    if AppConfig.get(HINT_KEY % vehicle.id):
        return None
    mt = _table_stamp()
    if mt is None:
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

    @app.route('/api/ice/suggest', methods=['GET', 'POST'])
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
        if request.method == 'POST':        # a read starts nothing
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
        from services.vehicle_figures import normalize_fuel
        veh.fossil_ref_fuel = normalize_fuel(d.get('fuel')) if d.get('fuel') else None
        veh.fossil_l_per_100km = None
        AppConfig.set(HINT_KEY % veh.id, datetime.now().isoformat(timespec='seconds'))
        db.session.commit()
        _mirror(veh)
        return jsonify({'ok': True})

    @app.route('/api/ice/hint', methods=['POST'])
    def api_ice_hint():
        d = request.get_json(silent=True) or {}
        veh = _vehicle(d.get('vehicle_id'))
        if veh is None:
            return jsonify({'ok': False}), 404
        AppConfig.set(HINT_KEY % veh.id, datetime.now().isoformat(timespec='seconds'))
        return jsonify({'ok': True})

    @app.route('/api/ice/reset', methods=['POST'])
    def api_ice_reset():
        """Back to the EU mean - and the app does not choose again."""
        d = request.get_json(silent=True) or {}
        veh = _vehicle(d.get('vehicle_id'))
        if veh is None:
            return jsonify({'ok': False, 'error': 'vehicle'}), 404
        veh.fossil_co2_per_km = None
        veh.fossil_ref_label = None
        veh.fossil_ref_source = None
        veh.fossil_ref_fuel = None
        AppConfig.set(HINT_KEY % veh.id, datetime.now().isoformat(timespec='seconds'))
        db.session.commit()
        _mirror(veh)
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
