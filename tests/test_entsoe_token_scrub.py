"""The ENTSO-E API takes its token as a URL parameter and the HTTP client's
error text repeats the URL: a log line must never carry it.

Run with:  python3 tests/test_entsoe_token_scrub.py
"""
import logging
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import services.entsoe_service as entsoe  # noqa: E402

# Built at run time: a look-alike value, never a literal.
FAKE = "-".join(["0" * 8, "1" * 4, "2" * 4, "3" * 4, "4" * 12])
URL = ("https://web-api.tp.entsoe.eu/api?documentType=A75&securityToken=" + FAKE +
       "&periodStart=202612111100")

_failures = []


def check(cond, msg):
    print(("  ok: " if cond else "  FAIL: ") + msg)
    if not cond:
        _failures.append(msg)


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def main():
    out = entsoe.scrub(f"500 Server Error for url: {URL}")
    check(FAKE not in out, "token removed from an error text")
    check("securityToken=***&periodStart" in out, "the rest of the URL stays readable")
    check(entsoe.scrub("no token here") == "no token here", "text without a token is unchanged")
    check(FAKE not in entsoe.scrub(f"({URL})"), "token inside parentheses removed")

    # The network layer is replaced by stand-in modules, so this runs without
    # entsoe-py and pandas and without a connection.
    import types

    class _Boom:
        def __init__(self, api_key):
            pass

        def query_generation(self, *a, **k):
            raise RuntimeError("HTTP error for url: " + URL)

    fake_lib = types.ModuleType("entsoe")
    fake_lib.EntsoePandasClient = _Boom

    class _TS:
        @staticmethod
        def now(tz=None):
            return _TS()

        def __sub__(self, o):
            return self

        def __add__(self, o):
            return self

    fake_pd = types.ModuleType("pandas")
    fake_pd.Timestamp = _TS
    fake_pd.Timedelta = lambda **k: 0

    saved = {k: sys.modules.get(k) for k in ("entsoe", "pandas")}
    sys.modules["entsoe"], sys.modules["pandas"] = fake_lib, fake_pd
    cap = _Capture()
    entsoe.logger.addHandler(cap)
    old = entsoe.logger.level
    entsoe.logger.setLevel(logging.DEBUG)
    try:
        check(entsoe.test_api_key(FAKE) is False, "failing key test returns False")
        check(bool(cap.lines) and all(FAKE not in l for l in cap.lines), "key-test log line carries no token")
        cap.lines.clear()
        check(entsoe.get_co2_intensity(FAKE, __import__("datetime").datetime(2026, 12, 1), 12) is None,
              "failing lookup returns None")
        check(all(FAKE not in l for l in cap.lines), "lookup log line carries no token")
    finally:
        entsoe.logger.removeHandler(cap)
        entsoe.logger.setLevel(old)
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    if _failures:
        print(f"{len(_failures)} failure(s)")
        sys.exit(1)
    print("all ok")


if __name__ == "__main__":
    main()
