"""Maintenance log service."""
import calendar
import re
from datetime import date, datetime, time, timedelta
from typing import Optional

from models.database import db, Charge, MaintenanceEntry, VehicleSync


# Default reminder intervals (used as suggestions in the UI form)
DEFAULT_INTERVALS = {
    'inspection': {'months': 12, 'km': 30000},
    'tires_winter': {'months': 6, 'km': None},
    'tires_summer': {'months': 6, 'km': None},
    'brakes': {'months': None, 'km': 50000},
    'wiper': {'months': 12, 'km': None},
    'battery_12v': {'months': 36, 'km': None},
    'tuv': {'months': 24, 'km': None},
    'cabin_filter': {'months': 12, 'km': 15000},
}


def add_entry(date_, item_type, title=None, odometer_km=None, cost_eur=None,
              notes=None, next_due_km=None, next_due_date=None, vehicle_id=None):
    entry = MaintenanceEntry(
        date=date_,
        item_type=item_type,
        title=title,
        odometer_km=odometer_km,
        cost_eur=cost_eur,
        notes=notes,
        next_due_km=next_due_km,
        next_due_date=next_due_date,
        vehicle_id=vehicle_id,
    )
    db.session.add(entry)
    db.session.commit()
    return entry


def update_entry(entry_id: int, **fields) -> Optional[MaintenanceEntry]:
    entry = db.session.get(MaintenanceEntry, entry_id) if entry_id is not None else None
    if not entry:
        return None
    for k, v in fields.items():
        if hasattr(entry, k):
            setattr(entry, k, v)
    db.session.commit()
    return entry


def delete_entry(entry_id: int) -> bool:
    entry = db.session.get(MaintenanceEntry, entry_id) if entry_id is not None else None
    if not entry:
        return False
    db.session.delete(entry)
    db.session.commit()
    return True


def list_entries(vehicle_id: Optional[int] = None):
    q = MaintenanceEntry.query
    if vehicle_id is not None:
        q = q.filter_by(vehicle_id=vehicle_id)
    return q.order_by(MaintenanceEntry.date.desc()).all()


def _archived_vehicle_ids() -> set:
    """Ids of archived cars (they have no due services, v3.0.300)."""
    from models.database import Vehicle
    return {r[0] for r in db.session.query(Vehicle.id).filter(Vehicle.is_archived.is_(True)).all()}


#: "due" means: within this many days or kilometres
DUE_DAYS = 30
DUE_KM = 1000
#: the driving of this many days says how fast the odometer runs
RATE_DAYS = 90
#: a rate from a shorter stretch of readings would be a guess
RATE_MIN_SPAN_DAYS = 14


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def next_due(entry):
    """``(date, km)`` at which this entry's work is due again. What the owner
    typed wins; an entry with neither gets the usual interval of its type."""
    if entry.next_due_date is not None or entry.next_due_km is not None:
        return entry.next_due_date, entry.next_due_km
    intv = DEFAULT_INTERVALS.get(entry.item_type) or {}
    due_date = due_km = None
    if intv.get('months') and entry.date:
        due_date = _add_months(entry.date, intv['months'])
    if intv.get('km') and entry.odometer_km:
        due_km = entry.odometer_km + intv['km']
    return due_date, due_km


def _group(entry):
    """Entries of one group replace each other: the newest one says what is
    next. Summer and winter tyres are one change after the other."""
    if (entry.item_type or '').startswith('tires'):
        return entry.vehicle_id, 'tires'
    if entry.item_type in DEFAULT_INTERVALS:
        return entry.vehicle_id, entry.item_type
    return entry.vehicle_id, entry.item_type, (entry.title or '').strip().lower()


def _latest_entries(vehicle_id):
    q = MaintenanceEntry.query
    if vehicle_id is not None:
        q = q.filter_by(vehicle_id=vehicle_id)
    latest = {}
    for e in q.order_by(MaintenanceEntry.date.asc(), MaintenanceEntry.id.asc()).all():
        latest[_group(e)] = e
    return list(latest.values())


def _readings(vehicle_id, since=None):
    """Oldest and newest odometer reading ``(when, km)`` of one car, from
    syncs and charges, optionally only from ``since`` on."""
    out = []
    for model, when, km in ((VehicleSync, VehicleSync.timestamp, VehicleSync.odometer_km),
                            (Charge, Charge.date, Charge.odometer)):
        q = db.session.query(when, km).filter(km.isnot(None), km > 0)
        if vehicle_id is not None:
            q = q.filter(model.vehicle_id == vehicle_id)
        if since is not None:
            q = q.filter(when >= (since if model is VehicleSync else since.date()))
        for order in ((when.asc(), km.asc()), (when.desc(), km.desc())):
            row = q.order_by(*order).first()
            if row:
                stamp = row[0] if isinstance(row[0], datetime) else datetime.combine(row[0], time(12))
                out.append((stamp, row[1]))
    return sorted(out)


def odometer_of(vehicle_id):
    """``(current km, km per day of the last 90 days)``; each may be None."""
    every = _readings(vehicle_id)
    current = max((km for _, km in every), default=None)
    recent = _readings(vehicle_id, datetime.now() - timedelta(days=RATE_DAYS))
    rate = None
    if recent:
        span = (recent[-1][0] - recent[0][0]).total_seconds() / 86400
        driven = recent[-1][1] - recent[0][1]
        if span >= RATE_MIN_SPAN_DAYS and driven > 0:
            rate = driven / span
    return current, rate


def _count(key, **one):
    """``key`` with its number; exactly one takes the ``_one`` text."""
    from services.i18n import t as _t
    (name, n), = one.items()
    return _t(key + '_one') if n == 1 else _t(key, **{name: n})


def _when(days, key_days, key_weeks):
    if days < 11:
        return _count(key_days, days=days)
    return _count(key_weeks, weeks=round(days / 7))


def _glue(text):
    """No line break between a number and its unit, nor inside brackets."""
    text = re.sub(r'\([^)]*\)', lambda m: m[0].replace(' ', '\u00a0'), text)
    return re.sub(r'(?<=\d) ', '\u00a0', text)


def type_name(item_type):
    from services.i18n import t as _t
    key = 'maint.type_%s' % item_type
    name = _t(key)
    return name if name != key else (item_type or '').replace('_', ' ').capitalize()


def get_due_items(current_odo_km: Optional[int] = None,
                  vehicle_id: Optional[int] = None):
    """What is overdue or due within ``DUE_DAYS`` days / ``DUE_KM`` km, the
    newest entry of each kind only, each car with its own odometer.

    A distance limit is also due when the driving of the last 90 days reaches
    it within ``DUE_DAYS``. ``current_odo_km`` overrides the odometer of the
    one car ``vehicle_id``.
    """
    from services.i18n import t as _t
    from services.units import dist, num
    today = date.today()
    out = []
    cars = {}
    # An archived car has no due dates: its history stays, reminders go.
    _archived = _archived_vehicle_ids()
    for entry in _latest_entries(vehicle_id):
        if entry.vehicle_id in _archived:
            continue
        if entry.vehicle_id not in cars:
            odo, rate = odometer_of(entry.vehicle_id)
            if current_odo_km is not None and vehicle_id is not None:
                odo = current_odo_km
            cars[entry.vehicle_id] = odo, rate
        odo, rate = cars[entry.vehicle_id]
        due_date, due_km = next_due(entry)
        severity = None
        reasons = []
        days_to = []          # for the order: how soon, in days

        if due_date is not None:
            days_left = (due_date - today).days
            if days_left < 0:
                severity = 'overdue'
                reasons.append(_count('maint.overdue_days', days=-days_left))
            elif days_left <= DUE_DAYS:
                severity = 'due_soon'
                reasons.append(_t('maint.due_today') if days_left == 0 else
                               _when(days_left, 'maint.due_in_days', 'maint.due_in_weeks'))
            days_to.append(days_left)

        if due_km is not None and odo is not None:
            km_left = due_km - odo
            eta = max(0, round(km_left / rate)) if rate else None
            if km_left < 0:
                severity = 'overdue'
                reasons.append(_t('maint.overdue_km', km=num(dist(-km_left, 0), 0)))
            elif km_left <= DUE_KM or (eta is not None and eta <= DUE_DAYS):
                severity = severity or 'due_soon'
                ahead = num(dist(km_left, 0), 0)
                text = _t('maint.due_today') if ahead == '0' else _t('maint.due_in_km', km=ahead)
                if eta:
                    text += ' (%s)' % _when(eta, 'maint.eta_days', 'maint.eta_weeks')
                reasons.append(text)
            if eta is not None:
                days_to.append(eta)

        if severity is None:
            continue
        name = type_name(entry.item_type)
        tyres = (entry.item_type or '').startswith('tires')
        out.append({
            'id': entry.id,
            'vehicle_id': entry.vehicle_id,
            'item_type': entry.item_type,
            'title': entry.title or name,
            'label': _t('maint.tire_change') if tyres else
                     (entry.title if entry.item_type == 'other' and entry.title else name),
            'severity': severity,
            'reasons': [_glue(r) for r in reasons],
            'next_due_km': due_km,
            'next_due_date': due_date.isoformat() if due_date else None,
            '_soon': min(days_to, default=DUE_DAYS),
        })

    # overdue first, then what comes soonest
    out.sort(key=lambda x: (x['severity'] != 'overdue', x.pop('_soon')))
    return out


def dashboard_line(vehicle_id: Optional[int] = None):
    """The due items for the dashboard; with several cars each names its car."""
    from models.database import Vehicle
    items = get_due_items(vehicle_id=vehicle_id)
    if items and vehicle_id is None:
        names = dict(db.session.query(Vehicle.id, Vehicle.name)
                     .filter(Vehicle.is_archived.isnot(True)).all())
        if len(names) > 1:
            for item in items:
                item['car'] = names.get(item['vehicle_id'])
    return items


def get_summary(vehicle_id: Optional[int] = None):
    q = MaintenanceEntry.query
    if vehicle_id is not None:
        q = q.filter_by(vehicle_id=vehicle_id)
    entries = q.all()
    total_cost = sum((e.cost_eur or 0) for e in entries)
    return {
        'count': len(entries),
        'total_cost': round(total_cost, 2),
        'last_inspection': max(
            (e.date for e in entries if e.item_type == 'inspection'),
            default=None,
        ),
    }
