"""Polestar connector via pypolestar."""
import asyncio
import logging
from datetime import datetime, timezone

try:
    from pypolestar import PolestarApi
    HAS_POLESTAR = True
except ImportError:
    HAS_POLESTAR = False

from .base import VehicleConnector, VehicleStatus, plausible_percent
from .registry import describe, register

logger = logging.getLogger(__name__)

CREDENTIAL_FIELDS = [
    {"key": "username", "label": "E-Mail (Polestar ID)", "type": "text",
     "label_key": "cred.email", "context": "Polestar ID"},
    {"key": "password", "label": "Passwort", "type": "password",
     "label_key": "cred.password", "context": "Polestar ID"},
    {"key": "vin", "label": "VIN (optional, bei mehreren Fahrzeugen)", "type": "text",
     "label_key": "cred.vin", "optional": True, "help_key": "cred.help_vin_multi"},
]


def _run_async(coro):
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                return pool.submit(asyncio.run, coro).result(timeout=30)
    except RuntimeError:
        pass
    return asyncio.run(coro)


def _utc(value):
    """An aware UTC datetime from what the library hands out (it builds the
    stamp itself from epoch seconds); a naive one is taken as UTC."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def _percent(value):
    """A whole-number percentage, or None. gRPC sends a float."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return plausible_percent(int(round(v)))


class PolestarConnector(VehicleConnector):

    async def _fetch(self, force=False):
        # pypolestar >= 1.3: ``async_init`` signs in and lists the cars,
        # ``update_latest_data`` pulls the telematics (GraphQL) and the
        # battery (gRPC), the ``get_*`` calls then read what was pulled.
        # The older calls this connector used (``api.vehicles``,
        # ``get_battery_data``, ``get_odometer_data``) are gone from every
        # published release since 1.3, so the brand never got past login.
        wanted = (self.credentials.get('vin') or '').strip()
        api = PolestarApi(
            username=self.credentials['username'],
            password=self.credentials['password'],
            vins=[wanted] if wanted else None,
        )
        try:
            await api.async_init()
            vins = api.get_available_vins()
            if not vins:
                raise RuntimeError("Kein Polestar-Fahrzeug gefunden")
            vin = wanted if wanted in vins else vins[0]
            await api.update_latest_data(vin)
            info = api.get_car_information(vin)
            tele = api.get_car_telematics(vin)
            grpc_battery = api.get_grpc_battery(vin)
            target = api.get_grpc_target_soc(vin)
        finally:
            try:
                await api.async_logout()
            except Exception as e:  # pragma: no cover - nothing to log out of
                logger.debug(f"Polestar logout failed: {e}")
        return self._status(vin, info, tele, grpc_battery, target)

    @staticmethod
    def _status(vin, info, tele, grpc_battery, target):
        """The figures of one poll. The gRPC battery (richer: plug, power)
        wins where the car serves it — the Polestar 2 does not — the
        GraphQL battery fills the rest."""
        gql = getattr(tele, 'battery', None)
        odo = getattr(tele, 'odometer', None)
        g = grpc_battery

        def pick(name):
            for src in (g, gql):
                v = getattr(src, name, None) if src is not None else None
                if v is not None:
                    return v
            return None

        status_word = getattr(g, 'charging_status', None) if g is not None else None
        if status_word is None and gql is not None:
            status_word = gql.charging_status
        # pypolestar's status enum is a StrEnum: "Charging", "Smart Charging
        # Paused", "Idle" ... Only a plain "Charging" means energy flows.
        is_charging = str(getattr(status_word, 'value', status_word) or '') == 'Charging'
        plug = getattr(g, 'charger_connection_status', None) if g is not None else None
        is_plugged = str(getattr(plug, 'value', plug) or '') == 'Connected' or is_charging

        watts = getattr(g, 'charging_power_watts', None) if g is not None else None
        stamp = _utc((g.timestamp if g is not None else None) or getattr(gql, 'event_updated_timestamp', None))
        odo_m = getattr(odo, 'odometer_meters', None)
        limit = plausible_percent(getattr(target, 'battery_charge_target_level', None)) if target is not None else None
        eta = pick('estimated_charging_time_to_full_minutes')

        return VehicleStatus(
            soc_percent=_percent(pick('battery_charge_level_percentage')),
            # whole km, cut like every connector's odometer
            odometer_km=int(odo_m / 1000) if odo_m else None,
            is_charging=is_charging,
            is_plugged_in=is_plugged,
            charge_power_kw=(watts / 1000.0) if watts is not None else None,
            estimated_range_km=pick('estimated_distance_to_empty_km'),
            charge_limit_ac=limit,
            charge_limit_dc=limit,
            est_charge_duration_min=eta if is_charging and eta else None,
            last_updated=str(stamp) if stamp else None,
            captured_at=stamp,
            vehicle_model=getattr(info, 'model_name', None) or 'Polestar',
            raw_data={'vin': vin},
        )

    def authenticate(self) -> bool:
        try:
            _run_async(self._fetch())
            return True
        except Exception as e:
            logger.error(f"Polestar auth failed: {e}")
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
        return "Polestar"


describe('polestar', PolestarConnector)
if HAS_POLESTAR:
    register('polestar', PolestarConnector)
