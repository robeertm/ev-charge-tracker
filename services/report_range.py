"""Range-bounded aggregations for the interactive /report page.

Distinct from services/report_service.py (the PDF generator) — this
module computes JSON-serialisable stats for a user-picked window
(today, week, month, quarter, half-year, year, custom) and feeds the
Chart.js plots on /report. The PDF generator still exists for the
"Export PDF" button and uses these same aggregations so the two
outputs stay in sync.
"""
from __future__ import annotations

import logging
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Optional

from services.i18n import format_date, format_month
from models.database import db, Charge, VehicleTrip, ParkingEvent, AppConfig


logger = logging.getLogger(__name__)


def _grade_label(grade, fuel):
    """"Super E5" of the price, or the fuel's name when no grade is known."""
    try:
        from services.fuel_price.section import grade_label
        return grade_label(grade, fuel or 'petrol')
    except Exception:  # noqa: BLE001
        return ''


DAY_NAMES_DE = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So']
DAY_NAMES_EN = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
DAY_NAMES = {'de': DAY_NAMES_DE, 'en': DAY_NAMES_EN,
             'fr': ['lun', 'mar', 'mer', 'jeu', 'ven', 'sam', 'dim'],
             'es': ['lun', 'mar', 'mié', 'jue', 'vie', 'sáb', 'dom'],
             'it': ['lun', 'mar', 'mer', 'gio', 'ven', 'sab', 'dom'],
             'nl': ['ma', 'di', 'wo', 'do', 'vr', 'za', 'zo']}

# All human-visible strings this module returns get pulled from here so the
# /report page doesn't leak German text to English users (and vice versa).
# The backend stays translation-aware so we can include the labels directly
# in the JSON payload — the frontend doesn't need a second round-trip to
# resolve them.
_LABELS = {
    'de': {
        'week_preset':    'KW {w}/{y}',     # e.g. "KW 16/2026"
        'week_bucket':    'KW{w:02d}',      # e.g. "KW16" for bucket-label charts
        'all':            'Gesamtzeitraum',
        'month_names':    ['Januar', 'Februar', 'März', 'April', 'Mai', 'Juni',
                           'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember'],
    },
    'en': {
        'week_preset':    'Week {w}/{y}',
        'week_bucket':    'W{w:02d}',
        'all':            'All time',
        'month_names':    ['January', 'February', 'March', 'April', 'May', 'June',
                           'July', 'August', 'September', 'October', 'November', 'December'],
    },
    'fr': {
        'week_preset':    'Semaine {w}/{y}',
        'week_bucket':    'S{w:02d}',
        'all':            'Toute la période',
        'month_names':    ['janvier', 'février', 'mars', 'avril', 'mai', 'juin',
                           'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'],
    },
    'es': {
        'week_preset':    'Semana {w}/{y}',
        'week_bucket':    'S{w:02d}',
        'all':            'Todo el periodo',
        'month_names':    ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
                           'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'],
    },
    'it': {
        'week_preset':    'Settimana {w}/{y}',
        'week_bucket':    'S{w:02d}',
        'all':            'Tutto il periodo',
        'month_names':    ['gennaio', 'febbraio', 'marzo', 'aprile', 'maggio', 'giugno',
                           'luglio', 'agosto', 'settembre', 'ottobre', 'novembre', 'dicembre'],
    },
    'nl': {
        'week_preset':    'Week {w}/{y}',
        'week_bucket':    'W{w:02d}',
        'all':            'Hele periode',
        'month_names':    ['januari', 'februari', 'maart', 'april', 'mei', 'juni',
                           'juli', 'augustus', 'september', 'oktober', 'november', 'december'],
    },
}


def _pack(lang: str) -> dict:
    return _LABELS.get(lang, _LABELS['de'])


def _format_month_year(d: date, lang: str) -> str:
    """Locale-independent month-year label. `strftime('%B %Y')` would use
    the server's LC_TIME setting, which isn't always what the app language
    is configured to."""
    p = _pack(lang)
    return f'{p["month_names"][d.month - 1]} {d.year}'


def resolve_range(preset: str, start: Optional[str] = None,
                  end: Optional[str] = None,
                  lang: str = 'de',
                  vehicle_id: Optional[int] = None) -> tuple[date, date, str]:
    """Turn a preset name (or custom start/end strings) into a concrete
    [start_date, end_date] pair (inclusive) plus a human-readable label.

    Supported presets: day, week, month, quarter, half, year, all, custom.
    'quarter' = current calendar quarter; 'half' = current half-year.
    'all' = from the earliest charge/trip to today.
    Custom requires both start and end in YYYY-MM-DD form.
    """
    today = date.today()
    p = (preset or 'month').lower()
    pack = _pack(lang)

    if p == 'custom' and start and end:
        try:
            s = date.fromisoformat(start)
            e = date.fromisoformat(end)
            if s > e:
                s, e = e, s
            return s, e, f'{format_date(s, lang)} – {format_date(e, lang)}'
        except ValueError:
            pass  # fall through to month

    if p == 'day':
        return today, today, format_date(today, lang)
    if p == 'week':
        start_dt = today - timedelta(days=today.weekday())  # Monday
        end_dt = start_dt + timedelta(days=6)
        return start_dt, end_dt, pack['week_preset'].format(w=start_dt.isocalendar()[1], y=start_dt.isocalendar()[0])
    if p == 'month':
        s = today.replace(day=1)
        last_day = monthrange(today.year, today.month)[1]
        e = today.replace(day=last_day)
        return s, e, _format_month_year(s, lang)
    if p == 'quarter':
        q = (today.month - 1) // 3 + 1
        qs_month = (q - 1) * 3 + 1
        s = date(today.year, qs_month, 1)
        qe_month = qs_month + 2
        last_day = monthrange(today.year, qe_month)[1]
        e = date(today.year, qe_month, last_day)
        return s, e, f'Q{q} {today.year}'
    if p == 'half':
        h = 1 if today.month <= 6 else 2
        s = date(today.year, 1 if h == 1 else 7, 1)
        e = date(today.year, 6, 30) if h == 1 else date(today.year, 12, 31)
        return s, e, f'H{h} {today.year}'
    if p == 'year':
        s = date(today.year, 1, 1)
        e = date(today.year, 12, 31)
        return s, e, str(today.year)
    if p == 'all':
        # v3.0.224: "All" of the car on screen starts with ITS first entry —
        # not with an archived car's history years earlier.
        cq = Charge.query
        tq = VehicleTrip.query
        if vehicle_id is not None:
            cq = cq.filter(Charge.vehicle_id == vehicle_id)
            tq = tq.filter(VehicleTrip.vehicle_id == vehicle_id)
        earliest_charge = (cq.order_by(Charge.date.asc())
                           .with_entities(Charge.date).first())
        earliest_trip = (tq.order_by(VehicleTrip.trip_date.asc())
                         .with_entities(VehicleTrip.trip_date).first())
        candidates = [d[0] for d in (earliest_charge, earliest_trip) if d and d[0]]
        # and with what the car itself reported before anything was logged
        from services.drive_cost import first_day
        reported = first_day(vehicle_id)
        candidates += [reported] if reported else []
        return min(candidates or [today]), today, pack['all']

    # Default fallback: current month.
    s = today.replace(day=1)
    last_day = monthrange(today.year, today.month)[1]
    return s, today.replace(day=last_day), _format_month_year(s, lang)


def _bucket_interval(start: date, end: date) -> str:
    """Pick a sensible aggregation bucket size for the chart X-axis.
    Up to ~14 days: daily. Up to ~13 weeks: weekly. Longer: monthly."""
    days = (end - start).days + 1
    if days <= 14:
        return 'day'
    if days <= 95:
        return 'week'
    return 'month'


def _iter_buckets(start: date, end: date, size: str, lang: str = 'de'):
    """Yield (bucket_start, bucket_end, label) for each bucket in the
    range. Labels are written in the page language: days without the year,
    W-NN / KW-NN for weekly, month and year for monthly."""
    pack = _pack(lang)
    if size == 'day':
        d = start
        while d <= end:
            yield d, d, format_date(d, lang, short=True)
            d = d + timedelta(days=1)
    elif size == 'week':
        d = start - timedelta(days=start.weekday())  # snap to Monday
        while d <= end:
            we = d + timedelta(days=6)
            label_w = d.isocalendar()[1]
            yield max(d, start), min(we, end), pack['week_bucket'].format(w=label_w)
            d = d + timedelta(days=7)
    else:  # month
        d = start.replace(day=1)
        while d <= end:
            last = monthrange(d.year, d.month)[1]
            me = d.replace(day=last)
            yield max(d, start), min(me, end), format_month(d, lang)
            # advance to 1st of next month
            if d.month == 12:
                d = date(d.year + 1, 1, 1)
            else:
                d = date(d.year, d.month + 1, 1)


def _safe(v, default=0):
    return default if v is None else v


def _km_basis(charges, trips, start: date, end: date, vehicle_id: int | None):
    """Kilometres for the ratio figures (EUR/100 km, kWh/100 km, fuel-car
    comparison) — and the sub-window they are valid for.

    Cost and kilometres must come from the same days. Kilometre data
    (odometer on charges, odometer from vehicle syncs, GPS trips) usually
    starts later than the charging history, so the ratio is formed only
    over the days that have both: from the first kilometre reading in the
    window (or the last one before it, if the car was already tracked) to
    the last reading. Charges outside that span still count in the
    totals, not in the ratios.

    Returns ``(km, source, basis_from, basis_to)``; ``basis_to`` is the
    window's end (see below), ``km`` is 0 and ``source`` is ``'none'``
    when nothing usable exists.
    """
    readings = []  # (date, km)
    for c in charges:
        if c.odometer:
            readings.append((c.date, int(c.odometer)))
    try:
        from models.database import VehicleSync
        sq = VehicleSync.query.filter(VehicleSync.odometer_km.isnot(None),
                                      VehicleSync.odometer_km > 0,
                                      VehicleSync.timestamp >= datetime.combine(start, datetime.min.time()),
                                      VehicleSync.timestamp <= datetime.combine(end, datetime.max.time()))
        if vehicle_id is not None:
            sq = sq.filter(VehicleSync.vehicle_id == vehicle_id)
        for r in sq.order_by(VehicleSync.timestamp.asc()).all():
            readings.append((r.timestamp.date(), int(r.odometer_km)))
        # anchor: last reading before the window
        aq = VehicleSync.query.filter(VehicleSync.odometer_km.isnot(None), VehicleSync.odometer_km > 0,
                                      VehicleSync.timestamp < datetime.combine(start, datetime.min.time()))
        if vehicle_id is not None:
            aq = aq.filter(VehicleSync.vehicle_id == vehicle_id)
        anchor_sync = aq.order_by(VehicleSync.timestamp.desc()).first()
    except Exception:
        anchor_sync = None
    pq = Charge.query.filter(Charge.date < start, Charge.odometer.isnot(None), Charge.odometer > 0)
    if vehicle_id is not None:
        pq = pq.filter(Charge.vehicle_id == vehicle_id)
    anchor_charge = pq.order_by(Charge.date.desc(), Charge.id.desc()).first()
    anchors = []
    if anchor_charge is not None:
        anchors.append((anchor_charge.date, int(anchor_charge.odometer)))
    if anchor_sync is not None:
        anchors.append((anchor_sync.timestamp.date(), int(anchor_sync.odometer_km)))
    # The span always runs to the window's end: charging after the last
    # reading pays for driving that follows it, and the last reading is
    # rarely more than a day or two old. What matters is the START — the
    # days before any kilometre data exist must stay out of the ratio.
    if readings:
        readings.sort()
        last_d = max(d for d, _ in readings)
        last_km = max(km for d, km in readings if d == last_d)
        if anchors:
            basis_from, base_km = start, max(anchors)[1]
        else:
            basis_from, base_km = readings[0][0], min(km for _, km in readings)
        km = last_km - base_km
        if km > 0:
            return float(km), 'odometer', basis_from, end
    if trips:
        tk = sum(_safe(t.distance_km) for t in trips)
        if tk > 0:
            bq = VehicleTrip.query.filter(VehicleTrip.trip_date < start)
            if vehicle_id is not None:
                bq = bq.filter(VehicleTrip.vehicle_id == vehicle_id)
            basis_from = start if bq.first() is not None else trips[0].trip_date
            return float(tk), 'trips', basis_from, end
    return 0.0, 'none', start, end


def _fleet_km_basis(charges, trips, start: date, end: date, vehicle_id: int | None):
    """``_km_basis`` per car, added up — and the charges the ratios use.

    v3.0.229: in the fleet view (``vehicle_id`` None) the readings of ALL cars
    went into one span: the highest odometer of one car minus the lowest of
    another (two cars of 1 350 and 1 400 km tracked became 1 400 km, and
    consumption 20.9 where the dashboard says 10.6). Every car forms its own
    span and its own ratio charges; the kilometres add up — the same rule as
    ``stats_service.tracked_basis``. One car (or a car picked) is unchanged.

    Returns ``(km, source, basis_from, basis_to, ratio_charges)``.
    """
    ids = {c.vehicle_id for c in charges} | {t.vehicle_id for t in trips}
    if vehicle_id is not None or len(ids) < 2:
        km, source, km_from, km_to = _km_basis(charges, trips, start, end, vehicle_id)
        return km, source, km_from, km_to, ([c for c in charges if km_from <= c.date <= km_to]
                                           if km > 0 else [])
    total, sources, froms, tos, ratio = 0.0, [], [], [], []
    for vid in sorted(ids, key=lambda v: (v is None, v or 0)):
        ch = [c for c in charges if c.vehicle_id == vid]
        tr = [t for t in trips if t.vehicle_id == vid]
        km, source, km_from, km_to = _km_basis(ch, tr, start, end, vid)
        if km <= 0:
            continue
        total += km
        sources.append(source)
        froms.append(km_from)
        tos.append(km_to)
        ratio += [c for c in ch if km_from <= c.date <= km_to]
    if total <= 0:
        return 0.0, 'none', start, end, []
    source = sources[0] if len(set(sources)) == 1 else 'odometer'
    return total, source, min(froms), max(tos), ratio


def _whole_history(start, end, vehicle_id, today):
    """``stats_service.tracked_basis`` when the window covers every kilometre
    that was tracked (what the dashboard's ratios are formed over), else None."""
    if end < today:
        return None
    from services.stats_service import tracked_basis
    basis = tracked_basis(vehicle_id)
    starts = [b['start'] for b in basis['per_vehicle'].values() if b['ok'] and b['start']]
    return basis if basis['ok'] and starts and start <= min(starts) else None


def _trip_list(feed, log_rows):
    """The trips of the window, each once. A car's own trip feed is the better
    record of a day it covers; the driving log fills the days it does not (the
    feed ended, began later, or never existed). Before, one trip in the feed
    was enough to leave out every day only the log knew."""
    out, covered = [], set()
    for t in feed:
        covered.add((t.vehicle_id, t.trip_date))
        out.append({'date': t.trip_date, 'km': _safe(t.distance_km),
                    'drive_min': t.drive_minutes, 'max_speed': t.max_speed_kmh})
    for tr, ts, _i in log_rows:
        if (tr.get('vehicle_id'), ts.date()) not in covered:
            out.append({'date': ts.date(), 'km': _safe(tr.get('km')),
                        'drive_min': tr.get('drive_min'), 'max_speed': tr.get('max_speed_kmh')})
    out.sort(key=lambda r: r['date'])
    return out


def build_report(start: date, end: date, lang: str = 'de',
                 vehicle_id: int | None = None,
                 with_fuel_section: bool = False) -> dict:
    """The heavy lifter — queries Charge + VehicleTrip + ParkingEvent for
    the window and shapes them into the JSON structure the /report page
    consumes. All numbers are rounded server-side so the frontend can
    render without worrying about precision.

    ``lang`` controls the bucket labels (KW vs W), day-of-week short
    names, and month-year preset label. The route layer should pull it
    from ``AppConfig['app_language']``.

    ``vehicle_id`` (v2.29) restricts every aggregation to one car;
    None means fleet-wide. ``with_fuel_section`` adds ``fuel_compare``
    (services.fuel_price.section) for the report page and the PDF.
    """
    cq = Charge.query.filter(Charge.date >= start, Charge.date <= end)
    if vehicle_id is not None:
        cq = cq.filter(Charge.vehicle_id == vehicle_id)
    charges = cq.order_by(Charge.date.asc()).all()

    tq = VehicleTrip.query.filter(VehicleTrip.trip_date >= start,
                                   VehicleTrip.trip_date <= end)
    if vehicle_id is not None:
        tq = tq.filter(VehicleTrip.vehicle_id == vehicle_id)
    trips = tq.order_by(VehicleTrip.start_time.asc()).all()

    bucket_size = _bucket_interval(start, end)
    buckets = list(_iter_buckets(start, end, bucket_size, lang))
    bucket_labels = [b[2] for b in buckets]

    # ── Buckets: kWh, cost, CO2, km, loss, extras ─────────────────
    buck_kwh = [0.0] * len(buckets)
    buck_cost = [0.0] * len(buckets)
    buck_co2 = [0.0] * len(buckets)
    buck_km = [0.0] * len(buckets)
    buck_trips = [0] * len(buckets)
    buck_charges = [0] * len(buckets)
    # v2.28.60: per-bucket loss + Zusatzkosten so the report can show
    # them as their own plots. ``buck_loss`` totals the explicit
    # ``Charge.loss_kwh`` column; ``buck_extras`` is start_fee + blocking
    # _fee from v2.28.59. Both are 0 by default — empty buckets render
    # an empty-state message on the frontend now.
    buck_loss = [0.0] * len(buckets)
    buck_extras_start = [0.0] * len(buckets)
    buck_extras_block = [0.0] * len(buckets)

    def _bucket_index(target: date) -> int:
        for i, (bs, be, _) in enumerate(buckets):
            if bs <= target <= be:
                return i
        return -1

    # v3.0.234: base fees of the providers (services.operator_fees, the one
    # rule), split into the same buckets as the charges.
    from services import operator_fees as _fees
    fee_in_bucket = _fees.in_buckets([(b[0], b[1]) for b in buckets], start, end, vehicle_id)
    buck_fees = list(fee_in_bucket)
    for i, f in enumerate(fee_in_bucket):
        buck_cost[i] += f
    total_fees = _fees.total(start, end, vehicle_id)
    fee_by_op = _fees.by_operator(start, end, vehicle_id)

    # What driving took and cost, charged or not (services.drive_cost): one
    # window for the whole range, one per bar of the charts.
    from services import drive_cost as _dc
    today = date.today()
    used, *buck_used = _dc.windows([(start, end)] + [(b[0], b[1]) for b in buckets],
                                   vehicle_id, today)
    drive = _dc.figures(used, total_fees)
    buck_fig = [_dc.figures(w, f) for w, f in zip(buck_used, buck_fees)]

    # another currency is never added up, a missing price never counts as zero
    from services.tariff_pricing import in_home_currency

    def _home_cost(c):
        return _safe(c.total_cost) if in_home_currency(c) else 0

    for c in charges:
        i = _bucket_index(c.date)
        if i < 0:
            continue
        buck_kwh[i] += _safe(c.kwh_loaded)
        buck_cost[i] += _home_cost(c)
        buck_co2[i] += _safe(c.co2_kg)
        buck_charges[i] += 1
        buck_loss[i] += _safe(c.loss_kwh)
        buck_extras_start[i] += _safe(getattr(c, 'start_fee_eur', None))
        buck_extras_block[i] += _safe(getattr(c, 'blocking_fee_eur', None))

    # ── Totals ──────────────────────────────────────────────────────
    total_kwh = sum(_safe(c.kwh_loaded) for c in charges)
    from services.price_estimate import estimated_sum as _estimated_sum, priced_kwh as _priced_kwh
    home = [c for c in charges if c.total_cost is not None and in_home_currency(c)]
    charges_cost = sum(_safe(c.total_cost) for c in home)
    priced_kwh = _priced_kwh(home)
    total_cost = charges_cost + total_fees
    total_discount = sum(_safe(c.discount_eur) for c in charges)
    total_co2_kg = sum(_safe(c.co2_kg) for c in charges)
    # v3.0.133: the money and efficiency figures (EUR/100 km, kWh/100 km,
    # ICE comparison) divide the window's charging cost by the window's
    # kilometres. Those kilometres used to be the sum of GPS trips — but
    # trips only exist from the day the vehicle connector started logging,
    # while charges reach back to the first entry. Over "all time" that
    # divided years of cost by weeks of driving (75 EUR/100 km on a real
    # installation). The odometer on the charges spans the same time as
    # the charges themselves, so the dashboard's basis is used here too:
    # highest reading inside the window minus the last reading before it
    # (or the first inside it). Trip km remain for the trip plots and are
    # the fallback when no odometer was ever recorded.
    total_km, km_source, km_from, km_to, ratio_charges = _fleet_km_basis(
        charges, trips, start, end, vehicle_id)
    # What those kilometres took: the energy used, not the energy charged. A
    # day without a charge has its consumption and its cost as well, and a full
    # battery at the end of the window is not driven yet.
    ratio_km, ratio_kwh = used['km'], used['km_plug']
    ratio_cost, ratio_co2_kg = used['km_cost'], used['km_co2']
    if used['km_from'] and used['km_from'] > km_from:
        km_from = used['km_from']
    if ratio_km <= 0:
        ratio_kwh = ratio_cost = ratio_co2_kg = 0.0
    else:
        # day by day from the same readings, so the bars add up to the figure
        # (a reading before the window is not mistaken for its first day)
        km_source = 'spread' if total_km <= 0 else km_source
        total_km = ratio_km
    # per 100 km: over a few kilometres the road alone (drive_cost.SHORT_KM)
    road = _dc.road_only(used)
    per100_kwh = ratio_kwh - (used['km_park_plug'] if road else 0.0)
    per100_cost = ratio_cost - (used['km_park_cost'] if road else 0.0)
    whole = _whole_history(start, end, vehicle_id, today) if ratio_km > 0 else None
    if whole:                       # the dashboard's figure to the digit
        total_km = ratio_km = whole['km']
        ratio_kwh, ratio_cost, ratio_co2_kg = whole['kwh'], whole['cost'], whole['co2']
        per100_kwh, per100_cost = ratio_kwh, ratio_cost
    _span_fees = _fees.total(km_from, km_to, vehicle_id)
    ratio_cost += _span_fees
    per100_cost += _span_fees
    avg_eur_per_100km = per100_cost / ratio_km * 100 if ratio_km > 0 else 0
    # everything ever logged: the dashboard's cost per 100 km, which counts the
    # charges from before the first odometer reading as well
    lifetime = False
    first_known = _dc.first_day(vehicle_id)
    if whole and first_known and start <= first_known:
        from services.stats_service import get_summary_stats
        own = get_summary_stats(vehicle_id=vehicle_id).get('cost_per_100km') or 0
        if own > 0:
            avg_eur_per_100km, lifetime = own, True
    total_loss = sum(_safe(c.loss_kwh) for c in charges)
    # The average leaves out estimated losses (LFP to 100 %: balancing).
    _loss_meas = [c for c in charges if c.loss_kwh is not None and not c.loss_estimated]
    loss_est_n = sum(1 for c in charges if c.loss_kwh is not None and c.loss_estimated)
    _meas_kwh = sum(_safe(c.kwh_loaded) for c in _loss_meas)
    _meas_loss = sum(_safe(c.loss_kwh) for c in _loss_meas)
    total_extras_start = sum(_safe(getattr(c, 'start_fee_eur', None)) for c in charges)
    total_extras_block = sum(_safe(getattr(c, 'blocking_fee_eur', None)) for c in charges)
    # the base fees of the providers belong to the extras tile too: its sub-line
    # names them, so the figure above must contain them
    total_extras = total_extras_start + total_extras_block + total_fees
    count_charges = len(charges)

    # ICE comparison: user-configurable fossil CO2/km (default 164 g)
    # v2.29: per-vehicle fossil reference when scoped, else AppConfig.
    fossil_co2_per_km = 164.0
    _vrow = None
    try:
        from models.database import db as _db, Vehicle as _V
        _vrow = None
        # v3.0.224: the car's own reference (vehicle_figures.fossil_g_per_km:
        # its setting, the flat setting only for the primary car, else 164);
        # fleet view: the primary car's.
        from services.vehicle_figures import fossil_g_per_km, primary_vehicle_id
        if vehicle_id is not None:
            _vrow = _db.session.get(_V, vehicle_id)
        if _vrow is None:
            _pid = primary_vehicle_id()
            _vrow = _db.session.get(_V, _pid) if _pid is not None else None
        if _vrow is not None:
            fossil_co2_per_km = fossil_g_per_km(_vrow)
        elif AppConfig.get('fossil_co2_per_km'):
            fossil_co2_per_km = float(AppConfig.get('fossil_co2_per_km', '164'))
    except (ValueError, TypeError, Exception):
        pass
    # ICE fuel cost: the comparison car's litres per 100 km (WLTP CO2 / fuel
    # factor, or typed) x the fuel price (setting; old flat cost as fallback).
    ice_model = {'cost_per_100km': 11.55, 'l_per_100km': 7.0, 'price': 1.65,
                 'fuel': 'petrol', 'source': 'default'}
    try:
        from services.vehicle_figures import ice_cost_model
        ice_model = ice_cost_model(_vrow)
    except Exception:  # noqa: BLE001
        pass
    # v3.0.3xx (plan S5): the fuel price is the kWh-weighted price stored per
    # charge (services/fuel_price, charge_fuel_ref) of the charges IN THE
    # BASIS WINDOW - the same charges the kilometres belong to. A charge
    # without a price counts with the fixed value, and the report says how
    # many did.
    fuel_cmp = None
    try:
        from services.fuel_price import compare as _fcmp
        fuel_cmp = _fcmp.weighted(ratio_charges, ice_model)
        ice_cost_per_100km = fuel_cmp['cost_per_100km']
    except Exception:  # noqa: BLE001 - never lose the report over the comparison
        ice_cost_per_100km = ice_model['cost_per_100km']
    if fuel_cmp is None:
        fuel_cmp = {'price_avg': ice_model['price'], 'levels': {'fixed': len(ratio_charges)},
                    'sources': [], 'n': len(ratio_charges), 'fixed_n': len(ratio_charges),
                    'missing_n': len(ratio_charges)}

    # only over kilometres whose energy is known: comparing the fuel for 90 km
    # with electricity for nothing is not a saving
    ice_co2_kg = ratio_km * fossil_co2_per_km / 1000
    co2_saved_kg = max(ice_co2_kg - ratio_co2_kg, 0)
    ice_cost = ratio_km * ice_cost_per_100km / 100
    # the one verdict every view reads: saved, or below zero when the electric
    # car was dearer (from the rounded figures, so it matches what is printed)
    cost_saved_eur = round(ice_cost, 2) - round(ratio_cost, 2) if ratio_km > 0 else 0.0

    avg_efficiency = (per100_kwh / ratio_km * 100) if ratio_km > 0 else 0
    if whole and drive['at'] == 'plug':
        drive['per100'] = round(avg_efficiency, 1)

    section = None
    if with_fuel_section and ratio_km > 0:
        try:
            from services.fuel_price import section as _fsec
            last = min(end, today)
            parts = list(_iter_buckets(start, last, _fsec.granularity(start, last), lang)) \
                if start <= last else []
            spans = [(b[0], b[1]) for b in parts]
            section = _fsec.build(
                parts, _dc.windows(spans, vehicle_id, today),
                _fees.in_buckets(spans, km_from, km_to, vehicle_id),
                ratio_charges, ice_model, fuel_cmp)
            section['by'] = _fsec.granularity(start, last)
        except Exception:  # noqa: BLE001 - never lose the report over the section
            logger.exception('fuel comparison section failed')
            section = None

    # ── Charge type split (AC/DC/PV) ───────────────────────────────
    type_totals = Counter()
    type_kwh = defaultdict(float)
    type_cost = defaultdict(float)
    for c in charges:
        k = (c.charge_type or 'AC').upper()
        type_totals[k] += 1
        type_kwh[k] += _safe(c.kwh_loaded)
        type_cost[k] += _home_cost(c)

    # ── Hour-of-day charge distribution ────────────────────────────
    hour_kwh = [0.0] * 24
    for c in charges:
        h = c.charge_hour
        if h is None or not (0 <= h < 24):
            continue
        hour_kwh[h] += _safe(c.kwh_loaded)

    # ── Regen by bucket — same trip-log values shown in the
    # Fahrtenbuch (measured + km × static-rate fallback). Aligned with
    # dashboard's "Rekuperation nach Zeitraum" so report stays
    # consistent. Trip log isn't filtered by the report range, so we
    # gate by trip start datetime fitting inside [start, end].
    buck_regen = [0.0] * len(buckets)
    try:
        from services.trips_service import get_trips
        all_trips = get_trips(vehicle_id=vehicle_id)
    except Exception:
        all_trips = []
    range_start_dt = datetime.combine(start, datetime.min.time())
    range_end_dt = datetime.combine(end, datetime.max.time())
    feed_in_range = []     # trip-log rows inside the window
    for tr in all_trips:
        from_obj = tr.get('from') or {}
        ts_s = from_obj.get('departed_at')
        if not ts_s:
            continue
        try:
            ts = datetime.fromisoformat(ts_s)
        except (TypeError, ValueError):
            continue
        if ts < range_start_dt or ts > range_end_dt:
            continue
        idx = _bucket_index(ts.date())
        if idx < 0:
            continue
        feed_in_range.append((tr, ts, idx))
        kwh = tr.get('regen_kwh') or 0
        if kwh > 0:
            buck_regen[idx] += kwh
    total_regen = sum(buck_regen)
    # One total for dashboard and report (stats_service.regen_total): the trips
    # carry estimates where the car did not measure, a period never exceeds
    # what the car recuperated altogether.
    from services.stats_service import regen_total
    ever = regen_total(vehicle_id) if total_regen > 0 else None
    if ever is not None and total_regen > ever:
        buck_regen = [v * ever / total_regen for v in buck_regen]
        total_regen = ever

    trip_list = _trip_list(trips, feed_in_range)
    count_trips = len(trip_list)
    trip_km = sum(t['km'] for t in trip_list)
    total_drive_min = sum(_safe(t['drive_min']) for t in trip_list)
    trip_rows = [(t['date'], t['km']) for t in trip_list]
    for d, _km in trip_rows:
        buck_trips[_bucket_index(d)] += 1
    # kilometres per day from the same books as the totals, so the bars add up
    days_km = {d: km for d, km in _dc.drive_days(vehicle_id, today).items()
               if start <= d <= end}
    if not days_km:
        for d, km in trip_rows:
            days_km[d] = days_km.get(d, 0.0) + km
    for d, km in days_km.items():
        buck_km[_bucket_index(d)] += km

    # ── Day-of-week pattern ────────────────────────────────────────
    day_names = DAY_NAMES.get(lang, DAY_NAMES_EN)
    dow_kwh = [0.0] * 7
    dow_trips = [0] * 7
    dow_km = [0.0] * 7
    for c in charges:
        dow_kwh[c.date.weekday()] += _safe(c.kwh_loaded)
    for d, _km in trip_rows:
        dow_trips[d.weekday()] += 1
    for d, km in days_km.items():
        dow_km[d.weekday()] += km

    # ── Trip length distribution ───────────────────────────────────
    # v3.0.155: the bounds are in the unit the owner reads — 5/20/50/100 mi
    # in miles, not 3.1/12.4/… (a bucket edge is a round number to a person)
    from services.units import dist as _dist, dist_label as _dist_label
    trip_buckets = [('< 5 ' + _dist_label(), 0), ('5–20', 0), ('20–50', 0), ('50–100', 0), ('100+', 0)]
    for _day, km in trip_rows:
        d = _dist(km)
        if d < 5:        trip_buckets[0] = (trip_buckets[0][0], trip_buckets[0][1] + 1)
        elif d < 20:     trip_buckets[1] = (trip_buckets[1][0], trip_buckets[1][1] + 1)
        elif d < 50:     trip_buckets[2] = (trip_buckets[2][0], trip_buckets[2][1] + 1)
        elif d < 100:    trip_buckets[3] = (trip_buckets[3][0], trip_buckets[3][1] + 1)
        else:            trip_buckets[4] = (trip_buckets[4][0], trip_buckets[4][1] + 1)

    # ── Top operators + stations ───────────────────────────────────
    op_kwh = defaultdict(float); op_cost = defaultdict(float); op_cnt = Counter()
    for c in charges:
        key = (c.operator or '').strip() or '—'
        op_kwh[key] += _safe(c.kwh_loaded)
        op_cost[key] += _home_cost(c)
        op_cnt[key] += 1
    for key, eur in fee_by_op.items():
        if key in op_kwh:
            op_cost[key] += eur
    top_operators = sorted(op_kwh.items(), key=lambda kv: kv[1], reverse=True)[:8]
    top_operators = [{'name': k, 'kwh': round(v, 1), 'cost': round(op_cost[k], 2),
                      'count': op_cnt[k]} for k, v in top_operators if v > 0]

    # ── Top charging locations (Charge.location_name within window) —
    # the user's "Top Ladeorte" plot wants to know where charges
    # happened, not where the car parked. ParkingEvent destinations
    # are kept around as a fallback when no charge has a location
    # name set.
    charge_loc_kwh = defaultdict(float)
    charge_loc_cnt = Counter()
    for c in charges:
        name = (c.location_name or '').strip()
        if not name:
            continue
        charge_loc_kwh[name] += _safe(c.kwh_loaded)
        charge_loc_cnt[name] += 1
    if charge_loc_cnt:
        top_locations = [
            {'name': k, 'count': charge_loc_cnt[k], 'kwh': round(charge_loc_kwh[k], 1)}
            for k, _ in charge_loc_cnt.most_common(8)
        ]
    else:
        # Fallback to parking destinations when no charge carries a
        # location_name — keeps the panel useful for users who haven't
        # filled the field yet.
        _pe_q = (ParkingEvent.query
                 .filter(ParkingEvent.arrived_at >= datetime.combine(start, datetime.min.time()),
                         ParkingEvent.arrived_at <= datetime.combine(end, datetime.max.time())))
        if vehicle_id is not None:
            _pe_q = _pe_q.filter(ParkingEvent.vehicle_id == vehicle_id)
        pe_rows = _pe_q.all()
        loc_cnt = Counter()
        for pe in pe_rows:
            if pe.favorite_name:
                loc_cnt[pe.favorite_name] += 1
            elif pe.label in ('home', 'work'):
                loc_cnt[pe.label.capitalize()] += 1
            elif pe.address:
                loc_cnt[pe.address[:40]] += 1
        top_locations = [{'name': k, 'count': v, 'kwh': 0.0}
                         for k, v in loc_cnt.most_common(8)]

    # ── Price development (per-charge avg EUR/kWh over time) ───────
    # v2.28.65: include zero-priced charges (PV self-consumption) so
    # the chart truthfully shows them as €0.00 dots alongside paid AC/DC
    # charges. Filtering them out made the plot look like the user was
    # paying full price across the board when in fact most charges are
    # free PV. The ``charge_type`` is included so the front-end can
    # color-code dots by AC / DC / PV.
    price_points = [{'x': c.date.isoformat(),
                     'y': round(c.eur_per_kwh, 4),
                     't': c.charge_type or 'AC'}
                    for c in charges
                    if c.eur_per_kwh is not None]

    # ── SoC usage depth per charge ─────────────────────────────────
    soc_points = [{'x': c.date.isoformat(),
                   'from': c.soc_from, 'to': c.soc_to}
                  for c in charges
                  if c.soc_from is not None and c.soc_to is not None]

    # ── Efficiency over time (energy used per 100 km, one point per bucket) ──
    efficiency_by_bucket = []
    for lbl, w in zip(bucket_labels, buck_used):
        kwh = w['km_plug'] if drive['at'] == 'plug' else w['km_kwh']
        if w['km'] >= 1 and kwh > 0:
            efficiency_by_bucket.append({'x': lbl, 'y': round(kwh / w['km'] * 100, 2)})

    # ── Biggest / fastest / longest (highlights for the window) ────
    def _longest_trip():
        with_km = [t for t in trip_list if t['km']]
        if not with_km:
            return None
        t = max(with_km, key=lambda x: x['km'])
        return {'date': t['date'].isoformat(), 'km': round(t['km'], 1),
                'drive_min': t['drive_min'], 'max_speed': t['max_speed']}
    def _biggest_charge():
        if not charges: return None
        c = max(charges, key=lambda x: _safe(x.kwh_loaded))
        if c.total_cost is not None and not in_home_currency(c):
            return {'date': c.date.isoformat(), 'kwh': round(_safe(c.kwh_loaded), 1),
                    'cost': None, 'type': c.charge_type}
        return {'date': c.date.isoformat(), 'kwh': round(_safe(c.kwh_loaded), 1),
                'cost': None if c.total_cost is None else round(c.total_cost, 2),
                'estimated': bool(c.cost_estimated), 'type': c.charge_type}
    def _cheapest_charge():
        priced = [c for c in charges if c.eur_per_kwh and c.eur_per_kwh > 0
                  and not c.cost_estimated and in_home_currency(c)]
        if not priced: return None
        c = min(priced, key=lambda x: x.eur_per_kwh)
        return {'date': c.date.isoformat(), 'eur_per_kwh': round(c.eur_per_kwh, 4),
                'kwh': round(_safe(c.kwh_loaded), 1)}

    out = {
        'range': {
            'start': start.isoformat(),
            'end': end.isoformat(),
            'bucket': bucket_size,
            'days': (end - start).days + 1,
        },
        'summary': {
            'total_kwh': round(total_kwh, 1),
            'total_cost': round(total_cost, 2),
            'total_fees_eur': round(total_fees, 2),
            'charges_cost_eur': round(charges_cost, 2),
            'estimated_cost_eur': _estimated_sum(home),   # the part nobody confirmed
            'total_discount_eur': round(total_discount, 2),
            'total_gross_eur': round(total_cost + total_discount, 2),
            'total_co2_kg': round(total_co2_kg, 1),
            'total_km': round(total_km, 1),
            'km_source': km_source,          # 'odometer' | 'trips' | 'none'
            'km_basis_from': km_from.isoformat(),   # the days the ratios are formed over
            'km_basis_to': km_to.isoformat(),
            'ratio_cost': round(ratio_cost, 2),     # what the energy used over that span cost
            'ratio_kwh': round(ratio_kwh, 1),       # that energy, at the plug
            'ratio_km': round(ratio_km, 1),
            'drive': drive,                         # used, cost, checks: drive_cost.figures
            'trip_km': round(trip_km, 1),    # GPS trips in the window (the plots' basis)
            'total_drive_min': total_drive_min,
            'total_loss_kwh': round(total_loss, 2),
            'avg_loss_pct': round(_meas_loss / _meas_kwh * 100, 2) if _meas_kwh > 0 else 0,
            'loss_measured_n': len(_loss_meas),
            'loss_estimated_n': loss_est_n,
            'total_extras_eur': round(total_extras, 2),
            'total_start_fee_eur': round(total_extras_start, 2),
            'total_blocking_fee_eur': round(total_extras_block, 2),
            'total_regen_kwh': round(total_regen, 2),
            'count_charges': count_charges,
            'count_trips': count_trips,
            'avg_efficiency_kwh_per_100km': round(avg_efficiency, 2),
            # only the kWh a price is known for: an unpriced charge is not a free one
            'avg_eur_per_kwh': round(total_cost / priced_kwh, 4) if priced_kwh > 0 else 0,
            'avg_eur_per_100km': round(avg_eur_per_100km, 2),
            'per_100km_lifetime': lifetime,     # over everything ever logged, as on the dashboard
            'road_only': road and not whole,    # per 100 km without the standing
            'ice_co2_kg': round(ice_co2_kg, 1),
            'co2_saved_kg': round(co2_saved_kg, 1),
            'ice_cost_eur': round(ice_cost, 2),
            'ice_l_per_100km': round(ice_model['l_per_100km'], 1),
            'ice_fuel_price': round(fuel_cmp['price_avg'], 3),
            'ice_cost_source': ice_model['source'],
            'fuel_price_avg': round(fuel_cmp['price_avg'], 3),
            'fuel_price_fixed': round(ice_model['price'], 3),
            'fuel_levels': {k: int((fuel_cmp.get('levels') or {}).get(k, 0)) for k in
                            ('station', 'area', 'region', 'country', 'world', 'estimate', 'fixed')},
            'fuel_sources': fuel_cmp.get('sources') or [],
            'fuel_charges_n': int(fuel_cmp.get('n') or 0),
            'fuel_fixed_n': int(fuel_cmp.get('fixed_n') or 0),
            'fuel_estimated_n': int(fuel_cmp.get('estimated_n') or 0),
            'fuel_grade': fuel_cmp.get('grade'),
            'fuel_grade_label': _grade_label(fuel_cmp.get('grade'), ice_model.get('fuel')),
            'cost_saved_eur': round(cost_saved_eur, 2),
        },
        'series': {
            'bucket_labels': bucket_labels,
            'bucket_starts': [b[0].isoformat() for b in buckets],
            # used, not charged: driving, standing, base fee stack to the cost
            'used_kwh': [f['kwh'] for f in buck_fig],
            'drive_eur': [f['drive_eur'] for f in buck_fig],
            'park_eur': [f['park_eur'] for f in buck_fig],
            'used_co2_kg': [round(w['co2'], 2) for w in buck_used],
            'kwh': [round(v, 2) for v in buck_kwh],
            'cost': [round(v, 2) for v in buck_cost],
            'fees': [round(v, 2) for v in buck_fees],
            'co2_kg': [round(v, 2) for v in buck_co2],
            'km': [round(v, 1) for v in buck_km],
            'trips_count': buck_trips,
            'charges_count': buck_charges,
            'loss_kwh': [round(v, 2) for v in buck_loss],
            'extras_start': [round(v, 2) for v in buck_extras_start],
            'extras_block': [round(v, 2) for v in buck_extras_block],
            'regen_kwh': [round(v, 2) for v in buck_regen],
        },
        'charge_type': {
            'labels': list(type_totals.keys()),
            'counts': list(type_totals.values()),
            'kwh': [round(type_kwh[k], 1) for k in type_totals.keys()],
            'cost': [round(type_cost[k], 2) for k in type_totals.keys()],
        },
        'hour_of_day': {
            'labels': [f'{h:02d}' for h in range(24)],
            'kwh': [round(v, 1) for v in hour_kwh],
        },
        'day_of_week': {
            'labels': day_names,
            'kwh': [round(v, 1) for v in dow_kwh],
            'trips': dow_trips,
            'km': [round(v, 1) for v in dow_km],
        },
        'trip_length_dist': {
            'labels': [b[0] for b in trip_buckets],
            'counts': [b[1] for b in trip_buckets],
        },
        'top_operators': top_operators,
        'top_locations': top_locations,
        'price_points': price_points,
        'soc_points': soc_points,
        'efficiency_by_bucket': efficiency_by_bucket,
        'highlights': {
            'longest_trip': _longest_trip(),
            'biggest_charge': _biggest_charge(),
            'cheapest_charge': _cheapest_charge(),
        },
    }
    if section is not None:
        out['fuel_compare'] = section
    return out
