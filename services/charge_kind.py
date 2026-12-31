# -*- coding: utf-8 -*-
"""AC or DC, and where — the two questions about a charge the app found itself.

Both auto detectors (the ``is_charging`` window and the SoC jump) used to
answer them on their own, and both answered wrongly for a fast charge on the
way home (09.12.2026, a car read through Home Assistant):

* **Type.** The SoC-jump detector could only ever write ``AC``. The car went
  from 36 % to 81 % within about twenty minutes — 36 kWh into an 80 kWh pack,
  more than 100 kW on average. No AC charger does that. The power a charge
  needed is the one piece of physics every source gives us (ΔSoC × usable
  capacity ÷ time), so it decides here, for every brand: above what an AC
  charger can deliver it is DC.
* **Place.** The place came from the car's coordinate at the time of the
  poll. That source freezes its position for hours; the coordinate still said
  "work", 19 km back. Place, operator and tariff were copied from there. The
  place of a charge is the **stop it happened at** (a parking event of the
  driving log), never the last coordinate and never the stop before.

Rules (one function each, used by both detectors and by the healing pass):

* ``classify``: DC when the car reported more power than an AC charger gives,
  or when the average power — counted conservatively, SoC two steps smaller
  and the time between the polls that bracket the charge — is above it. Above
  the line only without the conservative margin = DC with a reason to check.
* ``charge_place``: the stop the charge happened at. Home / work tariffs only
  for AC; a DC charge never gets them. Otherwise a suggestion from earlier
  confirmed charges at the same spot, else an empty price instead of a wrong
  one, and the reason says so.
* Every auto charge carries ``review_reason`` codes; the history shows them
  translated, in every language.

v3.0.297 (a fast charge of 23.12.2026, read every ten minutes: 29 → 45 → 76
→ 95 %, then two hours without a poll, the next one at home with 99 %):

* ``peak_power_kw``: the fastest step between two polls at the same odometer
  is proof of its own. A later poll after a long silence stretches the window
  and dilutes the average (100 kW became 19 kW) — it never turns a proven DC
  charge back into AC.
* ``charging_stop(..., during=)``: the stop is the one the car stood at while
  the SoC rose, not the stop it reached after the charge (home, where the
  late poll came from — that gave the home label, and with it AC).
* ``known_dc_place``: a spot where earlier confirmed charges were mostly DC
  (also corrected by hand) makes a charge there DC.
* ``end_at_departure``: a charge ends when the car left the charger, not at
  the first poll after a silence that found it at home.

No coordinates, place names or addresses are written to the log.
"""
from __future__ import annotations

import bisect
import json
import logging
import re
from datetime import datetime, timedelta, date as _date
from typing import Optional

from models.database import db, AppConfig, Charge, ParkingEvent, VehicleSync, Vehicle

logger = logging.getLogger(__name__)

# What an AC charge can reach when the car does not tell us its on-board
# charger: 22 kW is the most a public or home AC point delivers in Europe.
AC_DEFAULT_MAX_KW = 22.0
# Net power into the pack stays below the charger's rating (losses). Above
# rating × this factor it cannot have been AC.
DC_FACTOR = 1.1
# SoC is an integer at both ends: the jump may be up to two steps smaller.
SOC_STEP = 2
# A bracket this long says nothing about the power at a place we don't know.
LONG_WINDOW_MIN = 60.0
# Earlier charges within this radius count as "the same charging point".
PLACE_MEMORY_M = 150.0
# A stop that begins this soon before the first poll of the charge is still
# "the charging stop" (a stop edited by hand is rounded to the minute).
STOP_START_TOLERANCE = timedelta(minutes=2)
# v3.0.297: a step between two polls shorter than this does not count for the
# peak power (two polls a few seconds apart, one SoC step = absurd kW).
PEAK_MIN_STEP = timedelta(minutes=3)
# Driving consumption used to correct the SoC for km driven inside a window.
DRIVE_KWH_PER_100KM = 18.0
# Healing looks this far back.
HEAL_DAYS = 30
# Reason codes healing keeps: they describe how the charge was FOUND
# (v3.0.231), which re-deriving type and place cannot know.
KEEP_REASONS = ('soc_jump', 'time_window', 'wallbox_pending', 'wallbox_missing')
# v3.0.245: where the wallbox measurement stands. They describe the state of
# the measurement, not the charge, so re-deriving type and place never drops
# them (see ``apply``).
CONFIRMED_SOURCE = 'manual-confirmed'
WALLBOX_REASONS = ('wallbox_pending', 'wallbox_missing')

AUTO_NOTE_PREFIX = 'Automatisch erkannt'
AUTO_NOTE_SUFFIX = 'bitte prüfen'
SOC_RISE_NOTE = 'Automatisch erkannt aus SoC-Sprung (kein is_charging-Signal) — bitte prüfen'
NO_SESSION_NOTE = 'Automatisch erkannt (keine App-Session) — bitte prüfen'
# v3.0.245: a home charge whose wallbox reading is on its way. Not "please
# check": the measured kWh and cost replace the estimate within minutes.
WALLBOX_WAIT_NOTE = 'Automatisch erkannt · wartet auf die Wallbox-Messung'
# v3.0.245: an auto charge somebody confirmed in the edit form. The flag and
# the note say the same thing again.
CONFIRMED_NOTE = 'Automatisch erkannt · bestätigt'


def is_review_note(text) -> bool:
    """One of the app's own notes that ask for (or wait for) a check."""
    t = (text or '').strip()
    return ((t.startswith(AUTO_NOTE_PREFIX) and t.endswith(AUTO_NOTE_SUFFIX))
            or t == WALLBOX_WAIT_NOTE)


def review_note_for(c) -> str:
    """The "please check" note matching how this auto charge was found."""
    r = (getattr(c, 'review_reason', None) or '')
    return SOC_RISE_NOTE if 'soc_jump' in r.split(',') else NO_SESSION_NOTE


def waits_for_wallbox(c) -> bool:
    """An auto charge whose wallbox reading has not arrived yet."""
    return (bool(getattr(c, 'needs_review', False))
            and getattr(c, 'wallbox_charge_id', None) is None
            and 'wallbox_pending' in (getattr(c, 'review_reason', None) or '').split(','))


# ── type ──────────────────────────────────────────────────────────────

def _raw(sync) -> dict:
    raw = getattr(sync, 'raw_json', None)
    if not raw:
        return {}
    try:
        d = json.loads(raw)
        return d if isinstance(d, dict) else {}
    except (ValueError, TypeError):
        return {}


def reported_kw(sync) -> Optional[float]:
    """Charging power the source reported for this poll, if any.

    The stored power first; otherwise voltage × current where the source
    hands those over (the XPENG live feed does)."""
    p = getattr(sync, 'charge_power_kw', None)
    try:
        if p is not None and float(p) > 0:
            return float(p)
    except (TypeError, ValueError):
        pass
    raw = _raw(sync)
    v, a = raw.get('charge_voltage_v'), raw.get('charge_current_a')
    try:
        if v is not None and a is not None:
            kw = abs(float(v) * float(a)) / 1000.0
            if 0.0 < kw < 1000.0:
                return kw
    except (TypeError, ValueError):
        pass
    return None


def ac_limit_kw(vehicle_id) -> float:
    """The most an AC charge can deliver to this car: the owner's figure, else
    the on-board charger of a model where it is certain, else 22 kW."""
    try:
        v = db.session.get(Vehicle, vehicle_id) if vehicle_id is not None else None
        mk = float(v.max_ac_kw) if v is not None and v.max_ac_kw else None
        if mk and mk > 0:
            return mk
        if v is not None:
            from services.ev_name_hints import onboard_ac_kw
            known = onboard_ac_kw(v.battery_kwh, v.brand, v.model, v.name)
            if known:
                return known
    except (TypeError, ValueError):
        pass
    return AC_DEFAULT_MAX_KW


def classify(soc_from, soc_to, battery_kwh, minutes, *, reported_max_kw=None,
             place_label=None, samples=None, ac_limit=AC_DEFAULT_MAX_KW,
             bracketed=True, max_gap_min=None, ac_place=None,
             peak_kw=None, dc_place=False) -> dict:
    """AC or DC from the power the charge needed.

    ``minutes`` is the time between the polls that bracket the charge — the
    real charge was at most that long, so the average power is a LOWER
    bound. ``bracketed=False`` when the window is the charge itself.
    ``max_gap_min``: the longest silence between two polls inside the window
    (defaults to the whole window) — only a long silence can hide a fast
    charge inside a slow-looking average.
    ``ac_place``: the place is a known AC charging place (home / work, or
    earlier confirmed AC charges there). There only a power no AC point can
    deliver turns a charge into DC; a cached SoC (Kia/Hyundai clouds lag) or
    a jump near 100 % can fake a few kW too many.
    ``peak_kw`` (v3.0.297): the fastest step between two polls of the charge
    at the same odometer, counted conservatively (see :func:`peak_power_kw`).
    Above what any AC point delivers it is DC, however long the whole window
    — except at home / work, where (as for the window) only the car's own
    reading proves DC.
    ``dc_place`` (v3.0.297): earlier confirmed charges at this spot were DC
    (:func:`known_dc_place`) — a rise there is DC.

    Returns ``{'type', 'avg_kw', 'reasons'}``; reasons are codes such as
    ``dc_power:106`` (see :func:`review_texts`).
    """
    thr = float(ac_limit or AC_DEFAULT_MAX_KW) * DC_FACTOR
    # Above what ANY AC point delivers — certain even when the car's own
    # AC figure in Settings is only the default.
    thr_abs = max(float(ac_limit or AC_DEFAULT_MAX_KW), AC_DEFAULT_MAX_KW) * DC_FACTOR
    if ac_place is None:
        ac_place = place_label in ('home', 'work')
    reasons = []
    kind = 'AC'
    avg = None
    if reported_max_kw is not None and reported_max_kw > thr:
        kind = 'DC'
        reasons.append(f'dc_reported:{int(round(reported_max_kw))}')
    try:
        dsoc = (soc_to - soc_from) if soc_from is not None and soc_to is not None else None
    except TypeError:
        dsoc = None
    if dsoc and dsoc > 0 and battery_kwh and minutes and minutes > 0:
        hours = minutes / 60.0
        avg = dsoc / 100.0 * battery_kwh / hours
        low = max(dsoc - SOC_STEP, 0) / 100.0 * battery_kwh / hours
        kw = int(round(avg))
        if kind != 'DC':
            if low > thr_abs and place_label in ('home', 'work'):
                # v3.0.282: at the car's own AC place the power of a poll
                # window is a hint, never proof of DC. The window is only
                # the time between two polls that saw the charge (a cached
                # SoC, a slow cloud); the car's own reading of more than an
                # AC point can deliver (``dc_reported``) is the proof.
                reasons.append(f'power_unsure:{kw}')
            elif low > thr_abs:
                kind = 'DC'
                reasons.append(f'dc_power:{kw}')
            elif low > thr and not ac_place:
                kind = 'DC'
                reasons.append(f'dc_over_car:{kw}')
            elif avg > thr_abs and not ac_place:
                kind = 'DC'
                reasons.append(f'dc_unsure:{kw}')
            elif avg > thr:
                reasons.append(f'power_unsure:{kw}')
            elif (bracketed
                  and (minutes if max_gap_min is None else max_gap_min) > LONG_WINDOW_MIN
                  and place_label not in ('home', 'work', 'favorite')):
                reasons.append('type_unsure')
        # v3.0.297: one fast step is proof, a diluted average is not doubt.
        if kind != 'DC' and place_label not in ('home', 'work'):
            if peak_kw is not None and peak_kw > thr_abs:
                kind = 'DC'
                reasons = [r for r in reasons
                           if r.split(':')[0] not in ('power_unsure', 'type_unsure')]
                reasons.append(f'dc_peak:{int(round(peak_kw))}')
            elif dc_place:
                kind = 'DC'
                reasons = [r for r in reasons
                           if r.split(':')[0] not in ('power_unsure', 'type_unsure')]
                reasons.append('dc_place')
    if kind == 'DC':
        if samples is not None and samples <= 2:
            reasons.append('few_samples')
        if place_label in ('home', 'work'):
            reasons.append('dc_at_ac_place')
    return {'type': kind, 'avg_kw': round(avg, 1) if avg else None,
            'reasons': reasons}


def _place_votes(stop) -> tuple:
    """(AC, DC) count of earlier CONFIRMED charges within ``PLACE_MEMORY_M``
    of a stop — a charge somebody corrected by hand counts with its new type."""
    if stop is None or stop.label == 'unknown' or not _valid(stop.lat, stop.lon):
        return (0, 0)
    from services.trips_service import _haversine_m
    d = 0.002
    near = [c for c in Charge.query.filter(
                Charge.needs_review.isnot(True),
                Charge.charge_type.in_(('AC', 'DC')),
                Charge.location_lat.between(stop.lat - d, stop.lat + d),
                Charge.location_lon.between(stop.lon - 2 * d, stop.lon + 2 * d),
            ).limit(50).all()
            if _haversine_m(stop.lat, stop.lon, c.location_lat, c.location_lon)
            <= PLACE_MEMORY_M]
    n_ac = sum(1 for c in near if c.charge_type == 'AC')
    return (n_ac, len(near) - n_ac)


def known_ac_place(stop) -> bool:
    """Home, work, or a spot where earlier confirmed charges were AC."""
    if stop is None:
        return False
    if stop.label in ('home', 'work'):
        return True
    n_ac, n_dc = _place_votes(stop)
    return (n_ac + n_dc) > 0 and n_ac > (n_ac + n_dc) / 2


def known_dc_place(stop) -> bool:
    """v3.0.297: a spot (never home / work) where earlier confirmed charges
    were mostly DC — a fast charger the car has used before."""
    if stop is None or stop.label in ('home', 'work'):
        return False
    n_ac, n_dc = _place_votes(stop)
    return n_dc > 0 and n_dc > (n_ac + n_dc) / 2


def peak_power_kw(rows, battery_kwh) -> Optional[float]:
    """v3.0.297: the fastest charging step between two consecutive polls.

    Only steps where the SoC rose and the odometer did not move (the car stood
    at the charger), at least ``PEAK_MIN_STEP`` apart; the SoC counted two
    steps smaller, as in :func:`classify`. A poll after a long silence still
    gives its slow step — the maximum keeps the fast ones."""
    if not battery_kwh or battery_kwh <= 0:
        return None
    pts = sorted((r for r in rows
                  if getattr(r, 'timestamp', None) is not None
                  and getattr(r, 'soc_percent', None) is not None),
                 key=lambda r: r.timestamp)
    best = None
    for a, b in zip(pts, pts[1:]):
        dt = b.timestamp - a.timestamp
        if dt < PEAK_MIN_STEP:
            continue
        if (a.odometer_km is not None and b.odometer_km is not None
                and a.odometer_km != b.odometer_km):
            continue
        rise = b.soc_percent - a.soc_percent - SOC_STEP
        if rise <= 0:
            continue
        kw = rise / 100.0 * battery_kwh / (dt.total_seconds() / 3600.0)
        if best is None or kw > best:
            best = kw
    return round(best, 1) if best is not None else None


def rise_moment(rows) -> Optional[datetime]:
    """v3.0.297: the first poll that showed the SoC higher than the poll before
    it while the odometer stood still — a moment the car was at its charger."""
    pts = sorted((r for r in rows
                  if getattr(r, 'timestamp', None) is not None
                  and getattr(r, 'soc_percent', None) is not None),
                 key=lambda r: r.timestamp)
    for a, b in zip(pts, pts[1:]):
        if b.soc_percent > a.soc_percent and (
                a.odometer_km is None or b.odometer_km is None
                or a.odometer_km == b.odometer_km):
            return b.timestamp
    return None


def end_at_departure(stop, end: datetime, rows) -> datetime:
    """v3.0.297: the end of a charge whose top SoC only showed up after the
    car had left the charger (a silence, then a poll somewhere else). The car
    does not charge while it drives: the charge was over when it left — the
    departure of the charging stop, never before the last poll there."""
    if stop is None or end is None or stop.departed_at is None or stop.departed_at >= end:
        return end
    at_stop = [r.timestamp for r in rows
               if getattr(r, 'timestamp', None) is not None
               and stop.arrived_at - STOP_START_TOLERANCE <= r.timestamp <= stop.departed_at]
    if not at_stop:
        return end
    return max(stop.departed_at, max(at_stop))


# ── place ─────────────────────────────────────────────────────────────

def _valid(lat, lon) -> bool:
    try:
        return (lat is not None and lon is not None
                and not (abs(float(lat)) < 1e-9 and abs(float(lon)) < 1e-9))
    except (TypeError, ValueError):
        return False


def charging_stop(vehicle_id, start: datetime, end: datetime,
                  during: Optional[datetime] = None) -> Optional[ParkingEvent]:
    """The stop of the driving log the charge happened at, or None.

    ``during`` (v3.0.297): a moment the car was demonstrably charging (the
    first poll with a higher SoC at an unchanged odometer, or the first
    ``is_charging`` poll). The stop the car stood at then is the charging
    stop — whatever the window looks like. Without it the window stretched
    over a silence and the drive home picked the home stop: the longer
    overlap, and AC with it.

    Otherwise preferred: a stop that lies inside the charge window (the car
    arrived at the first poll of the charge at the earliest and left by its
    last one). Otherwise the stop with the largest overlap. A stop that ended
    before the charge began is never it — that is the "previous stop" of the
    old bug."""
    if start is None or end is None:
        return None
    if end < start:
        start, end = end, start
    q = ParkingEvent.query.filter(
        ParkingEvent.arrived_at <= end,
        db.or_(ParkingEvent.departed_at.is_(None), ParkingEvent.departed_at > start),
    )
    if vehicle_id is not None:
        q = q.filter(ParkingEvent.vehicle_id == vehicle_id)
    cands = q.all()
    if not cands:
        return None
    if during is not None:
        at = [pe for pe in cands
              if pe.arrived_at - STOP_START_TOLERANCE <= during
              and (pe.departed_at is None or pe.departed_at >= during)]
        if at:
            return max(at, key=lambda pe: pe.arrived_at)
    inside = [pe for pe in cands
              if pe.arrived_at >= start - STOP_START_TOLERANCE
              and pe.departed_at is not None and pe.departed_at <= end]
    if inside:
        return max(inside, key=lambda pe: ((pe.departed_at - pe.arrived_at), pe.arrived_at))

    def _overlap(pe):
        a = max(pe.arrived_at, start)
        b = min(pe.departed_at or end, end)
        return ((b - a).total_seconds(), pe.arrived_at)
    best = max(cands, key=_overlap)
    return best if _overlap(best)[0] > 0 else None


def _short_place(address: Optional[str]) -> Optional[str]:
    """"POI or street, ZIP City" → "POI or street, City" (no postcode)."""
    if not address:
        return None
    parts = [p.strip() for p in str(address).split(',') if p.strip()]
    if not parts:
        return None
    if len(parts) == 1:
        return re.sub(r'^\d{4,5}\s+', '', parts[0]) or None
    city = re.sub(r'^\d{4,5}\s+', '', parts[-1])
    return ', '.join(p for p in (parts[0], city) if p)


def stop_name(kind: str, address: Optional[str] = None) -> str:
    """Name of a charging stop nobody named: "Fast charging · <place>"."""
    from services.i18n import t
    base = t('chg.stop_dc') if kind == 'DC' else t('chg.stop_ac')
    short = _short_place(address)
    return f'{base} · {short}' if short else base


def operator_prices() -> dict:
    try:
        data = json.loads(AppConfig.get('operator_prices', '{}') or '{}')
    except (ValueError, TypeError):
        return {}
    out = {}
    if isinstance(data, dict):
        for k, v in data.items():
            try:
                if float(v) > 0:
                    out[k] = float(v)
            except (TypeError, ValueError):
                continue
    return out


def suggest_operator(lat, lon, kind=None, exclude_id=None):
    """(operator, price) from earlier CONFIRMED charges at the same spot
    (kept for callers; the chain lives in services/operator_detect)."""
    from services import operator_detect
    r = operator_detect.from_own_charges(lat, lon, None, kind, exclude_id=exclude_id)
    return (r['operator'], r['price']) if r else (None, None)


def _fresh_fix(sync) -> bool:
    """The sync's coordinate was measured where the car is now."""
    if sync is None or not _valid(getattr(sync, 'location_lat', None),
                                  getattr(sync, 'location_lon', None)):
        return False
    try:
        from services.trips_service import fix_predates_motion, STALE_GPS_MAX_MIN
        if fix_predates_motion(sync):
            return False
        lu = getattr(sync, 'location_last_updated_at', None)
        if lu is not None and sync.timestamp is not None:
            return (sync.timestamp - lu).total_seconds() / 60.0 <= STALE_GPS_MAX_MIN
        return True
    except Exception:
        return False


def charge_place(vehicle_id, start: datetime, end: datetime, kind: str, *,
                 fallback_sync=None, exclude_id=None,
                 during: Optional[datetime] = None, power_kw=None) -> dict:
    """Place, operator and price of a charge — from its own stop.

    ``power_kw``: what the car took, when it said so (tells the fast charger
    from the slow one next to it).

    Returns ``{'lat', 'lon', 'name', 'operator', 'eur', 'label', 'stop_id',
    'reasons'}``. Never borrows a tariff from a stop the car had left."""
    from services.i18n import t
    from services.trips_service import _classify_location
    out = {'lat': None, 'lon': None, 'name': None, 'operator': None,
           'eur': None, 'label': None, 'stop_id': None, 'reasons': [],
           'price_src': None}
    stop = charging_stop(vehicle_id, start, end, during=during)
    label = fav = address = None
    lat = lon = None
    if stop is not None:
        out['stop_id'] = stop.id
        if stop.label != 'unknown' and _valid(stop.lat, stop.lon):
            lat, lon = float(stop.lat), float(stop.lon)
            label = stop.label
            fav = stop.favorite_name if stop.favorite_name not in (None, '', '_synth') else None
            address = stop.address
            if label in ('other', 'favorite') and not fav:
                # a stop named before at a saved spot or remembered name
                lbl2, fav2 = _classify_location(lat, lon)
                if lbl2 in ('home', 'work', 'favorite'):
                    label, fav = lbl2, (fav2 if lbl2 == 'favorite' else None)
    elif _fresh_fix(fallback_sync):
        lat, lon = float(fallback_sync.location_lat), float(fallback_sync.location_lon)
        label, fav = _classify_location(lat, lon)
        if label in ('home', 'work'):
            fav = None
    out['lat'], out['lon'], out['label'] = lat, lon, label

    if label == 'home':
        out['name'] = AppConfig.get('home_label', 'Home') or 'Home'
    elif label == 'work':
        out['name'] = AppConfig.get('work_label', 'Work') or 'Work'
    elif fav:
        out['name'] = fav
    elif kind == 'DC' or lat is not None:
        out['name'] = stop_name(kind, address)

    if lat is not None or label in ('home', 'work') or start is not None:
        from services import operator_detect
        det = operator_detect.detect(lat, lon, None, kind, label=label, start=start,
                                     end=end, exclude_id=exclude_id, power_kw=power_kw)
        out['detect'] = det
        if det['operator']:
            # the name the user's tariff goes by, not the legal one of a register
            from services import tariff_pricing as _tp
            det['operator'] = _tp.provider_name(det['operator'])
            out['operator'] = det['operator']
            if det['source'] == 'own_charges' and det['price'] is not None:
                out['eur'] = det['price']
                out['price_src'] = 'place'
            if det['confidence'] == operator_detect.GUESS:
                out['reasons'].append('operator_guess')

    # The tariff of the day (one price calculator, services/tariff_pricing):
    # a dated tariff wins over the price of an older charge at the same spot,
    # the undated price of the old provider list comes next. Without any, the
    # older charge's price stays the suggestion.
    if out['operator'] and start is not None:
        from services import tariff_pricing as _pricing
        minutes = None
        if end is not None and end > start:
            minutes = round((end - start).total_seconds() / 60.0, 1)
        res = _pricing.price_charge(None, day=start, operator=out['operator'], kind=kind,
                                    label=label, duration_min=minutes)
        out['minutes'] = minutes
        if res['status'] == 'priced' or (res['status'] == 'open'
                                         and res['review_reason'] == _pricing.REASON_KWH):
            # (the kWh of the charge come later; apply() prices it again)
            out['eur'] = res['per_kwh'] or 0.0
            out['price_src'] = res['source']
            out['pricing'] = res
        elif res['status'] == 'open':
            out['eur'] = None
            out['price_src'] = None
            out['pricing'] = res
            out['reasons'].append(res['review_reason'])
        else:
            # not mirrored into the tariff tables (yet): the provider list
            flat = operator_prices().get(out['operator'])
            if flat is not None:
                out['eur'] = flat
                out['price_src'] = 'flat'

    # A price confirmed for a named place beats every other source there; at
    # home and at work a tariff with dates is the more precise answer.
    from services import charge_places
    own = charge_places.price_at(lat, lon, kind, label=label)
    if own is not None and not own['estimated'] and start is not None \
            and not (own['kind'] in ('home', 'work') and out['price_src'] == 'tariff'):
        out['eur'], out['price_src'] = own['eur'], 'place'
        out.pop('pricing', None)
        out['reasons'] = [r for r in out['reasons']
                          if r not in ('operator_guess', 'duration_unknown', 'kwh_unknown')]

    if lat is None:
        out['reasons'].append('place_unknown')
    if out['eur'] is None:
        out['reasons'].append('price_unknown')
    return out


# ── writing ───────────────────────────────────────────────────────────

def reason_string(*lists) -> Optional[str]:
    seen = []
    for lst in lists:
        for r in lst or ():
            if r and r not in seen:
                seen.append(r)
    return ','.join(seen) if seen else 'ok'


def review_texts(reason: Optional[str], estimated: bool = False) -> list:
    """The stored reason codes as sentences in the active language.
    ``estimated``: the charge has an estimated price, which already says that
    nobody knows the real one."""
    from services.i18n import t
    out = []
    for code in (reason or '').split(','):
        code = code.strip()
        if not code or code == 'ok':
            continue
        key, _, val = code.partition(':')
        if estimated and key == 'price_unknown':
            continue
        text = t(f'chg.why_{key}', kw=val, default='')
        if text:
            out.append(text)
    return out


def charge_window(c) -> tuple:
    """(start, end) datetimes of a charge from its date and clock times."""
    if c.date is None or c.charge_hour is None:
        return (None, None)
    d = c.date if isinstance(c.date, _date) else None
    if d is None:
        return (None, None)
    start = datetime(d.year, d.month, d.day, int(c.charge_hour) % 24,
                     int(c.charge_start_min or 0) % 60)
    if c.charge_end_hour is None:
        return (start, start)
    end = datetime(d.year, d.month, d.day, int(c.charge_end_hour) % 24,
                   int(c.charge_end_min or 0) % 60)
    if end < start:
        end += timedelta(days=1)
    return (start, end)


def _type_set_by_user(c) -> bool:
    """A type that contradicts the reason we stored was changed by a person
    (bulk type change keeps the review flag) — leave it alone."""
    r = c.review_reason or ''
    if not r:
        return False
    ours_dc = any(x.split(':')[0] in ('dc_reported', 'dc_power', 'dc_over_car', 'dc_unsure',
                                       'dc_peak', 'dc_place')
                  for x in r.split(','))
    return (c.charge_type == 'DC') != ours_dc


def apply(c, *, kind, place, reasons, battery_kwh, efficiency,
          keep_type=False, measured=False) -> bool:
    """Write type, energy, place, operator and price onto an auto charge.

    ``measured``: kWh came from a meter — never recomputed. Returns True when
    anything changed."""
    from services import price_estimate
    price_estimate.clear(c)      # an estimate is no state worth comparing; it is made again
    before = (c.charge_type, c.kwh_loaded, c.location_lat, c.location_lon,
              c.location_name, c.operator, c.eur_per_kwh, c.total_cost,
              c.review_reason, c.loss_kwh, c.price_source)
    _wb = [r for r in (c.review_reason or '').split(',') if r in WALLBOX_REASONS]
    basis = c.loss_basis()
    if not keep_type and kind in ('AC', 'DC') and c.charge_type != 'PV':
        c.charge_type = kind
    if not measured and c.soc_from is not None and c.soc_to is not None \
            and battery_kwh and c.soc_to > c.soc_from:
        net = (c.soc_to - c.soc_from) / 100.0 * battery_kwh
        if c.charge_type == 'DC':
            c.kwh_loaded = round(net, 2)
        else:
            c.kwh_loaded = round(net / efficiency if efficiency and efficiency > 0 else net, 2)
    c.location_lat = place.get('lat')
    c.location_lon = place.get('lon')
    c.location_name = (place.get('name') or None)
    if c.location_name:
        c.location_name = c.location_name[:200]
    c.operator = (place.get('operator') or None)
    if c.operator:
        c.operator = c.operator[:64]
    # v3.0.306: where the operator came from (home/work/own charges/station
    # data) and how sure that was; a name a person confirmed stays confirmed.
    _det = place.get('detect') or {}
    if c.operator and c.operator_source == CONFIRMED_SOURCE:
        pass
    elif c.operator and _det.get('operator') == c.operator:
        c.operator_source = (_det.get('source') or '')[:24] or None
        c.operator_confidence = (_det.get('confidence') or '')[:8] or None
    else:
        c.operator_source = None
        c.operator_confidence = None
    _drop_tariff_fees(c)
    # a price a person gave (for all charges at this place) stays
    typed = c.price_source == 'manual' and c.eur_per_kwh is not None
    if not typed:
        c.eur_per_kwh = place.get('eur')
        c.price_source = place.get('price_src') if c.eur_per_kwh is not None else None
    res = place.get('pricing') if not typed else None
    if res and res.get('status') in ('priced', 'open') and c.operator:
        # price again now that the kWh of this charge are known
        from services import tariff_pricing as _pricing
        from models.database import Tariff
        res = _pricing.price_charge(c, tariff=db.session.get(Tariff, res['tariff_id']),
                                    operator=c.operator, kind=c.charge_type,
                                    label=place.get('label'),
                                    duration_min=place.get('minutes'))
        if not _pricing.apply_price(c, res, recalc=False):
            c.eur_per_kwh = None
            c.price_source = None
            c.tariff_price_id = None
            c.price_snapshot_json = None
            if res.get('status') == 'open':
                reasons = list(reasons) + [res['review_reason']]
    elif not typed:
        from services import operator_tariffs as _tar
        _tar.stamp_charge(c)
    if c.eur_per_kwh is None and c.start_fee_eur is None and c.blocking_fee_eur is None:
        c.total_cost = None
    c.review_reason = reason_string(
        reasons, [r for r in place.get('reasons') or () if not typed or r != 'price_unknown'], _wb)
    c.drop_stale_loss(basis)
    if c.charge_type == 'DC' and not measured:
        c.loss_kwh = None
        c.loss_pct = None
    c.calculate_fields(battery_kwh, efficiency)
    after = (c.charge_type, c.kwh_loaded, c.location_lat, c.location_lon,
             c.location_name, c.operator, c.eur_per_kwh, c.total_cost,
             c.review_reason, c.loss_kwh, c.price_source)
    if before != after:
        logger.debug("charge %s re-derived: %s", c.id,
                     [i for i, (x, y) in enumerate(zip(before, after)) if x != y])
    return before != after


def _drop_tariff_fees(c):
    """Remove the session/time and blocking fees a tariff wrote onto this
    charge earlier (they are priced again; a fee typed by hand stays)."""
    try:
        snap = json.loads(c.price_snapshot_json or '{}')
    except (TypeError, ValueError):
        return
    parts = {p.get('part') for p in (snap.get('parts') or []) if isinstance(p, dict)}
    if parts & {'session', 'time'}:
        c.start_fee_eur = None
    if 'idle' in parts:
        c.blocking_fee_eur = None


def confirm_entry(c) -> None:
    """A person looked at this entry and keeps it: the flag, the app's own
    "please check" note (v3.0.245) and the wallbox reasons go; a confirmed
    operator is certain and feeds the detection of the next charge there
    (v3.0.306). A note somebody typed stays."""
    if not c.needs_review:
        return
    if is_review_note(c.notes):
        c.notes = CONFIRMED_NOTE
    if c.review_reason:
        c.review_reason = ','.join(r for r in c.review_reason.split(',')
                                   if r and r not in WALLBOX_REASONS) or 'ok'
    if c.operator:
        c.operator_source = CONFIRMED_SOURCE
        c.operator_confidence = 'sure'
    c.needs_review = False


def is_auto_charge(c) -> bool:
    return is_review_note(c.notes)


def max_gap_minutes(rows) -> Optional[float]:
    ts = sorted(r.timestamp for r in rows if getattr(r, 'timestamp', None))
    if len(ts) < 2:
        return None
    return max((b - a).total_seconds() for a, b in zip(ts, ts[1:])) / 60.0


def _syncs(vehicle_id, start, end):
    q = VehicleSync.query.filter(VehicleSync.timestamp >= start,
                                 VehicleSync.timestamp <= end)
    if vehicle_id is not None:
        q = q.filter(VehicleSync.vehicle_id == vehicle_id)
    return q.order_by(VehicleSync.timestamp.asc()).all()


def heal_auto_charges(vehicle_id=None, days: float = HEAL_DAYS, *,
                      battery_kwh_fn, efficiency_fn, records_own_charges_fn=None,
                      now: Optional[datetime] = None) -> dict:
    """Re-derive type, place, operator and price of open auto charges.

    Only charges nobody confirmed (``needs_review``), written by the app's own
    detectors (their note), without a meter reading behind them. Charges a
    person edited or confirmed are never touched. Idempotent: a second pass
    changes nothing."""
    now = now or datetime.now()
    since = (now - timedelta(days=days)).date()
    q = Charge.query.filter(Charge.needs_review.is_(True), Charge.date >= since,
                            Charge.wallbox_charge_id.is_(None))
    if vehicle_id is not None:
        q = q.filter(Charge.vehicle_id == vehicle_id)
    out = {'checked': 0, 'changed': 0, 'to_dc': 0, 'stops': 0}
    for c in q.all():
        if not is_auto_charge(c):
            continue
        if records_own_charges_fn is not None and records_own_charges_fn(c.vehicle_id):
            continue
        # Only charges with minute times (v3.0.200 on): an hour alone cannot
        # tell which stop the charge was at, nor the power it needed.
        if c.charge_start_min is None or c.charge_end_min is None:
            continue
        start, end = charge_window(c)
        if start is None:
            continue
        # v3.0.282: the primary detector counts the power over the time from
        # the last poll BEFORE the charging run (the car may have started
        # charging any time after it). Re-deriving over the run alone made a
        # 4-hour home charge look like 51 minutes — 32 kW, "DC".
        pre_start = None
        if (c.soc_from is not None
                and 'SoC-Sprung' not in (c.notes or '')
                and 'soc_jump' not in (c.review_reason or '').split(',')):
            _pre = (VehicleSync.query
                    .filter(VehicleSync.vehicle_id == c.vehicle_id,
                            VehicleSync.timestamp < start - timedelta(minutes=1),
                            VehicleSync.soc_percent.isnot(None))
                    .order_by(VehicleSync.timestamp.desc()).first())
            if (_pre is not None and _pre.soc_percent == c.soc_from
                    and start - _pre.timestamp <= timedelta(hours=24)):
                pre_start = _pre.timestamp
        out['checked'] += 1
        vid = c.vehicle_id
        bk = battery_kwh_fn(vid)
        eff = efficiency_fn(vid)
        rows = [s for s in _syncs(vid, start - timedelta(minutes=1),
                                  end + timedelta(minutes=1))
                if s.soc_percent is not None]
        soc_rise = ('SoC-Sprung' in (c.notes or '')
                    or 'soc_jump' in (c.review_reason or '').split(','))
        _keep = [r for r in (c.review_reason or '').split(',')
                 if r in KEEP_REASONS]
        if soc_rise and rows:
            # v3.0.231: a SoC-jump window starts at the last poll that still
            # CONFIRMED the low SoC — the row holding it lies before the
            # window. Without it an intermediate reading inside the window
            # would pass for the low point and raise the start SoC.
            _prev = (VehicleSync.query
                     .filter(VehicleSync.vehicle_id == vid,
                             VehicleSync.timestamp < start - timedelta(minutes=1),
                             VehicleSync.soc_percent.isnot(None))
                     .order_by(VehicleSync.timestamp.desc()).first())
            if _prev is not None and _prev.seen_until >= start - timedelta(minutes=1):
                rows = [_prev] + rows
        samples = None
        if (soc_rise and rows and c.soc_to is not None
                and 'time_window' not in _keep):
            # The end is the first poll at the top SoC — later polls at the
            # same SoC are the car standing (or driving home), not charging.
            peak = next((s for s in rows if s.soc_percent >= c.soc_to), None)
            before = [s for s in rows if peak is not None and s.timestamp < peak.timestamp]
            valley = None
            for s in before:
                if valley is None or s.soc_percent <= valley.soc_percent:
                    valley = s
            if peak is not None and valley is not None:
                start = max(start, valley.timestamp)
                if peak.timestamp < end + timedelta(minutes=1):
                    end = peak.timestamp
                    if (c.charge_end_hour, c.charge_end_min) != (end.hour, end.minute):
                        c.charge_end_hour = end.hour
                        c.charge_end_min = end.minute
                        c.odometer = peak.odometer_km or c.odometer
                if valley.odometer_km is not None and peak.odometer_km is not None \
                        and bk:
                    km = max(peak.odometer_km - valley.odometer_km, 0)
                    sf = max(0, int(round(valley.soc_percent
                                          - km * DRIVE_KWH_PER_100KM / bk)))
                    if sf < c.soc_to and sf != c.soc_from:
                        c.soc_from = sf
                samples = sum(1 for s in rows if valley.timestamp <= s.timestamp
                              <= peak.timestamp)
        powers = [p for p in (reported_kw(s) for s in rows) if p is not None]
        # v3.0.297: the stop the car stood at while the SoC rose, and a charge
        # whose top SoC was only seen after the car had left ends at the
        # departure from the charger (23.12.2026: 13:19–16:13 at "home").
        _charging = [s for s in rows if getattr(s, 'is_charging', False)]
        during = (_charging[0].timestamp if _charging and not soc_rise
                  else rise_moment(rows))
        stop = charging_stop(vid, start, end, during=during)
        if soc_rise and stop is not None and during is not None:
            _end = end_at_departure(stop, end, rows)
            if _end < end:
                end = _end
                if (c.charge_end_hour, c.charge_end_min) != (end.hour, end.minute):
                    c.charge_end_hour = end.hour
                    c.charge_end_min = end.minute
        minutes = (end - (pre_start or start)).total_seconds() / 60.0
        cls = classify(c.soc_from, c.soc_to, bk, minutes,
                       reported_max_kw=max(powers) if powers else None,
                       place_label=(stop.label if stop is not None else None),
                       ac_place=known_ac_place(stop),
                       samples=samples, ac_limit=ac_limit_kw(vid),
                       bracketed=soc_rise,
                       max_gap_min=max_gap_minutes([s for s in rows
                                                    if start <= s.timestamp <= end]),
                       peak_kw=peak_power_kw(rows, bk) if soc_rise else None,
                       dc_place=known_dc_place(stop))
        keep = _type_set_by_user(c)
        kind = c.charge_type if keep else cls['type']
        if c.charge_type == 'DC' and kind == 'AC' and not c.review_reason:
            kind = 'DC'      # a DC from reported power before this version stays
        place = charge_place(vid, start, end, kind, exclude_id=c.id, during=during,
                             power_kw=max(powers) if powers else None)
        was_ac = c.charge_type == 'AC'
        if apply(c, kind=kind, place=place, reasons=list(cls['reasons']) + _keep,
                 battery_kwh=bk, efficiency=eff, keep_type=keep):
            out['changed'] += 1
            if was_ac and c.charge_type == 'DC':
                out['to_dc'] += 1
        if stop is not None:
            out['stops'] += heal_stop_soc(stop)
    if out['changed'] or out['stops']:
        db.session.commit()
    else:
        db.session.rollback()
    # v3.0.245: open charges whose place is fixed but that still have no price
    # (the tariff came later, or the provider was set by hand) get it now.
    try:
        from services import operator_tariffs as _tar
        out['tariff'] = _tar.fill_open_charges(battery_kwh_fn, efficiency_fn)
    except Exception as exc:
        logger.warning('tariff fill skipped: %s', exc)
    # Whatever still has no price gets an estimate, marked as one.
    try:
        from services import price_estimate
        out['estimated'] = price_estimate.daily(battery_kwh_fn, efficiency_fn, days=days + 1)
    except Exception as exc:
        db.session.rollback()
        logger.warning('price estimate skipped: %s', exc)
    return out


def backfill_open_operators(battery_kwh_fn, efficiency_fn) -> int:
    """Once: auto charges that wait for review, have no price and were never
    run through the operator chain get operator, tariff and price now.

    Never touches a confirmed charge, a charge with a price or one tied to a
    wallbox measurement. Returns how many changed."""
    q = Charge.query.filter(Charge.needs_review.is_(True),
                            Charge.wallbox_charge_id.is_(None),
                            db.or_(db.and_(Charge.eur_per_kwh.is_(None),
                                           Charge.total_cost.is_(None)),
                                   Charge.cost_estimated.is_(True)),
                            Charge.operator_source.is_(None))
    n = 0
    for c in q.all():
        if not is_auto_charge(c) or c.operator_source == CONFIRMED_SOURCE:
            continue
        start, end = charge_window(c)
        if start is None:
            continue
        kind = c.charge_type if c.charge_type in ('AC', 'DC') else None
        if kind is None:
            continue
        keep = [r for r in (c.review_reason or '').split(',')
                if r and r not in ('ok', 'operator_guess', 'place_unknown', 'price_unknown')
                and r not in ('duration_unknown', 'kwh_unknown')]
        place = charge_place(c.vehicle_id, start, end, kind, exclude_id=c.id)
        if apply(c, kind=kind, place=place, reasons=keep,
                 battery_kwh=battery_kwh_fn(c.vehicle_id),
                 efficiency=efficiency_fn(c.vehicle_id), keep_type=True,
                 measured=c.kwh_loaded is not None and not c.soc_from):
            n += 1
    if n:
        db.session.commit()
    else:
        db.session.rollback()
    return n


def heal_stop_soc(stop) -> int:
    """Raise a charging stop's departure SoC to what the car had leaving."""
    from services.trips_service import soc_leaving_charge_stop
    r = soc_leaving_charge_stop(stop)
    if r is not None and (stop.soc_departed is None or r[0] > stop.soc_departed):
        stop.soc_departed = r[0]
        return 1
    return 0


def mark_charging_stops(trips) -> None:
    """Tell each driving-log endpoint whether a charge happened there.

    Sets ``charge`` ('AC'/'DC') on endpoint dicts of stops a charge overlaps,
    so the log can name a stop nobody named ("Fast charging · <place>")."""
    ids = set()
    for tr in trips or ():
        for side in ('from', 'to'):
            e = tr.get(side) or {}
            if e.get('id'):
                ids.add(e['id'])
    if not ids:
        return
    pes = {pe.id: pe for pe in ParkingEvent.query.filter(ParkingEvent.id.in_(ids)).all()}
    if not pes:
        return
    first = min(pe.arrived_at for pe in pes.values() if pe.arrived_at)
    charges = Charge.query.filter(Charge.date >= first.date() - timedelta(days=1)).all()
    by_vid = {}
    for c in charges:
        s, e = charge_window(c)
        if s is not None:
            by_vid.setdefault(c.vehicle_id, []).append((s, e, c.charge_type))
    # Sorted by start, with the longest charge of the car: only the charges
    # that can reach into a stop are looked at, not all of them per stop.
    windows = {}
    for vid, rows in by_vid.items():
        rows = sorted(((s, s + timedelta(minutes=1) if e is None or e == s else e, ct)
                       for s, e, ct in rows), key=lambda r: r[0])
        longest = max((e - s for s, e, _ct in rows), default=timedelta(0))
        windows[vid] = ([r[0] for r in rows], rows, max(longest, timedelta(0)))
    kinds = {}
    now = datetime.now()
    for pid, pe in pes.items():
        if pe.arrived_at is None or pe.vehicle_id not in windows:
            continue
        a, b = pe.arrived_at, pe.departed_at or now
        starts, rows, longest = windows[pe.vehicle_id]
        lo = bisect.bisect_left(starts, a - longest)
        for s, e, ct in rows[lo:bisect.bisect_right(starts, b)]:
            ov = (min(b, e) - max(a, s)).total_seconds()
            if ov > 0 and ov >= 0.5 * (e - s).total_seconds():
                if ct == 'DC' or pid not in kinds:
                    kinds[pid] = 'DC' if ct == 'DC' else 'AC'
    for tr in trips:
        for side in ('from', 'to'):
            e = tr.get(side) or {}
            k = kinds.get(e.get('id'))
            if k:
                e['charge'] = k
