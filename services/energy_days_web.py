# -*- coding: utf-8 -*-
"""Routes of the daily energy report: the page and the import (v3.0.218).

v3.0.220: the page lives under "Report" (``/report/energy``) with the
month and period comparison and a CSV export; ``/energy`` redirects."""
from __future__ import annotations

import json
import logging

from flask import Response, jsonify, redirect, render_template, request, url_for

from services.energy_days import RANGES  # one definition for every window

logger = logging.getLogger(__name__)

IMPORT_PATH = '/api/energy-days/import'


def register(app, *, active_vehicle_id, t):
    from services import energy_days as ed
    from services import readonly_api as ro
    from services import units as U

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

    def _pick_vehicle():
        from models.database import Vehicle, db
        with_days = ed.vehicles_with_days()
        picked = active_vehicle_id()
        # v3.0.280: one car picked → that car, even without a report (empty
        # page). Picking the archived car used to show the active car's days
        # under the report tab. Only the fleet view falls to a car with days.
        from flask import session
        chosen = session.get('vehicle_filter') not in (None, 'all')
        if isinstance(picked, int) and (picked in with_days or chosen):
            vid = picked
        else:
            vid = with_days[0] if with_days else (picked if isinstance(picked, int) else None)
        return vid, (db.session.get(Vehicle, vid) if vid else None)

    def _range():
        rng = request.args.get('range', '30')
        return rng if rng in RANGES else '30'

    @app.route('/energy')
    def energy_days_old():
        """v3.0.220: the page moved under "Report". Old bookmarks land there."""
        rng = request.args.get('range')
        return redirect(url_for('energy_days_page', **({'range': rng} if rng else {})), code=301)

    @app.route('/report/energy')
    def energy_days_page():
        vid, vehicle = _pick_vehicle()
        rng = _range()
        # v3.0.225: local calendar days cut from the vendor's China-time
        # days; summaries and charts add up finished days only, the log
        # also shows the provisional ones.
        days = ed.days_for(vid) if vid else []
        everything = ed.complete(days)
        rows = ed.window(everything, RANGES[rng])
        pending = [d for d in days if d.provisional]
        summary = ed.summarize(rows)
        previous = ed.summarize(ed.previous_window(everything, RANGES[rng])) \
            if RANGES[rng] else None
        delta = ed.compare(summary, previous, RANGES[rng]) if previous else None
        trend = ed.temperature_trend(rows)
        # an archived car's report is history — no "sign in again" or
        # "stale" warning for it
        state = ed.report_state(vid) if (vid and not (vehicle and vehicle.is_archived)) else None
        last_import = max((r.imported_at for r in days if r.imported_at), default=None)
        chart = {
            'labels': [r.day.isoformat() for r in rows],
            'drive': [r.kwh_drive for r in rows],
            'park': [r.kwh_park for r in rows],
            # v3.0.220: distances and rates in the owner's unit (km or mi)
            'per100': [U.per_dist(ed.per100_of(r)) for r in rows],
            'scatter': [{'x': r.avg_temp_c, 'y': U.per_dist(ed.per100(r.kwh_drive, r.km)),
                         'd': r.day.isoformat(), 'km': U.dist(r.km)}
                        for r in rows
                        if r.avg_temp_c is not None and ed.per100(r.kwh_drive, r.km)
                        and (r.km or 0) >= 5],
            'trend': trend and {'slope': U.per_dist(trend['slope']),
                                'intercept': U.per_dist(trend['intercept'])},
        }
        cat_max = max([v for side in summary['categories'].values() for _, v in side] or [0])
        shown = list(reversed(pending)) + list(reversed(rows))
        return render_template(
            'energy_days.html', vehicle=vehicle, rows=shown,
            log=ed.log_entries(shown),
            summary=summary, trend=trend, state=state, rng=rng, delta=delta,
            months=ed.months(everything), ranges=list(RANGES), last_import=last_import,
            chart_json=json.dumps(chart), cat_max=cat_max,
            temp_plot=ed.scatter_plot(chart['scatter'], chart['trend']),
            vendor_cut=any(d.cut == 'vendor' for d in shown),
            category_keys=ed.CATEGORY_KEYS)

    @app.route('/report/energy.csv')
    def energy_days_csv():
        vid, vehicle = _pick_vehicle()
        rng = _range()
        days = ed.days_for(vid) if vid else []
        rows = ed.window(ed.complete(days), RANGES[rng]) + [d for d in days if d.provisional]
        name = 'energy-days-%s.csv' % (rows[-1].day.isoformat() if rows else 'empty')
        return Response(ed.to_csv(rows), mimetype='text/csv; charset=utf-8',
                        headers={'Content-Disposition': 'attachment; filename="%s"' % name})
