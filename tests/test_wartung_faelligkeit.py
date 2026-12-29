# -*- coding: utf-8 -*-
"""Maintenance due: singular and plural per language, newest entry per kind, usual interval as fallback, km
projected from the last 90 days, each car with its own odometer."""
import json
import os
import re
import sys
from datetime import date, datetime, timedelta

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from models.database import db, MaintenanceEntry, Vehicle, VehicleSync  # noqa: E402
from services import maintenance_service as M  # noqa: E402

NB = '\u00a0'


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


def _car(name='Car', odo=20000, per_day=30):
    v = Vehicle(name=name, api_brand='kia')
    db.session.add(v); db.session.commit()
    for days in (60, 0):
        db.session.add(VehicleSync(vehicle_id=v.id, odometer_km=odo - per_day * days,
                                   timestamp=datetime.now() - timedelta(days=days)))
    db.session.commit()
    return v


def _entry(v, item_type, ago=100, **kw):
    e = MaintenanceEntry(vehicle_id=v.id, item_type=item_type,
                         date=date.today() - timedelta(days=ago), **kw)
    db.session.add(e); db.session.commit()
    return e


def _in(days):
    return date.today() + timedelta(days=days)


def test_inspection_date_and_tyre_km(app):
    v = _car()
    _entry(v, 'tuv', next_due_date=_in(20))
    _entry(v, 'tires_summer', next_due_km=20600)
    items = M.get_due_items(vehicle_id=v.id)
    # 600 km at 30 km a day are 20 days
    assert [i['item_type'] for i in items] == ['tuv', 'tires_summer']
    assert [i['severity'] for i in items] == ['due_soon', 'due_soon']
    assert '3' in items[0]['reasons'][0]
    assert '600' in items[1]['reasons'][0] and '3' in items[1]['reasons'][0]


def test_nothing_due_gives_nothing(app):
    v = _car()
    _entry(v, 'tuv', next_due_date=_in(31))
    _entry(v, 'brakes', next_due_km=22000)
    assert M.get_due_items(vehicle_id=v.id) == []


def test_projection_reaches_a_limit_beyond_1000_km(app):
    v = _car(per_day=100)
    _entry(v, 'brakes', next_due_km=22000)
    assert len(M.get_due_items(vehicle_id=v.id)) == 1


def test_newer_entry_replaces_and_interval_is_the_fallback(app):
    v = _car()
    _entry(v, 'tires_winter', ago=300, next_due_date=_in(-100))
    _entry(v, 'tires_summer', ago=10)                      # due in about 6 months
    _entry(v, 'wiper', ago=360)                            # 12 months
    _entry(v, 'inspection', ago=10, odometer_km=19500)     # 30 000 km
    items = M.get_due_items(vehicle_id=v.id)
    assert [i['item_type'] for i in items] == ['wiper']


def test_each_car_has_its_own_odometer(app):
    a, b = _car('A', odo=20000), _car('B', odo=90000)
    _entry(a, 'brakes', next_due_km=20500)
    _entry(b, 'brakes', next_due_km=95000)
    items = M.dashboard_line(None)
    assert [(i['car'], i['severity']) for i in items] == [('A', 'due_soon')]


# ── one, two, none: per language ──────────────────────────────────────
WORDS = {   # (one day, days, one week, weeks, today)
    'de': ('1 Tag', '2 Tage', '1 Woche', '2 Wochen', 'heute'),
    'en': ('1 day', '2 days', '1 week', '2 weeks', 'today'),
    'es': ('1 día', '2 días', '1 semana', '2 semanas', 'hoy'),
    'fr': ('1 jour', '2 jours', '1 semaine', '2 semaines', 'aujourd’hui'),
    'it': ('1 giorno', '2 giorni', '1 settimana', '2 settimane', 'oggi'),
    'nl': ('1 dag', '2 dagen', '1 week', '2 weken', 'vandaag'),
}


@pytest.fixture
def language():
    from services import i18n, units
    yield i18n.set_language
    i18n.set_language('de')
    units.set_unit('km')


def _has(text, words):
    """``words`` as whole words: "1 day" is not found in "1 days"."""
    return re.search(r'(?<!\w)' + re.escape(words.replace(' ', NB)) + r'(?!\w)', text)


@pytest.mark.parametrize('lang', sorted(WORDS))
def test_singular_and_plural_of_days_weeks_and_km(app, language, lang):
    language(lang)
    day, days, week, weeks, today = WORDS[lang]
    german_dative = {'2 Tage': '2 Tagen'}               # "in 2 Tagen", but "2 Tage überfällig"

    def reasons(**kw):
        MaintenanceEntry.query.delete()
        _entry(v, 'brakes', **kw)
        item, = M.get_due_items(vehicle_id=v.id)
        return item['reasons'][0]
    v = _car(per_day=30)
    assert today in reasons(next_due_date=_in(0))
    assert _has(reasons(next_due_date=_in(1)), day)
    assert _has(reasons(next_due_date=_in(2)), german_dative.get(days, days))
    assert _has(reasons(next_due_date=_in(-1)), day)
    assert _has(reasons(next_due_date=_in(-2)), days)
    assert _has(reasons(next_due_date=_in(14)), weeks)
    # the distance, and how long that takes at 30 km a day
    assert today in reasons(next_due_km=20000) and '0' not in reasons(next_due_km=20000)
    for km, eta in ((1, None), (2, None), (30, day), (60, days), (420, weeks)):
        text = reasons(next_due_km=20000 + km)
        assert _has(text, f'{km} km'), text
        assert ('(' in text) == (eta is not None) and (eta is None or _has(text, eta)), text
        assert ' ' not in text[text.find('('):] or eta is None, text      # brackets stay in one line
    assert _has(reasons(next_due_km=19999), '1 km') and _has(reasons(next_due_km=19998), '2 km')
    # a single week is never reached by the rounding of today, its text is there anyway
    for key in ('maint.due_in_weeks', 'maint.eta_weeks'):
        assert _has(M._glue(M._count(key, weeks=1)), week) and _has(M._glue(M._count(key, weeks=2)), weeks)


def test_every_counted_text_has_its_singular():
    for lang in WORDS:
        with open(os.path.join(ROOT, 'translations', lang + '.json'), encoding='utf-8') as f:
            tr = json.load(f)
        for key in ('due_in_days', 'overdue_days', 'due_in_weeks', 'eta_days', 'eta_weeks'):
            one, more = tr[f'maint.{key}_one'], tr[f'maint.{key}']
            assert '{' not in one and '1 ' in one and '{' in more, (lang, key)
            assert one != re.sub(r'\{\w+\}', '1', more), (lang, key)


def test_reading_the_due_items_writes_nothing(app):
    from sqlalchemy import event
    v = _car()
    _entry(v, 'tuv', next_due_date=_in(1))
    seen = []

    def note(conn, cur, statement, *rest):
        seen.append(statement.split(None, 1)[0].upper())
    event.listen(db.engine, 'before_cursor_execute', note)
    try:
        assert M.dashboard_line(v.id) and M.dashboard_line(None)
    finally:
        event.remove(db.engine, 'before_cursor_execute', note)
    assert set(seen) == {'SELECT'}


def test_a_line_break_falls_between_two_items_only():
    with open(os.path.join(ROOT, 'templates', 'dashboard.html'), encoding='utf-8') as f:
        line = f.read().split('id="dashMaintDue"', 1)[1].split('</a>', 1)[0]
    assert re.search(r'for m in maint_due %}<span class="ev-part', line)
    with open(os.path.join(ROOT, 'templates', 'maintenance.html'), encoding='utf-8') as f:
        assert 'parts(item.reasons)' in f.read()
