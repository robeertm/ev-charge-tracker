#!/usr/bin/env python3
"""Page load measurement at phone size (WebKit 390 px), network throttled.

    EV_DATA_DIR=<seeded dir> python tools/perf_measure.py [--runs 5] [--json out.json]

Needs a database seeded with `EV_SEED_DAYS=1825 python tools/seed_demo.py`
(five years of invented data) and Playwright with WebKit. Starts its own
instance on a free port. WebKit has no network emulation, so every local
response is held back by a fixed latency plus size / bandwidth (about a slow
4G link). External requests are blocked. Prints the median of N runs per page:
server time, bytes on the wire (gzip as sent), DOM nodes and load time.
"""
import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = ['/', '/history', '/history?per_page=200', '/report', '/trips',
         '/input', '/maintenance']
LATENCY_S = 0.15
BYTES_PER_S = 1.6e6 / 8


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--runs', type=int, default=5)
    ap.add_argument('--json')
    a = ap.parse_args()
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = dict(os.environ, SECRET_KEY='perf-test-only', APP_HOST='127.0.0.1',
               APP_PORT=str(port))
    proc = subprocess.Popen([os.environ.get('APP_PYTHON', sys.executable), 'app.py'], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f'http://127.0.0.1:{port}'
    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(base + '/api/health', timeout=2).read()
                break
            except Exception:
                time.sleep(0.5)
        from playwright.sync_api import sync_playwright
        out = {}
        with sync_playwright() as p:
            br = p.webkit.launch()
            for path in PAGES:
                runs = []
                for _ in range(a.runs):
                    ctx = br.new_context(viewport={'width': 390, 'height': 844},
                                         has_touch=True, is_mobile=True, device_scale_factor=2,
                                         extra_http_headers={'Accept-Encoding': 'gzip'})
                    sizes = []

                    def handle(route, request):
                        if not request.url.startswith(base):
                            return route.abort()
                        t0 = time.time()
                        resp = route.fetch()
                        body = resp.body()
                        sizes.append((len(body), time.time() - t0))
                        time.sleep(LATENCY_S + len(body) / BYTES_PER_S)
                        route.fulfill(response=resp, body=body)
                    pg = ctx.new_page()
                    # First-run redirect to /settings happens once per session:
                    # burn it unthrottled so the measured visit is the real page.
                    pg.route('**/*', lambda r: r.abort() if not r.request.url.startswith(base) else r.continue_())
                    pg.goto(base + '/', wait_until='load', timeout=120000)
                    pg.unroute_all(behavior='ignoreErrors')
                    ctx.route('**/*', handle)
                    t = time.time()
                    pg.goto(base + path, wait_until='load', timeout=120000)
                    load = time.time() - t
                    pg.wait_for_timeout(1500)
                    nodes = pg.evaluate('document.getElementsByTagName("*").length')
                    html_b, html_s = sizes[0] if sizes else (0, 0)
                    runs.append(dict(load_s=load, html_kb=html_b / 1024,
                                     server_s=html_s, total_kb=sum(x[0] for x in sizes) / 1024,
                                     nodes=nodes))
                    ctx.unroute_all(behavior='ignoreErrors')
                    ctx.close()
                out[path] = {k: round(statistics.median(r[k] for r in runs), 3)
                             for k in runs[0]}
                print(path, out[path], flush=True)
            br.close()
        if a.json:
            json.dump(out, open(a.json, 'w'), indent=1)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


if __name__ == '__main__':
    main()
