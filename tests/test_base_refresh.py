"""Base-image refresh pattern (plan werkstatt/BA, rollout koordinator/BU): the shipped stage upgrades its OS packages."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ['Dockerfile', 'login_helper/Dockerfile']


def test_dockerfiles_carry_base_refresh():
    for rel in FILES:
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert re.search(r"^ARG BASE_REFRESH=none$", text, re.M), rel
        assert re.search(r"BASE_REFRESH.{0,120}(apt-get|apk).{0,120}upgrade", text, re.S), rel
