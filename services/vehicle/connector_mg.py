"""MG / SAIC connector via saic-ismart-client-ng."""
import asyncio
import logging

try:
    from saic_ismart_client_ng import SaicApi
    from saic_ismart_client_ng.model import SaicApiConfiguration
    HAS_SAIC = True
except ImportError:
    HAS_SAIC = False

from .base import VehicleConnector, VehicleStatus, plausible_percent
from .registry import describe, register

logger = logging.getLogger(__name__)

CREDENTIAL_FIELDS = [
    {"key": "username", "label": "E-Mail / Telefon (MG iSMART)", "type": "text",
     "label_key": "cred.email_or_phone", "context": "MG iSMART"},
    {"key": "password", "label": "Passwort", "type": "password",
     "label_key": "cred.password", "context": "MG iSMART"},
    {"key": "vin", "label": "VIN (optional)", "type": "text",
     "label_key": "cred.vin", "optional": True, "help_key": "cred.help_vin_multi"},
    {"key": "region", "label": "Region", "type": "select", "label_key": "cred.region",
     "optional": True,
     "options": [
         {"value": "eu", "label": "Europa", "label_key": "set.api_region_eu"},
         {"value": "cn", "label": "China", "label_key": "set.api_region_cn"},
     ]},
]

REGION_URLS = {
    'eu': 'https://gateway-eu.saic-ismart.com',
    'cn': 'https://gateway-cn.saic-ismart.com',
}


# ``bmsChrgSts`` is the library's ``BmsChargingStatusCode``: 1, 3, 10 and 12
# are the CHARGING_* members, 11 SUPER_OFFBOARD_CHARGING (energy flowing in);
# 0 is UNPLUGGED, 2 CHARGE_DONE, 7 CONNECTED_NOT_CHARGING, 13 V2X_DISCHARGING.
_CHARGING_CODES = frozenset({1, 3, 10, 11, 12})


def _run_async(coro):
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                return pool.submit(asyncio.run, coro).result(timeout=60)
    except RuntimeError:
        pass
    return asyncio.run(coro)


class MGConnector(VehicleConnector):

    async def _fetch(self, force=False):
        # Kleinschreiben: die Tabelle unten ist klein geschrieben, das
        # Formular speicherte die Region aber lange in Grossbuchstaben —
        # 'CN' fiel damit wortlos auf das EU-Gateway zurueck.
        region = (self.credentials.get('region') or 'eu').strip().lower()
        base_url = REGION_URLS.get(region, REGION_URLS['eu'])
        config = SaicApiConfiguration(
            username=self.credentials['username'],
            password=self.credentials['password'],
            base_uri=base_url,
        )
        api = SaicApi(config)
        await api.login()
        vehicle_list = await api.vehicle_list()
        # ``vehicle_list()`` answers a VehicleListResp whose cars are in
        # ``vinList`` (camelCase like every field of this library); the
        # connector used to iterate the answer itself and read snake_case
        # names, so no value ever arrived.
        cars = list(getattr(vehicle_list, 'vinList', None) or [])
        if not cars:
            raise RuntimeError("Kein MG-Fahrzeug gefunden")

        vin = (self.credentials.get('vin') or '').strip()
        vehicle = next((v for v in cars if vin and v.vin == vin), cars[0])

        status = await api.get_vehicle_status(vehicle.vin)
        mgmt = await api.get_vehicle_charging_management_data(vehicle.vin)
        return self._status(vehicle, status, mgmt)

    @staticmethod
    def _status(vehicle, status, mgmt):
        bvs = getattr(status, 'basicVehicleStatus', None)
        cm = getattr(mgmt, 'chrgMgmtData', None)

        # The 12 V voltage (``batteryVoltage``) is not the state of charge:
        # it used to be stored as SoC. The traction battery's state of
        # charge is ``bmsPackSOCDsp``, in tenths of a percent (1000 = 100 %);
        # the 1023 "no value" marker falls out as above 100 %.
        raw_soc = getattr(cm, 'bmsPackSOCDsp', None)
        soc = None
        if raw_soc is not None:
            soc = plausible_percent(int(round(raw_soc / 10.0)))

        # ``mileage`` and ``fuelRangeElec`` come in tenths of a km.
        mileage = getattr(bvs, 'mileage', None)
        rng = getattr(bvs, 'fuelRangeElec', None)

        code = getattr(cm, 'bmsChrgSts', None)
        is_charging = code in _CHARGING_CODES
        plug_on = (getattr(cm, 'ccuOnbdChrgrPlugOn', None) == 1
                   or getattr(cm, 'ccuOffBdChrgrPlugOn', None) == 1)

        model = (getattr(vehicle, 'modelName', None) or getattr(vehicle, 'series', None)
                 or getattr(vehicle, 'name', None) or 'MG')
        return VehicleStatus(
            soc_percent=soc,
            odometer_km=int(mileage / 10) if mileage else None,
            is_charging=is_charging,
            is_plugged_in=plug_on or is_charging,
            estimated_range_km=int(rng / 10) if rng else None,
            vehicle_name=model,
            vehicle_model=model,
            raw_data={'vin': vehicle.vin},
        )

    def authenticate(self) -> bool:
        try:
            _run_async(self._fetch())
            return True
        except Exception as e:
            logger.error(f"MG auth failed: {e}")
            return False

    def test_connection(self) -> bool:
        return self.authenticate()

    def get_status(self, force=False) -> VehicleStatus:
        return _run_async(self._fetch(force))

    @staticmethod
    def credential_fields() -> list:
        return CREDENTIAL_FIELDS

    @staticmethod
    def brand_name() -> str:
        return "MG (iSMART)"


describe('mg', MGConnector)
if HAS_SAIC:
    register('mg', MGConnector)
