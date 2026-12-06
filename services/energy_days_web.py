# -*- coding: utf-8 -*-
"""Routes of the daily energy report: the page and the import (v3.0.218)."""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta

from flask import jsonify, render_template, request

logger = logging.getLogger(__name__)

IMPORT_PATH = '/api/energy-days/import'
RANGES = {'7': 7, '30': 30, '90': 90, 'all': None}


def register(app, *, active_vehicle_id, t):
    from services import energy_days as ed
    from services import readonly_api as ro

    @app.route(IMPORT_PATH, methods=['POST'])
    def energy_days_import():
        """Per-day figures from the vendor's energy report.

        Exempt from the web login (exact path) because it checks its own
        token; no token configured → 404. Shares the failure brake of the
        read-only endpoint, so guessing one does not reset the other."""
        from models.database import AppConfig
        expected = (AppConfig.get(ed.TOKEN_HASH_KEY, '') or '').strip()
        if not expected:
            return jsonify({'error': 'not_found'}), 404
        wait = ro.brake_retry_after()
        if wait:
            resp = jsonify({'error': 'too_many_attempts'})
            resp.status_code = 429
            resp.headers['Retry-After'] = str(wait)
            return resp
        presented = ro.bearer_from_header(request.headers.get('Authorization'))
        if not ro.token_matches(presented, expected):
            ro.note_failure()
            resp = jsonify({'error': 'unauthorized'})
            resp.status_code = 401
            resp.headers['WWW-Authenticate'] = 'Bearer'
            return resp
        if (request.content_length or 0) > 2_000_000:
            return jsonify({'error': 'too_large'}), 413
        payload = request.get_json(silent=True)
        try:
            counts = ed.apply_import(payload)
        except ed.ImportError_ as exc:
            return jsonify({'error': exc.code}), 400
        logger.info('energy report import: vehicle=%s session=%s %s',
                    (payload or {}).get('vehicle_id'), (payload or {}).get('session'),
                    counts)
        return jsonify({'ok': True, **counts})

    @app.route('/energy')
    def energy_days_page():
        from models.database import EnergyDay, Vehicle, db
        with_days = ed.vehicles_with_days()
        picked = active_vehicle_id()
        vid = picked if isinstance(picked, int) and picked in with_days else (
            with_days[0] if with_days else (picked if isinstance(picked, int) else None))
        vehicle = db.session.get(Vehicle, vid) if vid else None
        rng = request.args.get('range', '30')
        if rng not in RANGES:
            rng = '30'
        q = EnergyDay.query.filter_by(vehicle_id=vid) if vid else None
        rows = q.order_by(EnergyDay.day.asc()).all() if q is not None else []
        if rows and RANGES[rng]:
            cutoff = rows[-1].day - timedelta(days=RANGES[rng] - 1)
            rows = [r for r in rows if r.day >= cutoff]
        summary = ed.summarize(rows)
        trend = ed.temperature_trend(rows)
        state = ed.report_state(vid) if vid else None
        last_import = max((r.imported_at for r in rows if r.imported_at), default=None)
        chart = {
            'labels': [r.day.isoformat() for r in rows],
            'drive': [r.kwh_drive for r in rows],
            'park': [r.kwh_park for r in rows],
            'per100': [r.kwh_per_100km if (r.km or 0) > 0 else None for r in rows],
            'scatter': [{'x': r.avg_temp_c, 'y': r.kwh_per_100km, 'd': r.day.isoformat(),
                         'km': r.km}
                        for r in rows
                        if r.avg_temp_c is not None and r.kwh_per_100km and (r.km or 0) >= 5],
            'trend': trend,
        }
        cat_max = max([v for side in summary['categories'].values() for _, v in side] or [0])
        return render_template(
            'energy_days.html', vehicle=vehicle, rows=list(reversed(rows)),
            summary=summary, trend=trend, state=state, rng=rng,
            ranges=list(RANGES), last_import=last_import,
            chart_json=json.dumps(chart), cat_max=cat_max,
            category_keys=ed.CATEGORY_KEYS)
