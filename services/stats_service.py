"""Statistics and aggregation service."""
import bisect
from datetime import date, datetime, timedelta
from sqlalchemy import func, extract
from models.database import db, Charge, ThgQuota, AppConfig, VehicleSync
from services.vehicle.base import plausible_percent


def _vehicle_field(vehicle_id, attr, appconfig_key, default):
    """Vehicle-aware config lookup with AppConfig + default fallback.

    Resolution order:
      1. Vehicle row matching ``vehicle_id`` (if int)
      2. First non-archived Vehicle row (single-car install)
      3. ``AppConfig[appconfig_key]`` (legacy install path)
      4. ``default``

    Returned as the same type as ``default`` (float / int). Used by
    stats helpers so per-vehicle SoH baseline / fossil-CO2 / etc.
    can override the legacy AppConfig single-value config without
    requiring every caller to plumb vehicle_id through five layers.
    """
    try:
        from models.database import db as _db, Vehicle
        if isinstance(vehicle_id, int):
            v = _db.session.get(Vehicle, vehicle_id)
            if v is not None and getattr(v, attr) is not None:
                return type(default)(getattr(v, attr))
            if v is not None and not _is_original_vehicle(vehicle_id):
                # 🔴 Never borrow another car's value: a Kia without a
                # capacity was computed against the Skoda's 77 kWh. Only the
                # original car may fall back to the legacy single-car setting.
                return default
            if v is not None:
                return _appconfig_value(appconfig_key, default)
        v = (Vehicle.query.filter_by(is_archived=False)
             .order_by(Vehicle.id.asc()).first())
        if v is not None and getattr(v, attr) is not None:
            return type(default)(getattr(v, attr))
    except Exception:
        pass
    try:
        raw = AppConfig.get(appconfig_key)
        if raw not in (None, ''):
            return type(default)(raw)
    except (ValueError, TypeError):
        pass
    return default


def _is_original_vehicle(vehicle_id):
    """The car a legacy single-vehicle install was set up for: the lowest
    id. Settings from before per-vehicle fields (AppConfig) belong to it."""
    from models.database import Vehicle
    first = Vehicle.query.order_by(Vehicle.id.asc()).first()
    return first is not None and first.id == vehicle_id


def _appconfig_value(appconfig_key, default):
    try:
        raw = AppConfig.get(appconfig_key)
        if raw not in (None, ''):
            return type(default)(raw)
    except (ValueError, TypeError):
        pass
    return default


def _filter_by_vehicle(query, model, vehicle_id):
    """Apply the multi-vehicle filter introduced in v2.29.

    ``vehicle_id`` semantics:
      - None  → no filter (fleet-wide aggregate; default for legacy callers)
      - int   → filter to that specific vehicle

    Anchored on ``model.vehicle_id`` so the same helper works for any
    of the five child tables (Charge / VehicleSync / ParkingEvent /
    VehicleTrip / MaintenanceEntry).
    """
    if vehicle_id is None:
        return query
    return query.filter(model.vehicle_id == vehicle_id)


def get_soh_baseline(vehicle_id=None) -> float:
    """Return the configured SoH baseline used to scale raw BMS readings.

    Hyundai/Kia e-GMP vehicles (800 V platform — Ioniq 5/6, EV6, etc.)
    report SoH against an internal warranty-floor reference rather than
    the nominal pack capacity, yielding 120–130 % readings on fresh
    batteries. Setting baseline=125 maps those back to a "100 % when new"
    display. Older Kia/Hyundai 400 V models (e.g. Niro EV, Kona Electric)
    report against nominal and need baseline=100 (the default).

    v2.29: prefers the per-vehicle Vehicle.battery_soh_baseline; falls
    back to AppConfig.battery_soh_baseline (legacy single-vehicle
    installs) and finally to 100.
    """
    try:
        from models.database import db as _db, Vehicle
        if isinstance(vehicle_id, int):
            v = _db.session.get(Vehicle, vehicle_id)
            if v is not None and v.battery_soh_baseline:
                return float(v.battery_soh_baseline) or 100.0
            if v is not None and not _is_original_vehicle(vehicle_id):
                # 🔴 Another car's baseline (an EV6 at 125) must not scale
                # this car's raw SoH — unset means the raw value as reported.
                # The legacy single-car setting belongs to the original car.
                return 100.0
            if v is not None:
                try:
                    raw = float(AppConfig.get('battery_soh_baseline', '100'))
                    return raw if raw > 0 else 100.0
                except (ValueError, TypeError):
                    return 100.0
        # Single-vehicle install: take the only / first non-archived row.
        v = (Vehicle.query.filter_by(is_archived=False)
             .order_by(Vehicle.id.asc()).first())
        if v is not None and v.battery_soh_baseline:
            return float(v.battery_soh_baseline) or 100.0
    except Exception:
        pass
    try:
        raw = float(AppConfig.get('battery_soh_baseline', '100'))
        return raw if raw > 0 else 100.0
    except (ValueError, TypeError):
        return 100.0


def _scaled(raw, baseline):
    if raw is None:
        return None
    try:
        return round(float(raw) / baseline * 100.0, 1)
    except (ValueError, TypeError, ZeroDivisionError):
        return None


def scale_soh(raw, vehicle_id=None):
    """Apply the baseline scaling for display: raw / baseline * 100.
    None pass-through. Output rounded to one decimal.

    v2.29: optional ``vehicle_id`` so the per-vehicle baseline applies
    when scaling that vehicle's syncs. Callers that don't know which
    vehicle they're scaling (e.g. legacy aggregate views) keep the
    fleet/AppConfig fallback by passing None.
    """
    if raw is None:
        return None
    try:
        return round(float(raw) / get_soh_baseline(vehicle_id) * 100.0, 1)
    except (ValueError, TypeError):
        return None


def _measured_regen_rate_kwh_per_km(vehicle_id=None):
    """Compute kWh recuperated per km from the last ~90 days of vehicle syncs.

    Uses the monotonic regen_cumulative_kwh (delta) divided by the odometer
    delta over the same window. Returns None if there's insufficient data,
    in which case callers should fall back to the configured static rate.

    ``vehicle_id`` restricts the calculation to one vehicle; None for
    fleet-wide (which mixes drives across cars and is rarely useful —
    callers usually pass the active picker selection).
    """
    cutoff = datetime.now() - timedelta(days=90)
    q = VehicleSync.query.filter(
        VehicleSync.timestamp >= cutoff,
        VehicleSync.regen_cumulative_kwh.isnot(None),
        VehicleSync.odometer_km.isnot(None),
    )
    q = _filter_by_vehicle(q, VehicleSync, vehicle_id)
    rows = q.order_by(VehicleSync.timestamp.asc()).all()
    if len(rows) < 2:
        return None
    regen_delta = rows[-1].regen_cumulative_kwh - rows[0].regen_cumulative_kwh
    km_delta = rows[-1].odometer_km - rows[0].odometer_km
    if km_delta <= 10 or regen_delta <= 0:
        return None
    return round(regen_delta / km_delta, 4)


def get_recup_rate_kwh_per_km(vehicle_id=None):
    """Return the recuperation rate in kWh/km.

    Prefers a measured rate from the last 90 days of vehicle syncs (when
    available). Falls back to the user-configured static value (default 0.086).
    Returns a tuple (rate, source) where source is 'measured' or 'configured'.

    ``vehicle_id`` (v2.29) restricts the measurement window to one car
    so a fleet with mixed efficiencies (e.g. Niro + Skoda Enyaq) doesn't
    average them into a meaningless number. Configured fallback still
    comes from the global AppConfig — per-vehicle override is on the
    Vehicle row but threading it everywhere is Phase 2 work.
    """
    measured = _measured_regen_rate_kwh_per_km(vehicle_id=vehicle_id)
    if measured is not None and measured > 0:
        return measured, 'measured'
    # Configured fallback: per-vehicle row first, then AppConfig.
    try:
        from models.database import db as _db, Vehicle
        if isinstance(vehicle_id, int):
            v = _db.session.get(Vehicle, vehicle_id)
            if v is not None and v.recuperation_kwh_per_km:
                return float(v.recuperation_kwh_per_km), 'configured'
        v = (Vehicle.query.filter_by(is_archived=False)
             .order_by(Vehicle.id.asc()).first())
        if v is not None and v.recuperation_kwh_per_km:
            return float(v.recuperation_kwh_per_km), 'configured'
    except Exception:
        pass
    try:
        rate = float(AppConfig.get('recuperation_kwh_per_km', '0.086'))
    except (ValueError, TypeError):
        rate = 0.086
    return rate, 'configured'


def _regen_cumulative_at(rows_sorted, ts):
    """Helper: cumulative regen at or before `ts` (using sorted list of syncs).

    rows_sorted is a list of (timestamp, cumulative) tuples ordered by timestamp.
    Returns 0.0 if there's no data before ts.
    """
    if not rows_sorted or ts is None:
        return 0.0
    keys = [r[0] for r in rows_sorted]
    idx = bisect.bisect_right(keys, ts) - 1
    if idx < 0:
        return 0.0
    return rows_sorted[idx][1]


def get_regen_stats(vehicle_id=None):
    """Return recuperation aggregated by time period.

    Bucket totals (today / this_week / this_month / last_30d / last_90d /
    this_year) are sourced from the trip log — same values the user sees
    in the Fahrtenbuch, including the km × static-rate fallback for trips
    where SDK measurement was None or collapsed to a flat zero. This
    keeps the dashboard aligned with the table and stops "Gemessene
    Rekuperation heute" from sitting at 0 for hours while Kia's rolling
    3-month value lags the actual driving.

    Lifetime stays anchored on the SDK cumulative (cum_now - first_cum)
    because it's the most stable long-horizon read; per-trip
    inconsistencies wash out over years of data.

    Returns None when there's no regen data at all (no Kia/Hyundai sync
    data and no completed trips).
    """
    from models.database import db as _rdb
    _q = _rdb.session.query(VehicleSync.timestamp,
                            VehicleSync.regen_cumulative_kwh).filter(
        VehicleSync.regen_cumulative_kwh.isnot(None))
    _q = _filter_by_vehicle(_q, VehicleSync, vehicle_id)
    rows = _q.order_by(VehicleSync.timestamp.asc()).all()

    now = datetime.now()
    today_start = datetime.combine(now.date(), datetime.min.time())
    week_start = today_start - timedelta(days=now.weekday())
    month_start = datetime(now.year, now.month, 1)
    year_start = datetime(now.year, 1, 1)
    d30_start = now - timedelta(days=30)
    d90_start = now - timedelta(days=90)

    if rows:
        lookup = [(r[0], r[1]) for r in rows]
        cum_now = lookup[-1][1]
        first_ts = lookup[0][0]
        first_cum = lookup[0][1]
        lifetime = round(cum_now - first_cum, 2)
        sync_count = len(rows)
        first_sync_iso = first_ts.isoformat()
    else:
        cum_now = 0.0
        lifetime = 0.0
        sync_count = 0
        first_sync_iso = None

    # Trip-derived bucket sums. Imported here to avoid a top-level
    # circular import with trips_service.
    from services.trips_service import get_trips
    trips = get_trips(vehicle_id=vehicle_id)
    trip_regens = []
    for t in trips:
        from_obj = t.get('from') or {}
        ts_s = from_obj.get('departed_at')
        if not ts_s:
            continue
        try:
            ts = datetime.fromisoformat(ts_s)
        except (TypeError, ValueError):
            continue
        kwh = t.get('regen_kwh') or 0
        if kwh > 0:
            trip_regens.append((ts, kwh))

    if not rows and not trip_regens:
        return None

    def _bucket(start):
        return round(sum(kwh for ts, kwh in trip_regens if ts >= start), 2)

    # v3.0.220: without a vendor cumulative counter the lifetime is the sum
    # of the trips — the card showed "today 1.5 kWh, total 0 kWh" before.
    if not rows:
        lifetime = round(sum(kwh for _ts, kwh in trip_regens), 2)

    # Estimated km via recup rate — so "X kWh ≈ Y km range-equivalent"
    rate, _ = get_recup_rate_kwh_per_km()

    stats = {
        'today': _bucket(today_start),
        'this_week': _bucket(week_start),
        'this_month': _bucket(month_start),
        'last_30d': _bucket(d30_start),
        'last_90d': _bucket(d90_start),
        'this_year': _bucket(year_start),
        'lifetime': lifetime,
        'lifetime_estimated': not rows,
        'first_sync': first_sync_iso,
        'sync_count': sync_count,
        'rate_kwh_per_km': rate,
    }
    # km equivalents (how many km you could drive from that recuperated energy)
    # Using the average consumption as rough equivalence
    try:
        _all_charges = _filter_by_vehicle(Charge.query, Charge, vehicle_id).all()
        total_km = max((c.odometer for c in _all_charges if c.odometer), default=0)
        total_kwh = sum(c.kwh_loaded or 0 for c in _all_charges)
        kwh_per_100km = (total_kwh / (total_km / 100)) if total_km > 0 else 17
    except Exception:
        kwh_per_100km = 17
    if kwh_per_100km > 0:
        stats['lifetime_km_equiv'] = int(round(stats['lifetime'] / kwh_per_100km * 100))
    else:
        stats['lifetime_km_equiv'] = 0
    return stats


def get_summary_stats(vehicle_id=None):
    """Get overall summary statistics.

    ``vehicle_id`` (v2.29) restricts the aggregation to a single
    vehicle; pass None for fleet-wide totals.
    """
    charges = _filter_by_vehicle(Charge.query, Charge, vehicle_id).all()
    if not charges:
        return {}

    total_kwh = sum(c.kwh_loaded or 0 for c in charges)
    total_cost = sum(c.total_cost or 0 for c in charges)
    total_co2 = sum(c.co2_kg or 0 for c in charges)
    ac_count = sum(1 for c in charges if c.charge_type == 'AC')
    dc_count = sum(1 for c in charges if c.charge_type == 'DC')
    avg_eur = total_cost / total_kwh if total_kwh > 0 else 0

    # v3.0: THG-Quote rows are vehicle-scoped. Single-vehicle view
    # only counts that vehicle's payouts; fleet view sums everything.
    _thg_q = ThgQuota.query
    if vehicle_id is not None:
        _thg_q = _thg_q.filter(ThgQuota.vehicle_id == vehicle_id)
    total_thg = sum(t.amount_eur for t in _thg_q.all())
    net_cost = total_cost - total_thg

    # Total km = last (highest) odometer reading
    odo_values = [c.odometer for c in charges if c.odometer]
    total_km = max(odo_values) if odo_values else 0

    # Config values — v2.29 vehicle-aware with AppConfig fallback.
    battery_kwh = _vehicle_field(vehicle_id, 'battery_kwh', 'battery_kwh', 64.0)
    static_recup_rate = _vehicle_field(vehicle_id, 'recuperation_kwh_per_km',
                                        'recuperation_kwh_per_km', 0.086)

    # Hybrid recuperation total:
    #   km before vehicle-API tracking started → km × configured static rate (0.086)
    #   km from first vehicle sync onwards     → real measured cumulative kWh
    # This preserves the historical estimate AND layers measured values on top
    # as they come in, without double-counting.
    regen_stats = get_regen_stats(vehicle_id=vehicle_id)
    historical_km = 0
    historical_regen = 0
    measured_regen = 0
    if regen_stats:
        first_sync_q = VehicleSync.query.filter(VehicleSync.odometer_km.isnot(None))
        first_sync_q = _filter_by_vehicle(first_sync_q, VehicleSync, vehicle_id)
        first_sync = first_sync_q.order_by(VehicleSync.timestamp.asc()).first()
        if first_sync and first_sync.odometer_km:
            historical_km = first_sync.odometer_km
            historical_regen = historical_km * static_recup_rate
        # trip-estimated lifetime (no vendor counter) is not "measured":
        # the static-rate history above already covers those kilometres.
        measured_regen = 0 if regen_stats.get('lifetime_estimated') else (
            regen_stats.get('lifetime', 0) or 0)
        total_recuperation = round(historical_regen + measured_regen, 1)
    else:
        total_recuperation = round(total_km * static_recup_rate, 1) if total_km > 0 else 0

    # Rate shown on the dashboard is the CURRENT measured efficiency when
    # we have it — useful for seeing real driving style. Historical portion
    # still uses the static rate above.
    recup_kwh_per_km, recup_rate_source = get_recup_rate_kwh_per_km()
    # Verbrauch mit Rekup. = was aus dem Netz geladen wurde pro 100km
    consumption_with_recup = round(total_kwh / (total_km / 100), 3) if total_km > 0 else 0
    # Verbrauch ohne Rekup. = tatsächlicher Gesamtverbrauch des Autos pro 100km
    consumption_without_recup = round((total_kwh + total_recuperation) / (total_km / 100), 3) if total_km > 0 else 0
    # km extra durch Rekuperation
    recup_extra_km = round(total_recuperation / (consumption_without_recup / 100), 0) if consumption_without_recup > 0 else 0
    # Ladezyklen
    charge_cycles = int(round(total_kwh / battery_kwh)) if battery_kwh > 0 else 0
    recup_cycles = int(round(total_recuperation / battery_kwh)) if battery_kwh > 0 else 0
    # Kosten pro 100km
    cost_per_100km = round(total_cost / total_km * 100, 2) if total_km > 0 else 0
    net_cost_per_100km = round((total_cost - total_thg) / total_km * 100, 2) if total_km > 0 else 0

    # CO2 comparison — Well-to-Wheel, vehicle-aware in v2.29.
    fossil_co2_g_per_km = _vehicle_field(vehicle_id, 'fossil_co2_per_km',
                                          'fossil_co2_per_km', 164.0)
    fossil_co2_per_km = fossil_co2_g_per_km / 1000  # g → kg
    km_for_co2 = total_km if total_km > 0 else total_kwh * 5
    fossil_co2_kg = km_for_co2 * fossil_co2_per_km

    return {
        'total_charges': len(charges),
        'total_kwh': round(total_kwh, 1),
        'total_cost': round(total_cost, 2),
        'total_thg_eur': round(total_thg, 2),
        'net_cost': round(net_cost, 2),
        'total_co2_kg': round(total_co2, 2),
        'fossil_co2_kg': round(fossil_co2_kg, 2),
        'co2_savings_pct': round((1 - total_co2 / fossil_co2_kg) * 100, 1) if fossil_co2_kg > 0 and total_co2 > 0 else 0,
        'avg_eur_per_kwh': round(avg_eur, 2),
        'ac_count': ac_count,
        'dc_count': dc_count,
        'first_charge': min(c.date for c in charges) if charges else None,
        'last_charge': max(c.date for c in charges) if charges else None,
        'total_km': total_km,
        'consumption_with_recup': consumption_with_recup,
        'consumption_without_recup': consumption_without_recup,
        'total_recuperation': total_recuperation,
        'recup_extra_km': int(recup_extra_km),
        'charge_cycles': charge_cycles,
        'recup_cycles': recup_cycles,
        'cost_per_100km': cost_per_100km,
        'net_cost_per_100km': net_cost_per_100km,
        'recup_rate_kwh_per_km': round(recup_kwh_per_km, 4),
        'recup_rate_source': recup_rate_source,
        'regen_stats': regen_stats,
        'historical_regen_km': historical_km,
        'historical_regen_kwh': round(historical_regen, 1),
        'measured_regen_kwh': round(measured_regen, 2),
        'static_recup_rate': static_recup_rate,
    }


def get_monthly_stats(vehicle_id=None):
    """Get monthly aggregated statistics."""
    q = db.session.query(
        extract('year', Charge.date).label('year'),
        extract('month', Charge.date).label('month'),
        func.sum(Charge.kwh_loaded).label('kwh'),
        func.sum(Charge.total_cost).label('cost'),
        func.sum(Charge.co2_kg).label('co2'),
        func.count(Charge.id).label('count'),
        func.avg(Charge.loss_pct).label('avg_loss_pct'),
        func.min(Charge.odometer).label('odo_min'),
        func.max(Charge.odometer).label('odo_max'),
    )
    q = _filter_by_vehicle(q, Charge, vehicle_id)
    results = q.group_by(
        extract('year', Charge.date),
        extract('month', Charge.date)
    ).order_by(
        extract('year', Charge.date),
        extract('month', Charge.date)
    ).all()

    months = []
    for r in results:
        km = (r.odo_max - r.odo_min) if r.odo_min and r.odo_max and r.odo_max > r.odo_min else 0
        months.append({
            'year': int(r.year),
            'month': int(r.month),
            'label': f"{int(r.month):02d}/{int(r.year)}",
            'kwh': round(r.kwh or 0, 1),
            'cost': round(r.cost or 0, 2),
            'co2': round(r.co2 or 0, 2),
            'count': r.count,
            'km': km,
            'avg_loss_pct': round(r.avg_loss_pct or 0, 1),
            'cost_per_kwh': round((r.cost / r.kwh), 2) if r.cost and r.kwh and r.kwh > 0 else 0,
        })
    return months


def get_yearly_stats(vehicle_id=None):
    """Get yearly aggregated statistics."""
    q = db.session.query(
        extract('year', Charge.date).label('year'),
        func.sum(Charge.kwh_loaded).label('kwh'),
        func.sum(Charge.total_cost).label('cost'),
        func.sum(Charge.co2_kg).label('co2'),
        func.count(Charge.id).label('count'),
    )
    q = _filter_by_vehicle(q, Charge, vehicle_id)
    results = q.group_by(
        extract('year', Charge.date)
    ).order_by(
        extract('year', Charge.date)
    ).all()

    thg_map = {}
    _thg_q = ThgQuota.query
    if vehicle_id is not None:
        _thg_q = _thg_q.filter(ThgQuota.vehicle_id == vehicle_id)
    for t in _thg_q.all():
        for y in range(t.year_from, t.year_to + 1):
            thg_map[y] = thg_map.get(y, 0) + t.amount_eur / (t.year_to - t.year_from + 1)

    return [{
        'year': int(r.year),
        'kwh': round(r.kwh or 0, 1),
        'cost': round(r.cost or 0, 2),
        'co2': round(r.co2 or 0, 2),
        'count': r.count,
        'thg': round(thg_map.get(int(r.year), 0), 2),
        'net_cost': round((r.cost or 0) - thg_map.get(int(r.year), 0), 2),
    } for r in results]


def get_ac_dc_stats(vehicle_id=None):
    """Get AC vs DC comparison stats."""
    stats = {}
    for ct in ['AC', 'DC', 'PV']:
        q = Charge.query.filter_by(charge_type=ct)
        q = _filter_by_vehicle(q, Charge, vehicle_id)
        charges = q.all()
        if charges:
            total_kwh = sum(c.kwh_loaded or 0 for c in charges)
            total_cost = sum(c.total_cost or 0 for c in charges)
            stats[ct] = {
                'count': len(charges),
                'total_kwh': round(total_kwh, 1),
                'total_cost': round(total_cost, 2),
                'avg_eur_per_kwh': round(total_cost / total_kwh, 2) if total_kwh > 0 else 0,
                'avg_kwh_per_charge': round(total_kwh / len(charges), 1),
                'avg_loss_pct': round(sum(c.loss_pct or 0 for c in charges if c.loss_pct) / max(sum(1 for c in charges if c.loss_pct), 1), 1),
            }
    return stats


def get_vehicle_history(days=None, vehicle_id=None):
    """Return time series of tracked vehicle metrics from VehicleSync rows.

    days: optional, limit to last N days. None = all history.
    vehicle_id: v2.29 filter — None for fleet-wide (mixes brands), int
                for one specific car.
    """
    q = VehicleSync.query.order_by(VehicleSync.timestamp.asc())
    if days:
        cutoff = datetime.now() - timedelta(days=days)
        q = q.filter(VehicleSync.timestamp >= cutoff)
    q = _filter_by_vehicle(q, VehicleSync, vehicle_id)
    rows = q.all()
    if not rows:
        return None
    # this car's own baseline, looked up once (not once per sync row)
    baseline = get_soh_baseline(vehicle_id)

    series = {
        'timestamps': [r.timestamp.isoformat() for r in rows],
        'soc': [r.soc_percent for r in rows],
        'range_km': [r.estimated_range_km for r in rows],
        'odometer_km': [r.odometer_km for r in rows],
        'battery_12v': [plausible_percent(r.battery_12v_percent) for r in rows],
        'soh': [_scaled(r.battery_soh_percent, baseline) for r in rows],
        # Cumulative (monotonic) — real measured recup since tracking started
        'regen_kwh': [r.regen_cumulative_kwh for r in rows],
        # Raw rolling 3-month window value (kept for reference / tooltips)
        'regen_3mo': [r.total_regenerated_kwh for r in rows],
        'consumption_30d': [r.consumption_30d_kwh_per_100km for r in rows],
        'lat': [r.location_lat for r in rows],
        'lon': [r.location_lon for r in rows],
    }

    last = rows[-1]
    summary = {
        'count': len(rows),
        'first_seen': rows[0].timestamp.isoformat(),
        'last_seen': last.timestamp.isoformat(),
        'last': {
            'soc': last.soc_percent,
            'range_km': last.estimated_range_km,
            'odometer_km': last.odometer_km,
            'battery_12v': plausible_percent(last.battery_12v_percent),
            'soh': _scaled(last.battery_soh_percent, baseline),
            'regen_kwh': last.regen_cumulative_kwh,
            'regen_3mo': last.total_regenerated_kwh,
            'consumption_30d': last.consumption_30d_kwh_per_100km,
            'lat': last.location_lat,
            'lon': last.location_lon,
        },
    }

    # Compute deltas from first → last where meaningful
    def _first_non_null(values):
        for v in values:
            if v is not None:
                return v
        return None

    def _last_non_null(values):
        for v in reversed(values):
            if v is not None:
                return v
        return None

    odo_first = _first_non_null(series['odometer_km'])
    odo_last = _last_non_null(series['odometer_km'])
    summary['km_driven'] = (odo_last - odo_first) if (odo_first and odo_last) else 0

    soh_first = _first_non_null(series['soh'])
    soh_last = _last_non_null(series['soh'])
    summary['soh_delta'] = round(soh_last - soh_first, 2) if (soh_first is not None and soh_last is not None) else None

    regen_first = _first_non_null(series['regen_kwh'])
    regen_last = _last_non_null(series['regen_kwh'])
    summary['regen_delta'] = round(regen_last - regen_first, 1) if (regen_first is not None and regen_last is not None) else None

    return {'series': series, 'summary': summary}


def get_chart_data(vehicle_id=None):
    """Get data formatted for Chart.js."""
    monthly = get_monthly_stats(vehicle_id=vehicle_id)

    # Cumulative data
    cum_cost = 0
    cum_kwh = 0
    cumulative = []
    for m in monthly:
        cum_cost += m['cost']
        cum_kwh += m['kwh']
        cumulative.append({'label': m['label'], 'cost': round(cum_cost, 2), 'kwh': round(cum_kwh, 1)})

    # Cumulative CO2 and CO2 savings — Well-to-Wheel
    try:
        fossil_co2_g_per_km = float(AppConfig.get('fossil_co2_per_km', '164'))
    except (ValueError, TypeError):
        fossil_co2_g_per_km = 164.0
    fossil_co2_per_km = fossil_co2_g_per_km / 1000  # g → kg
    total_kwh_all = sum(m['kwh'] for m in monthly)
    odo_max = 0
    for c in Charge.query.all():
        if c.odometer and c.odometer > odo_max:
            odo_max = c.odometer
    # km per kWh ratio from odometer, or fallback
    km_per_kwh = odo_max / total_kwh_all if odo_max > 0 and total_kwh_all > 0 else 5.0

    cum_co2 = 0
    cum_savings = 0
    cumulative_co2 = []
    cumulative_co2_savings = []
    for m in monthly:
        cum_co2 += m['co2']
        est_km = m['kwh'] * km_per_kwh
        fossil_co2 = est_km * fossil_co2_per_km
        cum_savings += (fossil_co2 - m['co2'])
        cumulative_co2.append(round(cum_co2, 2))
        cumulative_co2_savings.append(round(cum_savings, 2))

    # Battery production CO2 for break-even line
    try:
        battery_kwh = float(AppConfig.get('battery_kwh', '64'))
    except (ValueError, TypeError):
        battery_kwh = 64.0
    try:
        co2_per_kwh = float(AppConfig.get('battery_co2_per_kwh', '100'))
    except (ValueError, TypeError):
        co2_per_kwh = 100.0
    battery_production_co2 = round(battery_kwh * co2_per_kwh, 0)

    return {
        'monthly_labels': [m['label'] for m in monthly],
        'monthly_cost': [m['cost'] for m in monthly],
        'monthly_kwh': [m['kwh'] for m in monthly],
        'monthly_co2': [m['co2'] for m in monthly],
        'monthly_count': [m['count'] for m in monthly],
        'monthly_cost_per_kwh': [m['cost_per_kwh'] for m in monthly],
        'cumulative_labels': [c['label'] for c in cumulative],
        'cumulative_cost': [c['cost'] for c in cumulative],
        'cumulative_kwh': [c['kwh'] for c in cumulative],
        'cumulative_co2': cumulative_co2,
        'cumulative_co2_savings': cumulative_co2_savings,
        'battery_production_co2': battery_production_co2,
    }
