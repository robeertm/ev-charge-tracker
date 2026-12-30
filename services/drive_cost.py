# -*- coding: utf-8 -*-
"""What driving cost — also on a day without a charge.

The report used to know only charged energy: a day of 90 km without a charge
read 0 kWh/100 km, cost nothing but the base fee and "saved" the whole fuel
bill. This module keeps the books of the battery instead:

* **Energy used per day**, best source first
    1. ``report``  the maker's own figure of that day (daily energy report,
                   or the consumption the maker states with the day's trips),
    2. ``soc``     state of charge before and after x usable capacity, plus
                   what was charged in between,
    3. ``avg``     kilometres x the car's own recent average (days of a
                   similar temperature first; a car without any usable day
                   yet: what its model typically needs) — only
                   where the state of charge says nothing or cannot be the
                   whole story, or where its 1 % step is coarser than the
                   distance.
  1 is a measurement, 2 and 3 are estimates and are named as such. A finished
  report replaces the estimate of its day by itself: nothing is stored.

* **The price of the energy in the battery.** Every charge mixes what it cost
  (losses included: the money is divided by the energy that arrived) into what
  was left in the battery. Every kWh used costs the mixed price of that
  moment. CO2 and the energy at the plug travel along the same way.

* **The books balance.** For every window

      paid + valued + adjust - used  =  value in the battery (end) - (start)

  ``valued`` is energy without a known price (a charge without a price or in
  another currency, a charge whose price is only an estimate, a rise of the
  state of charge nobody logged); without an estimate it enters at what the
  car paid last for the same kind of charging, and when it never paid at the
  usual price of the country (``typical_values``). How much of the money used
  rests on such estimates travels along as ``cost_est``. The state of charge at the start of a
  charge corrects the energy, never the money: what the daily figures
  missed is carried into the next mix instead of getting lost, so used and
  paid run together over time.

``compute`` is pure (no database), ``ledger`` loads one car, ``window`` adds
up one car or the fleet.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

#: Share of the energy at the plug that reaches the battery, when a charge
#: says neither its loss nor a usable state of charge.
EFFICIENCY = {'AC': 0.90, 'PV': 0.90, 'DC': 0.95}
#: A rise of the state of charge up to this many points is display noise.
NOISE_POINTS = 2
#: A day shorter than this many points of battery is finer than the display.
COARSE_POINTS = 4
#: Below this distance a figure per 100 km is the road's alone: one point of the
#: display or a warm-up while parked would be most of it (5 km read 61 kWh/100 km).
SHORT_KM = 20
#: Longest stretch without a reading whose kilometres are still booked.
MAX_GAP_DAYS = 120
#: How far a charge may be moved to the rise the car reported (clocks that
#: differ by the time zone, only the hour of the end known).
MATCH_HOURS = 3
#: Level assumed after a charge whose state of charge is unknown.
VIRTUAL_LEVEL = 80.0
#: How far one charge may move the price away from the plain mix because of a
#: difference carried over; the rest stays in the books for the next one.
CARRY_SHARE, CARRY_MIN = 0.25, 0.05
MAX_KM_STEP = 3000
#: How long after the state of charge the odometer of the same drive may come.
LATE_ODOMETER = timedelta(minutes=90)


@dataclass
class Reading:
    t: datetime
    soc: float | None = None
    odo: float | None = None
    charging: bool = False


@dataclass
class ChargeIn:
    day: date
    start: datetime | None = None       # None: only the day is known
    end: datetime | None = None
    kwh: float | None = None            # at the plug
    cost: float | None = None           # None: price not known
    estimated: bool = False             # the price is an estimate, nobody confirmed it
    co2: float | None = None            # kg, None: not known
    soc_from: float | None = None
    soc_to: float | None = None
    loss: float | None = None
    kind: str = 'AC'
    odo: float | None = None


@dataclass
class Measured:
    """The maker's figure for one local day."""
    kwh: float
    drive: float | None = None
    park: float | None = None
    climate: float | None = None        # heating/cooling while parked
    km: float | None = None
    whole: bool = True                  # False: driving only, parked energy unknown


@dataclass
class Day:
    day: date
    kwh: float = 0.0
    drive: float = 0.0
    park: float = 0.0
    climate: float | None = None
    source: str | None = None           # report | soc | avg
    km: float = 0.0
    cost: float = 0.0
    cost_park: float = 0.0
    cost_est: float = 0.0               # part of ``cost`` that rests on estimated prices
    co2: float = 0.0
    plug: float = 0.0
    paid: float = 0.0
    valued: float = 0.0
    valued_kwh: float = 0.0
    adjust: float = 0.0         # money: consumption and state of charge disagree
    value_end: float = 0.0              # money in the battery at the end of the day
    price: float | None = None          # mixed price at the end of the day


@dataclass
class Ledger:
    days: dict = field(default_factory=dict)
    opening_value: float = 0.0
    first: date | None = None
    km_from: date | None = None         # kilometres are known from this day on
    price: float | None = None
    price_basis: set = field(default_factory=set)   # 'usual' | 'country': where assumed prices came from
    stock_kwh: float | None = None
    reported: bool = False              # the maker reports the energy of the days
    battery_basis: str = 'own'          # own | name | model | class | default
    priced: bool = False                # at least one charge gave a price
    idle: list = field(default_factory=list)    # [(from, to, kWh)] the state of charge fell while parked

    def value_before(self, d: date) -> float:
        """Money in the battery at the start of day ``d``."""
        prev = [k for k in self.days if k < d]
        return self.days[max(prev)].value_end if prev else self.opening_value


# ── the pure part ─────────────────────────────────────────────────────
def _despike(reads):
    """Without a single odd value between two that agree (55, 3, 55)."""
    out = []
    for i, r in enumerate(reads):
        if 0 < i < len(reads) - 1 and r.soc is not None:
            a, b = reads[i - 1].soc, reads[i + 1].soc
            if a is not None and b is not None and abs(a - b) <= 3 \
                    and abs(r.soc - a) > 8 and abs(r.soc - b) > 8:
                out.append(Reading(r.t, None, r.odo))
                continue
        out.append(r)
    return out


def _merge(reads):
    """One reading per moment. Some cars send the odometer and the state of
    charge in two messages seconds apart, the second one still with the old
    value of the first."""
    out = []
    for r in reads:
        p = out[-1] if out else None
        if p is not None and r.t - p.t <= timedelta(minutes=2) and r.charging == p.charging:
            p.t = r.t
            p.soc = r.soc if r.soc is not None else p.soc
            p.odo = r.odo if r.odo is not None else p.odo
        else:
            out.append(Reading(r.t, r.soc, r.odo, r.charging))
    return out


def _late_odometer(reads, cap, per_km):
    """Some cars report the state of charge after a drive before the odometer:
    82 % and 57 % at the same kilometres, ten minutes later 101 km more at
    57 %. The drop is the drive's when the kilometres that follow at once
    used far too little without it; then the odometer of the reading in
    between is filled in by its share of the drop."""
    full = [r for r in reads if r.soc is not None and r.odo is not None]
    for p, q, r in zip(full, full[1:], full[2:]):
        first, own, km = p.soc - q.soc, q.soc - r.soc, r.odo - q.odo
        need = km * per_km
        if q.odo == p.odo and first > NOISE_POINTS and own >= 0 and 0 < km <= MAX_KM_STEP \
                and r.t - q.t <= LATE_ODOMETER and own / 100.0 * cap < 0.6 * need \
                and (first + own) / 100.0 * cap <= 1.6 * need:
            q.odo = p.odo + km * first / (first + own)
    return reads


def _rises(reads):
    """[(last reading below, first reading above, last reading, soc before,
    soc after)] — every charge the readings show."""
    out, cur, prev = [], None, None
    for r in reads:
        if r.soc is None:
            continue
        if prev is not None:
            up = r.soc - prev.soc
            if cur and (up < 0 or r.t - cur[2] > timedelta(hours=3)):
                out.append(tuple(cur))
                cur = None
            if up > 0 and cur:
                cur[2], cur[4] = r.t, r.soc
            elif up > 0:
                cur = [prev.t, r.t, r.t, prev.soc, r.soc]
        prev = r
    if cur:
        out.append(tuple(cur))
    return [e for e in out if e[4] - e[3] > 5]


def _place(charges, reads, cap):
    """[(start, end, charge)]. A charge belongs where the car reported its
    rise; without one it stays where the log puts it (noon when only the day
    is known)."""
    rises = _rises(reads)
    starts = [e[0] for e in rises]
    free, out = [True] * len(rises), []
    sec, reach = timedelta(seconds=1), timedelta(hours=MATCH_HOURS)

    def order(c):
        return (c.start is None, c.start or datetime.combine(c.day, datetime.min.time()))

    for c in sorted(charges, key=order):
        d0 = datetime.combine(c.day, datetime.min.time())
        if c.start is not None:
            a = c.start
            b = c.end if c.end and c.end > a else a + timedelta(minutes=30)
            lo, hi = a - reach, b + reach
        else:
            a, b = d0 + timedelta(hours=12), d0 + timedelta(hours=12, minutes=30)
            lo, hi = d0, d0 + timedelta(days=1)
        pts = net_of(c, cap) / cap * 100.0
        best = None
        i = max(0, bisect_left(starts, lo) - 1)
        while i < len(rises) and starts[i] <= hi:
            t0, t1, t2, s0, s1 = rises[i]
            if free[i] and t2 >= lo and t1 <= hi:
                off = min(abs(s1 - c.soc_to) if c.soc_to is not None else 99, abs(s1 - s0 - pts))
                away = max((t1 - b).total_seconds(), (a - t2).total_seconds(), 0) / 3600.0
                if off <= 8 or (c.start is None and c.soc_to is None):
                    score = away * 4 + off
                    if best is None or score < best[0]:
                        best = (score, i)
            i += 1
        if best is not None:
            free[best[1]] = False
            t0, t1, t2, _s0, s1 = rises[best[1]]
            short = c.soc_to is not None and s1 < c.soc_to - NOISE_POINTS
            a = min(max(a, t0 + sec), t1)
            b = max(t2 + sec, b) if short else t2 + sec
        out.append((a, max(b, a + sec), c))
    out.sort(key=lambda p: (p[0], p[1]))
    return out


def net_of(c: ChargeIn, cap: float) -> float:
    """kWh of a charge that reached the battery."""
    by_soc = None
    if c.soc_from is not None and c.soc_to is not None and c.soc_to > c.soc_from:
        by_soc = (c.soc_to - c.soc_from) / 100.0 * cap
    if not c.kwh or c.kwh <= 0:
        return by_soc or 0.0
    if by_soc is not None and by_soc <= c.kwh * 1.02:
        return by_soc
    if c.loss is not None and 0 <= c.loss < c.kwh:
        return c.kwh - c.loss
    return c.kwh * EFFICIENCY.get((c.kind or 'AC').upper(), 0.9)


def _overlap_days(a: datetime, b: datetime):
    """[(day, share of a..b)]"""
    if b <= a or a.date() == b.date():
        return [(b.date(), 1.0)]
    total = (b - a).total_seconds()
    out, t = [], a
    while t < b:
        n = min(b, datetime.combine(t.date() + timedelta(days=1), datetime.min.time()))
        out.append((t.date(), (n - t).total_seconds() / total))
        t = n
    return out


def _km_days(known, a: datetime, b: datetime, total):
    """{day: km} of what the odometer gained between two readings. Days whose
    kilometres are known otherwise (daily report, trips) keep them; the rest
    falls on the day of the second reading — or, when nothing was heard of the
    car for longer, evenly on the days in between."""
    last = b.date()
    if a.date() >= last:
        return {last: total}
    out, left, d = {}, total, a.date()
    while d < last:
        v = known.get(d)
        if v and v > 0 and left > 0:
            if d == a.date():
                v *= 1.0 - (a - datetime.combine(d, datetime.min.time())).total_seconds() / 86400.0
            out[d] = min(v, left)
            left -= out[d]
        d += timedelta(days=1)
    if left <= 0:
        return out
    n = (last - a.date()).days
    empty = [a.date() + timedelta(days=i + 1) for i in range(n)]
    empty = [d for d in empty if d not in out] if n > 3 else [last]
    for d in empty or [last]:
        out[d] = out.get(d, 0.0) + left / len(empty or [last])
    return out


def _trip_days(trips, a: datetime, b: datetime):
    """[(day, share of a..b)] by the kilometres of the trips in between; the
    day of ``b`` when no trip is known."""
    per = {}
    for t, km in trips:
        if a <= t < b and km and km > 0:
            per[t.date()] = per.get(t.date(), 0.0) + km
    total = sum(per.values())
    return [(d, km / total) for d, km in sorted(per.items())] if total else [(b.date(), 1.0)]


def _climate_factor(t):
    """What a temperature adds to the consumption of an electric car: about
    1.6 % per degree below 15, a little when it is hot."""
    return 1.0 if t is None else 1.0 + 0.016 * max(0.0, 15.0 - t) + 0.01 * max(0.0, t - 27.0)


def _mean_rate(samples, d, temps, days=42):
    """kWh per km of the days before ``d`` (up to six weeks), of a similar
    temperature when there are enough of them, else carried over to the
    temperature of the day. Sum / sum, never a mean of ratios."""
    recent = [s for s in samples if 0 < (d - s[0]).days <= days]
    if sum(s[1] for s in recent) < 30:
        recent = [s for s in samples if 0 < abs((d - s[0]).days) <= days]
    if sum(s[1] for s in recent) < 30:
        recent = samples
    km = sum(s[1] for s in recent)
    if km < 30:
        return None
    factor, t = 1.0, temps.get(d)
    if t is not None:
        warm = [s for s in recent if temps.get(s[0]) is not None]
        near = [s for s in warm if abs(temps[s[0]] - t) <= 5]
        if len(near) >= 3 and sum(s[1] for s in near) >= 50:
            recent, km = near, sum(s[1] for s in near)
        elif warm:
            was = sum(s[1] * _climate_factor(temps[s[0]]) for s in warm) / sum(s[1] for s in warm)
            factor = _climate_factor(t) / was
    return sum(s[2] for s in recent) / km * factor


def compute(charges, readings, capacity, measured=None, trips=None, temps=None,
            fallback_rate=None, today=None, typical=18.0, price_of=None,
            co2_of=0.0) -> Ledger:
    """The books of one car. ``trips`` is ``[(start, km)]``, ``measured``
    ``{day: Measured}``, ``temps`` ``{day: degrees}``, ``fallback_rate`` the
    car's own overall kWh per 100 km, ``typical`` that of its model in mild
    weather. ``price_of(kind, day)`` is the usual price per kWh at the plug,
    ``co2_of`` the usual kg CO2 per kWh, both for energy nobody logged."""
    measured, trips, temps = measured or {}, sorted(trips or []), temps or {}
    today = today or date.today()
    cap = float(capacity or 0)
    led = Ledger()
    if cap <= 0:
        return led
    reads = _late_odometer(_despike(_merge(sorted(readings, key=lambda r: r.t))), cap,
                           (fallback_rate or typical) / 100.0)
    placed = _place(charges, reads, cap)
    windows = [(a, b) for a, b, _ in placed]
    known_km = {}
    for t, km in trips:
        if km and km > 0:
            known_km[t.date()] = known_km.get(t.date(), 0.0) + float(km)
    known_km.update({d: m.km for d, m in measured.items() if m is not None and m.km})

    # 1. the timeline: energy between two known states of charge
    events = [(a, 1, i) for i, (a, _b, _c) in enumerate(placed)]
    wi = 0
    for r in reads:
        while wi < len(windows) and windows[wi][1] <= r.t:
            wi += 1
        inside = wi < len(windows) and windows[wi][0] <= r.t < windows[wi][1]
        if inside or r.charging:
            r = Reading(r.t, None, r.odo)       # booked by the charge itself
        events.append((r.t, 0, r))
    events.sort(key=lambda e: (e[0], e[1]))

    pieces = []             # [day, segment, kwh, moved]
    rises = []              # [day, segment, kwh]
    km_day = {}
    segs = []               # per charge: (charge, day, level before in kWh, net)
    level = odo = t_level = t_odo = None
    since = {}              # {day: km} since the state of charge last changed
    real_at = None          # when the state of charge was last read, not assumed
    last_end = None
    first_level = None

    def step_odo(t, value):
        nonlocal odo, t_odo
        if value is None or value <= 0:
            return
        if odo is None:
            odo, t_odo = float(value), t
            led.km_from = t.date()
            return
        diff, gap = float(value) - odo, (t - t_odo).days
        if diff < 0 or diff > MAX_KM_STEP * max(1, gap / 2.0):
            return                              # typo or a stale echo
        if diff > 0 and gap <= MAX_GAP_DAYS:    # longer: nobody watched the car
            for day, km in _km_days(known_km, t_odo, t, diff).items():
                km_day[day] = km_day.get(day, 0.0) + km
                since[day] = since.get(day, 0.0) + km
        elif diff > 0 and not km_day:
            led.km_from = t.date()              # a single old reading long before the rest
        odo, t_odo = float(value), t

    def step_soc(t, soc):
        nonlocal level, t_level, first_level
        if level is None:
            first_level = float(soc)
        else:
            d = level - soc
            if d < -NOISE_POINTS:
                rises.append([t.date(), len(segs), -d / 100.0 * cap])
            elif d:
                moved = bool(since) or odo is None
                if since:                       # booked where the kilometres are
                    km = sum(since.values())
                    spans = [(day, v / km) for day, v in since.items()]
                elif moved:
                    spans = _trip_days(trips, t_level, t)
                else:
                    spans = _overlap_days(t_level, t)
                    led.idle.append((t_level, t, d / 100.0 * cap))
                for day, share in spans:
                    pieces.append([day, len(segs), d / 100.0 * cap * share, moved])
            if d:
                since.clear()
        level, t_level = float(soc), t

    for t, kind, what in events:
        if kind == 0:
            step_odo(t, what.odo)
            if what.soc is not None:
                step_soc(t, what.soc)
                real_at = t
            continue
        a, b, c = placed[what]
        net = net_of(c, cap)
        pts = net / cap * 100.0
        sf, st = c.soc_from, c.soc_to
        if sf is not None and st is not None and st <= sf:
            st = None
        if sf is None and st is None:
            if level is not None and real_at is not None and a - real_at <= timedelta(hours=36):
                sf, st = level, level + pts
            else:                               # refilled what had been used
                st = level if level is not None else VIRTUAL_LEVEL
                sf = st - pts
        else:
            real_at = b
            if sf is None:
                sf = st - pts
            elif st is None:
                st = sf + pts
        sf, st = min(max(sf, 0.0), 100.0), min(max(st, 0.0), 100.0)
        step_odo(a, c.odo)
        if last_end is not None and a < last_end and level is not None:
            level, t_level = sf, a              # two rows of one charge: nobody drove
            since.clear()
        else:
            step_soc(a, sf)
        segs.append((c, c.day, sf / 100.0 * cap, net))
        since.clear()
        level, t_level = st, b
        last_end = b if last_end is None else max(last_end, b)
    led.stock_kwh = None if level is None else level / 100.0 * cap

    # 2. kilometres nobody saw a state of charge for (after the last one)
    open_km = {}
    for t, km in trips:
        if km and km > 0 and t.date() <= today and t_level is not None and t >= t_level:
            open_km[t.date()] = open_km.get(t.date(), 0.0) + float(km)
    if not km_day:
        for t, km in trips:
            if km and km > 0:
                km_day[t.date()] = km_day.get(t.date(), 0.0) + float(km)
                led.km_from = min(led.km_from or t.date(), t.date())
    if t_level is None:                         # no state of charge at all
        open_km = dict(km_day)
    elif sum(since.values()) * (fallback_rate or typical) / 100.0 > 2 * cap / 100.0:
        for d, km in since.items():             # the odometer moved, the SoC was not sent
            open_km[d] = max(open_km.get(d, 0.0), km)

    # 3. one figure per day, best source first
    soc_day, soc_park = {}, {}
    for day, _s, kwh, moved in pieces:
        soc_day[day] = soc_day.get(day, 0.0) + kwh
        if not moved:
            soc_park[day] = soc_park.get(day, 0.0) + kwh
    good = {}
    for d, m in measured.items():
        if m is None or m.kwh is None or m.kwh < 0:
            continue
        seen = km_day.get(d, 0.0)
        if seen > 10 and m.km is not None and m.km < 0.5 * seen:
            continue                            # the car had not uploaded the whole day yet
        good[d] = m
    samples = []
    for d, km in sorted(km_day.items()):
        kwh = good[d].kwh if d in good else soc_day.get(d, 0.0)
        if d in good and good[d].km:
            km = good[d].km
        if km >= 10 and 0.05 <= kwh / km <= 0.6:
            samples.append((d, km, kwh))

    def rate(d):
        return (_mean_rate(samples, d, temps)
                or (fallback_rate or typical * _climate_factor(temps.get(d))) / 100.0)

    left = 0.0 if t_level is None else led.stock_kwh    # what open kilometres can draw on
    days = led.days
    for d in sorted(set(soc_day) | set(good) | set(open_km) | set(km_day)
                    | {s[1] for s in segs} | {r[0] for r in rises}):
        x = days[d] = Day(d, km=km_day.get(d, 0.0))
        soc = soc_day.get(d, 0.0)
        park = min(max(soc_park.get(d, 0.0), 0.0), max(soc, 0.0))
        m = good.get(d)
        if m is not None:
            x.source = 'report'
            x.kwh = m.kwh
            if m.whole:
                x.park = max(m.park or 0.0, 0.0)
                x.climate = m.climate
            else:
                x.park = park
                x.kwh = m.kwh + park
            x.park = min(x.park, x.kwh)
        else:
            km = x.km
            by_avg = km * rate(d) if km > 0 else 0.0
            pt = cap / 100.0
            if d in open_km:
                need = open_km[d] * rate(d)
                x.source, x.kwh = 'avg', max(soc, 0.0) + need
                if need > left:                 # more than was in the battery: charged unseen
                    rises.append([d, len(segs), need - left])
                left = max(0.0, left - need)
            elif km > 0 and by_avg < COARSE_POINTS * pt and abs(soc - by_avg) <= 1.25 * pt:
                x.source, x.kwh, park = 'avg', by_avg, 0.0
            elif km >= 20 and soc - park < 0.4 * by_avg:
                # far too little for the distance: charged on the way, nobody logged it
                x.source, x.kwh = 'avg', by_avg + park
                rises.append([d, sum(1 for g in segs if g[1] <= d), x.kwh - max(soc, 0.0)])
            elif d in soc_day:
                x.source, x.kwh = 'soc', max(soc, 0.0)
            # heating, standing: not the road. On a day finer than the display
            # nothing beyond the car's usual consumption can be told apart.
            road = by_avg * (1.6 if by_avg >= COARSE_POINTS * pt else 1.0)
            if km > 0 and x.kwh > road:
                park = max(park, x.kwh - road)
            x.park = min(park, x.kwh)
        x.drive = x.kwh - x.park

    # 4. the money
    def own(attr):
        """The first charges' own figure per kWh in the battery."""
        for c, _d, _s, net in segs:
            v = getattr(c, attr)
            if v is not None and net > 0.5:
                return v / net
        return None

    paid_for = [(d, c.kind, c.cost, net) for c, d, _s, net in segs
                if c.cost is not None and net > 0.5]
    sure = {id(c) for c, *_x in segs if c.cost is not None and not c.estimated}

    def usual(d, kind):
        """Per kWh in the battery: the last ten charges of this kind before
        ``d`` that have a price, else the next ones; never paid for this
        kind: the usual price, else what any other kind cost."""
        rows = [p for p in paid_for if p[1] == kind]
        if not rows and price_of is not None:
            led.price_basis.add('country')
            return price_of(kind, d) / EFFICIENCY.get(kind, 0.9)
        rows = rows or paid_for
        rows = [p for p in rows if p[0] <= d][-10:] or rows[:10]
        kwh = sum(p[3] for p in rows)
        if kwh:
            led.price_basis.add('usual')
        return sum(p[2] for p in rows) / kwh if kwh else 0.0

    p_eur, p_co2 = own('cost'), own('co2')
    led.priced = p_eur is not None or price_of is not None
    if p_eur is None:
        p_eur = usual(today, 'AC') if led.priced else 0.0
    if p_co2 is None:
        p_co2 = co2_of / EFFICIENCY['AC']
    p_plug = next((c.kwh / net for c, _d, _s, net in segs if c.kwh and net > 0.5),
                  1.0 / EFFICIENCY['AC'])
    # money, CO2, energy at the plug, and the money that is only estimated
    price = [p_eur, p_co2, p_plug, 0.0 if sure else p_eur]
    stock0 = (first_level or 0.0) / 100.0 * cap
    pot = [stock0 * p for p in price]
    led.opening_value = pot[0]

    flows = {}                                  # segment -> [(day, share of the day)]
    parts = {}
    for day, s, kwh, _m in pieces:
        if kwh > 0:
            parts.setdefault(day, {})
            parts[day][s] = parts[day].get(s, 0.0) + kwh
    for d, x in days.items():
        part = parts.get(d, {})
        tot = sum(part.values())
        if x.kwh <= 0:
            continue
        if tot <= 0:
            part, tot = {sum(1 for g in segs if g[1] <= d): 1.0}, 1.0
        for s, v in part.items():
            flows.setdefault(s, []).append((d, v / tot))

    delta = {}                                  # day -> change of the money in the battery

    def move(d, eur):
        delta[d] = delta.get(d, 0.0) + eur

    def settle(d, kwh):
        """The price carries what the reported consumption and the state of
        charge disagree about (CARRY_SHARE). Where that is not enough, because
        the battery size entered is not the car's, the books would run out of
        what a battery can hold: then the difference is booked openly."""
        off = kwh * price[0] - pot[0]
        if abs(off) > 0.005:
            days[d].adjust += off
            move(d, off)
        for i in range(4):
            pot[i] = kwh * price[i]

    end_price, dearest = {}, price[0]
    rises_of = {}
    for d, s, kwh in rises:
        rises_of.setdefault(s, []).append((d, kwh))
    for s in range(len(segs) + 1):
        for d, kwh in rises_of.get(s, ()):
            at = usual(d, 'AC')
            for i, p in enumerate((at, price[1], price[2], at)):
                pot[i] += kwh * p
            days[d].valued += kwh * at
            days[d].valued_kwh += kwh
            move(d, kwh * at)
        for d, share in sorted(flows.get(s, [])):
            x = days[d]
            kwh = x.kwh * share
            x.cost += kwh * price[0]
            x.cost_park += x.park * share * price[0]
            x.cost_est += kwh * min(price[3], price[0])
            x.co2 += kwh * price[1]
            x.plug += kwh * price[2]
            for i in range(4):
                pot[i] -= kwh * price[i]
            move(d, -kwh * price[0])
            if pot[0] < 0:                      # a battery is empty, never less
                settle(d, 0.0)
            end_price[d] = price[0]
        if s == len(segs):
            break
        c, d, before, net = segs[s]
        eur = c.cost if c.cost is not None else net * usual(d, c.kind)
        known = [eur, c.co2, c.kwh, 0.0 if id(c) in sure else eur]
        after = before + net
        add_price = eur / net if net > 0.5 else 0.0
        for i in range(4):
            add = known[i] if known[i] is not None else net * price[i]
            pot[i] += add
            if i == 0:
                if id(c) not in sure:
                    days[d].valued += add
                    days[d].valued_kwh += net
                else:
                    days[d].paid += add
                move(d, add)
            if after > 0.5:
                plain = (price[i] * before + add) / after
                band = max(CARRY_SHARE * plain, CARRY_MIN if i == 0 else 0.0)
                price[i] = max(0.0, min(max(pot[i] / after, plain - band), plain + band))
        dearest = max(dearest, price[0], add_price)
        if pot[0] > 2 * cap * dearest:          # nor worth more than it can ever hold
            settle(d, after)
        end_price[d] = price[0]

    run, last_p = led.opening_value, None
    for d in sorted(days):
        run += delta.get(d, 0.0)
        last_p = end_price.get(d, last_p)
        days[d].value_end, days[d].price = run, last_p
    led.first = min(days) if days else None
    led.price = price[0] if led.priced else None
    return led


# ── loading one car ───────────────────────────────────────────────────
def charge_price(c):
    """``(cost, estimated)`` of one charge in the app's currency: what was
    paid, or an estimate nobody confirmed yet (``Charge.cost_estimated``), or
    ``(None, False)`` when there is neither. The one place this module asks."""
    from services import tariff_pricing as _pricing
    if (c.currency or c.tariff_id) and not _pricing.in_home_currency(c):
        return None, False                      # never converted, see get_summary_stats
    return c.total_cost, bool(getattr(c, 'cost_estimated', False))


def _charge_rows(vid):
    from models.database import Charge
    from services.vehicle_figures import _of
    out = []
    for c in Charge.query.filter(_of(Charge, vid)).order_by(Charge.date.asc(), Charge.id.asc()).all():
        start = end = None
        base = datetime.combine(c.date, datetime.min.time())
        if isinstance(c.charge_hour, int) and 0 <= c.charge_hour < 24:
            start = base + timedelta(hours=c.charge_hour, minutes=c.charge_start_min or 0)
            if isinstance(c.charge_end_hour, int) and 0 <= c.charge_end_hour < 24:
                end = base + timedelta(hours=c.charge_end_hour, minutes=c.charge_end_min or 0)
                if end < start:
                    end += timedelta(days=1)
        cost, estimated = charge_price(c)
        out.append(ChargeIn(day=c.date, start=start, end=end, kwh=c.kwh_loaded, cost=cost, estimated=estimated,
                            co2=c.co2_kg, soc_from=c.soc_from, soc_to=c.soc_to,
                            loss=c.loss_kwh, kind=c.charge_type or 'AC', odo=c.odometer))
    return out


def _sync_rows(vid):
    from models.database import VehicleSync
    from services.vehicle_figures import _of
    rows = (VehicleSync.query.with_entities(VehicleSync.timestamp, VehicleSync.soc_percent,
                                            VehicleSync.odometer_km, VehicleSync.is_charging)
            .filter(_of(VehicleSync, vid)).order_by(VehicleSync.timestamp.asc()).all())
    return [Reading(t, float(s) if s and 0 < s <= 100 else None, o, bool(chg))
            for t, s, o, chg in rows if t is not None]


def _trip_rows(vid):
    """([(start, km)], {day: Measured}) of the trips a source reports. The
    second part exists only for days whose every trip carries the maker's own
    consumption."""
    from models.database import VehicleTrip
    from services.vehicle_figures import _of
    trips, per = [], {}
    for t in VehicleTrip.query.filter(_of(VehicleTrip, vid)).all():
        km = t.distance_km or 0.0
        if km <= 0:
            continue
        trips.append((t.start_time or datetime.combine(t.trip_date, datetime.min.time()), km))
        per.setdefault(t.trip_date, []).append((km, t.consumption_kwh_per_100km))
    out = {}
    for d, rows in per.items():
        if all(c is not None and 5 <= c <= 60 for _km, c in rows):
            km = sum(k for k, _c in rows)
            out[d] = Measured(kwh=sum(k * c / 100.0 for k, c in rows), km=km, whole=False)
    return trips, out


def _report_days(vid):
    """{day: Measured} and {day: temperature} of the maker's daily report."""
    from services import energy_days as ed
    out, temps = {}, {}
    if not isinstance(vid, int):
        return out, temps
    for d in ed.days_for(vid):
        if d.avg_temp_c is not None:
            temps[d.day] = d.avg_temp_c
        if d.provisional or d.kwh_total is None:
            continue
        park = (d.categories or {}).get('park') or []
        climate = sum(i['kwh'] for i in park if i['type'] in ('__hvac', '__seatHeat')) or None
        out[d.day] = Measured(kwh=d.kwh_total, drive=d.kwh_drive, park=d.kwh_park,
                              climate=climate, km=d.km, whole=True)
    return out, temps


def _cached_temps():
    """Daily means already in the weather cache (no request goes out)."""
    from models.database import WeatherCache
    from services.weather_service import _get_home_coords, _key
    home = _get_home_coords()
    if not home:
        return {}
    rows = WeatherCache.query.filter_by(lat_key=_key(home[0]), lon_key=_key(home[1])).all()
    return {r.date: r.temp_mean_c for r in rows if r.temp_mean_c is not None}


def _fallback_rate(vid, cap):
    """The car's own overall kWh per 100 km out of the battery while it has no
    usable day yet: its 30-day figure, else its tracked ratio less the
    charging loss."""
    from models.database import VehicleSync
    from services.vehicle_figures import _of, km_basis
    row = (VehicleSync.query.with_entities(VehicleSync.consumption_30d_kwh_per_100km)
           .filter(_of(VehicleSync, vid), VehicleSync.consumption_30d_kwh_per_100km.isnot(None))
           .order_by(VehicleSync.timestamp.desc()).first())
    if row and row[0] and 5 <= row[0] <= 60:
        return float(row[0])
    b = km_basis(vid, battery_kwh=cap)
    if b['ok'] and b['km_per_kwh']:
        return 100.0 / b['km_per_kwh'] * EFFICIENCY['AC']
    return None


def _build(vid, today):
    from services import typical_values as typ
    from services.vehicle_figures import battery_basis, vehicle_row
    car = vehicle_row(vid)
    cap, basis = battery_basis(car)
    trips, measured = _trip_rows(vid)
    report, report_temps = _report_days(vid)
    measured.update(report)
    from services import home_price
    prices, own, assumed = {}, home_price.Own(), set()

    def price_of(kind, day):
        # what the owner says a kWh costs at home comes before the country's usual price
        mine = own.on(day) if kind == 'AC' else None
        assumed.add(mine is None)
        if mine:
            return mine['eur']
        if kind not in prices:
            prices[kind] = typ.electricity(kind)[0]
        return prices[kind]

    led = compute(_charge_rows(vid), _sync_rows(vid), cap, measured=measured, trips=trips,
                  temps={**_cached_temps(), **report_temps},
                  fallback_rate=_fallback_rate(vid, cap), today=today,
                  typical=typ.consumption(cap, getattr(car, 'brand', None),
                                          getattr(car, 'model', None)),
                  price_of=price_of, co2_of=typ.grid_kg_per_kwh())
    if assumed == {False}:
        led.price_basis.discard('country')
    led.battery_basis, led.reported = basis, bool(report)
    return led


def _this_hour():
    """The books depend on the day, and a day of the maker's report is
    provisional until a certain hour of the next."""
    now = datetime.now()
    return now.date(), now.hour


def ledger(vid, today=None) -> Ledger:
    """The books of one car, worked out once per request and kept across
    requests until a row changes (``services.kept``)."""
    today = today or date.today()
    try:
        from flask import g, has_request_context
        cache = g.__dict__.setdefault('_drive_cost', {}) if has_request_context() else None
    except Exception:                           # pragma: no cover
        cache = None
    if cache is None:
        return _build(vid, today)
    if (vid, today) not in cache:
        if today == date.today():
            from services import kept
            cache[(vid, today)] = kept.get('ledger', vid, lambda: _build(vid, date.today()), _this_hour)
        else:
            cache[(vid, today)] = _build(vid, today)
    return cache[(vid, today)]


def car_ids(vehicle_id=None):
    """The cars a figure covers: the one asked for, or every car with data."""
    if vehicle_id is not None:
        return [vehicle_id]
    from models.database import Charge, VehicleSync, VehicleTrip, db

    def seen(model):
        return {v for (v,) in db.session.query(model.vehicle_id).distinct().all()}

    ids = seen(Charge) | seen(VehicleSync) | {v for v in seen(VehicleTrip) if v is not None}
    return sorted(ids, key=lambda v: (v is None, v or 0))


_SUMS = ('kwh', 'drive', 'park', 'km', 'cost', 'cost_park', 'co2', 'plug',
         'paid', 'valued', 'valued_kwh', 'adjust', 'cost_est')


def _reasons(led, rows, w):
    """Why a figure of the window is an estimate, most telling first."""
    out = []
    if w['kwh_soc'] > 0:
        out.append('soc')
    if w['kwh_avg'] > 0:
        out.append('avg')
    if w['kwh_soc'] > 0 and led.battery_basis != 'own':
        out.append('battery')
    if w['cost_est'] > 0.005:
        out.append('price')
        if 'country' in led.price_basis:
            out.append('country')
    return out


def add_up(led: Ledger, start: date, end: date) -> dict:
    """One car's window (both days included)."""
    rows = [x for d, x in led.days.items() if start <= d <= end]
    out = {k: sum(getattr(x, k) for x in rows) for k in _SUMS}
    clim = [x.climate for x in rows if x.climate is not None]
    out['climate'] = sum(clim) if clim else None
    # the park figure is known where the maker states it or the SoC fell while parked
    for name in ('report', 'soc', 'avg'):
        out['days_' + name] = sum(1 for x in rows if x.source == name and x.kwh > 0)
        out['kwh_' + name] = sum(x.kwh for x in rows if x.source == name)
    before = led.value_before(start)
    out['value_start'] = before
    out['value_end'] = max(((x.day, x.value_end) for x in rows), default=(None, before),
                           key=lambda r: r[0])[1]
    # the part of the window whose kilometres are known, for figures per 100 km
    pairs = [x for x in rows if led.km_from and x.day >= led.km_from]
    for k in ('kwh', 'plug', 'cost', 'co2'):
        out['km_' + k] = sum(getattr(x, k) for x in pairs)
    # of these, what went into standing (at the plug: the same share)
    out['km_park'] = sum(x.park for x in pairs)
    out['km_park_plug'] = sum(x.plug * x.park / x.kwh for x in pairs if x.kwh > 0)
    out['km_park_cost'] = sum(x.cost_park for x in pairs)
    out['km_from'] = max(led.km_from, start) if led.km_from else None
    out['priced'] = led.priced
    out['basis'] = _reasons(led, rows, out)
    # which reading the owner knows: a car whose maker reports the energy is
    # shown out of the battery, everywhere and always, else at the plug
    out['at_battery'] = led.reported or not led.days
    return out


def windows(ranges, vehicle_id=None, today=None) -> list:
    """``window`` for several ``(start, end)`` at once (one look at the
    database, however many bars a chart has)."""
    today = today or date.today()
    books = [ledger(vid, today) for vid in car_ids(vehicle_id)]
    return [_total(books, a, b, today) for a, b in ranges]


def window(start: date, end: date, vehicle_id=None, today=None) -> dict:
    """What was used, what it cost and what was paid from ``start`` to
    ``end`` for one car, or added up over all cars."""
    return windows([(start, end)], vehicle_id, today)[0]


def _total(books, start, end, today):
    total = None
    for led in books:
        one = add_up(led, start, min(end, today))
        if total is None:
            total = one
            continue
        for k, v in one.items():
            if k == 'priced':
                total[k] = total[k] or v
            elif k == 'at_battery':
                total[k] = total[k] and v
            elif k == 'basis':
                total[k] = total[k] + [r for r in v if r not in total[k]]
            elif k == 'km_from':
                total[k] = min(filter(None, (total[k], v)), default=None)
            elif k == 'climate':
                total[k] = v if total[k] is None else (total[k] + (v or 0.0))
            else:
                total[k] += v
    if total is None:
        total = add_up(Ledger(), start, end)
    total['known'] = total['kwh'] > 0
    measured = total['kwh_report']
    total['quality'] = (None if not total['known'] else
                        'measured' if measured >= 0.995 * total['kwh'] else
                        'estimated' if measured <= 0.005 * total['kwh'] else 'mixed')
    total['price'] = total['cost'] / total['kwh'] if total['known'] and total['priced'] else None
    return total


def road_only(w: dict) -> bool:
    """True when the figures per 100 km of this window leave the standing out
    (SHORT_KM; never for days the maker itself reported)."""
    return 0 < w['km'] < SHORT_KM and not w['days_report']


def drive_days(vehicle_id=None, today=None) -> dict:
    """{day: km} over the cars covered, from the same books."""
    out = {}
    for vid in car_ids(vehicle_id):
        for d, x in ledger(vid, today).days.items():
            if x.km:
                out[d] = out.get(d, 0.0) + x.km
    return out


def first_day(vehicle_id=None):
    """The first day anything is known about, None on an empty installation."""
    return min((led.first for led in (ledger(v) for v in car_ids(vehicle_id)) if led.first),
               default=None)


def figures(w: dict, fees: float = 0.0) -> dict:
    """The figures of a window as every view shows them (rounded once, here).
    ``fees`` are the base fees of the window. Energy comes in the reading the
    car knows: out of the battery when its maker reports it, else at the plug
    (losses included), always so that kWh x price = money."""
    at_plug = not (w['at_battery'] and w['known'])
    kwh, km = (w['plug'] if at_plug else w['kwh']), w['km']
    basis_kwh = w['km_plug'] if at_plug else w['km_kwh']
    road = road_only(w)
    if road:
        basis_kwh -= w['km_park_plug'] if at_plug else w['km_park']
    power, paid, assumed, adjust, before = (
        round(w[k], 2) for k in ('cost', 'paid', 'valued', 'adjust', 'value_start'))
    after = round(w['value_end'], 2)
    if abs(check_sum(w)) < 0.005:       # the printed cents add up as well
        after = round(paid + assumed + adjust + before - power, 2)
    return {
        'known': w['known'], 'quality': w['quality'], 'basis': list(w['basis']),
        'estimated': bool(w['known'] and (w['quality'] != 'measured'
                                          or w['cost_est'] > 0.005 * max(w['cost'], 0.01))),
        'at': 'plug' if at_plug else 'battery',
        'kwh': round(kwh, 1), 'battery_kwh': round(w['kwh'], 1),
        'per100': round(basis_kwh / km * 100, 1) if km > 0 and basis_kwh > 0 else None,
        'road_only': road,
        'price': round(w['cost'] / kwh, 4) if kwh > 0 else None,
        'power_eur': power, 'drive_eur': round(power - round(w['cost_park'], 2), 2),
        'park_eur': round(w['cost_park'], 2), 'fees_eur': round(fees, 2),
        'total_eur': round(power + round(fees, 2), 2),
        'park_kwh': round(w['park'] * (kwh / w['kwh'] if w['kwh'] else 1.0), 1),
        'climate_kwh': None if not w['climate'] else round(w['climate'], 1),
        'guessed_price_eur': round(w['cost_est'], 2),
        'charged_eur': paid, 'assumed_eur': assumed, 'adjust_eur': adjust,
        'stock_start_eur': before, 'stock_end_eur': after,
        'check_eur': round(check_sum(w), 2),
        'days': {'report': w['days_report'], 'soc': w['days_soc'], 'avg': w['days_avg']},
        'co2_kg': round(w['co2'], 1),
    }


def check_sum(w: dict) -> float:
    """0 when the books of a window balance: what came in (paid, valued,
    adjusted) less what was used is the change of the money in the battery."""
    return (w['paid'] + w['valued'] + w['adjust'] - w['cost']) - (w['value_end'] - w['value_start'])
