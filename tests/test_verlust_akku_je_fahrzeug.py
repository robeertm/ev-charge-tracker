# -*- coding: utf-8 -*-
"""A charge's loss is measured against ITS OWN car's battery — and stays true.

What happened on a real install with two cars (an archived NMC car with a
64.8 kWh pack and a new LFP car with 80 kWh):

* the new car's row had no capacity yet, the lookup walked on to the first
  other car and the first charge was derived from the old pack (64.8) — a
  "33 % loss" that was really ~17 %;
* later charges had their kWh figure replaced by the metered one (or were
  edited) while the stored loss was carried along unchanged, because a loss
  is only derived while none is stored — so the number kept describing a
  charge that no longer existed (implied pack sizes from 54 to 90 kWh).

Every check says what must hold AND what must stay as it was: a loss typed by
hand always wins, and an untouched row is never rewritten.
"""
import os
import sys
import tempfile
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

ALT, NEU = 64.8, 80.0           # old NMC pack, new LFP pack


def pruefe(name, ist, soll):
    print(("  OK   " if ist == soll else "  FEHL ") + name + "   ist=%r soll=%r" % (ist, soll))
    assert ist == soll, "%s: ist=%r soll=%r" % (name, ist, soll)


@pytest.fixture
def zwei_autos(fresh_app_modules):
    d = tempfile.mkdtemp(prefix='evct-verlust-')
    fresh_app_modules(('app', 'config'), EV_DATA_DIR=d,
                      SECRET_KEY=os.environ.get('SECRET_KEY') or 'verlust-test')
    from app import create_app
    a = create_app()
    with a.app_context():
        from models.database import db, Vehicle, AppConfig
        alt = Vehicle.query.order_by(Vehicle.id.asc()).first()
        alt.name = 'Altwagen'
        alt.battery_kwh = ALT
        alt.battery_chemistry = 'nmc622'
        alt.is_archived = True
        neu = Vehicle(name='Neuwagen', battery_kwh=None, battery_chemistry='lfp',
                      is_archived=False)
        db.session.add(neu)
        AppConfig.set('battery_kwh', str(NEU))
        db.session.commit()
        yield a, alt.id, neu.id


def test_01_fahrzeug_ohne_kapazitaet_nimmt_nie_den_akku_eines_anderen(zwei_autos):
    from app import _get_battery_kwh
    _, alt, neu = zwei_autos
    pruefe('Neuwagen ohne Kapazität -> Einstellung der Installation, nicht Altwagen',
           _get_battery_kwh(vehicle_id=neu), NEU)
    pruefe('Altwagen bleibt bei seinem eigenen Akku', _get_battery_kwh(vehicle_id=alt), ALT)


def test_02_eigene_kapazitaet_gewinnt_je_fahrzeug(zwei_autos):
    from app import _get_battery_kwh
    from models.database import db, Vehicle
    _, alt, neu = zwei_autos
    db.session.get(Vehicle, neu).battery_kwh = 77.0
    db.session.commit()
    pruefe('Neuwagen eigener Wert', _get_battery_kwh(vehicle_id=neu), 77.0)
    pruefe('Altwagen unberührt', _get_battery_kwh(vehicle_id=alt), ALT)


def test_03_verlust_passt_zum_akku_des_eigenen_fahrzeugs(zwei_autos):
    from app import _get_battery_kwh
    from models.database import Charge
    _, alt, neu = zwei_autos
    for vid, akku in ((alt, ALT), (neu, NEU)):
        c = Charge(vehicle_id=vid, date=date(2026, 12, 1), charge_type='AC',
                   soc_from=40, soc_to=90, kwh_loaded=50.0)
        c.calculate_fields(_get_battery_kwh(vehicle_id=vid), None)
        pruefe('Verlust = kWh - dSoC x Akku (Fahrzeug %s)' % vid,
               round(c.loss_kwh, 3), round(50.0 - 0.5 * akku, 3))


def test_04_gemessene_kwh_ersetzt_schaetzung_der_verlust_wird_neu_gerechnet(zwei_autos):
    from models.database import Charge
    _, _, neu = zwei_autos
    c = Charge(vehicle_id=neu, date=date(2026, 12, 6), charge_type='AC',
               soc_from=33, soc_to=49, kwh_loaded=15.4, loss_kwh=1.502)
    c.calculate_fields(NEU, None)
    before = c.loss_basis()
    c.kwh_loaded = 14.992                    # the wall meter's figure
    pruefe('Verlust wurde als veraltet erkannt', c.drop_stale_loss(before), True)
    c.calculate_fields(NEU, None)
    pruefe('Verlust = 14,992 - 16 % x 80', round(c.loss_kwh, 3), round(14.992 - 12.8, 3))
    pruefe('Prozent folgen', c.loss_pct, round(2.192 / 14.992 * 100, 2))


def test_05_von_hand_getippter_verlust_gewinnt(zwei_autos):
    from models.database import Charge
    _, _, neu = zwei_autos
    c = Charge(vehicle_id=neu, date=date(2026, 12, 6), charge_type='AC',
               soc_from=33, soc_to=49, kwh_loaded=15.4, loss_kwh=1.502)
    before = c.loss_basis()
    c.kwh_loaded = 14.992
    c.loss_kwh = 3.0                         # the owner typed a new loss
    pruefe('nichts angefasst', c.drop_stale_loss(before), False)
    pruefe('Wert bleibt', c.loss_kwh, 3.0)


def test_06_unveraenderte_zeile_wird_nicht_angefasst(zwei_autos):
    from models.database import Charge
    _, _, neu = zwei_autos
    c = Charge(vehicle_id=neu, date=date(2026, 12, 6), charge_type='AC',
               soc_from=33, soc_to=49, kwh_loaded=15.4, loss_kwh=1.502)
    before = c.loss_basis()
    pruefe('keine Änderung -> kein Zurücksetzen', c.drop_stale_loss(before), False)
    pruefe('Verlust bleibt', c.loss_kwh, 1.502)


def test_07_lfp_bis_100_prozent_ist_geschaetzt(zwei_autos):
    from models.database import Charge
    _, alt, neu = zwei_autos
    mk = lambda vid, to: Charge(vehicle_id=vid, date=date(2026, 12, 2), soc_from=63, soc_to=to)
    pruefe('LFP auf 100 % -> geschätzt', mk(neu, 100).loss_estimated, True)
    pruefe('LFP auf 87 % -> gemessen', mk(neu, 87).loss_estimated, False)
    pruefe('NMC auf 100 % -> gemessen', mk(alt, 100).loss_estimated, False)


def test_08_durchschnitt_laesst_geschaetzte_verluste_weg(zwei_autos):
    from models.database import db, Charge
    from services.stats_service import get_monthly_stats, get_ac_dc_stats
    _, alt, neu = zwei_autos
    d = date(2026, 12, 2)
    for to, pct in ((80, 10.0), (85, 20.0), (100, 28.0)):
        db.session.add(Charge(vehicle_id=neu, date=d, charge_type='AC', soc_from=40, soc_to=to,
                              kwh_loaded=20.0, total_cost=5.0, loss_pct=pct, loss_kwh=pct / 5))
    db.session.commit()
    ac = get_ac_dc_stats(neu)['AC']
    pruefe('Ø AC nur gemessene', ac['avg_loss_pct'], 15.0)
    pruefe('AC gemessen/geschätzt', (ac['loss_measured_n'], ac['loss_estimated_n']), (2, 1))
    m = get_monthly_stats(neu)[-1]
    pruefe('Ø Monat nur gemessene', m['avg_loss_pct'], 15.0)
    pruefe('Monat gemessen/geschätzt', (m['loss_measured_n'], m['loss_estimated_n']), (2, 1))
