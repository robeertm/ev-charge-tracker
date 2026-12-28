"""scripts/audit_installed.py: findings count unless covered by a valid exception."""
import datetime
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import audit_installed as A  # noqa: E402

REPORT = {"dependencies": [{"name": "x", "version": "1", "vulns": [{"id": "PYSEC-1", "aliases": ["CVE-1"]}]},
                           {"name": "y", "version": "2", "vulns": []}]}


def _exc(items):
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump({"exceptions": items}, f)
    f.close()
    return f.name


def test_all():
    today = datetime.date(2026, 11, 21)
    assert A.findings(REPORT, set()) == ["x 1: PYSEC-1"]
    good = {"id": "CVE-1", "reason": "not reachable in this app", "until": "2027-03-01"}
    assert A.findings(REPORT, A.load_exceptions(_exc([good]), today)) == []
    for bad in ({**good, "until": "2026-01-01"}, {**good, "reason": "x"}, {**good, "until": "2030-01-01"}):
        assert A.findings(REPORT, A.load_exceptions(_exc([bad]), today)) == ["x 1: PYSEC-1"]
    assert A.load_exceptions("/nonexistent", today) == set()
    print("ok")


TODAY = datetime.date(2026, 12, 28)
PILLOW = {"id": "CVE-1", "package": "pillow", "reason": "only in a part nobody uses", "until": "2027-01-31"}


def _report(fixed):
    return {"dependencies": [{"name": "pillow", "version": "13.0.0", "vulns": [
        {"id": "GHSA-1", "aliases": ["CVE-1"], "fix_versions": fixed}]}]}


def test_an_exception_for_an_unfixed_finding_ends_with_the_fix():
    ends = set()
    ok = A.load_exceptions(_exc([{**PILLOW, "only_while_unfixed": True}]), TODAY, unfixed_only=ends)
    assert A.findings(_report([]), ok, ends) == []
    assert A.findings(_report(["13.0.1"]), ok, ends) == ["pillow 13.0.0: GHSA-1 (fixed in 13.0.1)"]
    # without the field an exception holds until its date, as before
    plain = A.load_exceptions(_exc([PILLOW]), TODAY)
    assert A.findings(_report(["13.0.1"]), plain) == []


def test_an_exception_for_an_unused_part_ends_with_its_first_use(tmp_path):
    exc = _exc([{**PILLOW, "not_used": "ImageMath"}])
    (tmp_path / "harmless.py").write_text("from PIL import Image  # NotImageMathAtAll\n")
    assert A.load_exceptions(exc, TODAY, roots=[str(tmp_path)]) == {"CVE-1"}
    (tmp_path / "user.py").write_text("from PIL import ImageMath\n")
    assert A.load_exceptions(exc, TODAY, roots=[str(tmp_path)]) == set()
    (tmp_path / "user.py").unlink()
    (tmp_path / "native.so").write_bytes(b"\x00PIL.ImageMath\x00")
    assert A.load_exceptions(exc, TODAY, roots=[str(tmp_path)]) == set()


def _pillow_exception():
    with open(A.EXC, encoding="utf-8") as f:
        return next((e for e in json.load(f)["exceptions"] if e["id"] == "CVE-2026-137940"), None)


def test_nothing_here_uses_the_affected_part_of_pillow():
    """App and every installed package, not only our own files."""
    assert A.users_of("ImageMath", "pillow") == []


def test_the_pillow_exception_is_removed_once_a_fixed_pillow_is_installed():
    """13.0.0 is the last affected release. With a newer one the exception
    has done its job: delete it together with this test."""
    from importlib import metadata

    from packaging.version import Version
    e = _pillow_exception()
    if e is None:
        return
    assert e["only_while_unfixed"] is True and e["not_used"] == "ImageMath"
    assert e["until"] <= "2027-01-31"
    assert Version(metadata.version("pillow")) <= Version("13.0.0"), \
        "a fixed Pillow is installed: remove CVE-2026-137940 from security-exceptions.json"


if __name__ == "__main__":
    test_all()
