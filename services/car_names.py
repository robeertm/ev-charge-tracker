# -*- coding: utf-8 -*-
"""Display form of catalogue car names.

The catalogue rows (EEA raw data) carry makes and models in capitals:
"KIA PICANTO", "ALFA ROMEO GIULIA". They are shown as "Kia Picanto" and
"Alfa Romeo Giulia"; the stored data stays as it is. Known abbreviations
(BMW, VW, DS, MG, GTS, GTI, AMG ...), tokens with a digit (X3, A4, RAV4)
and tokens of one or two letters (GT, CX, MX) keep their capitals; a token
that already has lower-case letters is left alone.
"""
from __future__ import annotations

import re

KEEP_UPPER = frozenset({
    'BMW', 'VW', 'DS', 'MG', 'GTS', 'GTI', 'GTD', 'GTE', 'GTC', 'GTV', 'GT', 'AMG', 'SUV',
    'MPV', 'CUV', 'TDI', 'TSI', 'TFSI', 'TCE', 'CRDI', 'HDI', 'CDTI', 'JTD', 'PHEV', 'HEV',
    'MHEV', 'LPG', 'CNG', 'EV', 'BEV', 'FCEV', 'BYD', 'GAC', 'SAIC', 'JAC', 'DFSK', 'SWM',
    'CLA', 'CLS', 'GLA', 'GLB', 'GLC', 'GLE', 'GLK', 'GLS', 'SLC', 'SLK', 'SLS', 'ASX',
    'LBX', 'RCZ', 'NSX', 'WRX', 'STI', 'XLR', 'ATS', 'CTS', 'SRX', 'XTS', 'DTS', 'USA',
    'UK', 'II', 'III', 'IV', 'VI', 'VII', 'VIII', 'IX', 'XI', 'XII',
})

_WORD = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9]+")


def _fix(tok: str) -> str:
    if tok.upper() != tok or tok.lower() == tok:
        return tok                      # already mixed case, or no letters
    if any(ch.isdigit() for ch in tok) or len(tok) <= 2 or tok in KEEP_UPPER:
        return tok
    return tok[:1] + tok[1:].lower()


def pretty(name):
    """``"ALFA ROMEO GIULIA"`` -> ``"Alfa Romeo Giulia"``. Non-text and empty
    input come back unchanged. Works token by token: a token that already has
    lower-case letters (``"Opel Corsa-e"``) stays as typed."""
    if not isinstance(name, str) or not name.strip():
        return name
    return _WORD.sub(lambda m: _fix(m.group(0)), name)
