#!/usr/bin/env python3
"""Fail when pip-audit finds a known vulnerability in the installed packages.

Used by .github/workflows/promote.yml against the published image before
`:latest` moves. Accepted findings live in security-exceptions.json, each with
`id`, `reason` (>= 10 characters) and `until` (YYYY-MM-DD, at most one year
ahead); an expired or malformed exception does not count. Two optional fields
tie an exception to the facts it rests on, checked on every run:

* `not_used`: a name (e.g. a submodule) that nothing but `package` itself may
  mention, neither this app nor any other installed package;
* `only_while_unfixed`: true = the exception ends as soon as a fixed release
  exists, whatever `until` says.

    python scripts/audit_installed.py [--input pip-audit.json]
"""
import argparse
import datetime
import json
import os
import re
import site
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
EXC = os.path.join(HERE, "..", "security-exceptions.json")


def users_of(name, package, roots=None):
    """Files that mention ``name``, outside ``package`` itself and outside
    this app's own tests. Python sources and compiled modules are read."""
    from importlib import metadata
    try:
        own = {os.path.realpath(str(f.locate())) for f in metadata.files(package) or []}
    except metadata.PackageNotFoundError:
        own = set()
    app = os.path.realpath(os.path.join(HERE, ".."))
    roots = roots or [app] + site.getsitepackages()
    word = re.compile(rb"\b%s\b" % re.escape(name.encode()))
    hits = []
    for root in roots:
        for folder, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")
                       and os.path.realpath(os.path.join(folder, d)) != os.path.join(app, "tests")]
            for n in names:
                p = os.path.realpath(os.path.join(folder, n))
                if not n.endswith((".py", ".so", ".pyd")) or p in own:
                    continue
                with open(p, "rb") as f:
                    if word.search(f.read()):
                        hits.append(p)
    return sorted(set(hits))


def load_exceptions(path=EXC, today=None, roots=None, unfixed_only=None):
    """Ids of the exceptions that count today. Ids that end with the first
    fixed release are also added to the set ``unfixed_only``."""
    today = today or datetime.date.today()
    ok = set()
    try:
        with open(path, encoding="utf-8") as f:
            items = json.load(f).get("exceptions", [])
    except (OSError, ValueError):
        return ok
    for e in items:
        try:
            until = datetime.date.fromisoformat(str(e.get("until", "")))
        except ValueError:
            continue
        if len(str(e.get("reason", "")).strip()) < 10 or not e.get("id"):
            continue
        if until < today or (until - today).days > 366:
            continue
        if e.get("not_used"):
            users = users_of(e["not_used"], e.get("package", ""), roots)
            if users:
                print("exception %s does not count, %s is used in: %s"
                      % (e["id"], e["not_used"], ", ".join(users[:5])))
                continue
        if e.get("only_while_unfixed") and unfixed_only is not None:
            unfixed_only.add(str(e["id"]))
        ok.add(str(e["id"]))
    return ok


def findings(report, accepted, unfixed_only=frozenset()):
    out = []
    for dep in report.get("dependencies", []):
        for v in dep.get("vulns", []):
            ids = {v.get("id", "")} | set(v.get("aliases", []))
            fixed = v.get("fix_versions") or []
            if ids & accepted and not (fixed and ids & unfixed_only):
                continue
            out.append("%s %s: %s%s" % (dep.get("name"), dep.get("version"), v.get("id"),
                                        " (fixed in %s)" % ", ".join(fixed) if fixed else ""))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", help="existing pip-audit JSON instead of running it")
    a = ap.parse_args()
    if a.input:
        with open(a.input, encoding="utf-8") as f:
            report = json.load(f)
    else:
        p = subprocess.run([sys.executable, "-m", "pip_audit", "--local", "-f", "json", "--progress-spinner", "off"],
                           capture_output=True, text=True)
        try:
            report = json.loads(p.stdout)
        except ValueError:
            print("pip-audit gave no result:", (p.stderr or "")[-300:])
            return 2
    unfixed_only = set()
    accepted = load_exceptions(unfixed_only=unfixed_only)
    bad = findings(report, accepted, unfixed_only)
    for b in bad:
        print("VULNERABLE", b)
    print("audit: %d finding(s)" % len(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
