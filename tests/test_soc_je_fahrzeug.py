# -*- coding: utf-8 -*-
"""SoC and regen readings of the driving log are read per car.

Two cars with overlapping series: a trip of car A must never take a reading
of car B (the nearest sync in time) as its start or end SoC.

Run with:  python3 -m pytest tests/test_soc_je_fahrzeug.py
"""
from datetime import datetime, timedelta

from services import trips_service as T


def _rows():
    t0 = datetime(2026, 12, 1, 8, 0)
    rows = []
    for i in range(6):
        ts = t0 + timedelta(minutes=10 * i)
        rows.append((ts, 80 - i, 1))            # car A
        rows.append((ts + timedelta(minutes=1), 20 + i, 2))   # car B, overlapping
    return sorted(rows)


def test_lookup_is_split_by_car():
    lk = T._PerCar(_rows())
    a, b = lk.of(1), lk.of(2)
    assert [v for _, v in a] == [80, 79, 78, 77, 76, 75]
    assert [v for _, v in b] == [20, 21, 22, 23, 24, 25]
    t = datetime(2026, 12, 1, 8, 25)
    assert T._soc_before(a, t) == 78          # not car B's 22/23
    assert T._soc_before(b, t) == 22
    assert T._soc_min_in(a, datetime(2026, 12, 1, 8, 0), datetime(2026, 12, 1, 8, 59)) == 75
    assert T._soc_min_in(b, datetime(2026, 12, 1, 8, 0), datetime(2026, 12, 1, 8, 59)) == 20


def test_unknown_car_is_empty_and_none_is_all():
    lk = T._PerCar(_rows())
    assert not lk.of(99)
    assert len(lk.of(None)) == 12
    assert T._lookup_of(lk, 1) is lk.of(1)
    plain = T._Lookup([(datetime(2026, 1, 1), 5)])
    assert T._lookup_of(plain, 1) is plain
