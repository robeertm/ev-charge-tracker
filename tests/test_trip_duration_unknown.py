"""A drive dated on one second after a long silence is shown as unknown."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from pathlib import Path

from services.trips_service import unknown_duration_window

T0 = datetime(2026, 12, 1, 8, 40, 0)


def _pair(seen_min_before=85, gap_s=0):
    prev = NS(departed_at=T0, last_seen_at=T0 - timedelta(minutes=seen_min_before),
              arrived_at=T0 - timedelta(hours=9))
    curr = NS(arrived_at=T0 + timedelta(seconds=gap_s))
    return prev, curr


def test_long_silence_same_second_is_unknown():
    prev, curr = _pair(85)
    start, end = unknown_duration_window(prev, curr)
    assert (end - start).total_seconds() == 85 * 60


def test_recent_sighting_is_not_unknown():
    assert unknown_duration_window(*_pair(10)) is None


def test_real_gap_between_times_is_not_unknown():
    assert unknown_duration_window(*_pair(85, gap_s=600)) is None


def test_translations_have_keys_in_all_languages():
    keys = ('trips.duration_unknown', 'trips.seen_between',
            'trips.col_duration_min', 'trips.col_seen_between')
    for f in Path('translations').glob('*.json'):
        d = json.loads(f.read_text())
        for k in keys:
            assert d.get(k), (f.name, k)
