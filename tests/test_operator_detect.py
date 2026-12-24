# -*- coding: utf-8 -*-
import os, sys
from datetime import datetime, date
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tempfile
import pytest


@pytest.fixture
def app(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-opdetect-')
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'detect-test')
    from app import create_app
    a = create_app()
    a.config['TESTING'] = True
    with a.app_context():
        yield a


def _vid():
    from models.database import Vehicle
    return Vehicle.query.order_by(Vehicle.id.asc()).first().id


def _add(app, op, lat, lon, kind='AC', review=False):
    from models.database import Charge, db
    c = Charge(vehicle_id=_vid(), date=date(2026, 12, 1), kwh_loaded=10.0, charge_type=kind, operator=op,
               location_lat=lat, location_lon=lon, needs_review=review)
    db.session.add(c)
    db.session.commit()
    return c


def test_sure_when_all_close_charges_agree(app):
    from services import operator_detect as od
    _add(app, 'Alpha', 51.0, 14.0)
    _add(app, 'Alpha', 51.0001, 14.0)
    r = od.detect(51.0, 14.0, None, 'DC')
    assert r['operator'] == 'Alpha' and r['confidence'] == 'sure' and r['source'] == 'own_charges'


def test_guess_when_operators_differ_or_far(app):
    from services import operator_detect as od
    _add(app, 'Alpha', 51.0, 14.0)
    _add(app, 'Beta', 51.0001, 14.0)
    assert od.detect(51.0, 14.0, None, 'DC')['confidence'] == 'guess'
    # 100 m away: AC memory still answers, but only as a guess; DC gets nothing
    _add(app, 'Gamma', 51.01, 14.0)
    assert od.detect(51.01 + 0.0009, 14.0, None, 'AC')['confidence'] == 'guess'
    assert od.detect(51.01 + 0.0009, 14.0, None, 'DC')['operator'] is None


def test_home_work_only_ac(app):
    from services import operator_detect as od
    assert od.detect(1.0, 1.0, None, 'AC', label='home')['source'] == 'home'
    assert od.detect(1.0, 1.0, None, 'AC', label='work')['source'] == 'work'
    assert od.detect(1.0, 1.0, None, 'DC', label='home')['operator'] is None


def test_wallbox_measurement_means_home(app):
    from models.database import WallboxCharge, db
    from services import operator_detect as od
    s, e = datetime(2026, 12, 1, 10), datetime(2026, 12, 1, 11)
    db.session.add(WallboxCharge(source_id='x', start_ts=int(s.timestamp()),
                                 end_ts=int(e.timestamp()), energy_kwh=5.0))
    db.session.commit()
    r = od.detect(None, None, None, 'AC', start=s, end=e)
    assert r['source'] == 'home' and r['confidence'] == 'sure'


def test_apply_stores_source_and_guess_reason(app):
    from services import charge_kind as ck
    from models.database import db
    _add(app, 'Alpha', 51.0, 14.0)
    _add(app, 'Beta', 51.0001, 14.0)
    c = _add(app, 'Zed', 51.0, 14.0, review=True)
    c.operator = None
    from services import operator_detect as od
    det = od.detect(51.0, 14.0, None, 'DC')
    ck.apply(c, kind='DC', place={'lat': 51.0, 'lon': 14.0, 'operator': det['operator'], 'detect': det,
                                  'reasons': ['operator_guess'], 'eur': None},
             reasons=[], battery_kwh=60.0, efficiency=0.9, keep_type=True, measured=True)
    assert c.operator_source == 'own_charges' and c.operator_confidence == 'guess'
    assert 'operator_guess' in c.review_reason
    # a confirmed name is not overwritten
    c.operator_source = ck.CONFIRMED_SOURCE
    ck.apply(c, kind='DC', place={'operator': c.operator, 'detect': {'operator': c.operator, 'source': 'home',
             'confidence': 'sure'}, 'reasons': []}, reasons=[], battery_kwh=60.0, efficiency=0.9,
             keep_type=True, measured=True)
    assert c.operator_source == ck.CONFIRMED_SOURCE
    db.session.rollback()


def test_backfill_skips_confirmed_and_priced(app):
    from services import charge_kind as ck
    c1 = _add(app, 'Alpha', 51.0, 14.0, review=True)
    c1.eur_per_kwh = 0.5
    c2 = _add(app, 'Alpha', 51.0, 14.0, review=False)
    from models.database import db
    db.session.commit()
    assert ck.backfill_open_operators(lambda v: 60.0, lambda v: 0.9) == 0
