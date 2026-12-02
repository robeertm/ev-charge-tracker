# -*- coding: utf-8 -*-
"""Speed-ups in the trip feed must not change a single number."""
import random
from datetime import datetime, timedelta
from types import SimpleNamespace

from services import trips_service as ts


def _linear_after(events, t, hours=ts._SDK_DEST_MAX_GAP_HOURS):
    cap = t + timedelta(hours=hours)
    for pe in events:
        if pe.arrived_at is not None and t <= pe.arrived_at <= cap:
            return pe
    return None


def test_find_pe_after_matches_linear_scan():
    rnd = random.Random(7)
    base = datetime(2024, 1, 1)
    evs = [SimpleNamespace(arrived_at=None)] + [
        SimpleNamespace(arrived_at=base + timedelta(minutes=rnd.randint(0, 60000)))
        for _ in range(300)]
    evs.sort(key=lambda e: (e.arrived_at is not None, e.arrived_at or base))
    indexed = ts._EvList(evs)
    for _ in range(500):
        t = base + timedelta(minutes=rnd.randint(-500, 61000))
        assert ts._find_pe_after(indexed, t) is _linear_after(evs, t)
        assert ts._find_pe_after(evs, t) is _linear_after(evs, t)


def test_lookup_keys_cached_and_equal():
    rows = [(datetime(2024, 1, 1) + timedelta(hours=i), float(i)) for i in range(50)]
    lk = ts._Lookup(rows)
    t = datetime(2024, 1, 2, 5, 30)
    assert ts._cum_regen_at(lk, t) == ts._cum_regen_at(list(rows), t)
    assert ts._cum_regen_at_or_after(lk, t) == ts._cum_regen_at_or_after(list(rows), t)
