# -*- coding: utf-8 -*-
"""A home charge is never DC because a poll window was short (ev-mike 20.12.).

The car was read at 23:43 (53 %), then at 12:08 (94 %, charging, 6.5 kW) and
12:59 (100 %). The charging run alone is 51 minutes; 47 % of the pack in
51 minutes is 32 kW. The healing pass counted only that run and turned the
home charge into "DC" — and a DC charge is never offered a wallbox reading, so
the measurement (29 kWh, 08:16-12:40) was never asked for.

Rules pinned here:
* at home / work the power of a poll window is a hint (``power_unsure``), the
  car's own reported power is the proof of DC;
* healing counts the power over the time from the poll before the run, like
  the detector does;
* the repaired charge asks for its wallbox reading again.

Run with:  python3 -m pytest tests/test_dc_am_eigenen_ort.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

HOME = (47.05000, 9.30000)
AKKU = 58.0


@pytest.fixture
def app_ctx(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-dcheim-')
    fresh_app_modules(('app', 'config'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'dc-test')
    from app import create_app
    a = create_app()
    with a.app_context():
        from models.database import db, Vehicle, AppConfig
        v = Vehicle.query.order_by(Vehicle.id.asc()).first()
        v.battery_kwh = AKKU
        v.is_archived = False
        v.wallbox_link_enabled = True
        AppConfig.set('home_lat', str(HOME[0]))
        AppConfig.set('home_lon', str(HOME[1]))
        AppConfig.set('operator_prices', json.dumps({'Zuhause / privat': 0.33}))
        db.session.commit()
        yield a, v.id


def _sync(vid, ts, soc, laedt=False, kw=None):
    from models.database import db, VehicleSync
    s = VehicleSync(vehicle_id=vid, timestamp=ts, soc_percent=soc, odometer_km=37196,
                    is_charging=laedt, charge_power_kw=kw,
                    location_lat=HOME[0], location_lon=HOME[1],
                    location_last_updated_at=ts)
    db.session.add(s)
    db.session.commit()
    return s


def _tag(h, m, d=20):
    return datetime(2026, 12, d, h, m)


def _fall(vid):
    """The 20.12. as it was stored: DC, 51-minute window, home."""
    from models.database import db, Charge, ParkingEvent
    from services.charge_kind import NO_SESSION_NOTE
    db.session.add(ParkingEvent(vehicle_id=vid, label='home', arrived_at=_tag(23, 0, 19),
                                departed_at=None, last_seen_at=_tag(13, 0),
                                lat=HOME[0], lon=HOME[1]))
    _sync(vid, _tag(23, 43, 19), 53)
    _sync(vid, _tag(12, 8), 94, laedt=True, kw=6.5)
    _sync(vid, _tag(12, 59), 100)
    c = Charge(vehicle_id=vid, date=_tag(12, 8).date(), charge_hour=12, charge_start_min=8,
               charge_end_hour=12, charge_end_min=59, charge_type='DC',
               soc_from=53, soc_to=100, kwh_loaded=27.26, needs_review=True,
               notes=NO_SESSION_NOTE, location_lat=HOME[0], location_lon=HOME[1],
               operator='Zuhause / privat',
               review_reason='dc_power:32,dc_at_ac_place,wallbox_missing')
    db.session.add(c)
    db.session.commit()
    return c


def test_01_fenster_leistung_am_eigenen_ort_ist_nur_ein_hinweis(app_ctx):
    from services.charge_kind import classify
    k = classify(53, 100, AKKU, 51, place_label='home')
    assert k['type'] == 'AC'
    assert [r.split(':')[0] for r in k['reasons']] == ['power_unsure']
    assert 'dc_at_ac_place' not in k['reasons']
    assert classify(53, 100, AKKU, 51, place_label='work')['type'] == 'AC'
    # elsewhere the same window is still a fast charge
    assert classify(53, 100, AKKU, 51, place_label='other')['type'] == 'DC'
    # the car's own report is the proof, home or not
    d = classify(53, 100, AKKU, 51, place_label='home', reported_max_kw=48.0)
    assert d['type'] == 'DC' and 'dc_at_ac_place' in d['reasons']


def test_02_heilen_macht_aus_dc_wieder_ac_und_fragt_die_wallbox(app_ctx):
    import app as A
    from services import shelly_link
    _, vid = app_ctx
    c = _fall(vid)
    r = A.heal_auto_charges(days=3650)
    assert r['changed'] == 1
    assert c.charge_type == 'AC'
    reasons = (c.review_reason or '').split(',')
    assert 'dc_at_ac_place' not in reasons and not any(x.startswith('dc_power') for x in reasons)
    assert 'wallbox_missing' in reasons and c.needs_review
    assert c.operator == 'Zuhause / privat'
    # the poll asks again from the charge on (it skipped DC charges)
    seit = shelly_link.nachfrage_seit(now_ts=int(_tag(14, 0).timestamp()))
    assert seit is not None and seit <= int(_tag(12, 8).timestamp())
    assert A.heal_auto_charges(days=3650)['changed'] == 0


def test_03_erkennung_im_lauf_bleibt_ac(app_ctx):
    import app as A
    from models.database import Charge
    _, vid = app_ctx
    _sync(vid, _tag(23, 43, 19), 53)
    _sync(vid, _tag(12, 8), 94, laedt=True, kw=6.5)
    end = _sync(vid, _tag(12, 59), 100)
    A._detect_auto_charge(end)
    rows = Charge.query.all()
    assert len(rows) == 1
    assert rows[0].charge_type == 'AC'
    assert 'dc_at_ac_place' not in (rows[0].review_reason or '')
