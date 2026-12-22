#!/usr/bin/env python3
"""What's new: check (and keep) the user-facing release notes behind the version number.

Data (static files, one small fetch per language):

  static/whatsnew/versions.json   {"versions": [{"v": "3.0.286", "date": "2026-12-22", "also": ["3.0.285"]}, ...]}  newest first
  static/whatsnew/<lang>.json     {"3.0.286": ["short sentence", ...], ...}   one file per app language (translations/*.json)

One entry covers one version, or a run of small versions of the same day ("also" lists the others, newest first); the
text is keyed by the entry's own (newest) version. Every version of the CHANGELOG is in exactly one entry.

Work that is not released yet is written as a FRAGMENT: one new file per change,

  static/whatsnew/unreleased/<shortname>.json   {"date": "YYYY-MM-DD", "en": ["..."], "de": ["..."], ... all languages}

Nobody edits versions.json or a language file by hand, so two branches never collide there. ``--close`` runs in the merge
after the version was stamped (merge_mit_version.py, ``nach_stempeln`` of werkstatt-merge.json): it collects all fragments
under the newest CHANGELOG version (several fragments give several sentences, sorted by file name), writes versions.json
and the language files and deletes the fragments. A version without any fragment (tests, tools, docs only) gets one
"behind the scenes" sentence in every language.

  python3 tools/whats_new_check.py              check, exit 1 and a list of what is missing
  python3 tools/whats_new_check.py --branch [BASE]  before the merge: user-visible changes need a new fragment
  python3 tools/whats_new_check.py --close      collect the fragments under the newest CHANGELOG version
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "static" / "whatsnew"
CHANGELOG = ROOT / "CHANGELOG.md"
TRANSLATIONS = ROOT / "translations"
CONFIG = ROOT / "config.py"
HEAD = re.compile(r"^## v(\d+\.\d+\.\d+) \((\d{4}-\d{2}-\d{2})\)\s*$", re.M)
UNRELEASED = "unreleased"
MAX_ITEMS = 4            # sentences per fragment and language
MAX_ITEMS_VERSION = 12   # a closed version may carry the sentences of several fragments
FRAGMENT_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*\.json")

# the one sentence of a version that changes nothing the user can see
BEHIND = {
    "de": "Hinter den Kulissen: nur interne Verbesserungen; in der App ändert sich nichts.",
    "en": "Behind the scenes: internal improvements only; nothing changes in the app.",
    "es": "Entre bastidores: solo mejoras internas; en la aplicación no cambia nada.",
    "fr": "En coulisses : uniquement des améliorations internes ; rien ne change dans l'application.",
    "it": "Dietro le quinte: solo miglioramenti interni; nell'app non cambia nulla.",
    "nl": "Achter de schermen: alleen interne verbeteringen; in de app verandert niets.",
}


def languages() -> list:
    return sorted(p.stem for p in TRANSLATIONS.glob("*.json"))


def changelog_versions() -> list:
    """[(version, date)] newest first, as written in the CHANGELOG."""
    return [(m.group(1), m.group(2)) for m in HEAD.finditer(CHANGELOG.read_text(encoding="utf-8"))]


def app_version() -> str:
    try:
        m = re.search(r"APP_VERSION\s*=\s*['\"]([^'\"]+)['\"]", CONFIG.read_text(encoding="utf-8"))
    except OSError:
        return ""
    return m.group(1) if m else ""


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def fragment_dir() -> Path:
    return DATA / UNRELEASED


def fragment_files() -> list:
    d = fragment_dir()
    return sorted(d.glob("*.json")) if d.is_dir() else []


def _check_fragment(path: Path, langs: list) -> list:
    out = []
    n = path.name
    if not FRAGMENT_NAME.fullmatch(n):
        out.append("fragment %s: the name must be lower case letters, digits, . _ - and end in .json" % n)
    try:
        d = _load(path)
    except ValueError as e:
        return out + ["fragment %s: not valid JSON (%s)" % (n, e)]
    if not isinstance(d, dict):
        return out + ["fragment %s: must be an object" % n]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d.get("date", ""))):
        out.append("fragment %s: \"date\" (YYYY-MM-DD) is missing" % n)
    for lang in langs:
        items = d.get(lang)
        if not isinstance(items, list) or not (1 <= len(items) <= MAX_ITEMS) or not all(isinstance(s, str) and s.strip() for s in items):
            out.append("fragment %s: language \"%s\" needs 1-%d non-empty sentences" % (n, lang, MAX_ITEMS))
    for k in d:
        if k != "date" and k not in langs:
            out.append("fragment %s: unknown key \"%s\"" % (n, k))
    return out


def covered(entry: dict) -> list:
    return [entry["v"]] + list(entry.get("also", []))


def check() -> list:
    problems = []
    langs = languages()
    cl_v = [c[0] for c in changelog_versions()]
    if len(langs) < 2:
        return ["no languages found in translations/"]
    idx_path = DATA / "versions.json"
    if not idx_path.is_file():
        return ["whatsnew/versions.json is missing"]
    idx = _load(idx_path)["versions"]
    seen = [v for e in idx for v in covered(e)]
    if len(set(seen)) != len(seen):
        problems.append("versions.json lists a version twice: %s" % sorted({v for v in seen if seen.count(v) > 1}))
    text = CHANGELOG.read_text(encoding="utf-8")
    m = re.search(r"^## \[Unreleased\]\s*$(.*?)(?=^## )", text, re.M | re.S)
    pending = bool(m and m.group(1).strip())
    frags = fragment_files()
    # fragments of a release whose merge did not close them yet (the rule in werkstatt-merge.json counts from main on):
    # the newest CHANGELOG version has no entry and waits for the next --close, which collects it
    waiting = bool(frags) and bool(cl_v) and cl_v[0] not in seen
    if frags and not pending and not waiting:
        problems.append("whatsnew/unreleased/ has fragments but the CHANGELOG has nothing unreleased (left over after a release? run: python3 tools/whats_new_check.py --close)")
    for f in frags:
        problems.extend(_check_fragment(f, langs))
    app_v = app_version()
    if app_v and app_v not in seen and not (waiting and app_v == cl_v[0]):
        problems.append("versions.json: the running version %s has no entry of its own" % app_v)
    for v in cl_v:
        if v not in seen and not (waiting and v == cl_v[0]):
            hint = " (no fragment under whatsnew/unreleased/ — add one, do not edit the language files or versions.json)" if v == cl_v[0] and not frags else ""
            problems.append("versions.json: %s missing%s" % (v, hint))
    for v in seen:
        if v not in cl_v:
            problems.append("versions.json: %s is not in the CHANGELOG" % v)
    for e in idx:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", e.get("date", "")):
            problems.append("versions.json: %s has no date" % e["v"])
    for lang in langs:
        p = DATA / ("%s.json" % lang)
        if not p.is_file():
            problems.append("%s.json is missing" % lang)
            continue
        d = _load(p)
        for e in idx:
            items = d.get(e["v"])
            if not isinstance(items, list) or not (1 <= len(items) <= MAX_ITEMS_VERSION) or not all(isinstance(s, str) and s.strip() for s in items):
                problems.append("%s.json: %s needs 1-%d non-empty sentences" % (lang, e["v"], MAX_ITEMS_VERSION))
        heads = {e["v"] for e in idx}
        for v in d:
            if v not in heads:
                problems.append("%s.json: %s is not an entry of versions.json" % (lang, v))
    return problems


# user-visible = everything except tests, docs, tools, scripts, CI and the whatsnew data itself
INVISIBLE = re.compile(r"^(tests/|docs/|tools/|scripts/|\.github/|static/whatsnew/|werkstatt-uploads/|[^/]*\.md$|werkstatt-merge\.json$|security-exceptions\.json$|THIRD-PARTY)")
FRAGMENT_PATH = "static/whatsnew/unreleased/"


def _git(*args) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def branch_files(base: str = "origin/main"):
    """{path: status} of what this branch changes against BASE (committed, uncommitted and new files); None if BASE is unknown."""
    try:
        mb = _git("merge-base", base, "HEAD").strip()
        out = _git("diff", "--name-status", mb).splitlines() + ["A\t" + f for f in _git("ls-files", "--others", "--exclude-standard").splitlines()]
    except (OSError, subprocess.CalledProcessError):
        return None
    files = {}
    for line in out:
        parts = line.split("\t")
        if len(parts) >= 2:
            files[parts[-1]] = parts[0][:1]
    return files


def check_branch(base: str = "origin/main") -> list:
    """A branch with user-visible changes must bring a NEW fragment under whatsnew/unreleased/."""
    files = branch_files(base)
    if files is None:
        return []        # no base to compare with: nothing to say
    visible = sorted(f for f, st in files.items() if not INVISIBLE.match(f) and st != "D")
    if not visible:
        return []
    if any(f.startswith(FRAGMENT_PATH) and f.endswith(".json") and st in "AMR" for f, st in files.items()):
        return []
    shown = ", ".join(visible[:3]) + (" ..." if len(visible) > 3 else "")
    return ["this branch changes user-visible files (%s) but brings no fragment: create %s<shortname>.json "
            "(\"date\" + 1-%d sentences in every language, see docs/whats-new.md). Create a fragment, do not edit the language files or versions.json."
            % (shown, FRAGMENT_PATH, MAX_ITEMS)]


def close() -> None:
    """Collect all fragments under the newest CHANGELOG version and delete them.

    Versions of the CHANGELOG that have no entry yet (a merge before this one did not close) join the same entry
    ("also"), so nothing is left without a line."""
    cl = changelog_versions()
    if not cl:
        return
    langs = languages()
    idx_path = DATA / "versions.json"
    idx = _load(idx_path)
    done = {v for e in idx["versions"] for v in covered(e)}
    todo = []
    for v, d in cl:
        if v in done:
            break
        todo.append((v, d))
    frags = fragment_files()
    if not todo:
        if frags:
            print("%s already has an entry; fragments left untouched" % cl[0][0])
            sys.exit(1)
        print("nothing to close")
        return
    bad = [p for f in frags for p in _check_fragment(f, langs)]
    if bad:
        for p in bad:
            print(p)
        sys.exit(1)
    newest, date = todo[0]
    loaded = [_load(f) for f in frags]
    texts = {lang: [s for fr in loaded for s in fr[lang]] for lang in langs} if loaded else {lang: [BEHIND[lang]] for lang in langs}
    entry = {"v": newest, "date": date}
    if len(todo) > 1:
        entry["also"] = [v for v, _ in todo[1:]]
    idx["versions"] = [entry] + idx["versions"]
    _write(idx_path, idx)
    for lang in langs:
        p = DATA / ("%s.json" % lang)
        _write(p, {newest: texts[lang], **_load(p)})
    for f in frags:
        f.unlink()
    print("closed: %s (%s)" % (", ".join("v" + v for v, _ in todo), "%d fragment%s" % (len(frags), "" if len(frags) == 1 else "s") if frags else "behind the scenes"))


if __name__ == "__main__":
    if "--close" in sys.argv:
        close()
    elif "--branch" in sys.argv:
        i = sys.argv.index("--branch")
        base = sys.argv[i + 1] if len(sys.argv) > i + 1 and not sys.argv[i + 1].startswith("-") else "origin/main"
        pr = check_branch(base)
        for p in pr:
            print(p)
        print("whats-new --branch: %s" % ("missing fragment" if pr else "ok"))
        sys.exit(1 if pr else 0)
    else:
        pr = check()
        for p in pr[:60]:
            print(p)
        print("whats-new: %s" % ("%d problems" % len(pr) if pr else "ok (%d languages, %d versions)" % (len(languages()), len(changelog_versions()))))
        sys.exit(1 if pr else 0)
