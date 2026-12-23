# -*- coding: utf-8 -*-
"""Routes of the discounts page (v3.0.232): the accounts, their ledger, the
saving figures, CSV export/import and the small JSON the charge dialog uses.

Plain form posts that redirect back with a flash, like the maintenance page —
no script is needed for the page itself.
"""
from __future__ import annotations

import csv
import io
import logging
from datetime import date, datetime

from flask import (Response, flash, jsonify, redirect, render_template,
                   request, url_for)

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 1024 * 1024


def _date(v, default=None):
    v = (v or '').strip()
    if not v:
        return default
    try:
        return datetime.strptime(v[:10], '%Y-%m-%d').date()
    except ValueError:
        return default


def register(app, *, active_vehicle_id, t):
    from models.database import db, Charge, Discount
    from services import discounts as D

    def _back():
        return redirect(url_for('pricing_page', tab='discounts'))

    def _fail(e):
        flash(t('disc.err.' + e.code, **{k: v for k, v in e.params.items()}),
              'danger')

    def page_context():
        """What the tab "Discounts" of the page /pricing shows."""
        vid = active_vehicle_id()
        rows = D.overview()
        for r in rows:
            r['ledger'] = D.ledger(r['d'])
        operators = sorted({(c.operator or '').strip() for c in
                            Charge.query.filter(Charge.operator.isnot(None)).all()
                            if (c.operator or '').strip()}
                           | {r['d'].operator for r in rows})
        return dict(rows=rows, today=date.today(),
                    savings=D.savings(vid if isinstance(vid, int) else None),
                    operators=operators, warn_days=D.EXPIRY_WARN_DAYS)

    @app.route('/discounts')
    def discounts_page():
        # The page moved into "Charging & prices" (tab Discounts).
        return redirect(url_for('pricing_page', tab='discounts'))

    @app.route('/discounts/new', methods=['POST'])
    def discounts_new():
        f = request.form
        try:
            D.create(
                f.get('operator'), f.get('kind'), value=f.get('value'),
                label=f.get('label'), note=f.get('note'),
                percent=f.get('percent'), max_eur=f.get('max_eur'),
                points_eur=f.get('points_eur'),
                valid_until=_date(f.get('valid_until')),
                on=_date(f.get('date'), date.today()))
            db.session.commit()
            flash(t('disc.flash_created'), 'success')
        except D.DiscountError as e:
            db.session.rollback()
            _fail(e)
        return _back()

    @app.route('/discounts/<int:did>/credit', methods=['POST'])
    def discounts_credit(did):
        f = request.form
        try:
            charge = None
            cid = (f.get('charge_id') or '').strip()
            if cid.isdigit():
                charge = db.session.get(Charge, int(cid))
            D.credit(did, f.get('amount', '').replace(',', '.'),
                     _date(f.get('date'), date.today()), charge,
                     f.get('note'))
            db.session.commit()
            flash(t('disc.flash_credited'), 'success')
        except D.DiscountError as e:
            db.session.rollback()
            _fail(e)
        return _back()

    @app.route('/discounts/<int:did>/payout', methods=['POST'])
    def discounts_payout(did):
        f = request.form
        try:
            D.redeem_by_hand(did, f.get('amount', '').replace(',', '.'),
                             _date(f.get('date'), date.today()), f.get('note'))
            db.session.commit()
            flash(t('disc.flash_paid_out'), 'success')
        except D.DiscountError as e:
            db.session.rollback()
            _fail(e)
        return _back()

    @app.route('/discounts/<int:did>/delete', methods=['POST'])
    def discounts_delete(did):
        d = db.session.get(Discount, did)
        if d is not None:
            D.delete(d)
            db.session.commit()
            flash(t('disc.flash_deleted'), 'warning')
        return _back()

    # ── the charge dialog ─────────────────────────────────────────
    @app.route('/api/discounts/options')
    def discounts_options():
        """Open discounts for a provider on a date (for the charge dialog
        when the provider or the date is changed there)."""
        on = _date(request.args.get('date'), date.today())
        charge = None
        cid = request.args.get('charge_id', '')
        if cid.isdigit():
            charge = db.session.get(Charge, int(cid))
        opts = D.open_for(request.args.get('operator'), on, charge)
        cur = D.current_redemption(charge) if charge is not None else None
        sel = cur['discount_id'] if cur else D.preselect(opts)
        accounts = [{'id': d.id, 'label': d.label or ''}
                    for d in Discount.query.filter_by(kind='points')
                    if D.norm_operator(d.operator)
                    == D.norm_operator(request.args.get('operator'))]
        return jsonify({'options': opts, 'selected': sel, 'accounts': accounts})

    @app.route('/api/discounts/preview')
    def discounts_preview():
        """What a redemption would take off — the dialog shows it before the
        person confirms. Nothing is booked here."""
        def num(k):
            try:
                return float(str(request.args.get(k, '')).replace(',', '.'))
            except ValueError:
                return None
        d = db.session.get(Discount, int(request.args['discount_id'])) \
            if (request.args.get('discount_id') or '').isdigit() else None
        if d is None:
            return jsonify({'eur': 0.0, 'units': 0.0})
        cid = request.args.get('charge_id', '')
        charge = db.session.get(Charge, int(cid)) if cid.isdigit() else None
        left = D.balance(d, ignoring_charge_id=charge.id if charge else None)
        kwh, price = num('kwh'), num('eur_per_kwh')
        gross = (kwh or 0) * (price or 0) + (num('start_fee') or 0) \
            + (num('blocking_fee') or 0)
        eur, units = D.worth(d, left, gross, kwh, price,
                             request.args.get('points') or None)
        return jsonify({'eur': eur, 'units': units, 'left': left,
                        'gross': round(gross, 2),
                        'net': round(max(gross - eur, 0), 2)})

    # ── CSV ───────────────────────────────────────────────────────
    @app.route('/api/discounts/export.csv')
    def discounts_export():
        buf = io.StringIO()
        csv.writer(buf, delimiter=';', lineterminator='\r\n').writerows(
            [[D_mask(c) for c in row] for row in D.export_rows()])
        stamp = date.today().strftime('%Y%m%d')
        return Response(
            '﻿' + buf.getvalue(), mimetype='text/csv',
            headers={'Content-Disposition':
                     f'attachment; filename=ev-tracker-discounts-{stamp}.csv'})

    def D_mask(cell):
        # Same rule as the charge sheet: a text cell that starts like a
        # formula must not be run as one by a spreadsheet program.
        if cell and cell[0] in ('=', '+', '-', '@', '\t', '\r'):
            return "'" + cell
        return cell

    @app.route('/api/discounts/import', methods=['POST'])
    def discounts_import():
        up = request.files.get('discounts_file')
        if not up or not up.filename:
            flash(t('disc.err.no_file'), 'danger')
            return _back()
        raw = up.read(MAX_UPLOAD_BYTES + 1)
        if len(raw) > MAX_UPLOAD_BYTES:
            flash(t('disc.err.too_large'), 'danger')
            return _back()
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw.decode('latin-1')
        first = text.split('\n', 1)[0]
        delim = ';' if first.count(';') >= first.count(',') else ','
        rows = [[(c[1:] if c.startswith("'") and len(c) > 1
                  and c[1] in '=+-@\t\r' else c) for c in r]
                for r in csv.reader(io.StringIO(text), delimiter=delim)]
        try:
            res = D.import_rows(rows)
            db.session.commit()
            flash(t('disc.flash_imported', discounts=res['discounts'],
                    entries=res['entries']), 'success')
        except D.DiscountError as e:
            db.session.rollback()
            _fail(e)
        return _back()

    return page_context
