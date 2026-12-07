"""Shared Chart.js settings (v3.0.222).

WebKit at a phone's pixel density shows a chart whose pixels change at the
moment it scrolls into view at the wrong scale (giant axis labels, no bars)
until the next paint. Measured on the phone profile: a forced redraw when a
chart becomes visible makes it worse, a chart that is drawn once and left
alone is always right. So every page that draws charts loads one settings
file right after Chart.js, and nothing repaints canvases behind its back.
"""
import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATES = os.path.join(ROOT, 'templates')
SETUP = os.path.join(ROOT, 'static', 'js', 'chart-setup.js')
CHART_TAG = "vendor/chartjs-4.4.6/chart.umd.js"


def _templates():
    for name in sorted(os.listdir(TEMPLATES)):
        if name.endswith('.html'):
            with open(os.path.join(TEMPLATES, name), encoding='utf-8') as fh:
                yield name, fh.read()


def test_every_page_with_charts_loads_the_shared_settings_right_after_chartjs():
    pages = 0
    for name, html in _templates():
        if CHART_TAG not in html:
            continue
        pages += 1
        lines = [l.strip() for l in html.splitlines()]
        i = next(n for n, l in enumerate(lines) if CHART_TAG in l)
        assert "js/chart-setup.js" in lines[i + 1], name
    assert pages >= 3        # dashboard, report, energy per day


def test_nothing_toggles_canvases_to_force_a_repaint():
    # The v3.0.222 first attempt (display none → back on every page-height
    # change) repainted every chart at random moments — exactly the trigger.
    for name, html in _templates():
        assert not re.search(r"querySelectorAll\(['\"]canvas['\"]\)[\s\S]{0,400}style\.display\s*=\s*['\"]none",
                             html), name


def test_settings_keep_a_chart_that_is_fine_untouched():
    with open(SETUP, encoding='utf-8') as fh:
        js = fh.read()
    assert 'maintainAspectRatio = false' in js and 'responsive = true' in js
    assert 'resizeDelay' in js                       # one resize after the page settled
    assert 'style.display' not in js                 # no forced repaint
    assert 'currentDevicePixelRatio' not in js       # no forced re-rasterisation
    assert 'IntersectionObserver' in js and 'chart.resize()' in js


@pytest.mark.skipif(not shutil.which('node'), reason='node not installed')
def test_settings_file_is_valid_javascript():
    subprocess.run(['node', '--check', SETUP], check=True)
