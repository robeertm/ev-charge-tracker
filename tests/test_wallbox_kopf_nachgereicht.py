# -*- coding: utf-8 -*-
"""A wallbox reading without its head, and the complete one a day later.

Taken from a real home charge (December 2026): the car charged 18:10–23:38. At
02:19 the analyzer answered 19:57:21–23:38:27, 25.3 kWh — the first two hours
were in neither its database nor its live buffer yet. The link refused it
rightly (the battery had gained 34.8 kWh) and then never asked again: the
routine poll only reaches an hour and a bit behind the previous one, and the
complete answer (18:10:00–23:38:00, 35.98 kWh) ended before that. Had it been
asked, the complete answer would have become a SECOND row: its start is 107
minutes off and its end 27 seconds — no twin by either existing rule.

Every rule is checked from both sides: two real charges a few minutes apart
must stay two.
"""
import os
import sys
import tempfile
import time
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('EV_DATA_DIR', tempfile.mkdtemp(prefix='evkopf-'))

from flask import Flask                                             # noqa: E402
from models.database import (db, AppConfig, Charge, DiscardedReading,  # noqa: E402
                             Vehicle, WallboxCharge)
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


def _auto_charge(v, tag, h_from, h_to, soc_from=40, soc_to=100, kwh=37.88,
                 bestaetigt=False, price=None):
    """An entry the car-side detector filed, as it stands after the reading
    did not come: "please check" — or confirmed by hand in the form."""
    c = Charge(vehicle_id=v.id, date=tag, charge_hour=h_from,
               charge_start_min=47, charge_end_hour=h_to, charge_end_min=48,
               kwh_loaded=kwh, charge_type='AC', eur_per_kwh=price,
               soc_from=soc_from, soc_to=soc_to,
               needs_review=not bestaetigt,
               notes=CONFIRMED_NOTE if bestaetigt else NO_SESSION_NOTE)
    c.calculate_fields(v.battery_kwh, 0.92)
    db.session.add(c)
    db.session.commit()
    return c


def _r(sid, start, end, kwh, cost=None):
    return {'id': sid, 'device_key': 'wallbox',
            'start_ts': int(start.timestamp()), 'end_ts': int(end.timestamp()),
            'energy_kwh': kwh, 'solar_kwh': None, 'battery_kwh': None,
            'grid_kwh': None, 'cost_eur': cost if cost is not None else round(kwh * 0.3, 2),
            'cost_model': 'fixed', 'coverage': 1.0, 'avg_power_w': 6600.0,
            'peak_power_w': 6700.0, 'session_count': 1}


def _p(*charges):
    return {'wallbox': {'device_key': 'wallbox', 'name': 'Wallbox'},
            'charges': list(charges)}


TAG = date.today() - timedelta(days=1)


def _t(h, m, s=0, tag=TAG):
    return datetime(tag.year, tag.month, tag.day, h, m, s)


TEIL = lambda: _r('teil', _t(19, 57, 21), _t(23, 38, 27), 25.332, 7.66)   # noqa: E731
GANZ = lambda: _r('ganz', _t(18, 10), _t(23, 38), 35.982, 10.88)          # noqa: E731


def test_01_gekuerzter_anfang_dann_vollstaendig():
    print("== Head missing first, complete answer later: one row, it wins ==")
    app, ctx = _app()
    v = _car()
    c = _auto_charge(v, TAG, 19, 23)
    L.store_charges(_p(TEIL()))
    t = L.match_all()
    pruefe("the truncated answer is refused", t['conflict'], 1)
    pruefe("and nothing was taken over", db.session.get(Charge, c.id).kwh_loaded, 37.88)

    neu, upd = L.store_charges(_p(GANZ()))
    pruefe("the complete answer files no second row", WallboxCharge.query.count(), 1)
    pruefe("counted as an update, not as new", (neu, upd), (0, 1))
    wc = WallboxCharge.query.one()
    pruefe("it carries the complete figures", (wc.source_id, wc.energy_kwh, wc.cost_eur),
           ('ganz', 35.982, 10.88))
    t = L.match_all()
    pruefe("now it matches", (t['matched'], t['conflict']), (1, 0))
    c = db.session.get(Charge, c.id)
    pruefe("the charge has the measured kWh", c.kwh_loaded, 35.982)
    pruefe("and the measured cost", c.total_cost, 10.88)
    pruefe("and points at the reading", c.wallbox_charge_id, wc.id)
    # Item 3: the meter began before the car's first "charging" — its clock
    # is the one that counts.
    pruefe("start is the meter's", (c.charge_hour, c.charge_start_min), (18, 10))
    pruefe("end is the meter's", (c.charge_end_hour, c.charge_end_min), (23, 38))

    print("== The truncated answer offered again changes nothing ==")
    L.store_charges(_p(TEIL()))
    L.merge_twins()
    pruefe("still one reading", WallboxCharge.query.count(), 1)
    pruefe("still the complete one", WallboxCharge.query.one().energy_kwh, 35.982)
    pruefe("still one charge", Charge.query.count(), 1)
    ctx.pop()


def test_02_ende_um_27_sekunden_verschoben():
    print("== Same start, end 27 s apart: one charge, the fuller answer wins ==")
    app, ctx = _app()
    v = _car()
    _auto_charge(v, TAG, 18, 23)
    L.store_charges(_p(_r('live', _t(18, 10, 0), _t(23, 38, 27), 30.0)))
    L.store_charges(_p(_r('minute', _t(18, 10, 0), _t(23, 38, 0), 35.982)))
    pruefe("one row", WallboxCharge.query.count(), 1)
    pruefe("the fuller one", WallboxCharge.query.one().energy_kwh, 35.982)

    print("== ... and the other way round: the thinner second answer is folded ==")
    app2, ctx2 = _app()
    WallboxCharge.query.delete()
    db.session.commit()
    L.store_charges(_p(_r('minute', _t(18, 10, 0), _t(23, 38, 0), 35.982)))
    L.store_charges(_p(_r('live', _t(18, 10, 0), _t(23, 38, 27), 30.0)))
    L.merge_twins()
    pruefe("one row", WallboxCharge.query.count(), 1)
    pruefe("the fuller one stays", WallboxCharge.query.one().energy_kwh, 35.982)
    ctx2.pop()
    ctx.pop()


def test_03_zwei_echte_ladungen_kurz_nacheinander_bleiben_zwei():
    print("== Two real charges ten minutes apart stay two ==")
    app, ctx = _app()
    v = _car()
    _auto_charge(v, TAG, 15, 16, soc_from=40, soc_to=50, kwh=6.3)
    _auto_charge(v, TAG, 17, 18, soc_from=50, soc_to=62, kwh=7.6)
    L.store_charges(_p(_r('a', _t(15, 0), _t(16, 0), 6.5)))
    # The second one carries MORE energy and starts 10 min after the first
    # ended: neither lies inside the other, so it must not take the first over.
    L.store_charges(_p(_r('b', _t(16, 10), _t(17, 40), 7.9)))
    pruefe("two readings", WallboxCharge.query.count(), 2)
    pruefe("each with its own figures",
           sorted(w.energy_kwh for w in WallboxCharge.query.all()), [6.5, 7.9])
    L.merge_twins()
    pruefe("nothing folded", WallboxCharge.query.count(), 2)

    print("== A reading over both does not swallow one of them ==")
    L.store_charges(_p(_r('ab', _t(15, 0), _t(17, 45), 14.4)))
    pruefe("it overlaps two rows, so it is a row of its own",
           WallboxCharge.query.count(), 3)
    pruefe("the singles are untouched",
           sorted(w.source_id for w in WallboxCharge.query.all()), ['a', 'ab', 'b'])
    ctx.pop()


def test_04_zugeordnete_messung_bleibt_unangetastet():
    print("== A matched reading is never rewritten by a thinner answer ==")
    app, ctx = _app()
    v = _car()
    _auto_charge(v, TAG, 18, 23)
    L.store_charges(_p(GANZ()))
    L.match_all()
    wc = WallboxCharge.query.one()
    pruefe("matched", wc.match_state, 'matched')
    neu, upd = L.store_charges(_p(TEIL()))
    pruefe("no new row", (neu, WallboxCharge.query.count()), (0, 1))
    wc = WallboxCharge.query.one()
    pruefe("figures unchanged", (wc.source_id, wc.energy_kwh), ('ganz', 35.982))
    ctx.pop()


def test_05_von_hand_bestaetigte_ladung_wird_nicht_ueberschrieben():
    print("== Confirmed by hand before the reading came: linked, not overwritten ==")
    app, ctx = _app()
    v = _car()
    c = _auto_charge(v, TAG, 19, 23, bestaetigt=True, price=0.33)
    vorher = (c.kwh_loaded, c.eur_per_kwh, c.total_cost, c.charge_hour)
    L.store_charges(_p(GANZ()))
    t = L.match_all()
    pruefe("matched", t['matched'], 1)
    pruefe("held, not applied", (t.get('held'), t['applied']), (1, 0))
    c = db.session.get(Charge, c.id)
    wc = WallboxCharge.query.one()
    pruefe("the charge points at the reading (curve is there)", c.wallbox_charge_id, wc.id)
    pruefe("what the person saved stays",
           (c.kwh_loaded, c.eur_per_kwh, c.total_cost, c.charge_hour), vorher)
    pruefe("the reading says why", wc.match_note, L.BESTAETIGT_NOTIZ)
    nach = L.hole_versaeumtes_nach('auto')
    pruefe("the catch-up does not take it over either", nach['applied'], 0)
    pruefe("still unchanged", db.session.get(Charge, c.id).kwh_loaded, vorher[0])

    print("== ... while an entry nobody confirmed takes it (control) ==")
    app2, ctx2 = _app()
    v2 = _car()
    c2 = _auto_charge(v2, TAG, 19, 23)
    L.store_charges(_p(GANZ()))
    t = L.match_all()
    pruefe("applied", t['applied'], 1)
    pruefe("measured kWh", db.session.get(Charge, c2.id).kwh_loaded, 35.982)
    ctx2.pop()
    ctx.pop()


def test_06_verworfen_bleibt_verworfen_auch_mit_gerundetem_ende():
    print("== A discarded reading does not return with its end rounded ==")
    app, ctx = _app()
    db.session.add(DiscardedReading(device_key='wallbox', source_id='weg',
                                    start_ts=int(_t(19, 57, 21).timestamp()),
                                    end_ts=int(_t(23, 38, 27).timestamp()),
                                    energy_kwh=25.332))
    db.session.commit()
    neu, _ = L.store_charges(_p(_r('weg2', _t(19, 57), _t(23, 38), 25.4)))
    pruefe("left out", (neu, WallboxCharge.query.count()), (0, 0))
    neu, _ = L.store_charges(_p(_r('andere', _t(19, 57), _t(23, 45), 25.4)))
    pruefe("a different end is a different reading", neu, 1)
    ctx.pop()




def _sync_since(monkeypatch, app):
    """Run one routine pass and return the ``since`` it asked with."""
    gefragt = {}
    monkeypatch.setattr(L, 'probe', lambda cfg=None: {
        'wallbox': {'device_key': 'wallbox'}, 'settle_minutes': 20})

    def fetch(cfg, days=None, since_ts=None):
        gefragt['since'] = since_ts
        gefragt['days'] = days
        return _p()
    monkeypatch.setattr(L, 'fetch_charges', fetch)
    res = L.sync(app)
    assert res['ok'], res
    return gefragt


def test_07_offene_messung_wird_tagelang_nachgefragt(monkeypatch):
    print("== A refused reading is asked about again on the routine poll ==")
    app, ctx = _app()
    v = _car()
    c = _auto_charge(v, TAG, 19, 23)
    L.store_charges(_p(TEIL()))
    L.match_all()
    jetzt = int(time.time())
    AppConfig.set(L.K_LAST_TS, jetzt - 1800)
    # The charge itself is not the reason here: give it its reading's id so
    # only the open READING keeps the window open.
    gefragt = _sync_since(monkeypatch, app)
    teil_start = int(_t(19, 57, 21).timestamp())
    pruefe("the poll reaches back to the open reading",
           gefragt['since'] <= teil_start, True)
    pruefe("by its own window, not a full backfill", gefragt['days'], None)

    print("== ... but only for a few days ==")
    WallboxCharge.query.delete()
    Charge.query.delete()
    db.session.commit()
    alt = date.today() - timedelta(days=L.NACHFRAGE_TAGE + 2)
    L.store_charges(_p(_r('alt', _t(19, 57, tag=alt), _t(23, 38, tag=alt), 5.0)))
    AppConfig.set(L.K_LAST_TS, int(time.time()) - 1800)
    gefragt = _sync_since(monkeypatch, app)
    pruefe("an open reading older than that does not widen the poll",
           gefragt['since'] >= int(time.time()) - 1800 - 2 * 3600, True)
    del c
    ctx.pop()


def test_08_ladung_ohne_messung_wird_nachgefragt(monkeypatch):
    print("== A home charge whose reading never came keeps the window open ==")
    app, ctx = _app()
    v = _car()
    _auto_charge(v, TAG, 19, 23, bestaetigt=True, price=0.33)
    AppConfig.set(L.K_LAST_TS, int(time.time()) - 1800)
    gefragt = _sync_since(monkeypatch, app)
    pruefe("the poll reaches back to the charge",
           gefragt['since'] <= int(_t(19, 0).timestamp()), True)

    print("== ... a DC charge does not ==")
    Charge.query.delete()
    db.session.commit()
    dc = _auto_charge(v, TAG, 19, 23)
    dc.charge_type = 'DC'
    db.session.commit()
    gefragt = _sync_since(monkeypatch, app)
    pruefe("routine window only",
           gefragt['since'] >= int(time.time()) - 1800 - 2 * 3600, True)
    ctx.pop()
