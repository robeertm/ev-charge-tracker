#!/usr/bin/env python3
"""Regenerate ``ev_specs.json`` from the upstream open-ev-data release.

open-ev-data (https://github.com/open-ev-data/open-ev-data-dataset,
CDLA-Permissive-2.0) publishes a fully-compiled ~3 MB JSON of every EV it
tracks — dozens of fields per car (chemistry, dimensions, performance …).
This app needs a handful of them: usable battery kWh and the AC/DC
charge-power caps to fill the vehicle form, and system power, curb weight,
drive, body style and wheelbase to suggest a comparable fuel car. So instead
of bundling the whole 3 MB release we extract a slim table here and commit
that.

Dev-time tool only — needs network, run it manually to refresh the bundle:

    python -m services.vehicle.build_ev_specs            # latest release
    python -m services.vehicle.build_ev_specs v1.24.0    # pin a version

The runtime (``ev_specs_service.py``) never calls this; it just reads the
committed ``ev_specs.json``. Keeping the extractor in-repo means the next
person can re-derive the bundle instead of reverse-engineering it.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

RELEASE_JSON = (
    'https://github.com/open-ev-data/open-ev-data-dataset'
    '/releases/download/{version}/open-ev-data-{version}.json'
)
LATEST_API = ('https://api.github.com/repos/open-ev-data/'
              'open-ev-data-dataset/releases/latest')
OUT_PATH = os.path.join(os.path.dirname(__file__), 'ev_specs.json')


def _num(value):
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None


def _label(entry: dict) -> str:
    """Human, roughly-unique variant label: ``2024 · Long Range · Sportback``.
    Drops the generic "Base" trim and collapses trim==variant duplicates so
    an RS Enyaq reads ``2023 · RS`` rather than ``2023 · RS · RS``."""
    parts: list[str] = []
    year = entry.get('year')
    if year:
        parts.append(str(year))
    trim = entry.get('trim') or {}
    if trim.get('name') and (trim.get('slug') or '').lower() != 'base':
        parts.append(trim['name'])
    variant = entry.get('variant') or {}
    if variant.get('name') and variant['name'] not in parts:
        parts.append(variant['name'])
    return ' · '.join(parts)


# Rows open-ev-data has wrong or not yet, checked against EV Database
# (ev-database.org, cars 3402/3275/3276, read 2026-10-14). Applied after
# every rebuild so a refresh cannot bring the old numbers back. Each entry
# replaces the upstream rows of the same make/model/variant label.
#
# XPENG G6 facelift (MY25, sold from Aug 2025, also MY26): LFP packs,
# 68.5 / 80.8 kWh nominal, 67.8 / 80.0 kWh usable, up to 382 / 451 kW DC.
# Upstream v1.24.0 still carried the pre-facelift 66.0 / 87.5 kWh NMC
# numbers under the 2025 labels — an AWD Performance owner would have
# been handed 87.5 kWh and every kWh-from-SoC figure would be 9 % high.
CORRECTIONS = [
    {'make': 'XPeng', 'model': 'G6', 'variant': f'{year} · {name}',
     'net_kwh': net, 'gross_kwh': gross, 'ac_kw': 11.0, 'dc_kw': dc}
    for year in (2025, 2026)
    for name, net, gross, dc in (
        ('Standard Range', 67.8, 68.5, 382.0),
        ('Long Range', 80.0, 80.8, 451.0),
        ('AWD Performance', 80.0, 80.8, 451.0),
    )
]
# Upstream labels that the corrections retire (pre-facelift names reused
# for 2025 that no longer exist in that model year).
RETIRED = [('XPeng', 'G6', '2025 · Ultra Long Range')]


# Fields the corrections leave alone: a corrected battery row keeps the
# power, mass and size the upstream row of the same label carried.
_KEEP_FROM_UPSTREAM = ('power_kw', 'curb_kg', 'drive', 'body', 'wheelbase_mm')


def apply_corrections(rows: list) -> list:
    """Replace/insert the CORRECTIONS rows; idempotent."""
    drop = {(c['make'], c['model'], c['variant']) for c in CORRECTIONS} | set(RETIRED)
    upstream = {}
    for r in rows:
        key = (r['make'], r['model'], r.get('variant', ''))
        if key in drop:
            upstream.setdefault(key, r)
    out = [r for r in rows if (r['make'], r['model'], r.get('variant', '')) not in drop]
    for c in CORRECTIONS:
        row = dict(c)
        old = upstream.get((c['make'], c['model'], c['variant'])) or {}
        for k in _KEEP_FROM_UPSTREAM:
            if k in old and k not in row:
                row[k] = old[k]
        out.append(row)
    out.sort(key=lambda r: (r['make'].lower(), r['model'].lower(), r.get('variant', '')))
    return out


def build(version: str | None = None) -> dict:
    if not version:
        with urllib.request.urlopen(LATEST_API, timeout=30) as resp:
            version = json.load(resp)['tag_name']
    url = RELEASE_JSON.format(version=version)
    with urllib.request.urlopen(url, timeout=90) as resp:
        src = json.load(resp)

    rows: list[dict] = []
    seen: set[tuple] = set()
    for entry in src.get('vehicles', []):
        make = (entry.get('make') or {}).get('name')
        model = (entry.get('model') or {}).get('name')
        if not make or not model:
            continue
        batt = entry.get('battery') or {}
        gross = _num(batt.get('pack_capacity_kwh_gross'))
        net = _num(batt.get('pack_capacity_kwh_net')) or gross
        if not net:
            continue  # useless for a kWh-from-SoC tracker without a capacity
        charging = entry.get('charging') or {}
        ac = _num((charging.get('ac') or {}).get('max_power_kw'))
        dc = _num((charging.get('dc') or {}).get('max_power_kw'))
        label = _label(entry)
        dedup = (make, model, label, net, ac, dc)
        if dedup in seen:
            continue
        seen.add(dedup)
        row = {'make': make, 'model': model, 'net_kwh': net}
        # Keep gross only when it's a distinct number from net (buffer info
        # for the battery certificate; net stays the SoH reference).
        if gross and (not net or abs(gross - net) > 0.05):
            row['gross_kwh'] = gross
        if label:
            row['variant'] = label
        if ac is not None:
            row['ac_kw'] = ac
        if dc is not None:
            row['dc_kw'] = dc
        # Power, mass, drive, body and wheelbase: what the comparison
        # fuel-car suggestion (services/ice_suggest.py) matches on.
        power = entry.get('powertrain') or {}
        kw = _num(power.get('system_power_kw'))
        if kw:
            row['power_kw'] = kw
        if power.get('drivetrain'):
            row['drive'] = str(power['drivetrain'])[:8]
        curb = _num((entry.get('weights') or {}).get('curb_weight_kg'))
        if curb:
            row['curb_kg'] = curb
        body = (entry.get('body') or {}).get('style')
        if body:
            row['body'] = str(body)[:16]
        wb = _num((entry.get('dimensions') or {}).get('wheelbase_mm'))
        if wb:
            row['wheelbase_mm'] = wb
        rows.append(row)

    rows = apply_corrections(rows)
    return {
        'source': 'open-ev-data',
        'source_repo': 'https://github.com/open-ev-data/open-ev-data-dataset',
        'source_version': version,
        'license': 'CDLA-Permissive-2.0',
        'note': ('Slim extract — usable battery kWh, AC/DC charge power, '
                 'system power, curb weight, drive, body style and wheelbase '
                 'are kept. Regenerate with services/vehicle/build_ev_specs.py. '
                 'Corrections from build_ev_specs.CORRECTIONS applied.'),
        'vehicle_count': len(rows),
        'vehicles': rows,
    }


def main() -> None:
    version = sys.argv[1] if len(sys.argv) > 1 else None
    doc = build(version)
    with open(OUT_PATH, 'w', encoding='utf-8') as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(',', ':'))
    print(f"wrote {OUT_PATH}: {doc['vehicle_count']} vehicles "
          f"from open-ev-data {doc['source_version']}")


if __name__ == '__main__':
    main()
