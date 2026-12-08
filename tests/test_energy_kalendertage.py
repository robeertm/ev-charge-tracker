# -*- coding: utf-8 -*-
"""Daily energy report: averages that add up, and the vendor's day boundary.

v3.0.225. Figures of a real car (vendor report and odometer, early December):
the vendor printed 16.7 kWh/100 km for a day with 57.1 km and 14.5 kWh —
nothing a reader can compute from the figures beside it gives 16.7. Two
causes, both pinned here:

* the vendor's figure counts only the energy while the wheels turn, and the
  average over 30 days was the km-weighted mean of those figures
  (Ø 21.2 next to 148.6 kWh / 540 km = 27.5);
* the vendor's day is a calendar day in China (UTC+8): 17:00 to 17:00 here
  in winter. 57.1 km in the report against 489 → ≈ 546 km on the odometer
  from 17:00 to 17:00, but 489 → 584 = 95 km over the local day.

Pure: no app, no database — rows and odometer readings are plain objects.
"""
import os
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace as NS

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services import energy_days as ed  # noqa: E402

try:
    from zoneinfo import ZoneInfo
    BERLIN = ZoneInfo('Europe/Berlin')
except Exception:  # pragma: no cover - no tz database
    BERLIN = None

needs_tz = pytest.mark.skipif(BERLIN is None, reason='no time zone database')


def row(day, km, per100, total, drive, park, rec, updated, speed=45.0, temp=-1.0):
    return NS(day=date.fromisoformat(day), km=km, kwh_per_100km=per100,
              kwh_total=total, kwh_drive=drive, kwh_park=park, kwh_recovered=rec,
              avg_speed_kmh=speed, avg_temp_c=temp, categories_json=None,
              source_updated_at=datetime.fromisoformat(updated),
              imported_at=datetime.fromisoformat(updated) + timedelta(minutes=40),
              source='xpeng_web')


# The vendor rows as imported (updated = when the vendor wrote the day,
# local time — always the evening of the day, i.e. after midnight in China).
R05 = row('2026-12-05', 18.8, 23.1, 6.1, 5.7, 0.4, 1.9, '2026-12-06 20:39:16')
R06 = row('2026-12-06', 8.6, 17.1, 4.3, 3.2, 1.1, 0.7, '2026-12-07 20:50:18')
R07 = row('2026-12-07', 57.1, 16.7, 14.5, 11.8, 2.7, 3.4, '2026-12-07 20:49:55')
# the next vendor day (07.12. 17:00 – 08.12. 17:00), figures made up
R08 = row('2026-12-08', 56.0, 18.0, 15.0, 12.6, 2.4, 3.0, '2026-12-08 21:05:00')

# Odometer of the same car: synced readings, parking spells (arrival + last
# sighting), and the start of a charge 06.12. 15:35 at 485 km. Its end is
# stored to the hour only ("17:00") and therefore is NOT a reading — v3.0.225
# took it for one and gave 06.12. 12.6 km instead of ≈ 9 (v3.0.226).
ODO = [
    ('2026-12-06 15:35:00', 485),
    ('2026-12-06 19:36:56', 489), ('2026-12-06 21:11:39', 489),
    ('2026-12-07 06:20:12', 489), ('2026-12-07 07:00:30', 506),
    ('2026-12-07 11:12:18', 507), ('2026-12-07 15:00:27', 507),
    ('2026-12-07 15:10:31', 511), ('2026-12-07 15:20:33', 525),
    ('2026-12-07 15:30:39', 529), ('2026-12-07 16:32:17', 529),
    ('2026-12-07 16:42:23', 535), ('2026-12-07 16:52:27', 542),
    ('2026-12-07 17:00:00', 545.7), ('2026-12-07 17:02:35', 546), ('2026-12-07 17:12:44', 550),
    ('2026-12-07 17:22:50', 555), ('2026-12-07 17:42:54', 555),
    ('2026-12-07 17:52:54', 557), ('2026-12-07 18:02:58', 557),
    ('2026-12-07 18:13:03', 560), ('2026-12-07 18:23:09', 577),
    ('2026-12-07 18:33:12', 584), ('2026-12-08 06:10:08', 584),
    ('2026-12-08 06:20:11', 588), ('2026-12-08 06:30:18', 597),
    ('2026-12-08 06:40:20', 601), ('2026-12-08 15:20:00', 601),
    ('2026-12-08 15:40:00', 623), ('2026-12-08 19:00:00', 623),
]


def odo(upto=None):
    pts = [(datetime.fromisoformat(t), k) for t, k in ODO]
    if upto:
        pts = [p for p in pts if p[0] <= upto]
    return ed.Odometer(pts)


# ── 1. averages: sum kWh / sum km ─────────────────────────────────────
def test_average_is_sum_kwh_over_sum_km_not_the_vendor_mean():
    s = ed.summarize([R05, R06, R07])
    assert s['km'] == 84.5 and s['kwh_total'] == 24.9 and s['kwh_drive'] == 20.7
    assert s['kwh_per_100km'] == round(24.9 / 84.5 * 100, 1) == 29.5
    assert s['kwh_per_100km_drive'] == round(20.7 / 84.5 * 100, 1) == 24.5
    # the old km-weighted mean of the vendor's figures, for the record
    old = sum(r.kwh_per_100km * r.km for r in (R05, R06, R07)) / 84.5
    assert round(old, 1) == 18.2 and s['kwh_per_100km'] != round(old, 1)


def test_the_30_day_block_divides_to_its_own_average():
    # the reported 30-day block: 540 km and 148.6 kWh → 27.5, never 21.2
    days = [NS(day=date(2026, 11, 1) + timedelta(days=i), km=18.0, kwh_total=148.6 / 30,
               kwh_drive=4.0, kwh_park=148.6 / 30 - 4.0, kwh_recovered=1.0,
               kwh_per_100km=21.2, avg_speed_kmh=40.0, avg_temp_c=0.0, categories_json=None)
            for i in range(30)]
    s = ed.summarize(days)
    assert s['km'] == 540.0 and s['kwh_total'] == 148.6
    assert s['kwh_per_100km'] == 27.5
    assert s['kwh_per_100km'] == round(s['kwh_total'] / s['km'] * 100, 1)


def test_a_day_divides_too():
    assert ed.per100_of(R07) == 25.4          # 14.5 / 57.1
    assert ed.per100(11.8, 57.1) == 20.7      # driving only
    assert ed.per100(0.7, 0.1) is None        # a shunt is no average


# ── 2. the vendor's day ends at midnight in China ─────────────────────
@needs_tz
def test_vendor_day_is_a_china_calendar_day():
    a, b = ed.vendor_window(date(2026, 12, 7), tz=BERLIN)
    assert (a, b) == (datetime(2026, 12, 6, 17), datetime(2026, 12, 7, 17))
    a, b = ed.vendor_window(date(2026, 7, 1), tz=BERLIN)     # summer time
    assert (a, b) == (datetime(2026, 6, 30, 18), datetime(2026, 7, 1, 18))


@needs_tz
def test_report_km_match_the_odometer_from_17_to_17_not_the_local_day():
    o = odo()
    a, b = ed.vendor_window(R07.day, tz=BERLIN)
    assert o.at(a) is None                    # no reading near 06.12. 17:00
    after_midnight = o.at(b) - o.at(datetime(2026, 12, 7))
    local_day = o.at(datetime(2026, 12, 8)) - o.at(datetime(2026, 12, 7))
    assert after_midnight == pytest.approx(56.7)              # of the vendor's 57.1
    assert local_day == 95 and abs(local_day - R07.km) > 30


# ── 3. local days cut at our midnight, provisional until complete ──────
@needs_tz
def test_yesterday_is_provisional_until_the_next_vendor_day_is_in():
    now = datetime(2026, 12, 8, 9, 0)
    days = ed.calendar_days([R05, R06, R07], odo(now), now=now, tz=BERLIN)
    last = days[-1]
    assert last.day == date(2026, 12, 7) and last.provisional
    assert last.tacho_km == 95                                # live odometer, whole day
    assert last.kwh_per_100km is None                         # no average that cannot add up
    assert last.energy_until == datetime(2026, 12, 7, 17)
    assert last.window_label == '07.12. 00:00 – 07.12. 17:00'
    # the 30-day block adds up finished days only
    assert all(not d.provisional for d in ed.complete(days))
    assert date(2026, 12, 7) not in [d.day for d in ed.complete(days)]


@needs_tz
def test_with_the_next_vendor_day_the_local_day_recalculates_itself():
    now = datetime(2026, 12, 8, 22, 0)
    days = ed.calendar_days([R05, R06, R07, R08], odo(now), now=now, tz=BERLIN)
    d7 = next(d for d in days if d.day == date(2026, 12, 7))
    assert not d7.provisional and d7.cut == 'local' and d7.whole_day
    assert d7.window_label is None
    assert d7.km == pytest.approx(95, abs=0.2) and d7.tacho_km == 95
    assert d7.kwh_total == pytest.approx(d7.kwh_drive + d7.kwh_park, abs=0.01)
    assert d7.kwh_per_100km == ed.per100(d7.kwh_total, d7.km)
    assert d7.km_source == 'odometer'
    # drive energy follows the kilometres: 00:00–17:00 drove 56.7 of the
    # vendor's 57.1 km, 17:00–24:00 drove 584 − 545.7 of the next vendor
    # day's 623 − 545.7 km
    early_share = (584 - 545.7) / (623 - 545.7)
    expect = R07.kwh_drive * 56.7 / 57.1 + R08.kwh_drive * early_share
    assert d7.kwh_drive == pytest.approx(expect, abs=0.15)
    # parked energy follows the hours: 17 h of one vendor day, 7 h of the next
    assert d7.kwh_park == pytest.approx(R07.kwh_park * 17 / 24 + R08.kwh_park * 7 / 24, abs=0.01)


@needs_tz
def test_nothing_is_lost_or_counted_twice():
    now = datetime(2026, 12, 8, 22, 0)
    rows = [R05, R06, R07, R08]
    days = ed.calendar_days(rows, odo(now), now=now, tz=BERLIN)
    for f in ('kwh_total', 'kwh_drive', 'kwh_park', 'kwh_recovered'):
        assert sum(getattr(d, f) for d in days) == pytest.approx(
            sum(getattr(r, f) for r in rows), abs=0.05), f


@needs_tz
def test_without_odometer_the_vendor_day_stays_whole_and_says_its_hours():
    days = ed.calendar_days([R05, R06, R07], ed.Odometer([]),
                            now=datetime(2026, 12, 8, 22), tz=BERLIN)
    d7 = days[-1]
    assert d7.day == date(2026, 12, 7) and d7.cut == 'vendor' and not d7.provisional
    assert d7.window_label == '06.12. 17:00 – 07.12. 17:00'
    assert d7.km == 57.1 and d7.kwh_per_100km == 25.4
    assert d7.vendor_per100 == 16.7                           # kept, only as a footnote figure


@needs_tz
def test_a_vendor_day_missing_at_the_vendor_does_not_block_forever():
    r18 = row('2026-11-19', 0.0, 0.0, 0.4, 0.0, 0.4, 0.0, '2026-11-20 21:31:17')
    r17 = row('2026-11-17', 0.0, 0.0, 0.1, 0.0, 0.1, 0.0, '2026-11-17 21:22:15')
    days = ed.calendar_days([r17, r18], ed.Odometer([]), now=datetime(2026, 11, 21), tz=BERLIN)
    assert [d.provisional for d in days] == [False, False]


@needs_tz
def test_csv_figures_divide_like_the_page():
    now = datetime(2026, 12, 8, 22, 0)
    days = ed.calendar_days([R05, R06, R07, R08], odo(now), now=now, tz=BERLIN)
    lines = ed.to_csv(days).strip().splitlines()
    head = lines[0].split(',')
    for ln in lines[1:]:
        v = dict(zip(head, ln.split(',')))
        if v['provisional'] == '1' or not v['kwh_per_100km']:
            continue
        assert float(v['kwh_per_100km']) == ed.per100(float(v['kwh_total']), float(v['km']))


# ── 4. a day's km: odometer or vendor, never a mix (v3.0.226) ─────────
@needs_tz
def test_the_day_before_gets_only_the_overhang_not_a_guessed_reading():
    """06.12.: vendor 8.6 km (05.12. 17:00 – 06.12. 17:00) plus what the next
    vendor day drove before our midnight: 57.1 − (545.7 − 489) = 0.4 km."""
    now = datetime(2026, 12, 8, 22, 0)
    days = {d.day: d for d in ed.calendar_days([R05, R06, R07, R08], odo(now), now=now, tz=BERLIN)}
    d6, d7 = days[date(2026, 12, 6)], days[date(2026, 12, 7)]
    assert d6.km == pytest.approx(9.0, abs=0.05) and d6.km_source == 'vendor'
    assert d7.km == 95 and d7.km_source == 'odometer'
    # 06. + 07. = vendor 06.12. + vendor 07.12. + odometer after 07.12. 17:00
    assert d6.km + d7.km == pytest.approx(R06.km + R07.km + (584 - 545.7), abs=0.1)
    # never more than the vendor days involved plus the odometer overhang
    assert d6.km <= R06.km + R07.km


@needs_tz
def test_each_day_takes_its_km_from_one_source():
    now = datetime(2026, 12, 8, 22, 0)
    for d in ed.calendar_days([R05, R06, R07, R08], odo(now), now=now, tz=BERLIN):
        parts_km = round(sum(p[3] for p in d.parts if p[3] is not None), 1)
        if d.km_source == 'odometer':
            assert d.km == d.tacho_km and d.whole_day and d.cut == 'local'
        else:
            assert d.km == parts_km
        # the vendor parts of one vendor day never add up to more than it drove
    for r in (R05, R06, R07, R08):
        got = sum(p[3] for d in ed.calendar_days([R05, R06, R07, R08], odo(now), now=now, tz=BERLIN)
                  for p in d.parts if p[0] is r)
        assert got == pytest.approx(r.km, abs=0.1)


@needs_tz
def test_the_30_day_block_adds_up_from_the_days():
    now = datetime(2026, 12, 8, 22, 0)
    days = ed.complete(ed.calendar_days([R05, R06, R07, R08], odo(now), now=now, tz=BERLIN))
    s = ed.summarize(days)
    assert s['km'] == pytest.approx(sum(d.km for d in days), abs=0.05)
    assert s['kwh_total'] == pytest.approx(sum(d.kwh_total for d in days), abs=0.05)
    assert s['kwh_per_100km'] == ed.per100(s['kwh_total'], s['km'])


def test_a_charge_end_known_to_the_hour_only_is_no_odometer_reading():
    c = NS(date=date(2026, 12, 6), charge_hour=15, charge_start_min=35,
           charge_end_hour=17, charge_end_min=0, odometer=485, needs_review=False)
    assert ed.charge_samples(c) == [(datetime(2026, 12, 6, 15, 35), 485)]
    c.charge_end_min = None
    assert ed.charge_samples(c) == [(datetime(2026, 12, 6, 15, 35), 485)]
    c.charge_end_min = 20
    assert ed.charge_samples(c)[-1] == (datetime(2026, 12, 6, 17, 20), 485)


def test_overhang_rule():
    # odometer only after midnight: the rest of the vendor km went before
    assert ed._drive_share_before_midnight(57.1, None, 489, 545.7) == pytest.approx(0.4 / 57.1)
    # odometer only before midnight: those km before, the rest after
    assert ed._drive_share_before_midnight(20.0, 100, 105, None) == pytest.approx(0.25)
    # more odometer km than the vendor counted: nothing left before midnight
    assert ed._drive_share_before_midnight(50.0, None, 489, 545.7) == 0.0
    assert ed._drive_share_before_midnight(20.0, None, None, 120) is None


def test_a_late_evening_fetch_catches_the_vendor_day():
    from services import xpeng_accounts as xa
    assert (23, 20) in xa.SLOTS and (21, 40) in xa.SLOTS and (7, 40) in xa.SLOTS
