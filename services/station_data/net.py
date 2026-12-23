# -*- coding: utf-8 -*-
"""The one door to the network for charging-station data.

Everything the station adapters send goes through :func:`fetch`, so a test
can replace this single function and see every URL and request body. Under
pytest the real function refuses to run: a test never reaches out by
accident.
"""
from __future__ import annotations

import logging
import os
import shutil
import threading
import time
import urllib.request

logger = logging.getLogger(__name__)

USER_AGENT = 'EV-Charge-Tracker (self-hosted; https://github.com/robeertm/ev-charge-tracker)'
_LOCK = threading.Lock()
_LAST: dict[str, float] = {}
_MIN_INTERVAL_S = 2.0       # per host: be gentle with shared public services


class Offline(Exception):
    """The network is not available (or not allowed)."""


def _under_test() -> bool:
    return 'PYTEST_CURRENT_TEST' in os.environ


def _throttle(url: str) -> None:
    host = url.split('/')[2] if '://' in url else url
    with _LOCK:
        wait = _MIN_INTERVAL_S - (time.time() - _LAST.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        _LAST[host] = time.time()


def fetch(url: str, *, data: bytes | None = None, headers: dict | None = None,
          timeout: float = 60.0, dest: str | None = None):
    """GET (or POST when ``data`` is given). Returns the body as bytes, or the
    path ``dest`` when the body was streamed to a file. Raises on failure."""
    if _under_test():
        raise Offline('network disabled under test')
    _throttle(url)
    req = urllib.request.Request(url, data=data, headers={'User-Agent': USER_AGENT,
                                                          **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if dest is None:
            return resp.read()
        tmp = dest + '.part'
        with open(tmp, 'wb') as fh:
            shutil.copyfileobj(resp, fh, length=1 << 16)
        os.replace(tmp, dest)
        return dest


fetch._real = True


def available() -> bool:
    """False while the real fetch would refuse (under pytest without a fake)."""
    return not (getattr(fetch, '_real', False) and _under_test())
