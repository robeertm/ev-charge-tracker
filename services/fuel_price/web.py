"""Routes of the fuel price per charge.

* ``GET  /api/fuel/backfill``        progress of the background run + consent
* ``POST /api/fuel/backfill/start``  confirm and start (also: go on after a stop)
* ``POST /api/fuel/backfill/stop``   stop after the current batch
* ``GET  /api/fuel/live``            the running charge: what the same energy
                                     would have cost as distance in the
                                     comparison car, and the saving so far
* ``POST /api/fuel/intro/claim``     may this page open the one-time window?
* ``POST /api/fuel/intro/start``     save what the window asked, then start

The live figure uses the cascade with today's date and the car's position
(``core.resolve`` on a charge that does not exist yet). When the charge is
over and stored, its own row (``charge_fuel_ref``) is worked out by the same
cascade from the same day and place, so the price does not jump; for six
hours after the end the route answers with the stored charge (``state``
``done``).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Callable, Optional

from flask import jsonify, request

from . import backfill, bridge, compare, core, ui

logger = logging.getLogger(__name__)

SESSION_GAP_H = 6        # syncs further apart than this are not one charge
DONE_SHOW_H = 6          # the finished charge is shown this long
NEAR_KM = 0.3            # "same place" for the electricity price


def _session(vid, now: datetime) -> Optional[dict]:
    """The charging session of the car from its syncs: the newest sync,
    the SoC before it started, the SoC now. None without any sync."""
    from models.database import VehicleSync
    rows = (VehicleSync.query.filter(VehicleSync.vehicle_id == vid,
                                     VehicleSync.timestamp >= now - timedelta(hours=48))
            .order_by(VehicleSync.timestamp.desc()).limit(400).all())
    if not rows:
        return None
    last = rows[0]
    charging = bool(last.is_charging)
    # the run of charging syncs that ends at (or last before) now
    i = 0
    if not charging:
        while i < len(rows) and not rows[i].is_charging:
            i += 1
        if i >= len(rows):
            return {'charging': False, 'last': last}
    run = []
    prev_ts = None
    for r in rows[i:]:
        if not r.is_charging:
            break
        if prev_ts and (prev_ts - r.timestamp) > timedelta(hours=SESSION_GAP_H):
            break
        run.append(r)
        prev_ts = r.timestamp
    if not run:
        return {'charging': False, 'last': last}
    first, newest = run[-1], run[0]
    j = i + len(run)
    before = rows[j] if j < len(rows) else None
    soc_start = first.soc_percent
    if (before is not None and before.soc_percent is not None
            and first.timestamp - before.timestamp <= timedelta(hours=12)
            and (before.odometer_km is None or first.odometer_km is None
                 or before.odometer_km == first.odometer_km)
            and (soc_start is None or before.soc_percent <= soc_start)):
        soc_start = before.soc_percent          # the charge started after this sync
    return {'charging': charging, 'last': last, 'first': first, 'newest': newest,
            'soc_start': soc_start, 'soc_now': newest.soc_percent,
            'power_kw': newest.charge_power_kw,
            'lat': next((r.location_lat for r in run if r.location_lat), None),
            'lon': next((r.location_lon for r in run if r.location_lon), None)}


def _el_price(vid, lat, lon) -> tuple:
    """The electricity price of the last charge at the same place:
    ``(price, estimated)``. A confirmed price comes first; an estimated one
    (``Charge.cost_estimated``) is only taken when there is no confirmed
    one, and then said (``el_estimated``) - never mixed in silently."""
    from models.database import Charge
    if lat is None or lon is None:
        return None, False
    q = (Charge.query.filter(Charge.vehicle_id == vid, Charge.location_lat.isnot(None))
         .order_by(Charge.date.desc(), Charge.id.desc()).limit(200).all())
    fallback = None
    for c in q:
        try:
            if core._distance_km(lat, lon, float(c.location_lat), float(c.location_lon)) > NEAR_KM:
                continue
        except (TypeError, ValueError):
            continue
        p, est = _charge_el_price(c)
        if p is None:
            continue
        if not est:
            return p, False
        if fallback is None:
            fallback = p
    return (fallback, True) if fallback is not None else (None, False)


def _charge_el_price(c) -> tuple:
    """``(price per kWh, estimated)`` of one charge."""
    est = bool(getattr(c, 'cost_estimated', False))
    if c.eur_per_kwh is not None:
        return float(c.eur_per_kwh), est
    if c.total_cost is not None and c.kwh_loaded:
        return float(c.total_cost) / float(c.kwh_loaded), est
    return None, False


def live(vid, battery_kwh: float, efficiency: float, now: Optional[datetime] = None) -> dict:
    """The live figure for car ``vid`` (see the module text)."""
    from models.database import Charge, ChargeFuelRef, Vehicle, db
    from services import vehicle_figures as VF
    bridge.ensure_registered()
    now = now or datetime.now()
    out = {'state': 'none', 'vehicle_id': vid, 'estimate': True}
    if not isinstance(vid, int):
        return out
    veh = db.session.get(Vehicle, vid)
    if veh is None:
        return out
    model = VF.ice_cost_model(veh)
    per100 = compare.ev_kwh_per_100km(vid)
    out.update({'fuel': model['fuel'], 'l_per_100km': round(model['l_per_100km'], 2),
                'currency': core.app_currency(),
                'kwh_per_100km': round(per100, 2) if per100 else None})
    ses = _session(vid, now)
    if not ses:
        return out
    if ses['charging'] and ses.get('first') is not None:
        soc0, soc1 = ses.get('soc_start'), ses.get('soc_now')
        net = max(0.0, (soc1 - soc0) / 100.0 * battery_kwh) if (
            soc0 is not None and soc1 is not None and battery_kwh) else 0.0
        dc = (ses.get('power_kw') or 0) > 22
        kwh = net if dc else (net / efficiency if efficiency else net)
        pseudo = SimpleNamespace(id=None, date=now.date(), vehicle_id=vid,
                                 location_lat=ses.get('lat'), location_lon=ses.get('lon'),
                                 wallbox_charge_id=None, operator=None, location_name=None,
                                 operator_source=None)
        ref = core.resolve(pseudo, veh)
        price = ref.price_app if ref.price_app is not None else model['price']
        level, src = ref.level, ref.source
        el, el_est = _el_price(vid, ses.get('lat'), ses.get('lon'))
        out.update({'state': 'charging', 'since': ses['first'].timestamp.isoformat(timespec='minutes'),
                    'soc_start': soc0, 'soc_now': soc1, 'kwh': round(kwh, 2)})
    else:
        last_charge_ts = ses.get('newest').timestamp if ses.get('newest') else None
        if last_charge_ts is None or now - last_charge_ts > timedelta(hours=DONE_SHOW_H):
            return out
        c = (Charge.query.filter(Charge.vehicle_id == vid,
                                 Charge.date >= last_charge_ts.date() - timedelta(days=1))
             .order_by(Charge.date.desc(), Charge.id.desc()).first())
        if c is None or not c.kwh_loaded:
            return out
        r = db.session.get(ChargeFuelRef, c.id)
        if r is not None and r.price_app is not None and r.fuel == model['fuel']:
            price, level, src = r.price_app, r.level, r.source
        else:
            ref = core.resolve(c, veh)
            price = ref.price_app if ref.price_app is not None else model['price']
            level, src = ref.level, ref.source
        kwh = float(c.kwh_loaded)
        el, el_est = _charge_el_price(c)
        out.update({'state': 'done', 'charge_id': c.id, 'kwh': round(kwh, 2)})
    ice = compare.ice_cost_of_kwh(kwh, per100 or 0, model['l_per_100km'], price)
    el_cost = kwh * el if el is not None else None
    m = core.source_meta(src)
    out.update({'price': round(price, 3), 'level': level, 'source': src,
                'source_title': core.plain_credit(m.get('attribution')) or m.get('name') or src,
                'source_link': m.get('link'), 'accuracy': core.ACCURACY.get(level, 'assumed'),
                'km': round(ice['km'], 1), 'litres': round(ice['litres'], 2),
                'ice_cost': round(ice['cost'], 2) if per100 else None,
                'el_price': round(el, 3) if el is not None else None,
                'el_estimated': bool(el_est) if el is not None else False,
                'fuel_estimated': level == 'estimate',
                'el_cost': round(el_cost, 2) if el_cost is not None else None,
                'saved': (round(ice['cost'] - el_cost, 2)
                          if (el_cost is not None and per100) else None)})
    return out


def register(app, active_vehicle_id: Callable, battery_kwh_fn: Callable,
             efficiency_fn: Callable) -> None:
    @app.route('/api/fuel/backfill')
    def api_fuel_backfill():
        return jsonify(backfill.status())

    @app.route('/api/fuel/backfill/start', methods=['POST'])
    def api_fuel_backfill_start():
        return jsonify(backfill.start(app))

    @app.route('/api/fuel/backfill/stop', methods=['POST'])
    def api_fuel_backfill_stop():
        return jsonify(backfill.stop())

    @app.route('/api/fuel/intro/claim', methods=['POST'])
    def api_fuel_intro_claim():
        return jsonify({'show': ui.claim()})

    @app.route('/api/fuel/intro/start', methods=['POST'])
    def api_fuel_intro_start():
        try:
            ui.save_intro(request.get_json(silent=True) or {})
        except ui.Invalid as exc:
            return jsonify({'ok': False, 'error': str(exc)}), 400
        return jsonify(dict(backfill.start(app), ok=True))

    def _safe(fn, *args):
        """A page is never lost over the fuel window or line."""
        try:
            return fn(*args)
        except Exception:  # noqa: BLE001
            logger.exception('fuel price page part failed')
            return None

    @app.context_processor
    def _fuel_page_parts():
        def langs():
            return [code for code, _q in request.accept_languages]
        return {'fuel_intro_due': lambda: bool(_safe(ui.due)),
                'fuel_intro_context': lambda: _safe(ui.intro_context, langs()),
                'fuel_line': lambda: _safe(ui.line),
                'fuel_real': lambda: _safe(real_pct)}

    def real_pct() -> float:
        """The surcharge inside the litres of the report's comparison car
        (0 = none, also when the car has its own typed value)."""
        from models.database import Vehicle, db
        from services import vehicle_figures as VF
        vid = active_vehicle_id()
        if not isinstance(vid, int):
            vid = VF.primary_vehicle_id()
        veh = db.session.get(Vehicle, vid) if vid is not None else None
        return VF.fossil_l_per_100km(veh).get('real_pct') or 0 if veh else 0

    @app.route('/api/fuel/live')
    def api_fuel_live():
        raw = request.args.get('vehicle_id')
        try:
            vid = int(raw) if raw not in (None, '') else active_vehicle_id()
        except (TypeError, ValueError):
            vid = None
        if not isinstance(vid, int):
            from services.vehicle_figures import primary_vehicle_id
            vid = primary_vehicle_id()
        try:
            bat = float(battery_kwh_fn(vid) or 0)
        except Exception:  # noqa: BLE001
            bat = 0.0
        try:
            eff = float(efficiency_fn(vid) or 0.88)
        except Exception:  # noqa: BLE001
            eff = 0.88
        try:
            return jsonify(live(vid, bat, eff))
        except Exception:  # noqa: BLE001
            logger.exception('live fuel figure failed')
            return jsonify({'state': 'none', 'vehicle_id': vid, 'error': 'failed'})
