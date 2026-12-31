# -*- coding: utf-8 -*-
"""What a model *name* tells about an electric car.

The comparison fuel car needs the electric car's power. Owners rarely fill
``power_kw``; the name they typed (or the vendor API delivered) usually says
enough:

* ``parse_name`` - splits "Hyundai Ioniq 5 AWD LR 72,6kWh MY21" into the plain
  model ("ioniq 5") and hints: drive (AWD / RWD), battery size (72,6 kWh),
  "long range" / "standard range", model year. The hints narrow down the
  versions of the shipped spec table.
* ``BUILTIN`` - a small table of common electric cars that the open spec
  table does not carry (Twingo, Zoe, Corsa-e, Niro, EV6 ...): power, battery,
  curb weight, body, drive per version. Used only when the spec table finds
  nothing.

Both are plain data and string handling - no network, no database.
"""
from __future__ import annotations

import re
import unicodedata

_KWH = re.compile(r'(\d{2,3}(?:[.,]\d{1,2})?)\s*kwh', re.I)
_YEAR = re.compile(r'\b(?:19|20)\d\d\b')
_MY = re.compile(r'\bmy\s?\d\d\b', re.I)
_DRIVE_AWD = ('awd', '4wd', '4x4', '4motion', 'allrad', 'quattro', 'dual')
_DRIVE_RWD = ('rwd', '2wd')
_LONG = ('lr', 'long', 'extended', 'maxi')
_STANDARD = ('sr', 'standard')
_NOISE = {'range', 'performance', 'edition', 'plus', 'pro', 'max', 'motor', 'e-tech',
          'electric', 'electrique', 'elektro'}


def fold(text) -> str:
    t = unicodedata.normalize('NFKD', str(text or ''))
    return ''.join(c for c in t if not unicodedata.combining(c)).lower()


def parse_name(brand, model) -> tuple[str, dict]:
    """``(plain model, hints)``. The brand word is dropped from the model when
    the owner typed it twice ("Hyundai" + "Hyundai Ioniq 5 ...")."""
    text = fold(model)
    hints = {'drive': None, 'battery_kwh': None, 'long': False, 'standard': False,
             'year': None}
    m = _KWH.search(text)
    if m:
        try:
            hints['battery_kwh'] = float(m.group(1).replace(',', '.'))
        except ValueError:
            pass
        text = _KWH.sub(' ', text)
    y = _YEAR.search(text)
    if y:
        hints['year'] = int(y.group(0))
    text = _YEAR.sub(' ', text)
    text = _MY.sub(' ', text)
    words = re.split(r'[\s,;/()]+', text)
    keep = []
    b = fold(brand).strip()
    for w in words:
        if not w:
            continue
        if w in _DRIVE_AWD:
            hints['drive'] = 'awd'
        elif w in _DRIVE_RWD:
            hints['drive'] = 'rwd'
        elif w in _LONG:
            hints['long'] = True
        elif w in _STANDARD:
            hints['standard'] = True
        elif w in _NOISE and keep:
            continue
        else:
            keep.append(w)
    if keep and b and keep[0] == b:
        keep = keep[1:]
    # "e-tech", "electric" etc. only after a real model word; a lone remainder stays
    return ' '.join(keep).strip(), hints


def word_match(core: str, row_model: str, row_make: str = '') -> bool:
    """Every word of ``core`` is a whole word of the row's make + model - so
    "ioniq 5" no longer matches "ioniq 6 (2025)" or "ioniq 9"."""
    hay = set(re.split(r'[\s,;/()·]+', fold('%s %s' % (row_make, row_model))))
    return all(w in hay for w in core.split() if w)


# ── cars the open spec table lacks ──────────────────────────────────────
# (match words, [versions]); a version is (name, kW, gross kWh, curb kg, drive, body)
# Figures are the manufacturers' published ones; "curb" is the mass in running
# order without driver.
BUILTIN = [
    ({'twingo'}, [('E-Tech 60 kW', 60.0, 27.5, 1170.0, 'rwd', 'hatchback')]),
    ({'zoe'}, [('R90', 68.0, 41.0, 1500.0, 'fwd', 'hatchback'),
               ('R110', 80.0, 52.0, 1577.0, 'fwd', 'hatchback'),
               ('R135', 100.0, 52.0, 1577.0, 'fwd', 'hatchback')]),
    ({'corsa'}, [('Electric 100 kW', 100.0, 50.0, 1530.0, 'fwd', 'hatchback')]),
    ({'mokka'}, [('Electric 100 kW', 100.0, 50.0, 1580.0, 'fwd', 'suv')]),
    ({'niro'}, [('EV', 150.0, 64.8, 1750.0, 'fwd', 'suv')]),
    ({'soul'}, [('EV', 100.0, 64.0, 1660.0, 'fwd', 'suv')]),
    ({'ev6'}, [('Standard Range', 125.0, 58.0, 1770.0, 'rwd', 'crossover'),
               ('Long Range', 168.0, 77.4, 1950.0, 'rwd', 'crossover'),
               ('AWD', 239.0, 77.4, 2100.0, 'awd', 'crossover')]),
    ({'ev9'}, [('Long Range', 150.0, 99.8, 2600.0, 'rwd', 'suv'),
               ('AWD', 283.0, 99.8, 2650.0, 'awd', 'suv')]),
    ({'i3'}, [('120 Ah', 125.0, 42.2, 1345.0, 'rwd', 'hatchback')]),
    ({'xc40'}, [('Recharge', 175.0, 79.0, 2000.0, 'fwd', 'suv')]),
    ({'e-up'}, [('e-up!', 61.0, 36.8, 1235.0, 'fwd', 'hatchback')]),
    ({'e-golf'}, [('e-Golf', 100.0, 35.8, 1615.0, 'fwd', 'hatchback')]),
    ({'mii'}, [('electric', 61.0, 36.8, 1235.0, 'fwd', 'hatchback')]),
    ({'atto'}, [('3', 150.0, 60.5, 1750.0, 'fwd', 'suv')]),
]


def builtin_rows(brand, model) -> list[dict]:
    """Rows shaped like the spec table's, for the cars in ``BUILTIN``."""
    core, _h = parse_name(brand, model)
    words = set(re.split(r'[\s,;/()·]+', core)) | set(re.split(r'[\s,;/()·]+', fold(brand)))
    # "twingo e-tech", "corsa-e": strip the electric suffix so the key words stay
    words |= {w.split('-')[0] for w in words if '-' in w}
    for key, versions in BUILTIN:
        if key <= words:
            return [{'make': (brand or '').strip(), 'model': model or '',
                     'variant': '%s' % v[0], 'net_kwh': None, 'gross_kwh': v[2],
                     'power_kw': v[1], 'curb_kg': v[3], 'drive': v[4], 'body': v[5],
                     'wheelbase_mm': None, 'builtin': True}
                    for v in versions]
    return []


# ── on-board charger, where the manufacturer leaves no doubt ────────────
# (match words, usable..gross battery kWh, the most any version takes on AC).
# Only cars whose EVERY version is known: the figure decides that a charge
# above it was DC, so a version with a bigger charger would be misread. The
# spec table is no source for this: it lists one charger per model, also for
# models sold with a stronger one as an option.
# Twingo E-Tech electric (2026, 27.5 kWh usable): 6.6 kW as standard, without
# DC; 11 kW with the DC option (Renault's price list and charging page). The
# battery tells it from the Twingo of 2020-2024 (about 22 kWh, 22 kW AC).
ONBOARD_AC = [
    ({'twingo'}, (25.0, 30.0), 11.0),
]


def onboard_ac_kw(battery_kwh, *names) -> float | None:
    """The most this car can draw on AC, or None when it is not certain."""
    if not battery_kwh:
        return None
    words = set(re.split(r'[\s,;/()·-]+', fold(' '.join(n for n in names if n))))
    for key, (low, high), kw in ONBOARD_AC:
        if key <= words and low <= battery_kwh <= high:
            return kw
    return None
