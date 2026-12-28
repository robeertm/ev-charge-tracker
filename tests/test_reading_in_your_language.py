# -*- coding: utf-8 -*-
"""Dates and numbers follow the language, and no list hides its cost column.

The driving log showed 2026-12-28 and 4.6 in a German page, the charge list
"30.0" next to "7,13 €", and a charge without a price read 0.00."""
import glob
import os
import re
import sys
from datetime import date, datetime

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services import units as U                    # noqa: E402
from services.i18n import set_language             # noqa: E402


@pytest.fixture(autouse=True)
def _back_to_german():
    yield
    set_language('de')


@pytest.mark.parametrize('lang, day, pct', [
    ('de', '03.04.2026', '7,5\u00a0%'), ('en', '3 Apr 2026', '7.5%'),
    ('fr', '03/04/2026', '7,5\u00a0%'), ('es', '03/04/2026', '7,5\u00a0%'),
    ('it', '03/04/2026', '7,5%'), ('nl', '03-04-2026', '7,5%')])
def test_day_and_percent_per_language(lang, day, pct):
    set_language(lang)
    assert U.day(date(2026, 4, 3)) == day
    assert U.day('2026-04-03T08:05:59') == day
    assert U.when(datetime(2026, 4, 3, 8, 5)) == day + ' 08:05'
    assert U.pct(7.5, 1) == pct


def test_nothing_known_is_not_a_zero():
    assert U.pct(None) == U.num(None) == '–'
    assert U.day(None) == U.when('') == ''
    assert U.day('not a date') == 'not a date'


def _read(name):
    with open(os.path.join(ROOT, 'templates', name), encoding='utf-8') as f:
        return f.read()


@pytest.mark.parametrize('name', ['trips.html', '_history_section.html', 'vehicle_raw.html'])
def test_the_lists_print_no_raw_numbers_or_dates(name):
    html = re.sub(r'style="[^"]*"', '', _read(name))
    assert not re.findall(r"""['"]%\.\df['"]\s*\|\s*format|strftime\('%d|replace\('T', ' '\)""", html)


def test_the_word_bucket_is_not_shown_to_anyone():
    import json
    for path in glob.glob(os.path.join(ROOT, 'translations', '*.json')):
        with open(path, encoding='utf-8') as f:
            texts = json.load(f)
        assert not [k for k, v in texts.items() if re.search(r'\bbucket\b', str(v), re.I)], path
