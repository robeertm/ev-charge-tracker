# -*- coding: utf-8 -*-
"""WCAG AA contrast on every main page, light and dark (v3.0.214).

Real instance with the demo dataset in Chromium. Every visible text node must
reach 4.5:1 (3:1 for large text) against its composited background. Findings
listed in EXEMPT carry a reason. Set EV_CONTRAST_REPORT=1 to print the full
list of the worst elements instead of failing on the first few.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contrast_lib import JS_AUDIT  # noqa: E402
from test_mobile_390 import phone_app, sync_api, PAGES  # noqa: E402,F401

# selector fragment -> reason
EXEMPT = {
    'leaflet': 'map attribution/controls are third-party content',
}


def _scan(page, base, path, theme):
    page.goto(base + path, wait_until='load', timeout=60000)
    page.add_style_tag(content='*,*::before,*::after{transition:none!important;animation:none!important}')
    page.evaluate("t => document.documentElement.setAttribute('data-bs-theme', t)", theme)
    page.evaluate("document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))")
    return page.evaluate(JS_AUDIT)


def test_text_contrast_aa_light_and_dark(phone_app):
    base, _ = phone_app
    bad, worst = [], []
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception:
            pytest.skip('no Chromium available')
        ctx = browser.new_context(viewport={'width': 1280, 'height': 900})
        ctx.route('**://*.tile.openstreetmap.org/**', lambda route: route.abort())
        page = ctx.new_page()
        page.goto(base + '/', wait_until='load')
        for theme in ('light', 'dark'):
            for path in PAGES:
                for r in _scan(page, base, path, theme):
                    if any(k in r['sel'] for k in EXEMPT):
                        continue
                    worst.append((r['ratio'] - r['need'], theme, path, r))
                    if r['ratio'] < r['need']:
                        bad.append(f"[{theme} {path}] {r['ratio']}:1 < {r['need']} {r['sel']} '{r['text']}' {r['fg']}")
        browser.close()
    if os.environ.get('EV_CONTRAST_REPORT'):
        seen = set()
        for d, theme, path, r in sorted(worst, key=lambda x: x[0]):
            k = (theme, r['sel'])
            if k in seen:
                continue
            seen.add(k)
            if len(seen) <= 60:
                print(f"{r['ratio']:5} need {r['need']} {theme:5} {path:12} {r['sel']} '{r['text']}'")
    assert not bad, '\n'.join(sorted(set(bad))[:40])
