# -*- coding: utf-8 -*-
"""A fuller reading of a charge that is filed already is a proposal on it.

Taken from a real home charge (01.12.2026): the car went 52 -> 100 %. The
charge was filed on the reading 19:03-22:29 (23.86 kWh) and taken over. Later
the analyzer answered the same evening completely, 16:31-22:29 (39.47 kWh):
same end, a start 2.5 hours earlier. No twin, so it became a second, LOOSE
row beside the filed one that nothing ever picked up again.

Now it hangs on the charge the older reading belongs to, as a proposal
("fuller reading available"). Nothing of a taken-over or hand-confirmed charge
is overwritten; a person takes the fuller one over — or throws it away.

Every rule is checked from both sides: a reading over TWO filed charges is no
fuller version of either, and a thinner one is never a proposal.
"""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='evvoll-'))

from flask import Flask                                             # noqa: E402
from models.database import (db, AppConfig, Charge, Vehicle,        # noqa: E402
                             WallboxCharge)
from services import shelly_link as L                               # noqa: E402
from services.charge_kind import CONFIRMED_NOTE, NO_SESSION_NOTE    # noqa: E402


def pruefe(name, ist, soll):
    print(("  OK   " if ist == soll else "  FEHL ") + name
          + "   ist=%r soll=%r" % (ist, soll))
    assert ist == soll, "%s: ist=%r soll=%r" % (name, ist, soll)


def _app():
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(app)
    ctx = app.app_context()
    ctx.push()
    db.create_all()
    AppConfig.set(L.K_ENABLED, '1')
    AppConfig.set(L.K_URL, 'https://box.invalid:8765')
    AppConfig.set(L.K_TOKEN, 'k')
    AppConfig.set(L.K_APPLY, 'auto')
    return app, ctx


def _car(battery=58.0):
    v = Vehicle(name='Car', battery_kwh=battery,
                wallbox_link_enabled=True, wallbox_device_key='')
    db.session.add(v)
    db.session.commit()
    return v


def _auto_charge(v, h_from, h_to, soc_from=52, soc_to=100, kwh=27.8,
                 bestaetigt=False, price=None, reason=None):
    c = Charge(vehicle_id=v.id, date=TAG, charge_hour=h_from,
               charge_start_min=47, charge_end_hour=h_to, charge_end_min=48,
               kwh_loaded=kwh, charge_type='AC', eur_per_kwh=price,
               soc_from=soc_from, soc_to=soc_to,
               needs_review=not bestaetigt, review_reason=reason,
               notes=CONFIRMED_NOTE if bestaetigt else NO_SESSION_NOTE)
    c.calculate_fields(v.battery_kwh, 0.92)
    db.session.add(c)
    db.session.commit()
    return c


def _r(sid, start, end, kwh, cost=None):
    return {'id': sid, 'device_key': 'wallbox',
            'start_ts': int(start.timestamp()), 'end_ts': int(end.timestamp()),
            'energy_kwh': kwh, 'solar_kwh': None, 'battery_kwh': None,
            'grid_kwh': None,
            'cost_eur': cost if cost is not None else round(kwh * 0.3, 2),
            'cost_model': 'fixed', 'coverage': 1.0, 'avg_power_w': 6600.0,
            'peak_power_w': 6700.0, 'session_count': 1}


def _p(*charges):
    return {'wallbox': {'device_key': 'wallbox', 'name': 'Wallbox'},
            'charges': list(charges)}


TAG = date.today() - timedelta(days=1)


def _t(h, m, s=0):
    return datetime(TAG.year, TAG.month, TAG.day, h, m, s)


KURZ = lambda: _r('kurz', _t(19, 3), _t(22, 29), 23.86, 7.16)    # noqa: E731
VOLL = lambda: _r('voll', _t(16, 31), _t(22, 29), 39.47, 11.84)  # noqa: E731


def _gebucht(bestaetigt=False, price=None, reason=None):
    app, ctx = _app()
    v = _car()
    c = _auto_charge(v, 19, 22, bestaetigt=bestaetigt, price=price, reason=reason)
    L.store_charges(_p(KURZ()))
    L.match_all()
    return app, ctx, v, c


def test_01_vollere_fassung_haengt_an_der_zuordnung():
    print("== The fuller reading hangs on the filed charge, no loose row ==")
    app, ctx, v, c = _gebucht()
    alt = WallboxCharge.query.one()
    pruefe("older reading matched and taken over",
           (alt.match_state, alt.applied_at is not None), ('matched', True))
    pruefe("charge carries its 23.86 kWh", db.session.get(Charge, c.id).kwh_loaded, 23.86)

    neu, _ = L.store_charges(_p(VOLL()))
    pruefe("stored as a row", (neu, WallboxCharge.query.count()), (1, 2))
    t = L.match_all()
    pruefe("classified as fuller", t[L.FULLER], 1)
    pruefe("nothing is left unmatched",
           WallboxCharge.query.filter_by(match_state='unmatched').count(), 0)
    voll = WallboxCharge.query.filter_by(source_id='voll').one()
    pruefe("proposal state", voll.match_state, L.FULLER)
    pruefe("on the charge of the older reading", voll.charge_id, c.id)
    pruefe("charge still points at the older reading",
           db.session.get(Charge, c.id).wallbox_charge_id, alt.id)
    c = db.session.get(Charge, c.id)
    pruefe("NOTHING was overwritten", (c.kwh_loaded, db.session.get(WallboxCharge, alt.id).energy_kwh),
           (23.86, 23.86))

    print("== Again, and a whole sync's worth of merging: unchanged ==")
    L.merge_twins()
    L.match_all()
    pruefe("still two rows", WallboxCharge.query.count(), 2)
    pruefe("still a proposal", WallboxCharge.query.filter_by(
        source_id='voll').one().match_state, L.FULLER)
    pruefe("charge unchanged", db.session.get(Charge, c.id).kwh_loaded, 23.86)
    ctx.pop()


def test_02_bestehende_lose_zeile_wird_eingeordnet():
    print("== A loose row from before the fix is filed as proposal ==")
    app, ctx, v, c = _gebucht()
    # What 3.0.276 left behind: the fuller reading, unmatched, no charge.
    db.session.add(WallboxCharge(
        device_key='wallbox', source_id='voll',
        start_ts=int(_t(16, 31).timestamp()), end_ts=int(_t(22, 29).timestamp()),
        energy_kwh=39.47, cost_eur=11.84, cost_model='fixed', session_count=1,
        match_state='unmatched', match_note='no charge of a linked car falls in this window'))
    db.session.commit()
    L.match_all()
    voll = WallboxCharge.query.filter_by(source_id='voll').one()
    pruefe("now a proposal on the charge", (voll.match_state, voll.charge_id),
           (L.FULLER, c.id))
    ctx.pop()


def test_03_uebernehmen_ersetzt_die_messung_und_die_ladung():
    print("== Accepting: the older reading takes the numbers, one row stays ==")
    app, ctx, v, c = _gebucht()
    alt_id = WallboxCharge.query.one().id
    L.store_charges(_p(VOLL()))
    L.match_all()
    voll = WallboxCharge.query.filter_by(source_id='voll').one()
    alt, grund = L.vollere_uebernehmen(voll)
    db.session.commit()
    pruefe("no refusal", grund, None)
    pruefe("one reading left", WallboxCharge.query.count(), 1)
    wc = WallboxCharge.query.one()
    pruefe("the older row, with the fuller figures",
           (wc.id, wc.source_id, wc.energy_kwh), (alt_id, 'voll', 39.47))
    c = db.session.get(Charge, c.id)
    pruefe("the charge got them (it had taken the old ones over)", c.kwh_loaded, 39.47)
    pruefe("still pointing at it", c.wallbox_charge_id, wc.id)
    print("== The same answer fetched again files nothing new ==")
    L.store_charges(_p(VOLL()))
    L.match_all()
    pruefe("still one reading", WallboxCharge.query.count(), 1)
    ctx.pop()


def test_04_von_hand_bestaetigte_ladung_behaelt_ihre_zahlen():
    print("== A charge confirmed by hand is not overwritten, even on accept ==")
    app, ctx = _app()
    v = _car()
    c = _auto_charge(v, 19, 22, bestaetigt=True, kwh=24.5, price=0.30)
    L.store_charges(_p(KURZ()))
    L.match_all()
    wc = WallboxCharge.query.one()
    pruefe("linked, figures held back", (wc.applied_at, wc.undone_at is not None),
           (None, True))
    L.store_charges(_p(VOLL()))
    L.match_all()
    pruefe("proposal", WallboxCharge.query.filter_by(
        source_id='voll').one().match_state, L.FULLER)
    pruefe("charge untouched by the proposal", db.session.get(Charge, c.id).kwh_loaded, 24.5)
    L.vollere_uebernehmen(WallboxCharge.query.filter_by(source_id='voll').one())
    db.session.commit()
    pruefe("charge still holds what the person saved",
           db.session.get(Charge, c.id).kwh_loaded, 24.5)
    pruefe("the reading has the fuller numbers waiting",
           WallboxCharge.query.one().energy_kwh, 39.47)
    ctx.pop()


def test_05_eine_messung_ueber_zwei_ladungen_ist_keine_vollere_fassung():
    print("== One reading over TWO filed charges is no fuller version of either ==")
    app, ctx = _app()
    v = _car()
    _auto_charge(v, 17, 18, soc_from=30, soc_to=50, kwh=11.0)
    _auto_charge(v, 20, 22, soc_from=50, soc_to=90, kwh=22.0)
    L.store_charges(_p(_r('a', _t(17, 5), _t(18, 40), 12.0),
                       _r('b', _t(20, 5), _t(22, 40), 23.0)))
    L.match_all()
    pruefe("two matched", WallboxCharge.query.filter_by(match_state='matched').count(), 2)
    L.store_charges(_p(_r('ab', _t(17, 0), _t(22, 45), 60.0)))
    t = L.match_all()
    pruefe("no proposal", t[L.FULLER], 0)
    pruefe("it stays a row of its own", WallboxCharge.query.filter_by(
        source_id='ab').one().match_state != L.FULLER, True)
    ctx.pop()


def test_06_duennere_messung_ist_kein_vorschlag():
    print("== A thinner reading inside a filed one is no proposal ==")
    app, ctx, v, c = _gebucht()
    L.store_charges(_p(_r('duenn', _t(19, 30), _t(22, 0), 10.0)))
    L.merge_twins()
    t = L.match_all()
    pruefe("no proposal", t[L.FULLER], 0)
    ctx.pop()


def test_07_preisgrund_nach_uebernahme_leer():
    print("== price_unknown goes once the meter brought a price ==")
    app, ctx, v, c = _gebucht(reason='price_unknown')
    c = db.session.get(Charge, c.id)
    pruefe("measured price on the entry", c.eur_per_kwh is not None, True)
    pruefe("the stale reason is gone", c.review_reason, 'ok')

    print("== Other reasons stay ==")
    app, ctx2, v, c = _gebucht(reason='place_unknown,price_unknown')
    c = db.session.get(Charge, c.id)
    pruefe("only price_unknown went", c.review_reason, 'place_unknown')

    print("== And one taken over before the fix is healed on the next pass ==")
    c.review_reason = 'price_unknown'
    db.session.commit()
    nach = L.hole_versaeumtes_nach('auto')
    db.session.commit()
    pruefe("healed", (nach['price'], db.session.get(Charge, c.id).review_reason),
           (1, 'ok'))
    ctx2.pop()
    ctx.pop()
