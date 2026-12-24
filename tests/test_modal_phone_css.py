# -*- coding: utf-8 -*-
"""Dialog rules for phones stay in the stylesheet (44 px controls, one width, themed lines)."""
import os

CSS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'static', 'css', 'custom.css')


def _css():
    with open(CSS, encoding='utf-8') as f:
        return f.read()


def test_modal_controls_reach_44px_on_phones():
    s = _css()
    assert '.modal-content .btn { min-height: 44px' in s
    assert '.form-select-sm):not(textarea)' in s and 'min-height: 44px' in s


def test_modal_sheets_share_one_inset_width():
    s = _css()
    assert '.modal-dialog.modal-fullscreen-md-down { width: auto' in s
    assert '.modal-dialog:not(.modal-fullscreen) { margin: .5rem' in s


def test_modal_lines_follow_theme():
    assert '.modal-header, .modal-footer { border-color: var(--ev-border); }' in _css()
