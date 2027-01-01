"""Open-Meteo weather correlation service.

Fetches daily mean temperatures for a coordinate and caches them in
WeatherCache. Used to correlate consumption (kWh/100km) with outside
temperature so the user can see why winter is more expensive.

Open-Meteo is free, no API key, rate-limited to ~10000 requests/day.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from models.database import db, WeatherCache, AppConfig

logger = logging.getLogger(__name__)

API_BASE = 'https://archive-api.open-meteo.com/v1/archive'


def _key(value: float) -> str:
    return f'{value:.2f}'


def _get_home_coords():
    try:
        lat = AppConfig.get('home_lat')
        lon = AppConfig.get('home_lon')
        if lat and lon:
            return float(lat), float(lon)
    except (ValueError, TypeError):
        pass
    return None


#: how long an answer without a value stands before the day is asked again: a young day gets its value soon
RETRY_YOUNG, RETRY_OLD, YOUNG_DAYS = timedelta(hours=1), timedelta(hours=24), 10
#: after a failed request nothing is asked for this long (page views must not wait for a dead service again and again)
PAUSE_S = 600
_pause_until = 0.0


def _newest_day() -> date:
    """The last day the service knows: its calendar is UTC, so just after
    midnight in Europe "today" is still in its future (HTTP 400)."""
    return datetime.now(timezone.utc).date()


def _stands(row, now: datetime) -> bool:
    """Is the cached day final for now? Not: an empty one after its waiting
    time (also those a failed request left behind up to 3.3.0), and a mean
    taken while the day was still running, once the day is over."""
    at = row.fetched_at
    if row.temp_mean_c is None:
        wait = RETRY_YOUNG if (now.date() - row.date).days <= YOUNG_DAYS else RETRY_OLD
        return at is not None and now - at < wait
    return at is None or at.date() > row.date or now.date() <= row.date


def _request(start: date, end: date, lat: float, lon: float, timeout: float) -> Optional[dict]:
    """``{date: temperature or None}`` as the service answers, ``None`` when it
    did not answer. A failure says nothing about the weather: it is never stored."""
    global _pause_until
    end = min(end, _newest_day())
    if end < start or time.monotonic() < _pause_until:
        return None
    params = {
        'latitude': f'{lat:.4f}',
        'longitude': f'{lon:.4f}',
        'start_date': start.isoformat(),
        'end_date': end.isoformat(),
        'daily': 'temperature_2m_mean',
        'timezone': 'auto',
    }
    url = API_BASE + '?' + urllib.parse.urlencode(params)
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'EV-Charge-Tracker'})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            daily = json.loads(resp.read().decode()).get('daily') or {}
        return {date.fromisoformat(d): t for d, t in zip(daily.get('time') or [],
                                                         daily.get('temperature_2m_mean') or [])}
    except Exception as e:  # noqa: BLE001 - the page goes on without the temperature
        _pause_until = time.monotonic() + PAUSE_S
        logger.warning(f"Open-Meteo fetch failed for {start}..{end}: {e}")
        return None


def _store(rows: dict, got: dict, lat_k: str, lon_k: str) -> None:
    """Write the answered days; a known value is never replaced by an empty one."""
    now = datetime.now()
    for d, temp in got.items():
        row = rows.get(d)
        if row is None:
            row = rows[d] = WeatherCache(date=d, lat_key=lat_k, lon_key=lon_k, temp_mean_c=temp)
            db.session.add(row)
        elif temp is not None:
            row.temp_mean_c = temp
        row.fetched_at = now
    db.session.commit()


def fetch_temp_for_date(d: date, lat: float, lon: float) -> Optional[float]:
    """Return daily mean temperature for `d` at coords. Caches results."""
    return fetch_range(d, d, lat, lon, timeout=10.0).get(d.isoformat())


def fetch_range(start: date, end: date, lat: float, lon: float, timeout: float = 15.0) -> dict:
    """Bulk-fetch a date range, returning {date_iso: temp_c}. Uses cache."""
    lat_k, lon_k = _key(lat), _key(lon)
    now = datetime.now()
    rows = {}
    for r in (WeatherCache.query
              .filter(WeatherCache.lat_key == lat_k, WeatherCache.lon_key == lon_k)
              .filter(WeatherCache.date >= start, WeatherCache.date <= end)
              .order_by(WeatherCache.id).all()):
        if r.date not in rows or rows[r.date].temp_mean_c is None:
            rows[r.date] = r
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    ask = [d for d in days if d not in rows or not _stands(rows[d], now)]
    if ask:
        # the whole span in one request (Open-Meteo allows ranges), only what was asked for is written
        got = _request(min(ask), max(ask), lat, lon, timeout)
        if got:
            _store(rows, {d: got[d] for d in ask if d in got}, lat_k, lon_k)
    return {d.isoformat(): r.temp_mean_c for d, r in rows.items()}


def get_consumption_temperature_correlation(months: int = 12, vehicle_id=None):
    """Consumption per 100 km against the outdoor temperature, month by month:
    ``[{label, per100, km, estimated, temp_avg_c}]``.

    The consumption is the one the report shows for the same month. How much
    was charged says nothing here: a month with twice the kilometres charges
    twice as much at the same temperature. The temperature is the mean of the
    days driven, weighted by the kilometres. Months without kilometres, or
    with too few to say anything per 100 km, are left out.

    ``vehicle_id``: one car only (None = whole fleet). For an archived car the
    window ends at its last day, not today.
    """
    from services import drive_cost
    home = _get_home_coords()
    if not home:
        return None
    driven = drive_cost.drive_days(vehicle_id)
    if not driven:
        return None
    last = date.today()
    if isinstance(vehicle_id, int):
        from services.vehicle_archive import is_archived
        if is_archived(vehicle_id):
            last = max(driven)
    ranges, first = [], last.replace(day=1)
    for _ in range(months):
        end = (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)
        ranges.append((first, end))
        first = (first - timedelta(days=1)).replace(day=1)
    ranges.reverse()
    figures = [(a, b, w, drive_cost.figures(w))
               for (a, b), w in zip(ranges, drive_cost.windows(ranges, vehicle_id))]
    figures = [x for x in figures if x[3]['per100'] and not x[3]['road_only']]
    days = [d for d in driven if any(a <= d <= b for a, b, _w, _f in figures)]
    if not days:
        return None
    temps = fetch_range(min(days), max(days), *home)

    out = []
    for a, b, w, f in figures:
        known = [(driven[d], temps[d.isoformat()]) for d in days
                 if a <= d <= b and temps.get(d.isoformat()) is not None]
        km = sum(k for k, _t in known)
        if km <= 0:
            continue
        out.append({
            'label': f'{a.month:02d}/{a.year}',
            'per100': f['per100'],
            'km': round(w['km'], 1),
            'estimated': f['quality'] != 'measured',
            'temp_avg_c': round(sum(k * t for k, t in known) / km, 1),
        })
    return out or None
