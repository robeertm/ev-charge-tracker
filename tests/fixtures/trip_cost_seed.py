# -*- coding: utf-8 -*-
"""Invented driving log for the tests of services/trip_cost.py."""
from datetime import date, datetime, timedelta

TODAY = date.today()


def seed(lang='de', currency='EUR', cars=1):
    """Five days with two trips each per car, one charge before them."""
    from models.database import db, AppConfig, Charge, ParkingEvent, Vehicle, VehicleSync
    AppConfig.set('app_language', lang)
    AppConfig.set('currency', currency)
    ids = []
    for n in range(cars):
        v = Vehicle(name=f'Car {n}', brand='Any', model='Car', battery_kwh=80.0)
        db.session.add(v)
        db.session.flush()
        ids.append(v.id)
        at = lambda ago, h: datetime.combine(TODAY - timedelta(days=ago), datetime.min.time()) + timedelta(hours=h)
        db.session.add(Charge(vehicle_id=v.id, date=TODAY - timedelta(days=6), charge_hour=2, charge_end_hour=5,
                              soc_from=20, soc_to=90, total_cost=21.37, eur_per_kwh=0.35, kwh_loaded=61.0,
                              charge_type='AC', odometer=1000 + n))
        soc, odo, legs = 90, 1000 + n, []
        for ago in range(5, 0, -1):
            legs += [(ago, 8, 27, 9 - n), (ago, 17, 13 + ago, 4)]
        db.session.add(VehicleSync(vehicle_id=v.id, timestamp=at(5, 6), soc_percent=soc, odometer_km=odo))
        spot = ParkingEvent(vehicle_id=v.id, arrived_at=at(6, 1), lat=51.0, lon=13.0, label='home',
                            odometer_arrived=odo, soc_arrived=soc, address='Start <1>')
        for i, (ago, h, km, used) in enumerate(legs):
            spot.departed_at, spot.odometer_departed, spot.soc_departed = at(ago, h), odo, soc
            spot.last_seen_at = at(ago, h)
            db.session.add(spot)
            db.session.add(VehicleSync(vehicle_id=v.id, timestamp=at(ago, h - .01), soc_percent=soc, odometer_km=odo))
            soc, odo = soc - used, odo + km
            if ago == 1 and i % 2:
                soc -= 1
            db.session.add(VehicleSync(vehicle_id=v.id, timestamp=at(ago, h + .6), soc_percent=soc, odometer_km=odo))
            spot = ParkingEvent(vehicle_id=v.id, arrived_at=at(ago, h + .5), lat=51.0 + i % 2, lon=13.0,
                                label='work' if i % 2 == 0 else 'home', odometer_arrived=odo, soc_arrived=soc)
        spot.last_seen_at = datetime.now()
        db.session.add(spot)
        if soc < 0:
            raise AssertionError(soc)
    db.session.commit()
    return ids
