"""Fuel price source adapters (see ``base.py`` for the row format and the
adapter contract). ``ADAPTERS`` is ordered by stage: national statistics
first, the World Bank database last."""
from __future__ import annotations

from . import (ca_statcan, eu_oil_bulletin, jp_anre, my_datagov, nz_mbie,
               uk_desnz, us_eia, worldbank)
from .base import SourceError

ADAPTERS = (eu_oil_bulletin, uk_desnz, us_eia, ca_statcan, nz_mbie, jp_anre,
            my_datagov, worldbank)
BY_SOURCE = {m.SOURCE: m for m in ADAPTERS}
NATIONAL = tuple(m for m in ADAPTERS if m.STAGE == 1)


def national_for(country: str):
    """The stage 1 adapter that serves ``country`` (ISO alpha-2), or None."""
    c = (country or '').upper()
    for m in NATIONAL:
        if m.COUNTRIES and c in m.COUNTRIES:
            return m
    return None


__all__ = ['ADAPTERS', 'BY_SOURCE', 'NATIONAL', 'SourceError', 'national_for']
