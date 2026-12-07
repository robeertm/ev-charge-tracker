# -*- coding: utf-8 -*-
"""What a car's data source delivers — the dashboard picks its cards from it.

Two sources of truth, asked once here:

* **declared** — the hand-curated feature matrix of the brand connector
  (``feature_matrix.MATRIX``): what the vendor API *can* send.
* **observed** — what this installation actually stored for the car:
  sync rows with a 12 V reading, charges, trips, days of a vendor energy
  report, …

A card appears when its capability holds. No template asks for a brand by
name: a new brand or data source only has to declare its features (or
simply deliver data) and the dashboard arranges itself. That is the whole
point — the Kia tiles on a XPENG and the permanent "—" placeholders came
from a template that knew brands instead of capabilities.

Rules (``has``):

* data-only capabilities (``charging``, ``trips``, ``energy_daily``) hold
  when there is data, whatever the brand says;
* observable capabilities (SoC, range, odometer, 12 V, SoH, regen,
  30-day consumption, position) hold when the brand declares ``yes`` —
  a freshly connected car must show its tiles before the first sync — or
  when data was observed (data beats a ``no`` or ``partial`` in the matrix);
  a ``partial`` one also holds while the car has no sync row yet, after
  that only with data;
* declared-only capabilities (doors, climate, tyres, charge limits, ETA)
  hold when the brand declares ``yes`` or ``partial``; the dashboard
  hides a tile that still has no value after the live call.
"""
from __future__ import annotations

from datetime import datetime, timedelta

#: feature-matrix key -> capabilities it stands for
_MATRIX_TO_CAPS = {
    'soc_range_odo': ('live_soc', 'range', 'odometer'),
    'live_status': ('live_status',),
    'location': ('position',),
    'battery_12v': ('battery_12v',),
    'soh': ('soh',),
    'regenerated': ('regen',),
    'consumption_30d': ('consumption_30d',),
    'doors_locks': ('doors_locks',),
    'climate': ('climate',),
    'tires': ('tires',),
    'charge_limits': ('charge_limits',),
    'charge_eta': ('charge_eta',),
    'portable_charge': ('portable_charge',),
}

DATA_ONLY = ('charging', 'trips', 'energy_daily')
OBSERVABLE = ('live_soc', 'range', 'odometer', 'battery_12v', 'soh', 'regen',
              'consumption_30d', 'position')
DECLARED_ONLY = ('live_status', 'doors_locks', 'climate', 'tires',
                 'charge_limits', 'charge_eta', 'portable_charge')
ALL = OBSERVABLE + DECLARED_ONLY + DATA_ONLY

#: Marker in ``observed()``: the car has sync rows at all. Without any, a
#: ``partial`` declaration is all we know and the tile stays (the live
#: call fills it or hides it).
SYNCED = '_synced'

#: How far back a stored reading still proves a capability.
OBSERVE_DAYS = 90

#: vehicle_syncs column(s) -> capability
_SYNC_COLUMNS = {
    'live_soc': ('soc_percent',),
    'range': ('estimated_range_km',),
    'odometer': ('odometer_km',),
    'battery_12v': ('battery_12v_percent',),
    'soh': ('battery_soh_percent',),
    'regen': ('regen_cumulative_kwh', 'total_regenerated_kwh'),
    'consumption_30d': ('consumption_30d_kwh_per_100km',),
    'position': ('location_lat',),
}

#: Vehicle-history plots on the dashboard: (plot id, capability).
HISTORY_PLOTS = (
    ('vhSoc', 'live_soc'),
    ('vhRange', 'range'),
    ('vhOdo', 'odometer'),
    ('vh12v', 'battery_12v'),
    ('vhSoh', 'soh'),
    ('vhRegen', 'regen'),
    ('vhCons', 'consumption_30d'),
)
#: plot id -> key of the history series it draws
PLOT_SERIES = {'vhSoc': 'soc', 'vhRange': 'range_km', 'vhOdo': 'odometer_km',
               'vh12v': 'battery_12v', 'vhSoh': 'soh', 'vhRegen': 'regen_kwh',
               'vhCons': 'consumption_30d'}


def declared(brand: str | None) -> dict:
    """capability -> 'yes' | 'partial' | 'no' from the feature matrix."""
    from services.vehicle.feature_matrix import get_features
    feats = get_features((brand or '').strip().lower())
    out = {c: 'no' for c in OBSERVABLE + DECLARED_ONLY}
    for key, caps in _MATRIX_TO_CAPS.items():
        for c in caps:
            out[c] = feats.get(key, 'no') or 'no'
    return out


def observed(vehicle_ids, now: datetime | None = None) -> set:
    """Capabilities proven by stored data of the given car(s).

    ``vehicle_ids`` is one id, a list of ids, or ``None`` for every car
    (fleet view)."""
    from sqlalchemy import func
    from models.database import Charge, EnergyDay, VehicleSync, VehicleTrip, db
    if isinstance(vehicle_ids, int):
        vehicle_ids = [vehicle_ids]
    since = (now or datetime.now()) - timedelta(days=OBSERVE_DAYS)

    def scoped(q, col):
        return q.filter(col.in_(vehicle_ids)) if vehicle_ids is not None else q

    found = set()
    cols = [(cap, c) for cap, names in _SYNC_COLUMNS.items() for c in names]
    q = db.session.query(func.count(VehicleSync.id),
                         *[func.count(getattr(VehicleSync, c)) for _, c in cols]) \
        .filter(VehicleSync.timestamp >= since)
    total, *counts = scoped(q, VehicleSync.vehicle_id).one()
    if total:
        found.add(SYNCED)
    for (cap, _), n in zip(cols, counts):
        if n:
            found.add(cap)
    if scoped(db.session.query(Charge.id), Charge.vehicle_id).first() is not None:
        found.add('charging')
    if scoped(db.session.query(VehicleTrip.id), VehicleTrip.vehicle_id).first() is not None:
        found.add('trips')
    if scoped(db.session.query(EnergyDay.id), EnergyDay.vehicle_id).first() is not None:
        found.add('energy_daily')
    return found


def resolve(decl: dict, seen: set) -> frozenset:
    """Apply the rules of the module docstring. Pure, for the test bench."""
    out = set()
    for c in DATA_ONLY:
        if c in seen:
            out.add(c)
    for c in OBSERVABLE:
        if decl.get(c) == 'yes' or c in seen or (
                decl.get(c) == 'partial' and SYNCED not in seen):
            out.add(c)
    for c in DECLARED_ONLY:
        if decl.get(c) in ('yes', 'partial'):
            out.add(c)
    return frozenset(out)


def capabilities(brand: str | None, vehicle_ids) -> frozenset:
    """The capability set of a car (or the union over a fleet)."""
    try:
        seen = observed(vehicle_ids)
    except Exception:
        seen = set()
    return resolve(declared(brand), seen)


def history_plots(series: dict | None) -> list:
    """Plot ids worth drawing: the series of the current window has a value.

    A plot without one point is an empty frame — exactly what the
    dashboard must not show. The declared capability alone is not enough
    (a Kia whose 12 V never came would still get an empty 12 V frame), and
    a value that is there proves the capability by itself."""
    series = series or {}
    return [pid for pid, _cap in HISTORY_PLOTS
            if any(v is not None for v in (series.get(PLOT_SERIES[pid]) or []))]


def grid_classes(weights, per_row: int) -> list:
    """Bootstrap column widths that fill every row — no holes, no lone half row.

    ``weights`` are item widths in units (a chart = 1, the map = 2) and
    ``per_row`` the units of one row (3 on wide screens, 2 on tablets).
    Rows are filled greedily; the items of an unfilled last row share the
    full width in proportion to their weight. Returns the column span (of
    12) per item."""
    rows, cur, used = [], [], 0
    for i, w in enumerate(weights):
        w = max(1, min(int(w), per_row))
        if used + w > per_row and cur:
            rows.append((cur, used))
            cur, used = [], 0
        cur.append((i, w))
        used += w
    if cur:
        rows.append((cur, used))
    spans = [12] * len(weights)
    for items, used in rows:
        total = used if used < per_row else per_row
        left = 12
        for k, (i, w) in enumerate(items):
            span = left if k == len(items) - 1 else round(12 * w / total)
            spans[i] = span
            left -= span
    return spans
