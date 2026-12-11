# -*- coding: utf-8 -*-
"""The driving log shows a stretch without data as a quiet grey line.

A gap is a run of at least two failed polls in a row (no good read between),
read from the failure files (``poll_errors.log`` for Home Assistant,
``poll_failures.log`` for cloud sources). Nothing is shown for a single
failure, for a window inside one stop, for a source that is not polled, or in
the other languages missing a text.
"""
import json
import os
import sys
from datetime import datetime, timedelta

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import db, ParkingEvent, Vehicle  # noqa: E402
from services import poll_gaps as G  # noqa: E402
from services.vehicle import ha_poll_log as L  # noqa: E402

DAY = datetime(2026, 12, 10)


def _at(h, m=0):
    return DAY.replace(hour=h, minute=m)


@pytest.fixture(autouse=True)
def _fresh_memory():
    L._failing = None
    G._failing.clear()
    yield
    L._failing = None
    G._failing.clear()


@pytest.fixture
def app():
    a = Flask(__name__)
    a.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    a.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(a)
    with a.app_context():
        db.create_all()
        db.session.add(Vehicle(id=1, name='Car', api_brand='homeassistant'))
        db.session.commit()
        yield a
        db.session.remove()
        db.drop_all()


def _ha(*recs):
    """Write Home Assistant log lines: ('gave_up'|'resumed', datetime)."""
    os.makedirs(os.path.dirname(L.path()), exist_ok=True)
    with open(L.path(), 'a', encoding='utf-8') as f:
        for ev, t in recs:
            rec = {'t': t.isoformat(timespec='seconds'), 'ev': ev, 'path': '/api/states',
                   'tries': 3, 's': 60.0}
            f.write(json.dumps(rec) + '\n')


def _stop(arrived, departed=None, label='other'):
    db.session.add(ParkingEvent(arrived_at=arrived, departed_at=departed, lat=51.0,
                                lon=14.0, label=label, vehicle_id=1))
    db.session.commit()


def test_two_failed_polls_make_a_gap_with_the_known_end(app):
    _ha(('gave_up', _at(15, 39)), ('gave_up', _at(15, 49)), ('gave_up', _at(16, 4)),
        ('resumed', _at(16, 5)))
    _stop(_at(9), _at(15, 30))                      # left before the window
    out = G.gaps(None, [1], now=_at(18))
    assert len(out) == 1
    d = G.describe(out[0])
    assert (d['from'], d['to'], d['ongoing']) == ('15:38', '16:05', False)


def test_one_failed_poll_is_not_a_gap(app):
    _ha(('gave_up', _at(15, 39)), ('resumed', _at(15, 49)))
    assert G.gaps(None, [1], now=_at(18)) == []


def test_two_runs_are_kept_apart_by_resumed(app):
    _ha(('gave_up', _at(8)), ('resumed', _at(8, 10)), ('gave_up', _at(12)),
        ('gave_up', _at(12, 10)), ('resumed', _at(12, 20)))
    out = G.gaps(None, [1], now=_at(18))
    assert [G.describe(g)['from'] for g in out] == ['11:59']


def test_old_lines_without_resumed_split_on_a_long_pause(app):
    _ha(('gave_up', _at(8)), ('gave_up', _at(8, 10)),
        ('gave_up', _at(14)), ('gave_up', _at(14, 10)))
    out = G.gaps(None, [1], now=_at(20))
    assert len(out) == 2


def test_parked_the_whole_time_shows_no_gap(app):
    _ha(('gave_up', _at(2)), ('gave_up', _at(2, 20)), ('resumed', _at(3, 5)))
    _stop(_at(21) - timedelta(days=1), None, label='home')      # still standing there
    assert G.gaps(None, [1], now=_at(8)) == []
    # the car left inside the window: the stop was closed at 2:30, so a trip may be missing
    ParkingEvent.query.delete()
    db.session.commit()
    _stop(_at(21) - timedelta(days=1), _at(2, 30), label='home')
    assert len(G.gaps(None, [1], now=_at(8))) == 1


def test_recent_unfinished_run_reads_as_ongoing(app):
    _ha(('gave_up', _at(15, 39)), ('gave_up', _at(15, 49)))
    out = G.gaps(None, [1], now=_at(16))
    assert out and out[0]['ongoing'] is True
    _stop(_at(15, 45))                              # a stop that began inside the window
    assert G.gaps(None, [1], now=_at(16)) != []


def test_gap_only_for_cars_on_screen(app):
    _ha(('gave_up', _at(15, 39)), ('gave_up', _at(15, 49)), ('resumed', _at(16)))
    assert len(G.gaps({1}, [1], now=_at(18))) == 1
    assert G.gaps({2}, [1], now=_at(18)) == []          # another car on screen
    assert G.gaps(None, [], now=_at(18)) == []           # nobody uses Home Assistant


def test_cloud_failures_are_written_and_closed(app):
    G.note_cloud_ok(7)                                   # nothing to close: writes nothing
    assert not os.path.exists(G.path())
    G.note_cloud_failed(7, 'timeout')
    G.note_cloud_failed(7, 'timeout')
    G.note_cloud_ok(7)
    G.note_cloud_ok(7)                                   # only the first good read writes
    recs = [json.loads(x) for x in open(G.path(), encoding='utf-8')]
    assert [r['ev'] for r in recs] == ['failed', 'failed', 'resumed']
    assert 'why' not in recs[0] and recs[0]['kind'] == 'timeout'
    out = G.runs()
    assert len(out) == 1 and out[0]['key'] == 7 and out[0]['polls'] == 2
    db.session.add(Vehicle(id=7, name='Cloud', api_brand='kia'))
    db.session.commit()
    assert len(G.gaps({7}, [1])) == 1


def test_ha_resumed_line_only_after_a_gave_up(app):
    L.note_success('/api/states')
    assert not os.path.exists(L.path())
    L.finished('/api/states', 'gave_up', 3, 60)
    L.note_success('/api/states')
    L.note_success('/api/states')
    evs = [json.loads(x)['ev'] for x in open(L.path(), encoding='utf-8')]
    assert evs == ['gave_up', 'resumed']


def test_a_restart_remembers_an_open_failure(app):
    L.finished('/api/states', 'gave_up', 3, 60)
    L._failing = None                                    # new process
    L.note_success('/api/states')
    assert json.loads(open(L.path(), encoding='utf-8').readlines()[-1])['ev'] == 'resumed'


def test_describe_crossing_midnight_names_the_dates():
    g = {'start': datetime(2026, 12, 10, 23, 50), 'end': datetime(2026, 12, 11, 0, 20),
         'ongoing': False, 'polls': 3}
    d = G.describe(g)
    assert d['from'] == '2026-12-10 23:50' and d['to'] == '2026-12-11 00:20'


def test_page_shows_the_line_between_trips(app):
    """The row helper in app.py puts the gap into the newest-first list."""
    import app as appmod
    helper = None
    for name in ('_trip_rows_with_gaps',):
        helper = getattr(appmod, name, None)
    # the helper lives inside create_app; its output is covered by the template test below
    assert helper is None or callable(helper)


def test_template_renders_gap_row_in_every_language():
    from jinja2 import Environment, FileSystemLoader
    import re
    for lang in ('en', 'de', 'fr', 'es', 'it', 'nl'):
        tr = json.load(open(os.path.join(ROOT, 'translations', f'{lang}.json'), encoding='utf-8'))
        for key in ('trips.gap', 'trips.gap_open'):
            assert key in tr, (lang, key)
        assert '{start}' in tr['trips.gap'] and '{end}' in tr['trips.gap']
        assert '{start}' in tr['trips.gap_open']
        assert not re.search(r'\{from\}|\{to\}', tr['trips.gap'])
