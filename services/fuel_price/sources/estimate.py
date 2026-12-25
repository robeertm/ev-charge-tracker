"""Estimate of a price nobody published: last known country price times the
Brent ratio.

For a country that only the World Bank database covers (and that ends in
April 2025) the price after the last published month is
``last price x (Brent now / Brent then)``, Brent being the daily spot price
from the EIA (public domain), averaged over the week. Taxes make a pump
price move less than crude does, so this over-states swings; it is an
estimate, every row carries ``estimated`` = True and ``source`` =
``estimate`` and has to be shown as "estimate".

Currency: the ratio is taken in US dollars. ``fx`` (optional, a function
``(currency, iso_date) -> units of that currency per US dollar``) turns it
into a ratio in the local currency, as the World Bank prices are dollars
anyway the result stays in the currency of the last price. Without ``fx`` the
exchange rate is taken as unchanged.
"""
from __future__ import annotations

from datetime import date, timedelta
from statistics import mean
from typing import Callable, Optional

from . import base

SOURCE = 'estimate'
MIN_RATIO = 0.5
MAX_RATIO = 2.0
META = base.meta(
    'Estimate: last published country price x Brent ratio',
    'https://www.eia.gov/dnav/pet/hist/RBRTEd.htm', 'Computed by this app',
    'Estimate computed by this app from the last published price and the Brent '
    'spot price (U.S. Energy Information Administration). Not an official price.')


def _d(s) -> date:
    return date.fromisoformat(s) if isinstance(s, str) else s


def mean_brent(brent: dict, start: date, end: date) -> Optional[float]:
    """Mean Brent (USD/bbl) over start..end; the days before ``start`` are
    used when the window holds no quote (weekend, holiday)."""
    vals = []
    d = start
    while d <= end:
        v = brent.get(d.isoformat())
        if v:
            vals.append(v)
        d += timedelta(days=1)
    if vals:
        return mean(vals)
    d = start - timedelta(days=1)
    for _ in range(7):
        v = brent.get(d.isoformat())
        if v:
            return v
        d -= timedelta(days=1)
    return None


def estimate_rows(last: dict, brent: dict, today: Optional[date] = None,
                  fx: Optional[Callable] = None) -> list:
    """Weekly estimate rows (Monday weeks) from the week after ``last``
    until the current week. ``last`` is a stored price row."""
    today = today or date.today()
    start = _d(last['period_start'])
    end = _d(last['period_end'])
    base_brent = mean_brent(brent, start, end)
    if not base_brent:
        return []
    cur = last.get('currency')
    fx0 = fx(cur, end.isoformat()) if fx and cur != 'USD' else None
    week = end + timedelta(days=1)
    week -= timedelta(days=week.weekday())          # Monday on or before
    if week <= end:
        week += timedelta(days=7)
    rows = []
    while week <= today:
        wend = week + timedelta(days=6)
        b = mean_brent(brent, week, min(wend, today))
        if b:
            ratio = b / base_brent
            if fx0:
                fx1 = fx(cur, week.isoformat())
                if fx1:
                    ratio *= fx1 / fx0
            ratio = max(MIN_RATIO, min(MAX_RATIO, ratio))
            rows.append(base.make_row(
                SOURCE, last['country'], last['fuel'], last['grade'],
                (week.isoformat(), wend.isoformat()), last['price'] * ratio, cur,
                last.get('unit', 'L'), 'country', estimated=True))
        week += timedelta(days=7)
    return rows
