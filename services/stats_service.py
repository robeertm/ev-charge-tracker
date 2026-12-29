"""Statistics and aggregation service."""
import bisect
from datetime import date, datetime, timedelta
from sqlalchemy import func, extract, case, and_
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
    """The car the flat legacy settings (AppConfig) describe.

    v3.0.224: that is the PRIMARY car (first non-archived), the one
    ``app.mirror_primary_vehicle_to_legacy_config`` copies into AppConfig —
    not the lowest id. With an archived first car the lowest id answered,
    so the retired car read the new car's mirrored settings and the new car
    fell to the defaults."""
    from services.vehicle_figures import primary_vehicle_id
    return vehicle_id is not None and primary_vehicle_id() == vehicle_id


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


def _charge_groups(vehicle_id):
    """The cars a figure covers: the one asked for, or — fleet view — every
    car that has charges (rows from before vehicles existed form their own
    group, ``None``)."""
    if isinstance(vehicle_id, int):
        return [vehicle_id]
    from services.drive_cost import car_ids
    return car_ids()


def _driven_cost(vid, b):
    """What the charge log alone cannot say, from the books of the battery
    (``services.drive_cost``), in place: charges without a confirmed price
    count with their estimate instead of as free, and a car whose log has
    holes (``ok`` False) gets its consumption there, marked ``estimated``."""
    from services.drive_cost import add_up, ledger
    from services.vehicle_figures import MIN_BASIS_KM, PLAUSIBLE_KWH_PER_100KM
    w = add_up(ledger(vid), date.min, date.today())
    if w['km'] < MIN_BASIS_KM or w['km_plug'] <= 0:
        return
    if not b['ok']:
        lo, hi = PLAUSIBLE_KWH_PER_100KM
        if not lo <= w['km_plug'] / w['km'] * 100 <= hi:
            return
        b.update(ok=True, estimated=True, km=w['km'], kwh=w['km_plug'],
                 km_per_kwh=w['km'] / w['km_plug'])
    elif w['cost_est'] <= 0.01 * w['cost']:
        return
    # the price of the energy used, for the energy this basis counts: cost per
    # 100 km stays consumption x price wherever it is shown
    b['cost'] = w['km_cost'] / w['km_plug'] * b['kwh']
    b['co2'] = w['km_co2'] / w['km_plug'] * b['kwh']


def tracked_basis(vehicle_id=None) -> dict:
    """Kilometres driven while tracked and the energy, cost and CO2 that
    belong to them (``services.vehicle_figures.km_basis``), per car and —
    for the fleet view — summed over the cars whose own ratio is plausible.
    ``ok`` is True when at least one car contributes."""
    from services.vehicle_figures import km_basis
    tot = {'km': 0.0, 'kwh': 0.0, 'cost': 0.0, 'co2': 0.0, 'ok': False, 'estimated': False,
           'odometer': 0.0, 'per_vehicle': {}}
    for vid in _charge_groups(vehicle_id):
        bat = _vehicle_field(vid, 'battery_kwh', 'battery_kwh', 0.0) if vid is not None else 0.0
        b = km_basis(vid, battery_kwh=bat or None)
        _driven_cost(vid, b)
        tot['per_vehicle'][vid] = b
        tot['odometer'] += b['odometer'] or 0
        if b['ok']:
            tot['ok'] = True
            tot['estimated'] = tot['estimated'] or bool(b.get('estimated'))
            for k in ('km', 'kwh', 'cost', 'co2'):
                tot[k] += b[k]
    return tot


def _km_per_kwh_of(vid, b):
    """km per charged kWh of one car: its own tracked ratio when plausible,
    else the documented default (``vehicle_figures.KM_PER_KWH_DEFAULT``)."""
    from services.vehicle_figures import KM_PER_KWH_DEFAULT
    if b and b.get('ok') and b.get('km_per_kwh'):
        return b['km_per_kwh']
    return KM_PER_KWH_DEFAULT


def _fossil_g_of(vid):
    from services.vehicle_figures import fossil_g_per_km, vehicle_row, FOSSIL_DEFAULT_G_PER_KM
    if vid is None:
        return _appconfig_value('fossil_co2_per_km', FOSSIL_DEFAULT_G_PER_KM)
    return fossil_g_per_km(vehicle_row(vid))


def _fossil_equivalent(vehicle_id, basis, charges):
    """(kg CO2 a fuel car would have emitted, km) for the kilometres the
    given charges paid for — each car with its own km/kWh and its own
    fuel-car reference."""
    kg = km = 0.0
    by_vid = {}
    for c in charges:
        by_vid.setdefault(c.vehicle_id, 0.0)
        by_vid[c.vehicle_id] += c.kwh_loaded or 0
    for vid, kwh in by_vid.items():
        b = basis['per_vehicle'].get(vid)
        k = kwh * _km_per_kwh_of(vid, b)
        if b and b.get('odometer'):
            k = min(k, float(b['odometer']))    # never more than the car has driven
        km += k
        kg += k * _fossil_g_of(vid) / 1000.0
    return kg, km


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
    q = db.session.query(VehicleSync.regen_cumulative_kwh, VehicleSync.odometer_km).filter(
        VehicleSync.timestamp >= cutoff,
        VehicleSync.regen_cumulative_kwh.isnot(None),
        VehicleSync.odometer_km.isnot(None),
    )
    q = _filter_by_vehicle(q, VehicleSync, vehicle_id)
    # Only both ends count; the rows between them (with their raw vendor
    # payload) used to be loaded as well on every page.
    first = q.order_by(VehicleSync.timestamp.asc(), VehicleSync.id.asc()).first()
    last = q.order_by(VehicleSync.timestamp.desc(), VehicleSync.id.desc()).first()
    if first is None:
        return None
    regen_delta = last.regen_cumulative_kwh - first.regen_cumulative_kwh
    km_delta = last.odometer_km - first.odometer_km
    if km_delta <= 10 or regen_delta <= 0:
        return None
    return round(regen_delta / km_delta, 4)


def get_recup_rate_kwh_per_km(vehicle_id=None):
    """Return the recuperation rate in kWh/km as ``(rate, source)``.

    Order, always for the car in question:
      1. ``measured`` — the vendor's cumulative regen counter over the last
         90 days of this car's syncs,
      2. the car's own rate (``report`` when carried over from the vendor's
         daily energy report, else ``configured``), or the report rate,
      3. ``default`` — the documented default.

    v3.0.224: without a ``vehicle_id`` the dashboard got a rate measured
    over ALL cars (an archived car's 90-day counter answered for the new
    one), and a car without a rate borrowed the first car's. Fleet view
    (None) now means the primary car's rate — one number cannot describe
    several cars.
    """
    from services.vehicle_figures import primary_vehicle_id, static_recup_rate
    if not isinstance(vehicle_id, int):
        vehicle_id = primary_vehicle_id()
    if vehicle_id is not None:
        measured = _measured_regen_rate_kwh_per_km(vehicle_id=vehicle_id)
        if measured is not None and measured > 0:
            return measured, 'measured'
        return static_recup_rate(vehicle_id)
    # legacy install without any vehicle row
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


def regen_parts(vid, basis_b) -> dict:
    """The recuperation of ONE car, one rule for every place that shows it
    (dashboard tile, "recuperation by period" card, report PDF).

    With a vendor counter: what the car recuperated on the kilometres tracked
    before the counter's first reading (km x its static rate) PLUS the
    counter's own lifetime value. Without a counter: every tracked km x its
    rate. ``known`` is False when neither is possible.
    """
    from services.vehicle_figures import static_recup_rate as _static
    if vid is None:
        srate = _appconfig_value('recuperation_kwh_per_km', 0.086)
    else:
        srate = _static(vid)[0]
    out = {'historical': 0.0, 'historical_km': 0.0, 'measured': 0.0,
           'estimated': 0.0, 'counter': False, 'known': False, 'rate': srate}
    q = _rdb_session().query(VehicleSync.regen_cumulative_kwh).filter(
        VehicleSync.regen_cumulative_kwh.isnot(None))
    q = q.filter(VehicleSync.vehicle_id.is_(None) if vid is None
                 else VehicleSync.vehicle_id == vid)
    cums = [r[0] for r in q.order_by(VehicleSync.timestamp.asc()).all()]
    if cums:
        out['counter'] = out['known'] = True
        out['measured'] = round(cums[-1] - cums[0], 2)
        first_sync = (VehicleSync.query
                      .filter(VehicleSync.vehicle_id == vid,
                              VehicleSync.regen_cumulative_kwh.isnot(None),
                              VehicleSync.odometer_km.isnot(None))
                      .order_by(VehicleSync.timestamp.asc()).first()) if vid is not None else None
        pre_km = 0.0
        if basis_b and basis_b.get('ok') and first_sync is not None and basis_b.get('start_odo') is not None:
            pre_km = max(float(first_sync.odometer_km) - basis_b['start_odo'], 0.0)
        out['historical_km'] = pre_km
        out['historical'] = pre_km * srate
    elif basis_b and basis_b.get('ok'):
        out['known'] = True
        out['estimated'] = basis_b['km'] * srate
    return out


def regen_total(vehicle_id=None):
    """Recuperated since tracking began (``regen_parts`` over the cars covered),
    None when it cannot be known."""
    total, known = 0.0, False
    try:
        basis = tracked_basis(vehicle_id)
        for vid in _charge_groups(vehicle_id):
            p = regen_parts(vid, basis['per_vehicle'].get(vid))
            known = known or p['known']
            total += p['historical'] + p['measured'] + p['estimated']
    except Exception:                                   # pragma: no cover
        return None
    return round(total, 2) if known else None


def _rdb_session():
    from models.database import db as _d
    return _d.session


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

    # v3.0.300: ONE total for the card, the dashboard tile and the report — the
    # same ``regen_parts`` the tile uses (pre-counter estimate + counter, or
    # tracked km x rate). A period can never exceed it: the buckets come from
    # the trip log (km x rate where a trip carries no measurement), the total
    # from the counter, and the two disagreed ("year 934, total 722").
    total = regen_total(vehicle_id)
    if total is not None:
        lifetime = total

    # Estimated km via recup rate — so "X kWh ≈ Y km range-equivalent"
    rate, _ = get_recup_rate_kwh_per_km(vehicle_id=vehicle_id)

    def _capped(start):
        v = _bucket(start)
        return round(min(v, total), 2) if total is not None else v

    stats = {
        'today': _capped(today_start),
        'this_week': _capped(week_start),
        'this_month': _capped(month_start),
        'last_30d': _capped(d30_start),
        'last_90d': _capped(d90_start),
        'this_year': _capped(year_start),
        'lifetime': lifetime,
        'lifetime_estimated': not rows,
        'first_sync': first_sync_iso,
        'sync_count': sync_count,
        'rate_kwh_per_km': rate,
    }
    # The kilometres this energy was good for: at the consumption the car would
    # have without it, the same figure as the "km by recuperation" tile.
    try:
        basis = tracked_basis(vehicle_id)
        gross = (basis['kwh'] + stats['lifetime']) / basis['km'] if basis['ok'] else 0.17
    except Exception:
        gross = 0.17
    stats['lifetime_km_equiv'] = int(round(stats['lifetime'] / gross)) if gross > 0 else 0
    return stats


def _fee_window(vehicle_id):
    """(first day of the month of the first charge, today) of the view — the
    span base fees count over (v3.0.234); (None, None) without charges."""
    from services import operator_fees as _fees
    first = _fees.first_charge_day(vehicle_id)
    return (first.replace(day=1), date.today()) if first else (None, None)


def get_summary_stats(vehicle_id=None):
    """Get overall summary statistics.

    ``vehicle_id`` (v2.29) restricts the aggregation to a single
    vehicle; pass None for fleet-wide totals.
    """
    charges = _filter_by_vehicle(Charge.query, Charge, vehicle_id).all()
    # A car that only reports kilometres and a state of charge has figures too
    # (estimated ones); nothing at all has none.
    from services import drive_cost as _dc
    driven = _dc.window(date.min, date.today(), vehicle_id)
    if not charges and driven['km'] < 1:
        return {}

    total_kwh = sum(c.kwh_loaded or 0 for c in charges)
    # A charge priced in another currency (a tariff abroad) is never converted:
    # its cost is kept apart (``cost_other_currencies``) and named on the
    # dashboard instead of being added to the sum in the app's currency.
    from services import tariff_pricing as _pricing
    home = [c for c in charges if _pricing.in_home_currency(c)]
    other_cost = {k: v for k, v in _pricing.cost_by_currency(
        [c for c in charges if not _pricing.in_home_currency(c)]).items()
        if k != _pricing._store.default_currency() and v}
    from services.price_estimate import estimated_sum as _estimated_sum
    charges_cost = sum(c.total_cost or 0 for c in home)
    # v3.0.234: the monthly base fees of the providers (periods, one rule in
    # services.operator_fees) belong to what the charging cost.
    from services import operator_fees as _fees
    _f0, _f1 = _fee_window(vehicle_id)
    total_fees = _fees.total(_f0, _f1, vehicle_id) if _f0 else 0.0
    total_cost = charges_cost + total_fees
    # v3.0.232: total_cost is what the charges really cost (net of discounts);
    # the discounts taken off are reported next to it.
    total_discount = sum(c.discount_eur or 0 for c in charges)
    total_co2 = sum(c.co2_kg or 0 for c in charges)
    ac_count = sum(1 for c in charges if c.charge_type == 'AC')
    dc_count = sum(1 for c in charges if c.charge_type == 'DC')
    # A charge nobody priced is not a free one: only the kWh a price is known
    # for divide the money.
    from services.price_estimate import priced_kwh as _priced_kwh
    priced_kwh = _priced_kwh(c for c in home if c.total_cost is not None)
    avg_eur = total_cost / priced_kwh if priced_kwh > 0 else 0
    # v3.0.306: the same price without the base fees (the fee shown apart).
    avg_eur_ex_fees = charges_cost / priced_kwh if priced_kwh > 0 else 0

    # v3.0: THG-Quote rows are vehicle-scoped. Single-vehicle view
    # only counts that vehicle's payouts; fleet view sums everything.
    _thg_q = ThgQuota.query
    if vehicle_id is not None:
        _thg_q = _thg_q.filter(ThgQuota.vehicle_id == vehicle_id)
    total_thg = sum(t.amount_eur for t in _thg_q.all())
    net_cost = total_cost - total_thg

    # v3.0.224 — kilometres, per car:
    #   ``total_km``  the odometer (what the "Odometer" tile shows; fleet:
    #                 the cars' odometers added up),
    #   ``km_basis``  what the car drove WHILE TRACKED, from its first
    #                 odometer reading on. Every ratio (consumption, cost per
    #                 100 km, recuperation, fuel-car comparison) divides by
    #                 this, together with the energy, cost and CO2 of the
    #                 same days (minus what is still stored in the battery).
    # Before, the absolute odometer was the divisor: a car tracked from
    # 56 000 km showed 2.8 kWh/100 km, and in a fleet view the highest
    # odometer of ANY car (an archived one) counted.
    basis = tracked_basis(vehicle_id)
    odo_values = [c.odometer for c in charges if c.odometer]
    total_km = basis['odometer'] if basis['odometer'] else (max(odo_values) if odo_values else 0)
    total_km = int(round(total_km))
    km_basis = basis['km'] if basis['ok'] else 0.0
    basis_kwh = basis['kwh'] if basis['ok'] else 0.0
    basis_cost = basis['cost'] if basis['ok'] else 0.0
    basis_co2 = basis['co2'] if basis['ok'] else 0.0

    # Config values — the car's own, never another car's.
    battery_kwh = _vehicle_field(vehicle_id, 'battery_kwh', 'battery_kwh', 64.0)

    # Recuperation, per car (rate from the car's own counter, energy report
    # or setting — see get_recup_rate_kwh_per_km):
    #   with a vendor counter: km tracked before the first counter reading
    #   × the car's static rate, plus the counter's lifetime value;
    #   without one: all tracked km × the car's rate.
    regen_stats = get_regen_stats(vehicle_id=vehicle_id)
    historical_km = 0
    historical_regen = 0.0
    measured_regen = 0.0
    estimated_regen = 0.0     # cars without a counter: tracked km × rate
    static_recup_rate = None
    for vid, b in basis['per_vehicle'].items():
        from services.vehicle_figures import static_recup_rate as _static
        srate = _static(vid)[0] if vid is not None else _appconfig_value('recuperation_kwh_per_km', 0.086)
        if static_recup_rate is None:
            static_recup_rate = srate
        _p = regen_parts(vid, b)        # the one rule (also the period card's total)
        historical_km += _p['historical_km']
        historical_regen += _p['historical']
        measured_regen += _p['measured']
        estimated_regen += _p['estimated']
    if static_recup_rate is None:
        static_recup_rate = _vehicle_field(vehicle_id, 'recuperation_kwh_per_km',
                                           'recuperation_kwh_per_km', 0.086)
    total_recuperation = round(historical_regen + measured_regen + estimated_regen, 1)

    # Rate shown on the dashboard: the car's current efficiency.
    recup_kwh_per_km, recup_rate_source = get_recup_rate_kwh_per_km(vehicle_id=vehicle_id)
    # Verbrauch mit Rekup. = was aus dem Netz geladen wurde pro 100km
    consumption_with_recup = round(basis_kwh / (km_basis / 100), 3) if km_basis > 0 else 0
    # Verbrauch ohne Rekup. = tatsächlicher Gesamtverbrauch des Autos pro 100km
    consumption_without_recup = round((basis_kwh + total_recuperation) / (km_basis / 100), 3) if km_basis > 0 else 0
    # km extra durch Rekuperation
    recup_extra_km = round(total_recuperation / (consumption_without_recup / 100), 0) if consumption_without_recup > 0 else 0
    if regen_stats and recup_extra_km:
        regen_stats['lifetime_km_equiv'] = int(recup_extra_km)      # one figure on the page, to the kilometre
    # Ladezyklen: energy that reached the battery (charging losses left
    # out) per battery capacity — a full cycle is one battery's worth.
    into_battery = sum(max((c.kwh_loaded or 0) - (c.loss_kwh or 0), 0) for c in charges)
    charge_cycles = int(round(into_battery / battery_kwh)) if battery_kwh > 0 else 0
    recup_cycles = int(round(total_recuperation / battery_kwh)) if battery_kwh > 0 else 0
    # CO2 comparison — Well-to-Wheel, per car: the fuel car drives the km
    # the recorded charges paid for (charged kWh × the car's own km/kWh,
    # default 5 km/kWh when its ratio cannot be formed).
    fossil_co2_kg, km_powered = _fossil_equivalent(vehicle_id, basis, charges)
    # Kosten pro 100km — ALL recorded charges over the km they paid for
    # (same km as the fuel-car comparison), so the whole cost history
    # counts, not only the months that happen to have odometer readings.
    if basis['ok'] and driven['plug'] > 0 and driven['cost_est'] > 0.01 * driven['cost']:
        # Charges nobody priced are not free: what the energy used cost.
        eur = (driven['cost'] + total_fees) / driven['plug'] * consumption_with_recup
        cost_per_100km = round(eur, 2)
        net_cost_per_100km = round(eur * (1 - total_thg / (driven['cost'] + total_fees)), 2)
    elif basis['ok'] and km_powered > 0:
        cost_per_100km = round(total_cost / km_powered * 100, 2)
        net_cost_per_100km = round((total_cost - total_thg) / km_powered * 100, 2)
    else:
        cost_per_100km = net_cost_per_100km = 0

    drive = _dc.figures(driven, total_fees)         # used, not charged
    if not charges:
        # the saving of a car without a logged charge: its kilometres in a fuel car
        fossil_co2_kg = sum(_fossil_g_of(vid) / 1000.0 * sum(x.km for x in _dc.ledger(vid).days.values())
                            for vid in _charge_groups(vehicle_id))
        saving_pct = round((1 - drive['co2_kg'] / fossil_co2_kg) * 100, 1) if fossil_co2_kg > 0 else 0
    else:
        saving_pct = (round((1 - total_co2 / fossil_co2_kg) * 100, 1)
                      if fossil_co2_kg > 0 and total_co2 > 0 else 0)
    return {
        'drive': drive,
        'total_charges': len(charges),
        'total_kwh': round(total_kwh, 1),
        'total_cost': round(total_cost, 2),
        'total_fees': round(total_fees, 2),
        'charges_cost': round(charges_cost, 2),
        'estimated_cost': _estimated_sum(home),      # the part nobody confirmed
        'cost_other_currencies': other_cost,
        'total_discount': round(total_discount, 2),
        'gross_cost': round(total_cost + total_discount, 2),
        'total_thg_eur': round(total_thg, 2),
        'net_cost': round(net_cost, 2),
        'total_co2_kg': round(total_co2, 2),
        'fossil_co2_kg': round(fossil_co2_kg, 2),
        'co2_savings_pct': saving_pct,
        'priced_kwh': round(priced_kwh, 1),
        'avg_eur_per_kwh': round(avg_eur, 2),
        'avg_eur_per_kwh_ex_fees': round(avg_eur_ex_fees, 2),
        'ac_count': ac_count,
        'dc_count': dc_count,
        'first_charge': min(c.date for c in charges) if charges else None,
        'last_charge': max(c.date for c in charges) if charges else None,
        'total_km': total_km,
        'km_basis': round(km_basis, 1),
        'km_basis_ok': bool(basis['ok']),
        'km_basis_estimated': basis['estimated'],     # charges missing: ≈
        'km_basis_from': min((b['start'] for b in basis['per_vehicle'].values()
                              if b['ok'] and b['start']), default=None),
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


def _month_span(y, m):
    return date(y, m, 1), (date(y, 12, 31) if m == 12 else date(y, m + 1, 1) - timedelta(days=1))


def _used_per_period(vehicle_id, known=(), yearly=False):
    """({(year, month) or year: window}, the periods with driving in them)."""
    from services import drive_cost as _dc
    today = date.today()
    keys, first = set(known), _dc.first_day(vehicle_id)
    if first:
        y, m = first.year, first.month
        while (y, m) <= (today.year, today.month):
            keys.add(y if yearly else (y, m))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    keys = sorted(keys)
    spans = [(date(k, 1, 1), date(k, 12, 31)) if yearly else _month_span(*k) for k in keys]
    used = dict(zip(keys, _dc.windows(spans, vehicle_id, today)))
    return used, [k for k in keys if used[k]['km'] >= 1]


def _home_priced():
    """SQL: the charge has a price, in the app's currency (another currency is
    never added to the sums, ``tariff_pricing.in_home_currency``)."""
    from services import tariff_pricing as _pricing
    code = func.upper(func.trim(func.coalesce(Charge.currency, '')))
    return and_(Charge.total_cost.isnot(None),
                code.in_(['', _pricing._store.default_currency()]))


def get_monthly_stats(vehicle_id=None):
    """Get monthly aggregated statistics."""
    q = db.session.query(
        extract('year', Charge.date).label('year'),
        extract('month', Charge.date).label('month'),
        func.sum(Charge.kwh_loaded).label('kwh'),
        # like price_estimate.priced_kwh: an estimate without kWh in its entry
        # names the energy it was worked out with
        func.sum(case((_home_priced(), func.coalesce(
            Charge.kwh_loaded, func.json_extract(Charge.price_basis_json, '$.kwh'), 0)), else_=0)).label('priced_kwh'),
        func.sum(case((_home_priced(), Charge.total_cost), else_=0)).label('cost'),
        func.max(case((and_(_home_priced(), Charge.cost_estimated.is_(True)), 1), else_=0)).label('estimated'),
        func.sum(Charge.co2_kg).label('co2'),
        func.count(Charge.id).label('count'),
        func.avg(case((Charge.loss_estimated_clause(), None), else_=Charge.loss_pct)).label('avg_loss_pct'),
        func.sum(case((and_(Charge.loss_estimated_clause(), Charge.loss_pct.isnot(None)), 1), else_=0)).label('loss_est_n'),
        func.sum(case((and_(Charge.loss_pct.isnot(None), func.not_(Charge.loss_estimated_clause())), 1), else_=0)).label('loss_meas_n'),
        func.min(Charge.odometer).label('odo_min'),
        func.max(Charge.odometer).label('odo_max'),
    )
    q = _filter_by_vehicle(q, Charge, vehicle_id)
    # v3.0.224: grouped per car as well — km of a month is each car's own
    # odometer span; in the fleet view one car's odometer minus another's
    # made a month of 93 000 km.
    q = q.add_columns(Charge.vehicle_id.label('vid'))
    results = q.group_by(
        extract('year', Charge.date),
        extract('month', Charge.date),
        Charge.vehicle_id,
    ).order_by(
        extract('year', Charge.date),
        extract('month', Charge.date)
    ).all()

    merged = {}
    for r in results:
        key = (int(r.year), int(r.month))
        m = merged.setdefault(key, {'kwh': 0.0, 'cost': 0.0, 'co2': 0.0, 'count': 0,
                                    'km': 0, 'loss_sum': 0.0, 'loss_n': 0, 'fees': 0.0})
        m['kwh'] += r.kwh or 0
        m['priced_kwh'] = m.get('priced_kwh', 0.0) + (r.priced_kwh or 0)
        m['cost'] += r.cost or 0
        m['estimated'] = m.get('estimated', False) or bool(r.estimated)
        m['co2'] += r.co2 or 0
        m['count'] += r.count
        if r.odo_min and r.odo_max and r.odo_max > r.odo_min:
            m['km'] += r.odo_max - r.odo_min
        m['loss_est_n'] = m.get('loss_est_n', 0) + (r.loss_est_n or 0)
        if r.avg_loss_pct is not None:
            n = r.loss_meas_n or 0
            m['loss_sum'] += r.avg_loss_pct * n
            m['loss_n'] += n

    # v3.0.234: base fees of the providers, month by month (a month with only
    # a fee and no charge is a month too).
    from services import operator_fees as _fees
    _f0, _f1 = _fee_window(vehicle_id)
    for key, eur in (_fees.by_month(_f0, _f1, vehicle_id).items() if _f0 else []):
        m = merged.setdefault(key, {'kwh': 0.0, 'cost': 0.0, 'co2': 0.0, 'count': 0,
                                    'km': 0, 'loss_sum': 0.0, 'loss_n': 0, 'fees': 0.0})
        m['fees'] += eur
        m['cost'] += eur

    # What driving took and cost that month, charged or not. A month of driving
    # without a charge is a month too.
    from services import drive_cost as _dc
    used, keys = _used_per_period(vehicle_id, merged)
    for key in keys:
        merged.setdefault(key, {'kwh': 0.0, 'cost': 0.0, 'co2': 0.0, 'count': 0,
                                'km': 0, 'loss_sum': 0.0, 'loss_n': 0, 'fees': 0.0})

    months = []
    for (year, month) in sorted(merged):
        m = merged[(year, month)]
        drv = _dc.figures(used[(year, month)], m['fees'])
        months.append({
            'drive': drv,
            'drive_km': round(used[(year, month)]['km'], 1),
            'year': year,
            'month': month,
            'label': f"{month:02d}/{year}",
            'kwh': round(m['kwh'], 1),
            'cost': round(m['cost'], 2),
            'estimated': m.get('estimated', False),     # a price in it nobody confirmed: ≈
            'fees': round(m['fees'], 2),
            'co2': round(m['co2'], 2),
            'count': m['count'],
            'km': m['km'],
            'avg_loss_pct': round(m['loss_sum'] / m['loss_n'], 1) if m['loss_n'] else 0,
            'loss_measured_n': m['loss_n'],
            'loss_estimated_n': m.get('loss_est_n', 0),
            'priced_kwh': round(m.get('priced_kwh', 0.0), 1),
            'cost_per_kwh': (round(m['cost'] / m['priced_kwh'], 2)
                             if m['cost'] and m.get('priced_kwh', 0) > 0 else 0),
        })
    return months


def get_yearly_stats(vehicle_id=None):
    """Get yearly aggregated statistics."""
    q = db.session.query(
        extract('year', Charge.date).label('year'),
        func.sum(Charge.kwh_loaded).label('kwh'),
        func.sum(case((_home_priced(), Charge.total_cost), else_=0)).label('cost'),
        func.max(case((and_(_home_priced(), Charge.cost_estimated.is_(True)), 1), else_=0)).label('estimated'),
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

    # v3.0.234: base fees per year (a year with only fees is a year too).
    from services import operator_fees as _fees
    _f0, _f1 = _fee_window(vehicle_id)
    fee_year = {}
    for (y, _m), eur in (_fees.by_month(_f0, _f1, vehicle_id).items() if _f0 else []):
        fee_year[y] = round(fee_year.get(y, 0.0) + eur, 2)
    by_year = {int(r.year): r for r in results}
    from services import drive_cost as _dc
    used, driven = _used_per_period(vehicle_id, set(by_year) | set(fee_year), yearly=True)
    out = []
    for y in sorted(set(by_year) | set(fee_year) | set(driven)):
        r = by_year.get(y)
        cost = (r.cost or 0) if r else 0
        fees = fee_year.get(y, 0.0)
        out.append({
            'year': y,
            'drive': _dc.figures(used[y], fees),
            'drive_km': round(used[y]['km'], 1),
            'kwh': round((r.kwh or 0) if r else 0, 1),
            'cost': round(cost + fees, 2),
            'estimated': bool(r and r.estimated),
            'fees': round(fees, 2),
            'co2': round((r.co2 or 0) if r else 0, 2),
            'count': r.count if r else 0,
            'thg': round(thg_map.get(y, 0), 2),
            'net_cost': round(cost + fees - thg_map.get(y, 0), 2),
        })
    return out


def get_ac_dc_stats(vehicle_id=None):
    """Get AC vs DC comparison stats."""
    from services import tariff_pricing as _pricing
    from services.price_estimate import priced_kwh as _priced_kwh
    stats = {}
    for ct in ['AC', 'DC', 'PV']:
        q = Charge.query.filter_by(charge_type=ct)
        q = _filter_by_vehicle(q, Charge, vehicle_id)
        charges = q.all()
        if charges:
            total_kwh = sum(c.kwh_loaded or 0 for c in charges)
            priced = [c for c in charges if c.total_cost is not None and _pricing.in_home_currency(c)]
            total_cost = sum(c.total_cost for c in priced)
            priced_kwh = _priced_kwh(priced)
            # Losses of charges to 100 % on an LFP pack are rough estimates
            # (balancing): they stay out of the average and are counted apart.
            _meas = [c for c in charges if c.loss_pct and not c.loss_estimated]
            _est_n = sum(1 for c in charges if c.loss_pct and c.loss_estimated)
            stats[ct] = {
                'count': len(charges),
                'total_kwh': round(total_kwh, 1),
                'total_cost': round(total_cost, 2),
                'estimated': any(c.cost_estimated for c in priced),
                # None: no price known, which is not a price of zero
                'avg_eur_per_kwh': round(total_cost / priced_kwh, 2) if priced_kwh > 0 else None,
                'avg_kwh_per_charge': round(total_kwh / len(charges), 1),
                'avg_loss_pct': round(sum(c.loss_pct for c in _meas) / max(len(_meas), 1), 1),
                'loss_measured_n': len(_meas),
                'loss_estimated_n': _est_n,
            }
    return stats


def get_vehicle_history(days=None, vehicle_id=None):
    """Return time series of tracked vehicle metrics from VehicleSync rows.

    days: optional, limit to last N days. None = all history.
    vehicle_id: v2.29 filter — None for fleet-wide (mixes brands), int
                for one specific car.
    """
    # the plotted columns only: the raw vendor payload is the bulk of a row
    q = db.session.query(
        VehicleSync.timestamp, VehicleSync.soc_percent, VehicleSync.estimated_range_km,
        VehicleSync.odometer_km, VehicleSync.battery_12v_percent,
        VehicleSync.battery_soh_percent, VehicleSync.regen_cumulative_kwh,
        VehicleSync.total_regenerated_kwh, VehicleSync.consumption_30d_kwh_per_100km,
        VehicleSync.location_lat, VehicleSync.location_lon,
    ).order_by(VehicleSync.timestamp.asc())
    if days:
        # v3.0.280: "the last 30 days" of an archived car are the last 30
        # days it was on the road, not the 30 days since — those are empty
        # by definition and hid its whole history card.
        anchor = datetime.now()
        if isinstance(vehicle_id, int):
            from services.vehicle_archive import is_archived
            if is_archived(vehicle_id):
                newest = (db.session.query(db.func.max(VehicleSync.timestamp))
                          .filter(VehicleSync.vehicle_id == vehicle_id).scalar())
                if newest is not None:
                    anchor = newest
        cutoff = anchor - timedelta(days=days)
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


def _co2_reference(vehicle_id, basis) -> dict:
    """What the saving is measured against, for the footer of the chart:
    one car → its fuel-car reference (name, g/km, own or default) and its
    km per kWh; several cars → ``fleet`` (each against its own)."""
    from services.vehicle_figures import fossil_reference, vehicle_row
    vids = [v for v in _charge_groups(vehicle_id) if v is not None]
    if len(vids) == 1:
        ref = dict(fossil_reference(vehicle_row(vids[0])))
        b = basis['per_vehicle'].get(vids[0])
        ref['km_per_kwh'] = round(_km_per_kwh_of(vids[0], b), 2)
        ref['km_per_kwh_own'] = bool(b and b.get('ok') and b.get('km_per_kwh'))
        return ref
    if not vids:
        g = _fossil_g_of(None)
        return {'g': g, 'name': None, 'source': 'vehicle' if g != 164.0 else 'default',
                'km_per_kwh': round(_km_per_kwh_of(None, basis['per_vehicle'].get(None)), 2),
                'km_per_kwh_own': False}
    return {'g': None, 'name': None, 'source': 'fleet', 'km_per_kwh': None,
            'km_per_kwh_own': False}


# A gap this long between two charge days ends the "early island"; an
# island of at most ISLAND_MAX_DAYS charge days is left off the axis.
ISLAND_GAP_DAYS = 180
ISLAND_MAX_DAYS = 2


def _leading_island_end(days):
    """First charge day after the gap that follows one or two stray early
    charge days (``days`` ascending, distinct), else None."""
    if len(days) <= ISLAND_MAX_DAYS:
        return None
    for i in range(1, ISLAND_MAX_DAYS + 1):
        if (days[i] - days[i - 1]).days > ISLAND_GAP_DAYS:
            return days[i]
    return None


def _co2_progress(vehicle_id, basis, today=None) -> dict:
    """Cumulative CO2 saving against a fuel car in finer steps than the
    month grid: one point per week while the history is at most a year old
    (a new car shows its line growing), per month beyond that. Every charge
    adds what its kilometres would have emitted in a fuel car minus the
    CO2 of its electricity — the same sum as the monthly figure, so the
    last point is the total. The series runs to today: a week without a
    charge is a flat step, not a missing point."""
    today = today or date.today()
    q = db.session.query(Charge.date, Charge.vehicle_id, Charge.kwh_loaded, Charge.co2_kg)
    q = _filter_by_vehicle(q, Charge, vehicle_id)
    # (day, kg a fuel car would have emitted minus the CO2 of the electricity)
    found = [r for r in q.all() if r[0] is not None]
    # per car once, not per charge: kg of the fuel car for a charged kWh
    per_kwh = {vid: _km_per_kwh_of(vid, basis['per_vehicle'].get(vid)) * _fossil_g_of(vid) / 1000.0
               for vid in {r[1] for r in found}}
    rows = [(d, (kwh or 0) * per_kwh[vid] - (co2 or 0)) for d, vid, kwh, co2 in found]
    if not rows:                                # nobody logged a charge: what was driven
        from services.drive_cost import ledger
        rows = [(d, x.km * g / 1000.0 - x.co2)
                for vid, g in ((v, _fossil_g_of(v)) for v in _charge_groups(vehicle_id))
                for d, x in ledger(vid, today).days.items() if x.km or x.co2]
    if not rows:
        return {'step': 'week', 'labels': [], 'starts': [], 'ends': [], 'values': []}
    first = min(r[0] for r in rows)
    last = max(max(r[0] for r in rows), today)
    # A stray old charge (a test or delivery charge long before the real
    # use) would stretch the axis over years of empty points. The axis
    # starts at the first charge after such a gap; the early charge still
    # counts in the running sum, so the last point stays the total.
    cut = _leading_island_end(sorted({r[0] for r in rows}))
    if cut is not None:
        first = cut
    weekly = (last - first).days <= 366

    def bucket(d):
        return d - timedelta(days=d.weekday()) if weekly else d.replace(day=1)

    def following(d):
        if weekly:
            return d + timedelta(days=7)
        return date(d.year + (d.month == 12), d.month % 12 + 1, 1)

    per_bucket = {}
    for d, saved in rows:
        key = bucket(d) if d >= first else bucket(first)
        per_bucket[key] = per_bucket.get(key, 0.0) + saved
    labels, starts, ends, values, cum = [], [], [], [], 0.0
    b, end = bucket(first), bucket(last)
    while b <= end:
        cum += per_bucket.get(b, 0.0)
        # A point stands for the end of its period (the last one for today),
        # so the line reaches the day of the latest charge instead of
        # stopping at the Monday that opened the week.
        period_end = min(following(b) - timedelta(days=1), last)
        starts.append(b.isoformat())
        ends.append(period_end.isoformat())
        labels.append(period_end.isoformat() if weekly else b.isoformat())
        values.append(round(cum, 2))
        b = following(b)
    return {'step': 'week' if weekly else 'month', 'labels': labels,
            'starts': starts, 'ends': ends, 'values': values}


def get_overview_tiles(vehicle_id=None, today=None):
    """The four tiles at the top of the dashboard (v3.0.283): the last
    charge, and this calendar month's kWh, cost and price per kWh next to
    the month before. Read-only, from the same monthly figures as the charts
    (base fees included in the cost, like the monthly cost chart)."""
    today = today or date.today()
    prev_y, prev_m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    by_key = {(m['year'], m['month']): m for m in get_monthly_stats(vehicle_id=vehicle_id)}

    def _month(y, m):
        r = by_key.get((y, m))
        if not r:
            return {'kwh': 0.0, 'cost': 0.0, 'count': 0, 'price': None, 'drive': None, 'km': 0.0,
                    'estimated': False}
        price = round(r['cost'] / r['priced_kwh'], 3) if r['priced_kwh'] > 0 and r['cost'] else None
        return {'kwh': r['kwh'], 'cost': r['cost'], 'count': r['count'], 'price': price,
                'drive': r['drive'], 'km': r['drive_km'], 'estimated': r['estimated']}

    q = _filter_by_vehicle(Charge.query, Charge, vehicle_id)
    last = q.order_by(Charge.date.desc(), Charge.charge_hour.desc().nullslast(), Charge.id.desc()).first()
    last_d = None
    if last is not None:
        last_d = {'date': last.date, 'kwh': last.kwh_loaded, 'cost': last.total_cost,
                  'estimated': bool(last.cost_estimated),
                  'type': last.charge_type, 'id': last.id}
    return {'last': last_d, 'month': _month(today.year, today.month),
            'prev': _month(prev_y, prev_m), 'today': today}


def get_chart_data(vehicle_id=None):
    """Get data formatted for Chart.js."""
    monthly = get_monthly_stats(vehicle_id=vehicle_id)
    # A car nobody logged a charge for: the charts show what it used.
    only_driven = bool(monthly) and not any(m['count'] for m in monthly)
    if only_driven:
        monthly = [dict(m, cost=m['drive']['total_eur'], kwh=m['drive']['kwh'],
                        co2=m['drive']['co2_kg']) for m in monthly]

    # Cumulative data
    cum_cost = 0
    cum_kwh = 0
    cumulative = []
    for m in monthly:
        cum_cost += m['cost']
        cum_kwh += m['kwh']
        cumulative.append({'label': m['label'], 'cost': round(cum_cost, 2), 'kwh': round(cum_kwh, 1)})

    # Cumulative CO2 and CO2 savings vs. a fuel car — v3.0.224, per car:
    # each month, the km the month's charges paid for (charged kWh × the
    # car's OWN tracked km/kWh) × the car's fuel-car reference, minus the
    # CO2 of that electricity. Before, one odometer (the highest of ANY
    # car, an archived one included) was divided by this car's kWh: 580 km
    # of a new car became 15 t "saved".
    basis = tracked_basis(vehicle_id)
    per_month = {}
    pq = db.session.query(
        extract('year', Charge.date).label('year'),
        extract('month', Charge.date).label('month'),
        Charge.vehicle_id.label('vid'),
        func.sum(Charge.kwh_loaded).label('kwh'),
        func.sum(Charge.co2_kg).label('co2'),
    )
    pq = _filter_by_vehicle(pq, Charge, vehicle_id)
    for r in pq.group_by(extract('year', Charge.date), extract('month', Charge.date),
                         Charge.vehicle_id).all():
        key = (int(r.year), int(r.month))
        km = (r.kwh or 0) * _km_per_kwh_of(r.vid, basis['per_vehicle'].get(r.vid))
        fossil = km * _fossil_g_of(r.vid) / 1000.0
        per_month[key] = per_month.get(key, 0.0) + fossil - (r.co2 or 0)

    cum_co2 = 0
    cum_savings = 0
    cumulative_co2 = []
    cumulative_co2_savings = []
    for m in monthly:
        cum_co2 += m['co2']
        cum_savings += per_month.get((m['year'], m['month']), 0.0)
        cumulative_co2.append(round(cum_co2, 2))
        cumulative_co2_savings.append(round(cum_savings, 2))

    # Battery production CO2 for the break-even line: the car's own pack
    # (gross size when known) × its own kg/kWh, else the default of its
    # cell chemistry (vehicle_figures.BATTERY_CO2_DEFAULTS). Fleet: the
    # packs of the cars on screen added up.
    from services.vehicle_figures import battery_production, vehicle_row
    packs = [battery_production(vehicle_row(vid)) for vid in _charge_groups(vehicle_id)
             if vid is not None]
    packs = [p for p in packs if p]
    if packs:
        battery_production_co2 = round(sum(p['kg'] for p in packs), 0)
        battery_info = packs[0] if len(packs) == 1 else {
            'kg': battery_production_co2, 'per_kwh': None, 'source': 'fleet',
            'kwh': sum(p['kwh'] for p in packs), 'range': None}
    else:
        try:
            _bk = float(AppConfig.get('battery_kwh', '') or 0)
        except (ValueError, TypeError):
            _bk = 0.0
        battery_production_co2 = round(_bk * _appconfig_value('battery_co2_per_kwh', 85.0), 0)
        battery_info = {'kg': battery_production_co2,
                        'per_kwh': _appconfig_value('battery_co2_per_kwh', 85.0),
                        'source': 'vehicle', 'kwh': _bk, 'range': None}

    # Break-even, honestly: what is left to make up, and — at the car's
    # average saving per km so far — roughly how many km that takes.
    # One source for the curve and the text: the saved CO2 of the sentence
    # under the chart IS the last point of the curve.
    progress = _co2_progress(vehicle_id, basis)
    saved = (progress['values'][-1] if progress['values']
             else (cumulative_co2_savings[-1] if cumulative_co2_savings else 0.0))
    remaining = max(battery_production_co2 - saved, 0.0)
    _fossil_kg, km_powered = _fossil_equivalent(vehicle_id, basis,
                                                _filter_by_vehicle(Charge.query, Charge, vehicle_id).all())
    if only_driven:
        km_powered = sum(m['drive_km'] for m in monthly)
    per_km = (saved / km_powered) if km_powered > 0 else 0.0
    breakeven = {
        'battery_kg': battery_production_co2,
        'saved_kg': round(saved, 0),
        'remaining_kg': round(remaining, 0),
        'reached': battery_production_co2 > 0 and saved >= battery_production_co2,
        'saving_per_km_g': round(per_km * 1000, 0),
        'remaining_km': int(round(remaining / per_km, -2)) if per_km > 0 and remaining > 0 else None,
        'battery': battery_info,
        # Share of the battery production already made up (1 decimal); the
        # chart draws the target line only when it is within reach of the
        # saving, else a 6 000 kg line flattens a 100 kg curve to nothing.
        'progress_pct': (round(saved / battery_production_co2 * 100, 1)
                         if battery_production_co2 > 0 else None),
    }
    top = max(progress['values'] or [0.0])
    breakeven['target_in_range'] = bool(
        battery_production_co2 > 0 and top > 0 and battery_production_co2 <= 4 * top)

    return {
        'only_driven': only_driven,
        'monthly_labels': [m['label'] for m in monthly],
        'monthly_cost': [m['cost'] for m in monthly],
        'monthly_fees': [m['fees'] for m in monthly],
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
        'co2_breakeven': breakeven,
        'co2_progress': progress,
        'co2_reference': _co2_reference(vehicle_id, basis),
    }
