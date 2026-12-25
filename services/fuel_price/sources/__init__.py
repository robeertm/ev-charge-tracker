"""Fuel price source adapters (see ``base.py`` for the row format and the
adapter contract). ``ADAPTERS`` is ordered by stage: national statistics
first, the World Bank database last."""
from __future__ import annotations

from . import (ca_statcan, es_miteco, eu_oil_bulletin, fr_prix_carburants, it_mimit,
               jp_anre, my_datagov, nz_mbie, tankerkoenig, uk_desnz, us_eia, worldbank)
from .base import SourceError

ADAPTERS = (eu_oil_bulletin, uk_desnz, us_eia, ca_statcan, nz_mbie, jp_anre,
            my_datagov, worldbank)
BY_SOURCE = {m.SOURCE: m for m in ADAPTERS}
# Station-level sources (S4): they need the places and days of the user's
# charges, so they are not part of the weekly country loop above.
# ``fetch(countries, get, since, points=...)`` returns condensed rows.
# Tankerkönig is live only, with the user's own key (see its module).
STATION_ADAPTERS = (fr_prix_carburants, es_miteco, it_mimit)
LIVE_ADAPTERS = (tankerkoenig,)
NATIONAL = tuple(m for m in ADAPTERS if m.STAGE == 1)


def national_for(country: str):
    """The stage 1 adapter that serves ``country`` (ISO alpha-2), or None."""
    c = (country or '').upper()
    for m in NATIONAL:
        if m.COUNTRIES and c in m.COUNTRIES:
            return m
    return None


__all__ = ['ADAPTERS', 'BY_SOURCE', 'STATION_ADAPTERS', 'LIVE_ADAPTERS', 'NATIONAL', 'SourceError', 'national_for']
