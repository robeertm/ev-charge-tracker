#!/usr/bin/env python3
"""Render static/icons/app-icon.svg to every PNG size the installable app needs.

Run from the repo root:  python3 tools/make_app_icons.py
Needs Playwright with Chromium (renders gradients and strokes faithfully,
ImageMagick's own SVG renderer does not) and Pillow (for the .ico bundle).
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'static', 'icons')
SRC = os.path.join(OUT, 'app-icon.svg')
SIZES = {
    'apple-touch-icon.png': 180,
    'icon-192.png': 192,
    'icon-512.png': 512,
    'icon-maskable-512.png': 512,
    'favicon-32.png': 32,
    'favicon-16.png': 16,
}


def main():
    from playwright.sync_api import sync_playwright
    svg = open(SRC, encoding='utf-8').read()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for name, size in SIZES.items():
            page = browser.new_page(viewport={'width': 600, 'height': 600})
            page.set_content(
                '<html><body style="margin:0">'
                f'<div style="width:{size}px;height:{size}px">'
                + svg.replace('width="512" height="512"', f'width="{size}" height="{size}" style="display:block"', 1)
                + '</div></body></html>')
            page.screenshot(path=os.path.join(OUT, name), clip={'x': 0, 'y': 0, 'width': size, 'height': size})
            page.close()
        browser.close()
    make_ico()


def make_ico():
    try:
        from PIL import Image
    except ImportError:
        print('Pillow missing: run again with "--ico-only" in an environment that has it')
        return
    big = Image.open(os.path.join(OUT, 'icon-512.png')).convert('RGBA')
    big.save(os.path.join(OUT, 'favicon.ico'), sizes=[(16, 16), (32, 32), (48, 48)])


if __name__ == '__main__':
    import sys
    if '--ico-only' in sys.argv:
        make_ico()
    else:
        main()
