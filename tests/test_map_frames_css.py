"""Map frames stay inside their card on the phone: clipped, 44 px zoom buttons (EK32)."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _css():
    return open(os.path.join(ROOT, 'static/css/custom.css'), encoding='utf-8').read()


def test_map_frames_are_clipped():
    css = _css()
    m = re.search(r'#tripsMap, #vhMap, #locMap \{([^}]*)\}', css)
    assert m and 'overflow: hidden' in m.group(1) and 'max-width: 100%' in m.group(1)


def test_zoom_buttons_44px():
    css = _css()
    assert re.search(r'leaflet-control-zoom-out \{[^}]*width: 44px[^}]*height: 44px', css)


def test_dashboard_map_invalidates_size():
    html = open(os.path.join(ROOT, 'templates/dashboard.html'), encoding='utf-8').read()
    assert 'map.invalidateSize()' in html
