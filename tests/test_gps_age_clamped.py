"""The driving-log GPS age hint must never be negative (timestamp in the future)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_gps_minutes_ago_is_clamped():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    m = re.search(r"'minutes_ago':\s*(.+),\n", src)
    assert m and m.group(1).strip().startswith("max(0,")


def test_calc_line_has_unit_in_all_languages():
    import json
    for lang in ("de", "en", "fr", "es", "it", "nl"):
        data = json.loads((ROOT / "translations" / f"{lang}.json").read_text(encoding="utf-8"))
        assert data["energy.calc_line"].rstrip().endswith("{drive} {u_cons}"), lang
