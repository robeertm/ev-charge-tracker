# -*- coding: utf-8 -*-
"""Routes of the charging-invoice import.

* ``POST /api/import/charging-invoice`` — the import itself. Exempt from the
  web login (exact path, see ``_AUTH_ALLOWED_EXACT`` in app.py) because it
  checks its own token; no token configured → 404. Shares the failure brake
  of the read-only endpoint.
* ``POST /api/invoice-import/token`` / ``…/token/delete`` — create / renew /
  delete the token from the settings card.
* ``POST /api/invoice-import/items/<id>/resolve`` — settle an unmatched line.
* ``POST /api/invoice-import/items/<id>/undo`` — take back a line that
  settled itself.

The settings-card routes sit behind the web login like every other page and
need the ``X-Requested-With`` header the card's own script sends (a forged
cross-site form cannot set it).
"""
from __future__ import annotations

import logging

from flask import jsonify, request

logger = logging.getLogger(__name__)

IMPORT_PATH = '/api/import/charging-invoice'


def register(app, *, write_guard, battery_kwh_fn, efficiency_fn, co2_fn=None,
             backup_fn=None):
    from services import invoice_import as II
    from services import readonly_api as ro

    def _fail(code, status, **extra):
        resp = jsonify({'error': code, **extra})
        resp.status_code = status
        return resp

    @app.route(IMPORT_PATH, methods=['POST'])
    def charging_invoice_import():
        expected = II.stored_hash()
        if not expected:
            return _fail('not_found', 404)
        wait = ro.brake_retry_after()
        if wait:
            resp = _fail('too_many_attempts', 429)
            resp.headers['Retry-After'] = str(wait)
            return resp
        presented = ro.bearer_from_header(request.headers.get('Authorization'))
        if not ro.token_matches(presented, expected):
            ro.note_failure()
            resp = _fail('unauthorized', 401)
            resp.headers['WWW-Authenticate'] = 'Bearer'
            return resp
        if (request.content_length or 0) > II.MAX_BYTES:
            return _fail('too_large', 413)
        raw = request.get_data(cache=False)
        if len(raw) > II.MAX_BYTES:
            return _fail('too_large', 413)
        import json
        try:
            doc = json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return _fail('invalid_json', 400)
        if not isinstance(doc, dict):
            return _fail('invalid_json', 400)
        dry = (request.args.get('dry_run') or '').lower() in ('1', 'true', 'yes')
        from services import units as U
        try:
            out = II.run(doc, dry_run=dry, currency=U.get_currency(),
                         battery_kwh_fn=battery_kwh_fn, efficiency_fn=efficiency_fn)
        except II.InvoiceError as exc:
            extra = {'details': exc.details} if exc.details else {}
            return _fail(exc.code, exc.status, **extra)
        logger.info('charging invoice import: provider=%s result=%s %s',
                    out['provider'], out['result'], out['counts'])
        if out['result'] == 'imported' and out['counts']['unmatched']:
            # Self-healing instead of push: what is clear settles itself.
            try:
                II.auto_settle(backup_fn=backup_fn, battery_kwh_fn=battery_kwh_fn,
                               efficiency_fn=efficiency_fn)
            except Exception:
                logger.warning('invoice import: self-settling failed', exc_info=True)
        if out['result'] == 'imported' and out['counts']['accepted'] and co2_fn:
            try:
                co2_fn()
            except Exception:
                logger.warning('invoice import: CO2 backfill not started', exc_info=True)
        return jsonify(out)

    @app.route('/api/invoice-import/token', methods=['POST'])
    def invoice_import_token_new():
        bad = write_guard()
        if bad:
            return bad
        token, created = II.new_token()
        logger.info('invoice import token created')
        return jsonify({'ok': True, 'token': token, 'created_at': created})

    @app.route('/api/invoice-import/token/delete', methods=['POST'])
    def invoice_import_token_delete():
        bad = write_guard()
        if bad:
            return bad
        II.delete_token()
        logger.info('invoice import token deleted')
        return jsonify({'ok': True})

    @app.route('/api/invoice-import/items/<int:item_id>/undo', methods=['POST'])
    def invoice_import_undo(item_id):
        bad = write_guard()
        if bad:
            return bad
        try:
            cid = II.undo_auto(item_id)
        except II.InvoiceError as exc:
            return _fail(exc.code, exc.status)
        return jsonify({'ok': True, 'charge_id': cid})

    @app.route('/api/invoice-import/items/<int:item_id>/resolve', methods=['POST'])
    def invoice_import_resolve(item_id):
        bad = write_guard()
        if bad:
            return bad
        body = request.get_json(silent=True) or {}
        try:
            cid = II.resolve(item_id, body.get('action'), body.get('charge_id'),
                             body.get('vehicle_id'), battery_kwh_fn=battery_kwh_fn,
                             efficiency_fn=efficiency_fn)
        except II.InvoiceError as exc:
            return _fail(exc.code, exc.status)
        if body.get('action') == 'create' and co2_fn:
            try:
                co2_fn()
            except Exception:
                logger.warning('invoice import: CO2 backfill not started', exc_info=True)
        return jsonify({'ok': True, 'charge_id': cid})
