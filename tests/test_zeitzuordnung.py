# -*- coding: utf-8 -*-
"""Charges over midnight, month end, year end and the clock change.

A charge row carries ONE date (the day it started) plus clock times. Every
sum (day, month, year, cost, kWh) must count a charge exactly once, in the
period of its start, however long it runs. The expected figures below are
worked out by hand (see the table in the comments); the server zone is set
by the test itself, never taken from the machine.
"""
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import db, Charge  # noqa: E402
from services import stats_service as S  # noqa: E402
from services import charge_kind as CK  # noqa: E402
from services.vehicle.gps_time import to_local_naive  # noqa: E402


class _Zone:
    def __init__(self, name):
        self.name = name
        self.before = os.environ.get('TZ')

    def __enter__(self):
        os.environ['TZ'] = self.name
        time.tzset()
        return self

    def __exit__(self, *a):
        if self.before is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = self.before
        time.tzset()


@pytest.fixture
def app():
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
        yield a
        db.session.remove()
        db.drop_all()


def _c(d, h, m, eh, em, kwh, cost):
    db.session.add(Charge(date=d, charge_hour=h, charge_start_min=m,
                          charge_end_hour=eh, charge_end_min=em,
                          kwh_loaded=kwh, total_cost=cost, charge_type='AC'))


# ── window: start/end from date + clock times ──────────────────────────

# Fall: (date, start h:m, end h:m) -> expected (start, end) and minutes
WINDOWS = [
    # over midnight 22:00 -> 06:00 = 8 h
    (date(2027, 5, 10), (22, 0), (6, 0), datetime(2027, 5, 10, 22), datetime(2027, 5, 11, 6), 480),
    # month end: 23:30 on the 31st -> 01:30 on the 1st = 2 h
    (date(2027, 1, 31), (23, 30), (1, 30), datetime(2027, 1, 31, 23, 30), datetime(2027, 2, 1, 1, 30), 120),
    # year end
    (date(2027, 12, 31), (23, 0), (5, 15), datetime(2027, 12, 31, 23), datetime(2028, 1, 1, 5, 15), 375),
    # leap day into March
    (date(2028, 2, 29), (23, 0), (2, 0), datetime(2028, 2, 29, 23), datetime(2028, 3, 1, 2), 180),
    # same day
    (date(2027, 6, 1), (8, 0), (9, 30), datetime(2027, 6, 1, 8), datetime(2027, 6, 1, 9, 30), 90),
]


@pytest.mark.parametrize('d,s,e,w0,w1,mins', WINDOWS)
def test_charge_window_rolls_the_end_into_the_next_day(d, s, e, w0, w1, mins):
    c = Charge(date=d, charge_hour=s[0], charge_start_min=s[1],
               charge_end_hour=e[0], charge_end_min=e[1])
    got = CK.charge_window(c)
    assert got == (w0, w1)
    assert (got[1] - got[0]).total_seconds() / 60 == mins


# ── sums: counted once, in the month/year of the START ─────────────────

def _ledger():
    # month end 31.01. 23:30 -> 01:30 : January, 20 kWh, 6.00 EUR
    _c(date(2027, 1, 31), 23, 30, 1, 30, 20.0, 6.00)
    # 15.01. same day: 10 kWh, 3.00
    _c(date(2027, 1, 15), 8, 0, 10, 0, 10.0, 3.00)
    # 01.02. 00:10 -> 03:00 starts in February: 15 kWh, 4.50
    _c(date(2027, 2, 1), 0, 10, 3, 0, 15.0, 4.50)
    # clock change nights
    _c(date(2027, 3, 27), 22, 0, 6, 0, 30.0, 9.00)    # spring night, March
    _c(date(2027, 10, 30), 22, 0, 6, 0, 40.0, 12.00)  # autumn night, October
    # year end 31.12.2026 23:00 -> 05:00: 2026, not 2027
    _c(date(2026, 12, 31), 23, 0, 5, 0, 25.0, 7.50)
    db.session.commit()


def test_monthly_sums_match_hand_calculation(app):
    _ledger()
    rows = {(m['year'], m['month']): m for m in S.get_monthly_stats()}
    # Expected by hand (kWh, EUR, count)
    expect = {
        (2026, 12): (25.0, 7.50, 1),
        (2027, 1): (30.0, 9.00, 2),
        (2027, 2): (15.0, 4.50, 1),
        (2027, 3): (30.0, 9.00, 1),
        (2027, 10): (40.0, 12.00, 1),
    }
    assert set(rows) == set(expect)
    for k, (kwh, cost, n) in expect.items():
        assert (rows[k]['kwh'], rows[k]['cost'], rows[k]['count']) == (kwh, cost, n), k


def test_yearly_sums_match_hand_calculation(app):
    _ledger()
    rows = {y['year']: y for y in S.get_yearly_stats()}
    # 2026: 25 kWh / 7.50 | 2027: 30+15+30+40 = 115 kWh in 5 charges / 9+4.5+9+12 = 34.50
    assert (rows[2026]['kwh'], rows[2026]['cost'], rows[2026]['count']) == (25.0, 7.50, 1)
    assert (rows[2027]['kwh'], rows[2027]['cost'], rows[2027]['count']) == (115.0, 34.50, 5)


def test_sum_of_months_equals_sum_of_years_equals_summary(app):
    _ledger()
    months = S.get_monthly_stats()
    years = S.get_yearly_stats()
    total_kwh = 140.0
    assert round(sum(m['kwh'] for m in months), 1) == total_kwh
    assert round(sum(y['kwh'] for y in years), 1) == total_kwh
    assert round(sum(m['cost'] for m in months), 2) == round(sum(y['cost'] for y in years), 2) == 42.00
    assert sum(m['count'] for m in months) == 6


@pytest.mark.parametrize('zone', ['Europe/Berlin', 'UTC', 'America/Los_Angeles', 'Pacific/Auckland'])
def test_sums_do_not_depend_on_server_zone(app, zone):
    """Charges are stored as dates; grouping must not shift with the zone."""
    with _Zone(zone):
        _ledger()
        rows = {(m['year'], m['month']): m['kwh'] for m in S.get_monthly_stats()}
        assert rows[(2027, 1)] == 30.0 and rows[(2027, 2)] == 15.0
        assert rows[(2026, 12)] == 25.0


# ── timestamps -> local clock (zone ≠ Europe/Berlin) ───────────────────

def test_to_local_naive_converts_utc_into_server_zone():
    # 2027-01-31 22:30 UTC: Berlin 23:30 same day, Auckland 11:30 on 1 Feb
    t = datetime(2027, 1, 31, 22, 30, tzinfo=timezone.utc)
    with _Zone('Europe/Berlin'):
        assert to_local_naive(t) == datetime(2027, 1, 31, 23, 30)
    with _Zone('Pacific/Auckland'):
        assert to_local_naive(t) == datetime(2027, 2, 1, 11, 30)
    with _Zone('UTC'):
        assert to_local_naive(t) == datetime(2027, 1, 31, 22, 30)


def test_utc_start_after_local_midnight_belongs_to_the_next_local_day():
    # Berlin summer: 2027-06-30 22:30 UTC = 01.07. 00:30 local -> July
    with _Zone('Europe/Berlin'):
        t = to_local_naive('2027-06-30T22:30:00Z')
        assert t == datetime(2027, 7, 1, 0, 30)
        assert t.date() == date(2027, 7, 1)


def test_clock_change_nights_local_conversion():
    # spring: 28.03.2027 01:30 UTC = 03:30 CEST (02:xx does not exist)
    with _Zone('Europe/Berlin'):
        assert to_local_naive('2027-03-28T00:30:00Z') == datetime(2027, 3, 28, 1, 30)
        assert to_local_naive('2027-03-28T01:30:00Z') == datetime(2027, 3, 28, 3, 30)
        # autumn: 31.10.2027 00:30 UTC = 02:30 CEST, 01:30 UTC = 02:30 CET
        a = to_local_naive('2027-10-31T00:30:00Z')
        b = to_local_naive('2027-10-31T01:30:00Z')
        assert a == b == datetime(2027, 10, 31, 2, 30)
        # both sit on the same calendar day, so the day/month is unambiguous
        assert a.date() == date(2027, 10, 31)


def test_real_elapsed_time_over_the_clock_change_is_not_the_wall_clock():
    """22:00 -> 06:00 is 8 h on the wall clock but 7 h (spring) / 9 h (autumn)
    in reality. Documented here: charge_window uses the wall clock, so a
    duration derived from it is off by one hour on those two nights (finding,
    not changed: the kWh come from the meter, not from the duration)."""
    spring = CK.charge_window(Charge(date=date(2027, 3, 27), charge_hour=22, charge_start_min=0,
                                     charge_end_hour=6, charge_end_min=0))
    assert spring[1] - spring[0] == timedelta(hours=8)
    with _Zone('Europe/Berlin'):
        s = datetime(2027, 3, 27, 22).astimezone(timezone.utc)
        e = datetime(2027, 3, 28, 6).astimezone(timezone.utc)
        assert e - s == timedelta(hours=7)
        s = datetime(2027, 10, 30, 22).astimezone(timezone.utc)
        e = datetime(2027, 10, 31, 6).astimezone(timezone.utc)
        assert e - s == timedelta(hours=9)
