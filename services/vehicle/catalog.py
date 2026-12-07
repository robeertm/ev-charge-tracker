# -*- coding: utf-8 -*-
"""The one brand catalog: what the UI offers, and what each brand needs.

Before this module there were three lists of brands and they had drifted
apart:

  * ``templates/_car_wizard.html`` carried a hard-coded JavaScript array,
  * ``templates/settings.html`` carried a hard-coded ``<select>``,
  * ``app.py`` carried the pip-package map for the install button.

The drift was not cosmetic. The wizard offered a Škoda tile that wrote
``api_brand = 'vw'``, so an Enyaq was handed to ``VWConnector`` — the VW
WeConnect connector — and the sign-in could only fail. The same tile
covered Seat and Cupra, which are two different ``BRAND_PARAM`` values
upstream, and Audi and Dacia had no tile at all although
``services.vehicle.connector_vag`` and ``connector_renault`` register
them. Four working connectors were unreachable from the UI and one was
reachable under the wrong name.

So the catalog lives here, once, next to the connectors it describes, and
both templates render from it. ``tests/test_vehicle_catalog.py`` checks
every key against the ``register(...)`` calls in the connector modules —
a tile that names a brand no connector registers is now a failing test,
not a support mail.

``pkg`` is a *group* key, not a package name: several brands share one
pip install (Seat and Cupra are both ``seatcupra``). ``None`` means the
brand needs nothing beyond the core requirements.
"""
from __future__ import annotations

from typing import Dict, List, Optional


class Brand:
    """One selectable brand.

    ``key``    — the registry key, i.e. exactly what is stored in
                 ``Vehicle.api_brand`` and looked up by
                 ``registry.get_connector()``.
    ``label``  — what the user sees. Product names, not brand keys.
    ``pkg``    — package group for the install button, or ``None``.
    ``token``  — True when the brand uses the Kia/Hyundai sign-in pane
                 (password via the SDK's CCI flow, browser token as
                 fallback) instead of the plain credential pane.
    ``legacy`` — the brand still works but its API is being retired. It
                 stays selectable so existing vehicles keep their stored
                 value (a <select> that cannot represent what is in the
                 database would silently rewrite it on the next save),
                 but it is not offered as a choice to someone setting up
                 a new car.
    ``sunset`` — free text naming when the old access stops, shown next
                 to the label. A date is what makes a deprecation
                 actionable; "deprecated" on its own is not.
    ``maker``  — the car maker this key stands for, as printed wherever a
                 car's make is shown (certificate, fleet table, read-only
                 API). Defaults to ``label``; set where the label names an
                 access route rather than the make ("Kia (Pleos)" → Kia).
                 ``None`` for an *integration* — a key that can carry a car
                 of any make (Home Assistant) and therefore says nothing
                 about who built it. See ``services/vehicle/maker.py``.
    """

    __slots__ = ('key', 'label', 'pkg', 'token', 'legacy', 'sunset', 'replaced_by',
                 'maker', 'integration')

    def __init__(self, key: str, label: str, pkg: Optional[str], token: bool = False,
                 legacy: bool = False, sunset: str = '', replaced_by: str = '',
                 maker: str = '', integration: bool = False):
        self.key = key
        self.label = label
        self.pkg = pkg
        self.token = token
        self.legacy = legacy
        self.sunset = sunset
        self.replaced_by = replaced_by
        self.integration = integration
        self.maker: Optional[str] = None if integration else (maker or label)

    def as_dict(self) -> dict:
        return {'key': self.key, 'label': self.label,
                'pkg': self.pkg or '', 'token': self.token,
                'legacy': self.legacy, 'sunset': self.sunset,
                'replaced_by': self.replaced_by}


# Order is display order: the two brands with the richest data first, then
# the VW group, then the rest roughly by how often they come up.
BRANDS: List[Brand] = [
    Brand('hyundai',  'Hyundai',      'hyundai-kia', token=True),
    Brand('kia',      'Kia',          'hyundai-kia', token=True),
    # v3.0.157: the official Pleos Vehicle Data API (Europe). Since
    # 14 Oct 2026 Kia/Hyundai EU refuse the app sign-in above with code
    # 9035; this is the sanctioned door — no package, plain HTTPS with a
    # Client ID/Secret the owner creates on pleos.ai. The old entries stay
    # offered: outside Europe they still work, and Pleos is EU-only.
    Brand('kia_pleos',     'Kia (Pleos)',     None, maker='Kia'),
    Brand('hyundai_pleos', 'Hyundai (Pleos)', None, maker='Hyundai'),
    Brand('genesis_pleos', 'Genesis (Pleos)', None, maker='Genesis'),
    # The official Škoda API — no package, plain HTTPS with an API key
    # the owner creates in the MyŠkoda app.
    Brand('skoda_api', 'Škoda',        None),
    # The old access. Škoda stops serving third-party clients in October
    # 2026; kept selectable so existing cars keep working until they are
    # switched over, but not offered to anyone setting up a new one.
    Brand('skoda',    'Škoda',        'skoda',
          legacy=True, sunset='10/2026', replaced_by='skoda_api'),
    Brand('vw',       'VW',           'vw'),
    Brand('seat',     'Seat',         'seatcupra'),
    Brand('cupra',    'Cupra',        'seatcupra'),
    Brand('audi',     'Audi',         'audi'),
    Brand('tesla',    'Tesla',        'tesla'),
    Brand('renault',  'Renault',      'renault'),
    Brand('dacia',    'Dacia',        'renault'),
    Brand('polestar', 'Polestar',     'polestar'),
    Brand('mg',       'MG',           'mg'),
    Brand('smart',    'Smart #1/#3',  'smart', maker='Smart'),
    Brand('porsche',  'Porsche',      'porsche'),
    Brand('xpeng',    'XPENG (Enode)', None, maker='XPENG'),
    # v3.0.158: any car whose data already reaches Home Assistant (core
    # Tibber integration, an OBD dongle over MQTT, …) — for cars without a
    # vendor API a private owner can use, the XPENG G6 among them.
    # An integration, not a maker: it must never be printed as the make.
    Brand('homeassistant', 'Home Assistant', None, integration=True),
    # v3.0.195 (experimental): Leapmotor read straight from a self-hosted
    # Leapmotor Mate install over its local web server — no Home Assistant,
    # no MQTT broker, nothing to install. The make is Leapmotor.
    Brand('leapmotor_mate', 'Leapmotor (Mate)', None, maker='Leapmotor'),
    # XPENG live values through the XPENG app's own cloud, read-only, with a
    # second XPENG account — no Home Assistant. The app's identity comes from
    # the install's own profile; nothing of XPENG's ships with the tracker.
    Brand('xpeng_app', 'XPENG (live)', None, maker='XPENG'),
]

# XPENG used to be deliberately absent from the list above: it
# authenticates against the Enode aggregator with a client ID and a
# client secret, not with a car account's e-mail and password, and both
# credential boxes were hard-labelled for the latter — so a tile would
# have asked for the wrong two things. The form now draws its labels
# from ``connector.credential_fields()``, which is exactly the fix that
# comment asked for, so the brand is offered like any other.


# pip packages per group key. The install button and the native
# installer both read this; the container image installs
# requirements-vehicles.txt instead, which must stay in step with it
# (tests/test_vehicle_catalog.py checks that too).
PACKAGES: Dict[str, List[str]] = {
    # Track the upstream community SDK. 4.26.5 brought the headless CCI
    # password sign-in; 4.41.1 restored EU sign-in after the maker's 14 Oct 2026 server change that
    # had answered HTTP 400 code 9035 (upstream kia_uvo#1939); 5.2.1 fixes
    # 5.2.0's false "charging" on the newer status feed, and the cap keeps
    # the next major from arriving untested. This is an
    # UNOFFICIAL community route the maker works against and may break
    # again — the warning shown to users lives in the credential help and
    # in hk.err_vendor_block. selenium/webdriver-manager stay for the
    # browser-login *fallback*.
    'hyundai-kia': ['hyundai-kia-connect-api>=5.2.1,<6', 'selenium>=4,<5', 'webdriver-manager>=4,<5'],
    'vw':          ['carconnectivity>=0.11.0,<0.12', 'carconnectivity-connector-volkswagen<0.11'],
    'skoda':       ['carconnectivity>=0.11.0,<0.12', 'carconnectivity-connector-skoda<0.14'],
    'seatcupra':   ['carconnectivity>=0.11.0,<0.12', 'carconnectivity-connector-seatcupra<0.7'],
    'audi':        ['carconnectivity>=0.11.0,<0.12', 'carconnectivity-connector-audi<0.4'],
    'tesla':       ['teslapy>=2.0.0,<3'],
    # 0.6.0 is the first renault-api that can answer Renault's e-mail
    # code (Gigya 403101); the code page needs it.
    'renault':     ['renault-api>=0.6.1,<0.7', 'aiohttp>=3.9,<4'],
    'polestar':    ['pypolestar>=1.0.0,<2'],
    'mg':          ['saic-ismart-client-ng>=0.5.0,<0.17'],
    'smart':       ['pySmartHashtag>=0.1.0,<0.16'],
    'porsche':     ['pyporscheconnectapi>=0.1.0,<0.3'],
}


def brands_for_ui() -> List[dict]:
    """The catalog as plain dicts, ready for ``|tojson`` in a template.

    Includes the legacy entries: the fleet form must be able to display
    what is already stored.
    """
    return [b.as_dict() for b in BRANDS]


def by_key(key: str) -> Optional[Brand]:
    for b in BRANDS:
        if b.key == key:
            return b
    return None


def legacy_keys() -> List[str]:
    """Brands whose API is being retired — the ones worth warning about."""
    return [b.key for b in BRANDS if b.legacy]


# One credential column per connector field key. ``locale`` and
# ``region`` are the same stored column on purpose: they are the same
# question ("which market is this account in?") and Renault happens to
# spell it the other way. Before this map, ``locale`` was in Renault's
# field list and in NO credential dict anywhere, so a French owner could
# type a region into the form and the connector still signed them in
# against de_DE.
FIELD_COLUMN = {
    'username': 'api_username',
    'password': 'api_password',
    'pin': 'api_pin',
    'region': 'api_region',
    'locale': 'api_region',
    'vin': 'api_vin',
    'key_valid_until': 'api_key_valid_until',
}


def form_fields(brand: str) -> List[dict]:
    """What the credential form should show for this brand.

    The answer comes from the connector itself (see
    ``registry.credential_fields_of``), enriched with the form input each
    field writes to. An unknown or empty brand yields ``[]`` — no brand,
    no credential boxes.
    """
    from .registry import credential_fields_of
    out = []
    for f in credential_fields_of((brand or '').strip().lower()):
        col = FIELD_COLUMN.get(f.get('key'))
        if not col:
            continue
        d = dict(f)
        d['column'] = col
        d['input_id'] = 'vf_' + col
        out.append(d)
    return out


def fields_for_ui() -> Dict[str, List[dict]]:
    """``{brand key: [field, …]}`` for every brand the UI can offer.

    Rendered into the settings page and the car wizard so the browser can
    redraw the credential boxes the moment the brand changes, without a
    round trip.
    """
    return {b.key: form_fields(b.key) for b in BRANDS}


def required_columns(brand: str) -> List[str]:
    """The credential columns this brand cannot work without."""
    return [f['column'] for f in form_fields(brand) if not f.get('optional')]


def credentials_of(vehicle) -> Dict[str, str]:
    """The credential dict to hand a connector for THIS vehicle.

    There were seven hand-written copies of this dict — in the sync
    service, in five routes and in the legacy AppConfig helper — and all
    seven listed the same five keys. None of them carried ``locale``,
    which is the only region key Renault and Dacia read.
    """
    get = lambda col: (getattr(vehicle, col, '') or '')       # noqa: E731
    return {
        'username': get('api_username'),
        'password': get('api_password'),
        'pin': get('api_pin'),
        'region': get('api_region') or 'EU',
        'locale': get('api_region') or 'de_DE',
        'vin': get('api_vin'),
        'key_valid_until': get('api_key_valid_until'),
    }


def legacy_credentials() -> Dict[str, str]:
    """Credentials from the flat ``vehicle_api_*`` AppConfig keys.

    These mirror the PRIMARY vehicle and nothing else, so this is the
    fallback for an install that has no vehicle rows at all — never the
    way to answer "which car is on screen". It lives here so there is
    one copy of it rather than one per caller.
    """
    from models.database import AppConfig
    return {
        'username': AppConfig.get('vehicle_api_username', ''),
        'password': AppConfig.get('vehicle_api_password', ''),
        'pin': AppConfig.get('vehicle_api_pin', ''),
        'region': AppConfig.get('vehicle_api_region', 'EU') or 'EU',
        'locale': AppConfig.get('vehicle_api_region', '') or 'de_DE',
        'vin': AppConfig.get('vehicle_api_vin', ''),
    }


def credentials_present(brand: str, username: str = '', password: str = '',
                        vin: str = '', pin: str = '', region: str = '') -> bool:
    """Is this vehicle configured enough to talk to its API?

    Three places used to spell this out as ``api_brand and api_username``,
    which was true for every brand until the official Škoda API arrived —
    it authenticates with an API key and a VIN and has **no username at
    all**. A correctly configured Škoda would therefore have been told it
    had no credentials, by the "test connection" button, by the manual
    sync and by the fleet table, all three.

    So the question is asked once, here — and asked of the brand, which
    is the only thing that knows. A leftover user name from a previous
    brand no longer counts as "configured": it is not a credential this
    connector will ever send.
    """
    brand = (brand or '').strip().lower()
    if not brand:
        return False
    values = {'api_username': username, 'api_password': password,
              'api_vin': vin, 'api_pin': pin, 'api_region': region}
    needed = required_columns(brand)
    if not needed:
        # A brand we cannot describe (hand-set api_brand, or a connector
        # module that failed to import). Fall back to the old question
        # rather than declaring a working vehicle unconfigured.
        if (username or '').strip():
            return True
        return bool((password or '').strip() and (vin or '').strip())
    return all((values.get(col) or '').strip() for col in needed)
