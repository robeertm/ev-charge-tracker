# -*- coding: utf-8 -*-
"""Charts are drawn lazily so a tap is not stuck behind a dozen chart builds."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*p):
    with open(os.path.join(ROOT, *p), encoding='utf-8') as f:
        return f.read()


def test_helper_defined_after_chart_setup_loaded():
    js = _read('static', 'js', 'chart-setup.js')
    assert 'window.evLazyChart' in js
    assert 'IntersectionObserver' in js
    # a handle that can be destroyed before the chart exists (range switch)
    assert 'destroy: function' in js


def test_report_and_dashboard_use_lazy_charts():
    for name in ('report.html', 'dashboard.html'):
        html = _read('templates', name)
        assert 'chart-setup.js' in html
        assert 'evLazyChart(el, cfg)' in html, name
        assert 'const chart = new Chart(el, cfg)' not in html, name


def test_trip_popups_built_on_open():
    html = _read('templates', 'trips.html')
    assert 'marker.bindPopup(() =>' in html
