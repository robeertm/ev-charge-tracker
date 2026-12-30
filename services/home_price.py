# -*- coding: utf-8 -*-
"""What the user says a kWh costs at home, on a given day.

The price at home is entered in three places and kept in the tariff tables:

* on the start page and in the provider list of the settings: a flat price of
  the provider "Home / private" (in whatever language it was typed), without a
  date;
* as a price per period of that provider;
* as a price with the scope ``home`` of any other contract.

Which of them applies on a day is decided by the price calculator
(services/tariff_pricing.select_rule), nothing here has rules of its own: a
dated price that was valid on the day, else an undated one. A day outside every
period has no price of the user. Two contracts that both fit with different
prices: nobody knows which, so none.

Used by the estimated price of a charge (services/price_estimate.py), the
driving cost (services/drive_cost.py) and the start page.
"""
from __future__ import annotations

from datetime import date, datetime

from models.database import AppConfig, Tariff, TariffPrice


def names() -> set:
    """How the provider "home" is called: in every language of the app and as
    the user named the place."""
    from services.i18n import SUPPORTED_LANGUAGES, _load_lang
    out = {(AppConfig.get('home_label') or 'home').strip().casefold(), 'home'}
    for code, _label in SUPPORTED_LANGUAGES:
        words = _load_lang(code) or {}
        out |= {(words.get(k) or '').strip().casefold() for k in ('set.op_home_private', 'pest.kind_home')}
    return out - {''}


class Own:
    """The user's prices at home, read once for many days."""

    def __init__(self):
        from services import operator_tariffs, tariff_store
        self.currency = tariff_store.default_currency()
        self.dated = operator_tariffs.enabled()
        self._names = names()
        rows = Tariff.query.order_by(Tariff.archived.asc(), Tariff.id.asc()).all()
        self.mine = [t for t in rows if tariff_store.provider_of(t).casefold() in self._names]
        ids = {t.id for t in self.mine}
        scoped = {p.tariff_id for p in TariffPrice.query.filter(TariffPrice.scope == 'home').all()}
        self.others = [t for t in rows if t.id in scoped - ids]
        prices = TariffPrice.query.filter(TariffPrice.tariff_id.in_(ids | scoped)).all()
        self._timed = any(p.time_from is not None for p in prices)
        self._periods = any(p.valid_from is not None for p in prices if p.tariff_id in ids)
        self._rules = {}

    def _rule(self, t, when):
        from services import tariff_pricing as tp
        day = when.date() if isinstance(when, datetime) else when
        minute = tp.start_minute(None, when) if self._timed else None
        key = (t.id, day, minute)
        if key not in self._rules:
            rule, source = tp.select_rule(t, day, operator=self._operator(t), kind='AC', label='home',
                                          dated=self.dated, minute=minute)
            if source == 'flat' and t.archived:
                rule = None                     # a contract put away: only the time it was valid
            self._rules[key] = (rule, source)
        return self._rules[key]

    def _operator(self, t):
        """Any other contract counts with its price for home only, not with
        the one for its network."""
        from services import tariff_store
        return tariff_store.provider_of(t) if t in self.mine else None

    def _eur(self, t, rule, when, kwh, minutes):
        """Per kWh in the currency of the app, fees of the charge included."""
        from services import charge_prices, tariff_pricing as tp
        eur = rule.per_kwh
        if rule.per_min or rule.per_session:
            res = tp.price_charge(None, tariff=t, day=when, operator=self._operator(t), kind='AC',
                                  label='home', kwh=kwh, duration_min=minutes, idle_min=0, dated=self.dated)
            eur = res['total'] / kwh if res['status'] == 'priced' and res['total'] and kwh else None
        if not eur or eur <= 0:
            return None
        day = when.date() if isinstance(when, datetime) else when
        eur = charge_prices.convert(float(eur), (t.currency or self.currency).strip().upper(), self.currency, day)
        return None if eur is None else round(eur, 4)

    def on(self, when, kwh=None, minutes=None):
        """``{'eur', 'dated', 'since', 'tariff'}`` for a charge that began on
        ``when`` (a day, or a time where a price depends on it), else None."""
        if when is None:
            return None
        found = {}
        for group, tariffs in (('mine', self.mine), ('others', self.others)):
            for t in tariffs:
                rule, source = self._rule(t, when)
                eur = self._eur(t, rule, when, kwh, minutes) if rule is not None else None
                if eur is not None:
                    found.setdefault((source, group), []).append(
                        {'eur': eur, 'dated': source == 'tariff', 'tariff': t.name,
                         'since': rule.valid_from.isoformat() if rule.valid_from else None})
        for source in ('tariff', 'flat'):
            if found.get((source, 'mine')):
                return found[source, 'mine'][0]
            hits = found.get((source, 'others'), [])
            if hits and len({h['eur'] for h in hits}) == 1:
                return hits[0]
        if self._periods and self.dated:
            return None                         # outside every period
        from services.charge_kind import operator_prices
        for name, eur in operator_prices().items():     # not in the tables (yet)
            if name.strip().casefold() in self._names:
                return {'eur': round(eur, 4), 'dated': False, 'since': None, 'tariff': name}
        return None


def today():
    """The price at home the user entered, per kWh, as of today, or None."""
    hit = Own().on(date.today())
    return hit['eur'] if hit else None
