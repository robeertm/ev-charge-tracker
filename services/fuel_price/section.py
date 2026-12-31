"""The "comparison with the fuel car" section of the report (plan S6).

The figures of the section are the report's own rule applied to smaller
pieces of the same window: per month (per week when the window stays inside
one month) the kilometres of that piece, what driving them cost, and the fuel
price of the charges of the same piece (``compare.weighted``). So a month's
bar is what the tile says when that month is picked. A month without a charge
takes over the price of the month before (marked "carried").

Accuracy, price regions and sources are counted over the charges the totals
of the report are made of (the basis window), so they add up to the summary.

All figures stay per kilometre, per litre and in the app's currency; the page
converts to miles and gallons.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from services.i18n import t

from . import bridge, compare, core

#: order of the levels in the accuracy bar, most exact first
LEVEL_ORDER = ('station', 'area', 'region', 'country', 'world', 'estimate', 'fixed')
ESTIMATED = ('estimate',)


def granularity(start: date, end: date) -> str:
    """``month`` once the window covers two calendar months, else ``week``."""
    return 'month' if (end.year * 12 + end.month) > (start.year * 12 + start.month) else 'week'


def _cap(text: str) -> str:
    """First letter capital (a label or a heading that stands by itself)."""
    return text[:1].upper() + text[1:]


def shares(counts: dict) -> dict:
    """Whole percentages per level that add up to 100 (largest remainder)."""
    total = sum(counts.values())
    if total <= 0:
        return {}
    exact = {k: v * 100.0 / total for k, v in counts.items() if v > 0}
    out = {k: int(v) for k, v in exact.items()}
    for k in sorted(exact, key=lambda k: (out[k] - exact[k], LEVEL_ORDER.index(k)))[:100 - sum(out.values())]:
        out[k] += 1
    return out


def grade_label(grade: Optional[str], fuel: str) -> str:
    if grade:
        return t('fuel.grade_' + grade)
    return t('ice.fuel_' + (fuel if fuel in core.FUELS else 'petrol'))


def _accuracy(levels: dict) -> dict:
    from services import units
    pct = shares({k: int(levels.get(k, 0)) for k in LEVEL_ORDER})
    rows = [{'level': k, 'n': int(levels.get(k, 0)), 'pct': pct[k], 'label': _cap(t('fuel.level_' + k))}
            for k in LEVEL_ORDER if k in pct]
    parts = [t('report.fcmp_share_' + r['level'], p=units.pct(r['pct'])) for r in rows]
    text = (', '.join(parts) + '.') if parts else ''
    return {'rows': rows, 'text': text[:1].upper() + text[1:]}


def _region_name(country: Optional[str], region: Optional[str], cache: dict) -> str:
    """A name to read, never a code: the country, and the region when the
    local border file knows its name."""
    from services import geo_region
    from services.price_estimate import country_name
    if not country:
        return t('report.fcmp_no_place')
    name = country_name(country)
    if name == country:
        name = t('report.fcmp_other_country')
    if not region:
        return name
    if country not in cache:
        try:
            cache[country] = dict(geo_region.regions_of(country))
        except Exception:  # noqa: BLE001 - no border file, no region names
            cache[country] = {}
    names = cache[country]
    code = region if '-' in region else '%s-%s' % (country, region)
    part = names.get(code) or names.get(region)
    return '%s · %s' % (name, part) if part and part != code else name


def regions(charges: list, model: dict, currency: str) -> list:
    """One row per price area, level and source: charges, price (weighted by
    kWh) - the charges of the basis window, fixed ones included."""
    refs = compare._refs([c.id for c in charges if c.id is not None])
    fuel = model.get('fuel') or 'petrol'
    fixed_price = float(model.get('price') or 0.0)
    groups: dict = {}
    names: dict = {}
    for c in charges:
        r = refs.get(c.id)
        if compare.usable(r, fuel, currency):
            key = (_region_name(r.country, r.region, names), r.level, r.source)
            price = r.price_app
        else:
            country = r.country if r is not None else None
            key = (_region_name(country, None, names), 'fixed', '')
            price = fixed_price
        g = groups.setdefault(key, {'n': 0, 'kwh': 0.0, 'acc': 0.0, 'sum': 0.0})
        kwh = max(float(c.kwh_loaded or 0.0), 0.0)
        g['n'] += 1
        g['kwh'] += kwh
        g['acc'] += kwh * price
        g['sum'] += price
    out = []
    for (name, level, source), g in groups.items():
        meta = core.source_meta(source) if source else {}
        out.append({
            'region': name, 'charges': g['n'],
            'price': round(g['acc'] / g['kwh'] if g['kwh'] > 0 else g['sum'] / g['n'], 3),
            'level': level, 'level_label': _cap(t('fuel.level_' + level)),
            'source': core.plain_credit(meta.get('attribution')) or meta.get('name') or source
            if source else t('report.fcmp_fixed_source'),
            'link': meta.get('link')})
    out.sort(key=lambda x: (-x['charges'], x['region'], LEVEL_ORDER.index(x['level'])))
    return out


def _sources(charges: list, fuel_cmp: dict, currency: str) -> list:
    out = [{'title': s['title'], 'link': s.get('link'), 'licence': s.get('licence')}
           for s in fuel_cmp.get('sources') or []]
    refs = compare._refs([c.id for c in charges if c.id is not None])
    if any(r.fx_day is not None and compare.usable(r, r.fuel, currency) for r in refs.values()):
        from . import fx
        out.append({'title': core.plain_credit(fx.ATTRIBUTION), 'link': fx.LINK, 'licence': None})
    return out


def build(buckets: list, used: list, fees: list, ratio_charges: list, model: dict,
          fuel_cmp: dict) -> dict:
    """``buckets`` = ``(first, last, label)``; ``used`` = ``drive_cost.windows``
    and ``fees`` the base fees of the same buckets (both clipped to the basis);
    ``ratio_charges``/``model``/``fuel_cmp`` = what the report's totals use."""
    from services import drive_cost as dc
    bridge.ensure_registered()
    currency = fuel_cmp.get('currency') or core.app_currency()
    price = fuel_cmp.get('price_avg', model.get('price'))
    per100 = fuel_cmp.get('cost_per_100km', model.get('cost_per_100km'))
    labels, prices, kinds, ev, ice, saved = [], [], [], [], [], []
    started = False
    for (first, last, label), w, fee in zip(buckets, used, fees):
        mine = [c for c in ratio_charges if first <= c.date <= last]
        km = w['km']
        kind = None
        if mine:
            part = compare.weighted(mine, model, currency=currency)
            price, per100 = part['price_avg'], part['cost_per_100km']
            if part['price_real'] is None:
                kind = 'fixed'
            else:
                kind = 'estimated' if part['estimated_n'] else 'measured'
        elif km > 0:
            kind = 'carried'
        started = started or kind is not None
        labels.append(label)
        prices.append(round(price, 3) if started and kind else None)
        kinds.append(kind if started else None)
        if km >= 1:
            cost = w['km_cost'] + fee
            per_cost = cost - (w['km_park_cost'] if dc.road_only(w) else 0.0)
            ev.append(round(per_cost / km * 100, 2))
            ice.append(round(per100, 2))
            saved.append(round(km * per100 / 100 - cost, 2))
        else:
            ev.append(None)
            ice.append(None)
            saved.append(None)
    grade = fuel_cmp.get('grade')
    return {
        'available': any(v is not None for v in saved),
        'fuel': model.get('fuel') or 'petrol',
        'grade': grade,
        'grade_label': grade_label(grade, model.get('fuel') or 'petrol'),
        'labels': labels, 'price': prices, 'price_kind': kinds,
        'ev_per100': ev, 'ice_per100': ice, 'saved': saved,
        'accuracy': _accuracy(fuel_cmp.get('levels') or {}),
        'regions': regions(ratio_charges, model, currency),
        'sources': _sources(ratio_charges, fuel_cmp, currency),
    }
