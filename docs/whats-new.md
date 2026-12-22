# Version history behind the version number

The version number (footer, top bar, Settings → About, setup page) is a button (`data-whatsnew`) that opens the window of
`static/js/whatsnew.js`: a dialog on a wide screen, a sheet from the bottom on a phone. Esc, the × button, a tap outside
and a swipe down close it; the installed version is marked.

Data, served as static files (one small fetch for the page language, English only as a fallback for a missing entry):

- `static/whatsnew/versions.json` — the entries, newest first: `{"v": "3.0.286", "date": "2026-12-22", "also": ["3.0.285"]}`.
  An entry is one version or a run of small versions of the same day (`also`, newest first); the text is keyed by `v`.
  Every version of the CHANGELOG is in exactly one entry.
- `static/whatsnew/<lang>.json` — `{"<v>": ["sentence", ...]}`, 1–4 plain sentences for users, one file per app language
  (the six files in `translations/`). No ticket numbers, file names, hosts, people or places.

## Writing an entry: one fragment per change

Nobody edits `versions.json` or a language file by hand (two branches would collide). Each change that users can see adds
**one new file** `static/whatsnew/unreleased/<shortname>.json`:

```json
{"date": "2026-12-22", "de": ["…"], "en": ["…"], "es": ["…"], "fr": ["…"], "it": ["…"], "nl": ["…"]}
```

- **At the merge** (`merge_mit_version.py`, step `nach_stempeln`, declared in `werkstatt-merge.json`) the version is stamped and
  `python3 tools/whats_new_check.py --close` runs: it collects all fragments under the newest CHANGELOG version (several
  fragments give several sentences, sorted by file name), writes `versions.json` and the six language files and deletes the
  fragments, all in the same version commit. A version without a fragment (tests, tools, docs only) gets one "behind the scenes"
  sentence. Versions that still have no entry (an earlier merge did not close) join the same entry.
- **Before the merge:** `python3 tools/whats_new_check.py --branch` fails when the branch changes anything outside
  `tests/`, `docs/`, `tools/`, `scripts/`, `.github/` and `*.md` without a new fragment. The fix is always a fragment.
- **The check** (`python3 tools/whats_new_check.py`, run by `tests/test_whats_new.py`) fails when a CHANGELOG version lacks an
  entry or a language sentence, an entry names a version the CHANGELOG does not know, or a fragment lacks a language or a date.
- `tests/test_whats_new_browser.py` opens the window in Chromium and WebKit (click, keyboard, Esc, phone width, dark theme).
