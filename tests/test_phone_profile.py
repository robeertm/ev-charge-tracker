# -*- coding: utf-8 -*-
"""Phone mode (``is_mobile``) in the browser tests and tools always names a device pixel factor above 1.

WebKit 26.0 for Linux (Playwright 1.58) ends with a segmentation fault in phone mode when the factor is 1, which is what
Playwright takes when none is given: "Page crashed" / "Target page, context or browser has been closed" in more than half of the
loads, on a page of plain text just as on the pages of the app. No phone has a factor of 1. Use 2: it holds as well as 3 and
takes less memory (two browsers at once: 1.6 GB instead of 2.2 GB)."""
import ast
import glob
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def phone_contexts_without_factor(source):
    """Lines of ``new_context(..., is_mobile=...)`` where the factor is missing or a plain 1."""
    bad = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and getattr(node.func, 'attr', '') in ('new_context', 'new_page')):
            continue
        kw = {k.arg: k.value for k in node.keywords}
        mobile, factor = kw.get('is_mobile'), kw.get('device_scale_factor')
        if mobile is None or (isinstance(mobile, ast.Constant) and not mobile.value):
            continue
        if factor is None or (isinstance(factor, ast.Constant) and factor.value <= 1):
            bad.append(node.lineno)
    return bad


def test_every_phone_context_names_a_factor():
    files = glob.glob(os.path.join(ROOT, 'tests', '*.py')) + glob.glob(os.path.join(ROOT, 'tools', '*.py'))
    assert files
    bad = []
    for path in files:
        with open(path, encoding='utf-8') as f:
            bad += ['%s:%d' % (os.path.relpath(path, ROOT), n) for n in phone_contexts_without_factor(f.read())]
    assert not bad, 'phone mode without device_scale_factor (use 2, 3 takes 600 MB more), WebKit crashes: %s' % bad


def test_the_check_sees_a_missing_factor():
    assert phone_contexts_without_factor('b.new_context(is_mobile=True)') == [1]
    assert phone_contexts_without_factor('b.new_context(is_mobile=touch, device_scale_factor=1)') == [1]
    assert not phone_contexts_without_factor('b.new_context(is_mobile=True, device_scale_factor=3)')
    assert not phone_contexts_without_factor('b.new_context(viewport=v)')
