# -*- coding: utf-8 -*-
"""What driving cost, also on a day without a charge (services/drive_cost.py).

A day of 87 km without a charge used to read "cost 0.39, 0.0 kWh/100 km,
saved 15.26 on fuel". These tests keep the books: energy per day from the
best source, the mixed price of the battery, and the check that what was paid
and what was used only ever differ by what is in the battery.

Run with:  python3 -m pytest tests/test_drive_cost.py -n 2
"""
import os
import sys
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services import drive_cost as D                                  # noqa: E402
from services.drive_cost import ChargeIn, Measured, Reading           # noqa: E402

D0 = date(2026, 11, 2)
CAP = 80.0


def at(day, hour, minute=0):
    return datetime.combine(D0 + timedelta(days=day), datetime.min.time()) + timedelta(hours=hour, minutes=minute)


def charge(day, hour, frm, to, eur, kwh=None, **kw):
    net = (to - frm) / 100.0 * CAP
    return ChargeIn(day=D0 + timedelta(days=day), start=at(day, hour), end=at(day, hour + 1),
                    kwh=kwh if kwh is not None else net / 0.9, cost=eur, co2=kw.pop('co2', 10.0),
                    soc_from=frm, soc_to=to, **kw)


def books(charges, readings, **kw):
    kw.setdefault('today', D0 + timedelta(days=40))
    return D.compute(charges, readings, CAP, **kw)


def total(led, a=0, b=40):
    return D._total([led], D0 + timedelta(days=a), D0 + timedelta(days=b), D0 + timedelta(days=400))


#: charge to 99 % on day 0, then 87 km on day 2 from 55 to 31 %
WEEK = [Reading(at(0, 6), 29, 1000), Reading(at(0, 22), 99, 1000), Reading(at(1, 8), 99, 1000),
        Reading(at(1, 18), 55, 1160), Reading(at(2, 7), 55, 1160), Reading(at(2, 19), 31, 1247)]


# ── a day without a charge ────────────────────────────────────────────
def test_a_day_without_a_charge_has_its_energy_and_its_cost():
    led = books([charge(0, 20, 29, 99, 24.0)], WEEK)
    x = led.days[D0 + timedelta(days=2)]
    assert x.source == 'soc' and x.km == 87
    assert x.kwh == pytest.approx(24 / 100 * CAP)
    # 24.00 for 56 kWh in the battery: the mix is what the charge cost there
    assert x.cost == pytest.approx(x.kwh * 24.0 / 56.0)
    assert x.paid == 0
    f = D.figures(total(led, 2, 2), fees=0.39)
    assert f['total_eur'] == round(f['power_eur'] + 0.39, 2) and f['power_eur'] == 8.23
    assert f['estimated'] and f['basis'] == ['soc']


# ── the mixed price ───────────────────────────────────────────────────
def test_each_charge_mixes_its_price_into_what_is_left():
    # 50 % left at 0.30, then 40 % for 0.60 per kWh in the battery
    reads = [Reading(at(0, 8), 10, 100), Reading(at(1, 8), 90, 100), Reading(at(1, 20), 50, 260),
             Reading(at(2, 8), 90, 260), Reading(at(2, 20), 50, 420)]
    led = books([charge(0, 20, 10, 90, 64 * 0.30), charge(1, 22, 50, 90, 32 * 0.60)], reads)
    first, second = led.days[D0 + timedelta(days=1)], led.days[D0 + timedelta(days=2)]
    assert first.cost == pytest.approx(32 * 0.30, abs=0.01)
    mix = (40 * 0.30 + 32 * 0.60) / 72
    assert second.cost == pytest.approx(32 * mix, abs=0.01)


def test_charging_losses_are_part_of_the_price():
    lossy = charge(0, 20, 29, 99, 20.0, kwh=70.0)       # 70 bought, 56 arrive
    led = books([lossy], WEEK)
    f = total(led, 2, 2)
    assert f['cost'] / f['kwh'] == pytest.approx(20.0 / 56.0)
    assert f['plug'] == pytest.approx(f['kwh'] * 70 / 56)   # the same energy at the plug
    shown = D.figures(f)
    assert shown['kwh'] * shown['price'] == pytest.approx(shown['power_eur'], abs=0.02)


def test_solar_enters_with_its_own_value_and_makes_driving_cheaper():
    free = books([charge(0, 20, 29, 99, 24.0), charge(1, 20, 55, 95, 0.0, kind='PV')],
                 WEEK[:4] + [Reading(at(2, 7), 95, 1160), Reading(at(2, 19), 70, 1250)])
    day = free.days[D0 + timedelta(days=2)]
    assert day.cost == pytest.approx(0.25 * CAP * (44 * 24.0 / 56) / 76, abs=0.01)


# ── the order of the sources ──────────────────────────────────────────
def test_the_makers_report_wins_over_the_state_of_charge_and_replaces_it():
    d = D0 + timedelta(days=2)
    before = books([charge(0, 20, 29, 99, 24.0)], WEEK)
    after = books([charge(0, 20, 29, 99, 24.0)], WEEK,
                  measured={d: Measured(kwh=20.4, drive=18.9, park=1.5, climate=0.8, km=87)})
    assert (before.days[d].source, after.days[d].source) == ('soc', 'report')
    assert after.days[d].kwh == 20.4 and after.days[d].park == 1.5
    assert after.days[d].cost == pytest.approx(20.4 * 24.0 / 56.0)
    assert D.figures(total(after, 2, 2))['estimated'] is False
    # a report that has only half the day yet does not replace the estimate
    half = books([charge(0, 20, 29, 99, 24.0)], WEEK, measured={d: Measured(kwh=4.0, km=20)})
    assert half.days[d].source == 'soc' and half.days[d].kwh == before.days[d].kwh


def test_kilometres_times_the_cars_own_average_when_nothing_else_is_known():
    d = D0 + timedelta(days=5)
    led = books([charge(0, 20, 29, 99, 24.0)], WEEK, trips=[(at(5, 9), 50.0)])
    x = led.days[d]
    assert x.source == 'avg'
    used = (99 - 31) / 100 * CAP / 247      # its own kWh per km of the days before
    assert x.kwh == pytest.approx(50 * used, rel=0.02)
    assert D.figures(total(led, 5, 5))['basis'][0] == 'avg'


def test_the_average_follows_the_temperature():
    warm = {D0 + timedelta(days=i): 20.0 for i in range(5)}
    d = D0 + timedelta(days=5)
    trips = [(at(5, 9), 50.0)]
    mild = books([charge(0, 20, 29, 99, 24.0)], WEEK, trips=trips, temps={**warm, d: 20.0})
    cold = books([charge(0, 20, 29, 99, 24.0)], WEEK, trips=trips, temps={**warm, d: -5.0})
    assert cold.days[d].kwh > 1.25 * mild.days[d].kwh


# ── what the readings do ──────────────────────────────────────────────
def test_a_state_of_charge_sent_after_the_odometer_is_still_driving():
    """Some cars send the new odometer first and the new charge a moment later."""
    reads = [Reading(at(0, 22), 90, 1000), Reading(at(1, 8), 90, 1000), Reading(at(1, 12), 90, 1050),
             Reading(at(1, 12, 30), 78, 1050), Reading(at(2, 8), 78, 1050)]
    x = books([charge(0, 20, 40, 90, 15.0)], reads).days[D0 + timedelta(days=1)]
    assert x.kwh == pytest.approx(0.12 * CAP) and x.park == 0


def test_a_charge_logged_two_hours_off_is_not_counted_twice():
    """The log in local time, the readings in UTC: the rise the car reported
    is that charge, not a second one, and nobody drove it back down."""
    reads = [Reading(at(0, 5), 42, 1000), Reading(at(0, 6), 60, 1000, True),
             Reading(at(0, 8), 89, 1000, True), Reading(at(0, 8, 40), 90, 1000),
             Reading(at(0, 15), 85, 1025), Reading(at(1, 8), 85, 1025)]
    led = books([charge(0, 10, 42, 90, 12.0)], reads)
    w = total(led)
    assert w['valued_kwh'] == 0
    assert w['kwh'] == pytest.approx(0.05 * CAP)


def test_days_nobody_heard_of_the_car_share_the_kilometres():
    reads = WEEK + [Reading(at(12, 9), 31, 2247)]       # 1000 km later, charged on the way
    led = books([charge(0, 20, 29, 99, 24.0)], reads)
    w = total(led, 3, 12)
    assert w['km'] == pytest.approx(1000)
    assert max(x.km for d, x in led.days.items() if d > D0 + timedelta(days=2)) < 200
    assert 15 < w['kwh'] / w['km'] * 100 < 30           # not 1000 km for nothing
    assert w['valued'] > 0 and D.check_sum(total(led)) == pytest.approx(0, abs=1e-6)


def test_a_single_old_reading_does_not_become_kilometres():
    old = [Reading(datetime(2024, 6, 1), 50, 100)]
    led = books([charge(0, 20, 29, 99, 24.0)], old + WEEK)
    assert total(led)['km'] == 247


# ── prices nobody confirmed ───────────────────────────────────────────
def test_a_charge_without_a_price_is_not_free():
    """It enters at what the car paid last for the same kind of charging and
    is named as an estimate; what was confirmed stays apart."""
    led = books([charge(0, 20, 29, 99, 24.0), charge(1, 20, 55, 99, None)],
                WEEK[:4] + [Reading(at(2, 7), 99, 1160), Reading(at(2, 19), 75, 1247)])
    w = total(led)
    assert w['paid'] == 24.0
    assert w['valued'] == pytest.approx(0.44 * CAP * 24.0 / 56.0)
    x = led.days[D0 + timedelta(days=2)]
    assert 0 < x.cost_est < x.cost                      # only the share of that charge
    f = D.figures(w)
    assert 'price' in f['basis'] and f['guessed_price_eur'] > 0
    assert D.check_sum(w) == pytest.approx(0, abs=1e-6)


def test_an_estimated_price_counts_but_not_as_paid():
    led = books([charge(0, 20, 29, 99, 24.0, estimated=True)], WEEK)
    w = total(led)
    assert w['paid'] == 0 and w['valued'] == 24.0
    assert w['cost'] == pytest.approx(w['cost_est'])
    assert D.figures(w)['estimated'] is True


def test_many_charges_without_a_price_do_not_push_the_price_up():
    """79 of 80 charges without a price: valued at the mixed price itself, a
    small difference fed on itself until a kWh cost 1.01."""
    charges, reads, odo = [charge(0, 1, 20, 52, 11.5)], [Reading(at(0, 0), 20, 0)], 0
    for i in range(1, 40):
        reads += [Reading(at(i, 7), 90 if i > 1 else 52, odo)]
        odo += 150
        reads += [Reading(at(i, 18), 50 if i > 1 else 12, odo)]
        charges.append(charge(i, 20, 50 if i > 1 else 12, 90, None))
    led = books(charges, reads)
    assert led.price == pytest.approx(11.5 / (0.32 * CAP), rel=0.03)


def test_a_car_with_nothing_but_readings_costs_what_its_country_pays():
    prices = {'AC': 0.36, 'DC': 0.61}
    led = books([], WEEK, price_of=prices.get, co2_of=0.3)
    f = D.figures(total(led, 2, 2))
    assert f['known'] and f['estimated'] and 'country' in f['basis']
    assert f['power_eur'] == pytest.approx(0.24 * CAP / 0.9 * 0.36, abs=0.01)
    assert f['co2_kg'] > 0


def test_only_kilometres_are_enough():
    reads = [Reading(at(0, 8), None, 500), Reading(at(1, 18), None, 560)]
    led = books([], reads, price_of=lambda k, d: 0.25, typical=16.0)
    f = D.figures(total(led))
    assert f['known'] and f['per100'] == pytest.approx(16.0 / 0.9, abs=0.1)
    assert f['power_eur'] == pytest.approx(60 * 0.16 / 0.9 * 0.25, abs=0.01)
    assert f['stock_end_eur'] == 0                      # no debt in a battery nobody saw


# ── the check sum ─────────────────────────────────────────────────────
def _long_run(seed=7, days=120):
    """Four months of driving, charging, rounding to whole percent."""
    import random
    rnd = random.Random(seed)
    soc, odo, reads, charges, paid = 80.0, 1000.0, [], [], 0.0
    for i in range(days):
        reads.append(Reading(at(i, 7), round(soc), round(odo)))
        km = rnd.choice([0, 12, 25, 40, 87])
        soc -= km * 0.21 / CAP * 100 + rnd.uniform(0, 0.8)
        odo += km
        reads.append(Reading(at(i, 18), round(soc), round(odo)))
        if soc < 35:
            to = rnd.choice([80.0, 99.0])
            net = (to - soc) / 100 * CAP
            eur = net / 0.9 * rnd.choice([0.29, 0.39, 0.59])
            paid += eur
            charges.append(charge(i, 20, round(soc), round(to), round(eur, 2), kwh=net / 0.9))
            soc = to
    return charges, reads, paid


def test_paid_and_used_only_differ_by_what_is_in_the_battery():
    charges, reads, paid = _long_run()
    led = books(charges, reads, today=D0 + timedelta(days=130))
    for a, b in ((0, 130), (0, 30), (31, 60), (40, 40), (77, 91)):
        assert D.check_sum(total(led, a, b)) == pytest.approx(0, abs=1e-6), (a, b)
    w = total(led, 0, 130)
    assert w['paid'] == pytest.approx(paid, abs=0.2) and w['valued'] == 0
    assert abs(w['paid'] - w['cost']) < 0.99 * CAP * 0.66       # one battery at most
    # windows add up to the whole
    parts = [total(led, i * 10, i * 10 + 9) for i in range(13)]
    for k in ('cost', 'kwh', 'km', 'paid'):
        assert sum(p[k] for p in parts) == pytest.approx(total(led, 0, 129)[k]), k
    # printed to the cent the columns still add up
    f = D.figures(total(led, 31, 60))
    assert round(f['charged_eur'] + f['assumed_eur'] + f['stock_start_eur'] - f['stock_end_eur'], 2) == f['power_eur']


def test_the_price_stays_among_the_prices_paid():
    charges, reads, _paid = _long_run(seed=3)
    led = books(charges, reads, today=D0 + timedelta(days=130))
    prices = [x.price for x in led.days.values() if x.price is not None]
    assert min(prices) > 0.29 / 0.9 * 0.7 and max(prices) < 0.59 / 0.9 * 1.3


def test_standing_is_told_apart_from_driving():
    reads = WEEK[:3] + [Reading(at(3, 8), 93, 1000), Reading(at(3, 18), 80, 1050)]
    led = books([charge(0, 20, 29, 99, 24.0)], reads)
    w = total(led, 1, 3)
    assert w['park'] == pytest.approx(0.06 * CAP) and w['drive'] == pytest.approx(0.13 * CAP)
    f = D.figures(w)
    assert f['drive_eur'] + f['park_eur'] == pytest.approx(f['power_eur'], abs=0.001)


@pytest.mark.parametrize('entered', (0.6, 0.85, 1.15, 1.6))
def test_a_wrong_battery_size_never_empties_the_books_below_zero(entered):
    """The car reports what it used; the size of the battery somebody entered
    is not the car's. The books stay between nothing and what fits in, every
    window still balances, and the price stays among the prices paid."""
    charges, readings, measured, soc, odo = [], [], {}, 80.0, 1000
    for d in range(60):
        readings.append(D.Reading(at(d, 7), soc, odo))
        odo += 60
        soc -= 20
        readings.append(D.Reading(at(d, 9), soc, odo))
        measured[D0 + timedelta(days=d)] = D.Measured(kwh=0.20 * CAP, km=60, whole=False)
        if soc < 35:
            net = (80 - soc) / 100 * CAP
            charges.append(charge(d, 20, soc, 80, round(net * 0.4, 2), net))
            soc = 80.0
    led = D.compute(charges, readings, CAP * entered, measured=measured)
    paid = [c.cost for c in charges]
    assert all(x.value_end > -1e-6 and x.value_end < 2 * CAP for x in led.days.values())
    for a, b in ((0, 59), (3, 3), (10, 40)):
        assert D.check_sum(total(led, a, b)) == pytest.approx(0, abs=1e-6)
    w = total(led, 0, 59)
    assert w['kwh'] == pytest.approx(60 * 0.20 * CAP)
    near = 0.8 < entered < 1.2                  # an entry 40 % off costs accuracy, not sanity
    assert w['cost'] == pytest.approx(sum(paid), rel=0.15 if near else 0.30)
    if near:
        assert 0.3 < led.price < 0.5


def test_nothing_at_all_is_empty_not_an_error():
    f = D.figures(D._total([], D0, D0, D0))
    assert f['known'] is False and f['total_eur'] == 0 and f['per100'] is None


# ── built-in standard values ──────────────────────────────────────────
def test_every_currency_and_kind_has_a_price():
    from services import charge_prices, typical_values as T, units
    for cur in units.CURRENCIES:
        for cc in ('-', 'DE', 'US', 'JP', 'XX'):
            ac, dc = T.electricity('AC', cc, cur)[0], T.electricity('DC', cc, cur)[0]
            assert ac > 0 and dc > ac, (cur, cc)
            # one table: the estimated price of a charge is the same figure
            assert (ac, dc) == tuple(charge_prices.usual_in(cur, cc, use, date.today())[0]
                                     for use in ('home', 'dc')), (cur, cc)
    assert T.electricity('AC', 'DE', 'EUR') == (0.36, 'DE')
    assert all(T.fuel(cur) for cur in units.CURRENCIES if cur != 'EUR') and T.fuel('EUR') is None
    assert T.electricity('AC', 'SE', 'SEK')[0] == 3.30
    assert T.electricity('AC', 'SE', 'EUR')[0] == pytest.approx(0.30, abs=0.02)


def test_battery_and_consumption_by_model_then_class():
    from services import typical_values as T
    kwh, basis = T.battery('Hyundai', 'Ioniq 5 LR 72,6kWh')
    assert (kwh, basis) == (72.6, 'name')
    assert T.battery('Tesla', 'Model 3')[1] == 'model'
    assert T.battery('', '') == (None, None)
    small, big = T.consumption(25.8, 'Renault', 'Twingo'), T.consumption(93.8, 'Kia', 'EV9')
    assert 11 < small < 15 < 19 < big < 25
    assert 12 <= T.consumption(64.0) <= 20


# ── dates in the page language ────────────────────────────────────────
def test_dates_are_written_in_the_page_language():
    from services.i18n import format_date, format_month
    d = date(2026, 12, 28)
    assert [format_date(d, l) for l in ('de', 'en', 'fr', 'es', 'it', 'nl')] == [
        '28.12.2026', '28 Dec 2026', '28/12/2026', '28/12/2026', '28/12/2026', '28-12-2026']
    assert format_date('2026-12-28', 'de', short=True) == '28.12.'
    assert format_month(d, 'de') == '12/2026' and format_month(d, 'en') == 'Dec 2026'
    assert format_date('not a date', 'de') == 'not a date'
