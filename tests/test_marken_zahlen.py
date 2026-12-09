# -*- coding: utf-8 -*-
"""One test bench for the figures every brand puts in the app.

Why this exists. Three times in a row a wrong figure showed up only at the
owner's: invented odometer readings (a charge "ending at 17:00" that only
carried the hour), two sources mixed in one day, and defaults of one brand
shown for another. Each brand's connector has tests of its own, but each
tests what its author thought of. This file puts every brand through the
SAME questions and pins the answers in one table:

    brand            fixture                                   what is pinned
    ---------------  ----------------------------------------  -------------------------------
    XPENG (app)      xpeng_app/feed.json                       SoC, odometer, range, plug, power,
                                                               a replayed frame, fix time (UTC)
    XPENG (app)      xpeng_app/energy_report.json              China-time days cut at local
                                                               midnight, km of a day from ONE
                                                               source, kWh/100 km
    XPENG (HA)       xpeng_ha/states.json                      SoC, odometer, range, plug,
                                                               charging state word, freshness (UTC)
    Hyundai / Kia    hyundai_kia/vehicles.json                 SoC, odometer in km AND in miles,
                                                               range unit, charging, power
    Renault / Dacia  renault/kamereon.json                     SoC, odometer, range, plug,
                                                               charging code, capture time
    Tesla            tesla/vehicle_data.json                   SoC, odometer and range from MILES,
                                                               plug (door AND latch), power
    Polestar         polestar/states.json                      pypolestar's real models: SoC, odometer
                                                               (m), range, plug, power (W), UTC stamp
    MG               mg/vehicle.json                           saic-ismart-client-ng's real answers:
                                                               SoC in tenths (not the 12 V voltage)
    Smart            smart/vehicle.json                        pySmartHashtag's real parser: exact
                                                               charging word, plug from connection
    Porsche          porsche/vehicle.json                      pyporscheconnectapi's real vehicle
    VW group         vag/vehicle.json                          carconnectivity's real objects, km/mi
    Leapmotor        (fake Mate of test_leapmotor_mate.py)     SoC, odometer, live charge power
    Hyundai/Kia Pleos pleos/snapshot.json                      km, miles, metres, sentinel time

The connectors of the vendor libraries (Polestar, MG, Smart, Porsche, VW group)
are fed the libraries' OWN model objects — only the network is replaced — and
skip where the library is not installed (nothing is invented in their place).
What the answers do not state is listed in ``GAPS`` with its reason, not guessed.

Plus the battery size per car from the offline spec bundle (what every
kWh/100 km and every charge's kWh is derived from).

The fixtures under ``tests/fixtures/marken/<brand>/`` are made-up values in
the SHAPE the vendor's side sends — no identifiers, no places, no names of
cars of a real person. Nothing here talks to a network, and every clock is
fixed (``NOW`` / ``EPOCH``): a test that read the real time would give other
answers at midnight.

Run with:  python3 -m pytest tests/test_marken_zahlen.py -n 2
"""
import io
import json
import os
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FIX = os.path.join(ROOT, 'tests', 'fixtures', 'marken')

#: The fixed clock of this file: 2026-12-07 09:00 UTC.
EPOCH = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc).timestamp()

try:
    from zoneinfo import ZoneInfo
    BERLIN = ZoneInfo('Europe/Berlin')
except Exception:  # pragma: no cover - no tz database
    BERLIN = None


def load(brand, name):
    with open(os.path.join(FIX, brand, name), encoding='utf-8') as fh:
        return json.load(fh)


@pytest.fixture(autouse=True)
def _frozen_clock(monkeypatch):
    """The clock watchdog: whatever reads ``time.time`` in these tests gets
    the fixed moment, so nothing here depends on when the bench runs."""
    monkeypatch.setattr(time, 'time', lambda: EPOCH)


# ═══ The table: brand → fixture → expected figures ════════════════════
# Each row is a question put to a brand's normalisation; the numbers are
# what the owner would read in the app.
EXPECT = {
    'xpeng_app/charging': dict(soc=55, odo=4183, rng=280, plugged=True, charging=True,
                               power=7.2, unit='km'),
    'xpeng_app/parked': dict(soc=61, odo=4183, rng=280, plugged=True, charging=False,
                             power=0.0, unit='km'),
    'xpeng_ha/parked': dict(soc=78, odo=4183, rng=392, plugged=False, charging=False,
                            power=0.0, unit='km'),
    'xpeng_ha/charging': dict(soc=79, odo=4183, rng=392, plugged=True, charging=True,
                              power=11.04, unit='km'),
    'hyundai_kia/eu_km': dict(soc=64, odo=12345, rng=312, plugged=False, charging=False,
                              power=None, unit='km'),
    'hyundai_kia/eu_charging': dict(soc=71, odo=12345, rng=312, plugged=True, charging=True,
                                    power=10.6, unit='km'),
    # 1000 mi = 1609 km, 100 mi = 161 km — stored is always km
    'hyundai_kia/us_miles': dict(soc=50, odo=1609, rng=161, plugged=False, charging=False,
                                 power=None, unit='mi'),
    'hyundai_kia/us_range_without_unit': dict(soc=50, odo=1609, rng=161, plugged=False,
                                              charging=False, power=None, unit='mi'),
    'renault/charging': dict(soc=63, odo=12345, rng=260, plugged=True, charging=True,
                             power=None, unit=None),
    'renault/parked': dict(soc=41, odo=12345, rng=170, plugged=False, charging=False,
                           power=None, unit=None),
    # Tesla: 10000 mi = 16093 km, 200 mi = 321 km; kW as the car says
    'tesla/charging': dict(soc=55, odo=16093, rng=321, plugged=True, charging=True,
                           power=11.0, unit=None),
    'tesla/parked': dict(soc=55, odo=16093, rng=321, plugged=False, charging=False,
                         power=0.0, unit=None),
    'tesla/complete': dict(soc=90, odo=16093, rng=514, plugged=True, charging=False,
                           power=0.0, unit=None),
    'tesla/door_open_no_cable': dict(soc=55, odo=16093, rng=321, plugged=False, charging=False,
                                     power=0.0, unit=None),
    # Polestar: odometer in metres cut to km, SoC rounded, power in W -> kW
    'polestar/charging': dict(soc=55, odo=4183, rng=281, plugged=True, charging=True,
                              power=11.04, unit=None),
    'polestar/parked': dict(soc=80, odo=4183, rng=400, plugged=False, charging=False,
                            power=0.0, unit=None),
    'polestar/paused': dict(soc=70, odo=4183, rng=350, plugged=True, charging=False,
                            power=0.0, unit=None),
    'polestar/no_grpc_charging': dict(soc=55, odo=4183, rng=280, plugged=True, charging=True,
                                      power=None, unit=None),
    'polestar/no_grpc_parked': dict(soc=80, odo=4183, rng=400, plugged=False, charging=False,
                                    power=None, unit=None),
    # MG: SoC from bmsPackSOCDsp / 10; mileage and range in tenths of a km
    'mg/charging': dict(soc=64, odo=12345, rng=312, plugged=True, charging=True,
                        power=None, unit=None),
    'mg/dc_charging': dict(soc=64, odo=12345, rng=312, plugged=True, charging=True,
                           power=None, unit=None),
    'mg/parked': dict(soc=80, odo=12345, rng=312, plugged=False, charging=False,
                      power=None, unit=None),
    'mg/plugged_idle': dict(soc=80, odo=12345, rng=312, plugged=True, charging=False,
                            power=None, unit=None),
    'mg/no_value_marker': dict(soc=None, odo=12345, rng=312, plugged=False, charging=False,
                               power=None, unit=None),
    # Smart: only the words CHARGING / DC_CHARGING mean energy flows
    'smart/ac_charging': dict(soc=55, odo=12345, rng=180, plugged=True, charging=True,
                              power=None, unit=None),
    'smart/parked': dict(soc=64, odo=12345, rng=250, plugged=False, charging=False,
                         power=None, unit=None),
    'smart/plugged_idle': dict(soc=64, odo=12345, rng=250, plugged=True, charging=False,
                               power=None, unit=None),
    'smart/waiting_for_charging': dict(soc=64, odo=12345, rng=250, plugged=True, charging=False,
                                       power=None, unit=None),
    'smart/dc_charging': dict(soc=40, odo=12345, rng=140, plugged=True, charging=True,
                              power=None, unit=None),
    # Porsche: kilometres and percent as sent
    'porsche/bev': dict(soc=64, odo=12345, rng=312, plugged=False, charging=False,
                        power=None, unit=None),
    # VW group: carconnectivity names the unit; stored is km
    'vag/charging_km': dict(soc=55, odo=12345, rng=280, plugged=False, charging=True,
                            power=11.0, unit='km'),
    'vag/off_km': dict(soc=61, odo=12345, rng=300, plugged=False, charging=False,
                       power=0.0, unit='km'),
    'vag/ready_for_charging': dict(soc=61, odo=12345, rng=300, plugged=False, charging=False,
                                   power=0.0, unit='km'),
    'vag/us_miles': dict(soc=50, odo=1609, rng=161, plugged=False, charging=False,
                         power=0.0, unit='mi'),
    'vag/state_unknown_power_flowing': dict(soc=55, odo=12345, rng=280, plugged=False,
                                            charging=True, power=7.2, unit='km'),
    # Leapmotor via Mate: newest SoC of its exports, highest odometer, live card while charging
    'leapmotor_mate/idle': dict(soc=71, odo=10261, rng=None, plugged=False, charging=False,
                                power=None, unit='km'),
    'leapmotor_mate/charging_now': dict(soc=43, odo=10261, rng=None, plugged=True, charging=True,
                                        power=10.8, unit='km'),
    # Pleos (Kia/Hyundai/Genesis official API)
    'pleos/eu_charging': dict(soc=71, odo=12345, rng=312, plugged=True, charging=True,
                              power=None, unit='km'),
    'pleos/eu_parked': dict(soc=64, odo=12345, rng=312, plugged=False, charging=False,
                            power=None, unit='km'),
    'pleos/us_miles': dict(soc=50, odo=1609, rng=161, plugged=False, charging=False,
                           power=None, unit='mi'),
    'pleos/odometer_in_meters': dict(soc=50, odo=12345, rng=100, plugged=False, charging=False,
                                     power=None, unit=None),
}

#: What no answer states and the code therefore does NOT claim — each with the
#: reason it is left open instead of guessed. A figure moves out of this table
#: only together with a sample the vendor really sent.
GAPS = {
    ('tesla', 'timestamp'): 'vehicle_state.timestamp is epoch MILLISECONDS; last_updated keeps the '
                            'raw text and no code reads it as a time, so no zone is claimed.',
    ('tesla', 'range'): 'battery_range is the RATED range in miles, whatever the car shows; the '
                        'API names no other unit, so only the mile conversion is pinned.',
    ('polestar', 'plug_without_grpc'): 'The Polestar 2 does not serve the gRPC battery; there the '
                                       'plug is only known while charging, never "plugged, idle".',
    ('mg', 'power'): 'realtimePower has no unit in the library; the figure is not forwarded '
                     'until a real answer shows whether it is 0.1 kW or W.',
    ('mg', 'time'): 'statusTime is not forwarded: the library does not say whether it is '
                    'seconds or milliseconds, nor the zone.',
    ('mg', 'region_url'): 'REGION_URLS differs from the library default gateway; unverifiable '
                          'without an account, so left as it is.',
    ('smart', 'time'): 'The library turns updateTime into a naive datetime without naming a zone; '
                       'captured_at is not forwarded.',
    ('porsche', 'charging'): 'CHARGING_SUMMARY.mode (OFF/DIRECT/PROFILE) is the chosen charge MODE, '
                             'not a state, and the library has no charging state: no sample '
                             'tells "charging" from "mode DIRECT, idle", so is_charging stays '
                             'unclaimed.',
    ('porsche', 'missing_soc'): 'The library answers 0 for a missing BATTERY_LEVEL; a 0 % reading '
                                'cannot be told from "no value".',
    ('vag', 'plug'): 'No plug state is read from carconnectivity (charging.connector); is_plugged_in '
                     'stays False for this group.',
    ('leapmotor_mate', 'unit'): 'Mate exports carry no distance unit; km is assumed.',
    ('pleos', 'power'): 'Pleos serves no charging power (stated by the vendor).',
}


def check(key, st):
    """Put one status against its row of the table."""
    want = EXPECT[key]
    got = dict(soc=st.soc_percent, odo=st.odometer_km, rng=st.estimated_range_km,
               plugged=st.is_plugged_in, charging=st.is_charging,
               power=st.charge_power_kw, unit=st.distance_unit)
    assert got == want, '%s: %r != %r' % (key, got, want)


# ═══ XPENG app: the live feed ═════════════════════════════════════════
def _live_state():
    from services import xpeng_app_live as live
    feed = load('xpeng_app', 'feed.json')
    clock = {'t': EPOCH}
    st = live.LiveState(feed['vin'], clock=lambda: clock['t'])
    return feed, clock, st


def test_xpeng_app_feed_charging_frame():
    feed, clock, st = _live_state()
    assert st.apply_frame(json.dumps(feed['frames'][0]['frame'])) == 'state'
    s = st.to_status()
    check('xpeng_app/charging', s)
    assert s.est_charge_duration_min == 95 and s.charge_limit_ac == 90
    # the time of the data is the (fixed) clock, in UTC with an offset
    assert s.last_updated == '2026-12-07T09:00:00+00:00'
    assert s.captured_at == datetime.fromtimestamp(EPOCH, timezone.utc)
    assert s.location_last_updated_at == datetime.fromtimestamp(EPOCH, timezone.utc)
    assert (s.location_lat, s.location_lon) == (10.0, 20.0)


def test_xpeng_app_feed_parked_frame_keeps_odometer_and_range_of_the_first():
    feed, clock, st = _live_state()
    st.apply_frame(feed['frames'][0]['frame'])
    clock['t'] += feed['frames'][1]['at']
    assert st.apply_frame(feed['frames'][1]['frame']) == 'state'
    s = st.to_status()
    check('xpeng_app/parked', s)
    # the old position stays, and says how old it is
    assert s.raw_data['fix_age_s'] == 600
    assert s.est_charge_duration_min is None          # not charging: no ETA


def test_xpeng_app_replayed_frame_is_ignored_as_a_whole():
    feed, clock, st = _live_state()
    st.apply_frame(feed['frames'][0]['frame'])
    assert st.apply_frame(feed['stale_replay']) == 'replay'
    s = st.to_status()
    assert s.odometer_km == 4183 and s.soc_percent == 55   # nothing of the old frame


# ═══ XPENG app: the energy report in China time ═══════════════════════
def _report():
    doc = load('xpeng_app', 'energy_report.json')
    from services import energy_days as ed
    P = datetime.fromisoformat
    rows = []
    for r in doc['rows']:
        upd = P(r['source_updated_at'])
        rest = {k: v for k, v in r.items() if k not in ('day', 'source_updated_at')}
        rows.append(NS(day=date.fromisoformat(r['day']), categories_json=None, source='xpeng_web',
                       source_updated_at=upd, imported_at=upd, **rest))
    odo = ed.Odometer([(P(t), k) for t, k in doc['odometer']])
    return doc, ed, rows, odo


@pytest.mark.skipif(BERLIN is None, reason='no time zone database')
def test_xpeng_report_days_are_china_days_cut_at_local_midnight():
    doc, ed, rows, odo = _report()
    # a vendor day is a calendar day in UTC+8: 17:00 to 17:00 here in winter,
    # 18:00 to 18:00 in summer
    assert ed.vendor_window(date(2026, 12, 3), tz=BERLIN) == (datetime(2026, 12, 2, 17),
                                                              datetime(2026, 12, 3, 17))
    assert ed.vendor_window(date(2026, 7, 1), tz=BERLIN) == (datetime(2026, 6, 30, 18),
                                                             datetime(2026, 7, 1, 18))
    days = ed.calendar_days(rows, odo, now=datetime.fromisoformat(doc['now']), tz=BERLIN)
    assert [d.day for d in days] == [date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)]
    first, whole, last = days
    # 03.12. is a whole local day: the odometer covers it (1012 → 1045)
    assert (whole.km, whole.km_source) == (33.0, 'odometer')
    assert whole.provisional is False and whole.window_label is None
    # kWh: 70 % of the first vendor day's driving + 25 % of the second's
    assert whole.kwh_drive == 7.54 and whole.kwh_park == 1.89 and whole.kwh_total == 9.43
    assert whole.kwh_recovered == 1.93
    assert whole.kwh_per_100km == 28.6                       # 9.43 / 33 × 100
    assert whole.kwh_per_100km == ed.per100(whole.kwh_total, whole.km)
    # the evening of 02.12. is the vendor's km, never the odometer's: a day the
    # odometer does not cover whole has ONE source, the vendor
    assert (first.km, first.km_source, first.provisional) == (12.0, 'vendor', False)
    assert first.window_label == '02.12. 17:00 – 03.12. 00:00'
    # 04.12. waits for its vendor day: provisional, no average claimed
    assert last.provisional is True and last.kwh_per_100km is None
    assert last.km == 15.0


@pytest.mark.skipif(BERLIN is None, reason='no time zone database')
def test_xpeng_report_a_charge_with_only_the_hour_is_no_odometer_reading():
    """The hour of a charge's end is not a minute: "17:00" for a charge that
    ended at 16:20 put the vendor day's edge on the wrong side of a drive."""
    from services import energy_days as ed
    charge = NS(odometer=1000, date=date(2026, 12, 2), charge_hour=15, charge_start_min=35,
                charge_end_hour=17, charge_end_min=0, needs_review=False)
    assert ed.charge_samples(charge) == [(datetime(2026, 12, 2, 15, 35), 1000)]
    charge.charge_end_min = 20
    assert len(ed.charge_samples(charge)) == 2


def test_the_average_is_the_sum_of_kwh_over_the_sum_of_km():
    from services import energy_days as ed
    doc, _, rows, _ = _report()
    s = ed.summarize(rows)
    assert s['km'] == 60.0 and s['kwh_total'] == 17.5
    assert s['kwh_per_100km'] == 29.2                        # 17.5 / 60, not the vendor's mean
    assert s['kwh_per_100km'] == round(s['kwh_total'] / s['km'] * 100, 1)


# ═══ XPENG via Home Assistant ═════════════════════════════════════════
def _ha_status(monkeypatch, states):
    from services.vehicle import connector_homeassistant as H

    class Ctx:
        def __init__(self, r):
            self.r = r

        def __enter__(self):
            return self.r

        def __exit__(self, *a):
            return False

    def fake(req, timeout=None):
        body = {'message': 'API running.'} if req.full_url.endswith('/api/') else states
        return Ctx(io.BytesIO(json.dumps(body).encode()))

    monkeypatch.setattr(urllib.request, 'urlopen', fake)
    monkeypatch.setattr(H, '_now', lambda: EPOCH)
    return H.HomeAssistantConnector({'username': 'http://10.0.0.5:8123', 'password': 't',
                                     'vin': 'xpeng_g6'}).get_status()


@pytest.mark.parametrize('case', ['parked', 'charging'])
def test_xpeng_ha_states(monkeypatch, case):
    doc = load('xpeng_ha', 'states.json')
    s = _ha_status(monkeypatch, doc[case])
    check('xpeng_ha/' + case, s)
    # freshness is the integration's own "last data" stamp, normalised to UTC —
    # not the time Home Assistant wrote the state
    assert s.raw_data['entities']['soc'] == 'sensor.xpeng_g6_battery'
    stamp = s.captured_at if isinstance(s.captured_at, datetime) else None
    if stamp is not None:
        assert stamp.utcoffset() == timedelta(0)
        assert stamp.isoformat().startswith('2026-11-10T14:03:12')


def test_xpeng_ha_the_target_and_the_range_added_are_not_soc_or_range(monkeypatch):
    doc = load('xpeng_ha', 'states.json')
    s = _ha_status(monkeypatch, doc['parked'])
    # "max charge 90 %" is a limit, "last charge range added 120 km" is an
    # amount: neither is the car's state of charge or range
    assert s.soc_percent == 78 and s.estimated_range_km == 392


def test_xpeng_ha_miles_are_stored_as_km(monkeypatch):
    doc = load('xpeng_ha', 'states.json')
    states = json.loads(json.dumps(doc['parked']))
    for st in states:
        if st['entity_id'] == 'sensor.xpeng_g6_odometer':
            st['state'] = '2500'
            st['attributes']['unit_of_measurement'] = 'mi'
    s = _ha_status(monkeypatch, states)
    assert s.odometer_km == 4023                              # 2500 mi × 1.609344, cut like every connector


# ═══ Hyundai / Kia ════════════════════════════════════════════════════
def _kia_status(attrs, region='EU'):
    from services.vehicle import connector_hyundai_kia as K
    vehicle = NS(**{k: v for k, v in attrs.items()})
    # the attributes the SDK always has, set or not
    defaults = dict(front_left_door_is_open=False, front_right_door_is_open=False,
                    back_left_door_is_open=False, back_right_door_is_open=False,
                    trunk_is_open=False, hood_is_open=False, tire_pressure_all_warning_is_on=False,
                    tire_pressure_front_left_warning_is_on=False,
                    tire_pressure_front_right_warning_is_on=False,
                    tire_pressure_rear_left_warning_is_on=False,
                    tire_pressure_rear_right_warning_is_on=False,
                    steering_wheel_heater_is_on=False, back_window_heater_is_on=False,
                    defrost_is_on=False, id='car-1', data=None)
    for k, v in defaults.items():
        if not hasattr(vehicle, k):
            setattr(vehicle, k, v)
    if vehicle.location_last_updated_at:
        vehicle.location_last_updated_at = datetime.fromisoformat(vehicle.location_last_updated_at)
    conn = K.KiaConnector({'username': 'owner@example.invalid', 'password': 'x', 'region': region})
    conn._ensure_auth = lambda: None
    conn._get_manager = lambda: NS(update_vehicle_with_cached_state=lambda _id: None)
    conn._get_vehicle = lambda: vehicle
    return conn.get_status()


@pytest.mark.parametrize('case', ['eu_km', 'eu_charging', 'us_miles', 'us_range_without_unit'])
def test_hyundai_kia_vehicle(case):
    doc = load('hyundai_kia', 'vehicles.json')
    s = _kia_status(doc[case], region='US' if case.startswith('us') else 'EU')
    check('hyundai_kia/' + case, s)
    assert s.vehicle_model == 'IONIQ 5'
    assert s.battery_12v_percent == 88 and s.battery_soh_percent == 97


def test_hyundai_kia_a_car_without_unit_in_the_us_cloud_is_in_miles():
    doc = load('hyundai_kia', 'vehicles.json')
    attrs = dict(doc['us_miles'], odometer_unit=None, ev_driving_range_unit=None)
    s = _kia_status(attrs, region='US')
    assert s.odometer_km == 1609 and s.distance_unit == 'mi'


def test_hyundai_kia_a_car_without_unit_in_the_eu_cloud_is_in_km():
    doc = load('hyundai_kia', 'vehicles.json')
    attrs = dict(doc['eu_km'], odometer_unit=None, ev_driving_range_unit=None)
    s = _kia_status(attrs, region='EU')
    assert s.odometer_km == 12345 and s.estimated_range_km == 312


def test_hyundai_kia_the_fix_time_is_the_librarys_own_and_carries_an_offset():
    doc = load('hyundai_kia', 'vehicles.json')
    s = _kia_status(doc['eu_km'])
    assert s.location_last_updated_at == datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)


# ═══ Renault / Dacia ═════════════════════════════════════════════════
@pytest.fixture
def renault(monkeypatch, tmp_path):
    """Only the network is replaced; renault-api's own schemas parse what
    Kamereon sends, so a misread field name fails here as it did for an owner."""
    pytest.importorskip('renault_api')
    from renault_api.renault_session import RenaultSession
    from renault_api.kamereon import schemas
    from services.vehicle import connector_renault as cr

    doc = load('renault', 'kamereon.json')
    vin = doc['vin']
    monkeypatch.setattr(cr, 'STATE_DIR', str(tmp_path / 'renault'))
    state = {'battery': doc['battery_status']}

    def data(attrs):
        return schemas.KamereonVehicleDataResponseSchema.load(
            {'data': {'type': 'Car', 'id': vin, 'attributes': attrs}})

    async def login(self, login_id, password):
        return None

    async def get_person(self):
        return schemas.KamereonPersonResponseSchema.load({'accounts': [
            {'accountId': 'acc-myr', 'accountType': 'MYRENAULT', 'accountStatus': 'ACTIVE'}]})

    async def get_account_vehicles(self, account_id):
        return schemas.KamereonVehiclesResponseSchema.load({
            'accountId': account_id, 'country': 'FR', 'vehicleLinks': [{'vin': vin, 'vehicleDetails': {
                'vin': vin, 'model': {'code': 'XCB1VE', 'label': 'MEGANE E-TECH', 'group': '971'}}}]})

    async def get_vehicle_details(self, account_id, v):
        return schemas.KamereonVehicleDetailsResponseSchema.load({
            'vin': vin, 'model': {'code': 'XCB1VE', 'label': 'MEGANE E-TECH', 'group': '971'}})

    async def http_request(self, method, endpoint, json=None, *, schema=None):
        last = endpoint.split('?')[0].rstrip('/').rsplit('/', 1)[-1]
        return data({'battery-status': state['battery'], 'cockpit': doc['cockpit'],
                     'location': doc['location']}[last])

    monkeypatch.setattr(RenaultSession, 'login', login)
    monkeypatch.setattr(RenaultSession, 'get_person', get_person)
    monkeypatch.setattr(RenaultSession, 'get_account_vehicles', get_account_vehicles)
    monkeypatch.setattr(RenaultSession, 'get_vehicle_details', get_vehicle_details)
    monkeypatch.setattr(RenaultSession, 'http_request', http_request)
    return cr, state, doc


@pytest.mark.parametrize('case,body', [('charging', 'battery_status'), ('parked', 'battery_parked')])
def test_renault_status(renault, case, body):
    cr, state, doc = renault
    state['battery'] = doc[body]
    s = cr.RenaultConnector({'username': 'owner@example.invalid', 'password': 'pw',
                             'locale': 'fr_FR', 'vin': ''}).get_status()
    check('renault/' + case, s)
    assert (s.location_lat, s.location_lon) == (10.0, 20.0)
    assert s.vehicle_model == 'MEGANE E-TECH'
    # the car's own capture time is the position's stamp (UTC), not the poll
    assert str(s.captured_at).startswith('2026-12-07')


@pytest.mark.parametrize('code,charging', [(0.0, False), (0.1, False), (0.2, False),
                                           (0.3, False), (0.4, False), (1.0, True)])
def test_renault_only_charge_in_progress_is_charging(renault, code, charging):
    cr, state, doc = renault
    state['battery'] = dict(doc['battery_status'], chargingStatus=code)
    s = cr.RenaultConnector({'username': 'owner@example.invalid', 'password': 'pw',
                             'locale': 'fr_FR', 'vin': ''}).get_status()
    assert s.is_charging is charging and s.is_plugged_in is True


# ═══ Tesla ════════════════════════════════════════════════════════════
def _tesla_status(case, **patch):
    from services.vehicle import connector_tesla as T
    doc = load('tesla', 'vehicle_data.json')
    data = json.loads(json.dumps(doc['common']))
    data['charge_state'] = dict(doc[case], **patch)

    class Car:
        def get_vehicle_data(self):
            return data

    conn = T.TeslaConnector({'username': 'owner@example.invalid', 'password': 'x'})
    conn._vehicle = Car()
    return conn.get_status()


@pytest.mark.parametrize('case', ['charging', 'parked', 'complete', 'door_open_no_cable'])
def test_tesla_vehicle_data(case):
    s = _tesla_status(case)
    check('tesla/' + case, s)
    assert s.vehicle_model == 'Tesla Model 3' and s.charge_limit_ac == 90


def test_tesla_a_plug_needs_the_port_door_open_and_the_latch_engaged():
    # an open door alone (nothing plugged in) is no plug; a latch alone neither
    assert _tesla_status('door_open_no_cable').is_plugged_in is False
    assert _tesla_status('parked', charge_port_latch='Engaged').is_plugged_in is False


@pytest.mark.parametrize('state', ['Starting', 'Stopped', 'NoPower', 'Complete', 'Disconnected'])
def test_tesla_only_the_word_charging_is_charging(state):
    assert _tesla_status('charging', charging_state=state).is_charging is False


@pytest.mark.parametrize('car_type,label', [('model3', 'Tesla Model 3'), ('modely', 'Tesla Model Y'),
                                            ('models', 'Tesla Model S'), ('modelx', 'Tesla Model X')])
def test_tesla_model_label(car_type, label):
    from services.vehicle import connector_tesla as T
    doc = load('tesla', 'vehicle_data.json')
    data = json.loads(json.dumps(doc['common']))
    data['charge_state'] = doc['parked']
    data['vehicle_config'] = {'car_type': car_type}
    conn = T.TeslaConnector({'username': 'owner@example.invalid', 'password': 'x'})
    conn._vehicle = NS(get_vehicle_data=lambda: data)
    assert conn.get_status().vehicle_model == label


# ═══ Polestar (pypolestar's own models) ═══════════════════════════════
def _polestar_status(monkeypatch, case, grpc=True, target=True):
    pytest.importorskip('pypolestar')
    from pypolestar import PolestarApi
    from pypolestar import const as C
    from pypolestar.enum import (ChargeTargetLevelSettingType, ChargingConnectionStatus,
                                 ChargingStatus, ChargingType)
    from pypolestar.grpc_models import GrpcBatteryData, GrpcTargetSocData
    from services.vehicle import connector_polestar as P

    doc = load('polestar', 'states.json')
    vin = doc['vin']
    held = {C.CAR_INFO_DATA: doc['info'], C.TELEMATICS_DATA: doc['telematics']['parked' if case in ('parked', 'paused') else 'charging']}
    if grpc:
        g = doc['grpc'][case if case in doc['grpc'] else 'charging']
        held[C.GRPC_BATTERY_DATA] = GrpcBatteryData(
            charger_connection_status=ChargingConnectionStatus[g['charger_connection_status']],
            charging_status=ChargingStatus[g['charging_status']],
            battery_charge_level_percentage=g['battery_charge_level_percentage'],
            estimated_distance_to_empty_km=g['estimated_distance_to_empty_km'],
            estimated_charging_time_to_full_minutes=g['estimated_charging_time_to_full_minutes'],
            charging_power_watts=g['charging_power_watts'],
            charging_current_amps=g['charging_current_amps'],
            charging_voltage_volts=g['charging_voltage_volts'],
            charging_type=ChargingType[g['charging_type']],
            average_energy_consumption_kwh_per_100km=None,
            estimated_charging_time_minutes_to_target_distance=None,
            estimated_charging_time_minutes_to_minimum_soc=None,
            timestamp=datetime.fromtimestamp(EPOCH, timezone.utc))
        if target:
            held[C.GRPC_TARGET_SOC_DATA] = GrpcTargetSocData(
                battery_charge_target_level=doc['target_soc'],
                charge_target_level_setting_type=ChargeTargetLevelSettingType.CHARGE_TARGET_LEVEL_SETTING_TYPE_UNSPECIFIED,
                pending_battery_charge_target_level=None,
                pending_charge_target_level_setting_type=ChargeTargetLevelSettingType.CHARGE_TARGET_LEVEL_SETTING_TYPE_UNSPECIFIED)

    async def async_init(self, verbose=False):
        self.available_vins.add(vin)
        self.data_by_vin[vin].update(held)

    async def update_latest_data(self, v, **kw):
        return None

    async def async_logout(self):
        return None

    monkeypatch.setattr(PolestarApi, 'async_init', async_init)
    monkeypatch.setattr(PolestarApi, 'update_latest_data', update_latest_data)
    monkeypatch.setattr(PolestarApi, 'async_logout', async_logout)
    return P.PolestarConnector({'username': 'owner@example.invalid', 'password': 'pw', 'vin': ''}).get_status()


@pytest.mark.parametrize('case', ['charging', 'parked', 'paused'])
def test_polestar_with_grpc(monkeypatch, case):
    s = _polestar_status(monkeypatch, case)
    check('polestar/' + case, s)
    assert s.vehicle_model == 'Polestar 4'              # the library splits "Polestar4"
    # the car's own stamp, aware UTC (the library builds it from epoch seconds)
    assert s.captured_at == datetime.fromtimestamp(EPOCH, timezone.utc)
    assert s.charge_limit_ac == 90 and s.charge_limit_dc == 90      # a percent, not amps


@pytest.mark.parametrize('case', ['charging', 'parked'])
def test_polestar_without_grpc_reads_graphql_only(monkeypatch, case):
    s = _polestar_status(monkeypatch, case, grpc=False)
    check('polestar/no_grpc_' + case, s)
    assert s.charge_limit_ac is None
    # the stamp is the GraphQL battery's own
    assert s.captured_at == datetime.fromtimestamp(EPOCH, timezone.utc)


def test_polestar_range_is_the_distance_to_empty_not_a_charging_time(monkeypatch):
    # the old connector stored estimated_charging_time_minutes_to_target_distance
    s = _polestar_status(monkeypatch, 'charging')
    assert s.estimated_range_km == 281 and s.est_charge_duration_min == 95


# ═══ MG (saic-ismart-client-ng's own answers) ═════════════════════════
def _mg_status(monkeypatch, case, **mgmt_patch):
    pytest.importorskip('saic_ismart_client_ng')
    from saic_ismart_client_ng.api.vehicle.schema import (BasicVehicleStatus, VehicleListResp,
                                                          VehicleStatusResp, VinInfo)
    from saic_ismart_client_ng.api.vehicle_charging.schema import ChrgMgmtData, ChrgMgmtDataResp
    from services.vehicle import connector_mg as M

    doc = load('mg', 'vehicle.json')

    class Api:
        def __init__(self, config):
            self.config = config

        async def login(self):
            return None

        async def vehicle_list(self):
            return VehicleListResp(vinList=[VinInfo(**v) for v in doc['vinList']])

        async def get_vehicle_status(self, vin):
            return VehicleStatusResp(basicVehicleStatus=BasicVehicleStatus(**doc['status']['basicVehicleStatus']))

        async def get_vehicle_charging_management_data(self, vin):
            return ChrgMgmtDataResp(chrgMgmtData=ChrgMgmtData(**dict(doc['mgmt'][case], **mgmt_patch)))

    monkeypatch.setattr(M, 'SaicApi', Api)
    return M.MGConnector({'username': 'owner@example.invalid', 'password': 'pw'}).get_status()


@pytest.mark.parametrize('case', ['charging', 'dc_charging', 'parked', 'plugged_idle', 'no_value_marker'])
def test_mg_answers(monkeypatch, case):
    s = _mg_status(monkeypatch, case)
    check('mg/' + case, s)
    assert s.vehicle_model == 'MG4 Electric'


def test_mg_the_12v_voltage_is_not_the_state_of_charge(monkeypatch):
    # batteryVoltage 126 (12.6 V) used to be stored as "SoC 126"
    s = _mg_status(monkeypatch, 'parked')
    assert s.soc_percent == 80


@pytest.mark.parametrize('code,charging', [(0, False), (1, True), (2, False), (3, True), (4, False),
                                           (5, False), (6, False), (7, False), (8, False),
                                           (9, False), (10, True), (11, True), (12, True),
                                           (13, False)])
def test_mg_charging_codes_are_the_librarys_charging_members(monkeypatch, code, charging):
    s = _mg_status(monkeypatch, 'parked', bmsChrgSts=code)
    assert s.is_charging is charging


# ═══ Smart (pySmartHashtag's own parser) ══════════════════════════════
def _smart_status(monkeypatch, case, soc_unit_free=True):
    pytest.importorskip('pysmarthashtag')
    from unittest.mock import MagicMock
    from pysmarthashtag.vehicle.vehicle import SmartVehicle
    from services.vehicle import connector_smart as S

    doc = load('smart', 'vehicle.json')
    c = doc['cases'][case]
    state = {'vehicleStatus': {'updateTime': doc['update_time_ms'], 'additionalVehicleStatus': {
        'maintenanceStatus': {'odometer': doc['odometer']},
        'electricVehicleStatus': {'chargeLevel': c['chargeLevel'], 'distanceToEmptyOnBatteryOnly': c['range'],
                                  'chargerState': c['chargerState'], 'statusOfChargerConnection': c['conn']}}}}
    car = SmartVehicle(MagicMock(), doc['base'], state)

    class Account:
        def __init__(self, username, password):
            self.vehicles = {}

        async def get_vehicles(self):
            self.vehicles = {car.vin: car}

        async def get_vehicle_information(self, vin):
            return None

    monkeypatch.setattr(S, 'SmartAccount', Account)
    return S.SmartConnector({'username': 'owner@example.invalid', 'password': 'pw'}).get_status()


@pytest.mark.parametrize('case', ['ac_charging', 'parked', 'plugged_idle', 'waiting_for_charging', 'dc_charging'])
def test_smart_vehicle(monkeypatch, case):
    s = _smart_status(monkeypatch, case)
    check('smart/' + case, s)
    assert s.vehicle_model == 'Smart #1 Premium'


def test_smart_not_charging_contains_the_word_charging_but_is_not_charging(monkeypatch):
    # "NOT_CHARGING" / "WAITING_FOR_CHARGING" read as charging with a substring test
    assert _smart_status(monkeypatch, 'parked').is_charging is False
    assert _smart_status(monkeypatch, 'waiting_for_charging').is_charging is False


# ═══ Porsche (pyporscheconnectapi's own vehicle) ══════════════════════
def _porsche_status(monkeypatch, case):
    pytest.importorskip('pyporscheconnectapi')
    from unittest.mock import AsyncMock, MagicMock
    from pyporscheconnectapi.vehicle import PorscheVehicle
    from services.vehicle import connector_porsche as PC

    car = PorscheVehicle(MagicMock(), data=load('porsche', 'vehicle.json')[case])
    car.get_stored_overview = AsyncMock()

    class Account:
        def __init__(self, username, password):
            pass

        async def get_vehicles(self):
            return [car]

    monkeypatch.setattr(PC, 'PorscheConnectAccount', Account)
    return PC.PorscheConnector({'username': 'owner@example.invalid', 'password': 'pw'}).get_status()


def test_porsche_vehicle(monkeypatch):
    s = _porsche_status(monkeypatch, 'bev')
    # the charging flag and the plug are GAPS (see GAPS): not pinned here
    want = EXPECT['porsche/bev']
    assert (s.soc_percent, s.odometer_km, s.estimated_range_km) == (want['soc'], want['odo'], want['rng'])
    assert s.vehicle_model == 'Taycan' and s.charge_power_kw is None


# ═══ VW group (carconnectivity's own objects) ═════════════════════════
def _vag_status(monkeypatch, tmp_path, case):
    pytest.importorskip('carconnectivity')
    import config
    from carconnectivity.charging import Charging
    from carconnectivity.drive import ElectricDrive
    from carconnectivity.garage import Garage
    from carconnectivity.units import Length, Power
    from carconnectivity.vehicle import ElectricVehicle
    from services.vehicle import connector_vag as V

    c = load('vag', 'vehicle.json')[case]
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    car = ElectricVehicle(vin='WVW00000000000001', garage=Garage(parent=None))
    now = datetime.fromtimestamp(EPOCH, timezone.utc)
    drive = ElectricDrive(drive_id='primary', drives=car.drives)
    drive.level._set_value(c['soc'], measured=now)
    drive.range._set_value(c['range'], unit=Length(c['range_unit']), measured=now)
    car.drives.add_drive(drive)
    car.odometer._set_value(c['odometer'], unit=Length(c['odometer_unit']), measured=now)
    if c['state']:
        car.charging.state._set_value(Charging.ChargingState[c['state']], measured=now)
    car.charging.power._set_value(c['power'], unit=Power.KW, measured=now)
    monkeypatch.setattr(V.VAGConnector, '_find_vehicle', lambda self: car)
    return V.VWConnector({'username': 'owner@example.invalid', 'password': 'pw'}).get_status()


@pytest.mark.parametrize('case', ['charging_km', 'off_km', 'ready_for_charging', 'us_miles',
                                  'state_unknown_power_flowing'])
def test_vag_vehicle(monkeypatch, tmp_path, case):
    check('vag/' + case, _vag_status(monkeypatch, tmp_path, case))


# ═══ Leapmotor via Mate (the fake Mate of its own test file) ══════════
@pytest.fixture
def mate():
    sys.path.insert(0, os.path.join(ROOT, 'tests'))
    import test_leapmotor_mate as TM
    TM.M._SESSIONS.clear()
    m = TM.FakeMate()
    yield m
    m.close()
    TM.M._SESSIONS.clear()


@pytest.mark.parametrize('charging,key', [(False, 'idle'), (True, 'charging_now')])
def test_leapmotor_mate_status(mate, charging, key):
    from services.vehicle import connector_leapmotor_mate as LM
    mate.charging = charging
    s = LM.LeapmotorMateConnector({'username': mate.url, 'password': ''}).get_status()
    check('leapmotor_mate/' + key, s)


# ═══ Pleos (Kia / Hyundai / Genesis official API) ═════════════════════
@pytest.mark.parametrize('case', ['eu_charging', 'eu_parked', 'us_miles', 'odometer_in_meters'])
def test_pleos_snapshot(case):
    from services.vehicle import connector_pleos as PL
    doc = load('pleos', 'snapshot.json')
    s = PL.KiaPleosConnector({'username': 'id', 'password': 'secret'})._to_status(doc[case], doc['car'])
    check('pleos/' + case, s)


def test_pleos_remain_time_sentinel_is_no_charge_time():
    from services.vehicle import connector_pleos as PL
    doc = load('pleos', 'snapshot.json')
    c = PL.KiaPleosConnector({'username': 'id', 'password': 'secret'})
    assert c._to_status(doc['eu_parked'], doc['car']).est_charge_duration_min is None
    assert c._to_status(doc['eu_charging'], doc['car']).est_charge_duration_min == 54
    assert c._to_status(doc['eu_charging'], doc['car']).last_updated == '2026-12-07T09:00:00Z'


# ═══ What is left open, and why ═══════════════════════════════════════
def test_every_gap_names_its_reason():
    from services.vehicle import registry
    brands = {b for b, _ in GAPS}
    assert brands <= {'tesla', 'polestar', 'mg', 'smart', 'porsche', 'vag', 'leapmotor_mate', 'pleos'}
    for key, why in GAPS.items():
        assert len(why) > 40, key


# ═══ Battery size per car (offline spec bundle) ═══════════════════════
@pytest.mark.parametrize('query,variant_part,net_kwh', [
    ('xpeng g6 2024 long range', 'Long Range', 80.8),
    ('xpeng g6 2024 standard range', 'Standard Range', 66.0),
    ('hyundai ioniq 5 2024 awd', 'AWD', 72.6),
    ('renault megane 2024 40 kwh', '40 kWh', 38.0),
    ('renault megane e-tech 2024', '2024', 57.0),
    ('dacia spring 2024 essential', 'Essential', 26.8),
])
def test_battery_kwh_of_a_car_comes_from_the_bundle(query, variant_part, net_kwh):
    from services.vehicle import ev_specs_service as specs
    rows = [r for r in specs.search(query, 40) if variant_part in r.get('variant', '')]
    assert rows, query
    assert {r['net_kwh'] for r in rows[:1]} == {net_kwh}


def test_a_charge_is_measured_against_the_cars_own_battery_size():
    """SoC delta × battery size = kWh that landed in the pack. The same 20 %
    are 13.2 kWh in a 66 kWh car and 7.6 kWh in a 38 kWh one; with the wrong
    default the loss of a charge is invented."""
    pytest.importorskip('flask_sqlalchemy')
    from models.database import Charge
    for kwh_pack, in_pack, loss in ((66.0, 13.2, 1.8), (38.0, 7.6, 7.4)):
        c = Charge(soc_from=40, soc_to=60, kwh_loaded=15.0, charge_type='DC')
        c.calculate_fields(battery_kwh=kwh_pack)
        assert c.soc_charged == 20
        assert round(15.0 - c.loss_kwh, 1) == in_pack
        assert c.loss_kwh == pytest.approx(loss)
