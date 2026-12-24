"""The long lists scroll with the page, not in an inner box (#4015 follow-up)."""
import os
import re

CSS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'static', 'css', 'custom.css')


def test_sticky_head_has_no_inner_scroll_box():
    css = open(CSS, encoding='utf-8').read()
    block = re.search(r'\.ev-sticky-head\s*\{([^}]*)\}', css).group(1)
    assert 'max-height: none' in block
    assert 'overflow-y: visible' in block
    assert '78vh' not in block
