# -*- coding: utf-8 -*-
"""Is the operator of a station the provider of a tariff?

Registers and maps write the legal name ("Brand mobility+ AG und Co.KG"), a
person writes the brand ("Brand mobility+", "brand"). Compared letter by
letter they never meet, so a stored tariff was never found at the provider's
own stations. ``match`` compares what is left when legal forms, countries and
punctuation are taken away:

* ``'same'``  the same words (or the same letters: "Muster Energie" and
  "MusterEnergie AG"),
* ``'close'`` one name is the other plus a word ("Brand" / "Brand Recharge")
  and they begin with the same, distinctive word,
* ``None``    anything else. Words many companies share ("Stadtwerke",
  "Autohaus") never make a match on their own: the municipal utility of one
  town is not the one of the next.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_LEGAL = {
    'ag', 'gmbh', 'mbh', 'co', 'cokg', 'kg', 'kgaa', 'ohg', 'gbr', 'ug', 'se', 'ev', 'eg', 'und', 'and', 'et', 'y', 'e',
    'sa', 'sas', 'sasu', 'sarl', 'srl', 'spa', 'sl', 'slu', 'bv', 'nv', 'vof', 'cv', 'ltd', 'limited', 'plc', 'llc',
    'llp', 'inc', 'corp', 'corporation', 'company', 'ab', 'as', 'asa', 'aps', 'oy', 'oyj', 'ou', 'uab', 'sia', 'doo',
    'dd', 'ad', 'sro', 'zrt', 'kft', 'nyrt', 'sp', 'z', 'zoo', 'oo', 'aktiengesellschaft', 'gesellschaft', 'the',
    'haftungsbeschrankt', 'group', 'gruppe', 'holding', 'international',
}
_COUNTRY = {
    'deutschland', 'germany', 'europe', 'europa', 'france', 'italia', 'italy', 'espana', 'spain', 'nederland',
    'netherlands', 'austria', 'osterreich', 'oesterreich', 'schweiz', 'suisse', 'switzerland', 'belgium', 'belgie',
    'belgique', 'polska', 'poland', 'uk', 'usa', 'sverige', 'norge', 'danmark', 'portugal', 'ireland', 'finland', 'eu',
}
# first words that say nothing about who it is
_COMMON = {
    'stadtwerke', 'stadtwerk', 'stadt', 'gemeinde', 'autohaus', 'hotel', 'energie', 'energy', 'energieversorgung',
    'elektro', 'elektrizitatswerk', 'charge', 'charging', 'ladestation', 'ladesaule', 'e', 'ev', 'park', 'parken',
    'city', 'landkreis', 'municipal', 'mairie', 'ville', 'commune', 'comune', 'ayuntamiento', 'gemeente', 'sonstiges',
    'other', 'arbeit', 'work', 'zuhause', 'home', 'privat', 'private', 'power', 'strom', 'electric', 'mobility',
    'emobility', 'regionalwerke', 'kreiswerke', 'supermarkt', 'das', 'der', 'die', 'la', 'le', 'el', 'il', 'de',
}


@lru_cache(maxsize=4096)
def words(name: str) -> tuple:
    """The distinctive words of a company name, in order."""
    text = unicodedata.normalize('NFKD', (name or '').casefold().replace('ß', 'ss'))
    text = ''.join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[.'’´`]", '', text)
    found = [w for w in re.split(r'[^0-9a-z\u0370-\uffff]+', text) if w]
    kept = tuple(w for w in found if w not in _LEGAL and w not in _COUNTRY)
    return kept or tuple(found)


@lru_cache(maxsize=8192)
def match(a: str, b: str):
    """'same' | 'close' | None, see the module text."""
    a, b = (a or '').strip(), (b or '').strip()
    if not a or not b:
        return None
    if a.casefold() == b.casefold():
        return 'same'
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return None
    if wa == wb or ''.join(wa) == ''.join(wb):
        return 'same'
    if wa[0] == wb[0] and wa[0] not in _COMMON and len(wa[0]) > 1:
        sa, sb = set(wa), set(wb)
        if sa <= sb or sb <= sa:
            return 'close'
    return None


def same(a, b) -> bool:
    return match(a or '', b or '') is not None


def best(name, candidates):
    """(candidate, 'same'|'close') that fits ``name`` best, else (None, None).
    Two different candidates that are only close = nobody knows: (None, None)."""
    close = []
    for c in candidates:
        m = match(name or '', c or '')
        if m == 'same':
            return c, m
        if m == 'close' and c not in close:
            close.append(c)
    return (close[0], 'close') if len(close) == 1 else (None, None)
