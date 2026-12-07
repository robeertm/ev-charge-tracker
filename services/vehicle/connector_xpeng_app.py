# -*- coding: utf-8 -*-
"""XPENG live values through the XPENG app's own cloud — no Home Assistant.

Brand key ``xpeng_app``. The car's credential field holds a handle
(``xpa-…``) that points at a sealed session (``services.xpeng_app_accounts``);
the app's identity comes from the install's own profile
(``services.xpeng_app_profile``) — nothing of XPENG's is in this repository.

What a sync gets: SoC, range, odometer, plugged in / charging and charging
power, the position with the time of its last valid fix (a car whose GPS is
stuck in a garage keeps its old position *and* says how old it is), and the
time of the newest data. The sync model files it like every other brand, so
the dashboard, the charge watcher, parking events and the trip log work the
same way.

Strictly read-only. ``force`` cannot wake anything — there is no wake in
this connector; it only makes the cloud's last known state be read now.

When XPENG ends the session for good, the account is marked "expired" once
and the sync raises a refusal with ``kind = 'token_expired'``: the loop then
pauses this car (``login_state``) instead of asking again every tick, and
the XPENG settings card shows "please sign in again".
"""
from __future__ import annotations

import logging
import threading

from services.vehicle.base import VehicleConnector
from services.vehicle.registry import register

logger = logging.getLogger(__name__)

BRAND = 'xpeng_app'
CREDENTIAL_FIELDS = [
    {'key': 'username', 'label': 'Live access', 'type': 'text',
     'label_key': 'cred.xpeng_app_handle', 'help_key': 'cred.help_xpeng_app_handle'},
]
_paho_warned = threading.Event()


def _t(key, **kw):
    try:
        from services.i18n import t
        return t(key, **kw)
    except Exception:                      # pragma: no cover
        return key


def _stamp(sealed: str | None, profile: dict) -> tuple:
    """What a running feed was built from: a new import or a new profile
    means a new feed; a status change of the account does not."""
    import hashlib
    return (hashlib.sha256((sealed or '').encode('ascii')).hexdigest()[:16],
            profile['source']['sha256'], profile['tls']['client_cert'][-64:])


class XpengAppError(RuntimeError):
    """A failure with a ``kind`` the sync loop and the test button understand."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def _paho_available() -> bool:
    try:
        import paho.mqtt.client  # noqa: F401
        return True
    except ImportError:
        if not _paho_warned.is_set():
            _paho_warned.set()
            logger.warning('XPENG live: paho-mqtt is not installed — cloud state only, '
                           'no live feed')
        return False


class XpengAppConnector(VehicleConnector):
    #: Tests set this to a callable returning a fake broker client.
    MQTT_FACTORY = None
    #: Tests set this to a transport for the REST client.
    SENDER = None
    #: Tests set this to an extra CA (PEM) for their local servers.
    EXTRA_CA = None

    def __init__(self, credentials: dict):
        super().__init__(credentials)
        self.handle = (credentials.get('username') or '').strip()

    # .. wiring .......................................................
    def _account(self):
        from services import xpeng_app_accounts
        acc = xpeng_app_accounts.by_handle(self.handle)
        if acc is None or not acc.session_enc:
            raise XpengAppError('credentials_rejected', _t('xpa.err_no_access'))
        return acc

    def _profile(self):
        from services import xpeng_app_profile
        try:
            return xpeng_app_profile.load()
        except xpeng_app_profile.ProfileError:
            raise XpengAppError('error', _t('xpa.err_no_profile')) from None

    def _feed(self, acc, profile):
        """The account's feed, created (and started) on first use."""
        from flask import current_app, has_app_context
        from services import xpeng_app_accounts, xpeng_app_api, xpeng_app_live
        feed = xpeng_app_live.get_feed(self.handle)
        stamp = _stamp(acc.session_enc, profile)
        if feed is not None and getattr(feed, '_stamp', None) == stamp and not feed.ended:
            return feed
        if feed is not None and feed.ended and getattr(feed, '_stamp', None) == stamp:
            return feed                              # still the ended session: no new attempt
        try:
            session = xpeng_app_accounts.load(acc)
        except xpeng_app_accounts.BadSession:
            raise XpengAppError('credentials_rejected', _t('xpa.err_no_access')) from None
        app = current_app._get_current_object() if has_app_context() else None
        acc_id, vehicle_id = acc.id, acc.vehicle_id

        def in_app(fn):
            def run(*a):
                if app is None:
                    return fn(*a)
                with app.app_context():
                    return fn(*a)
            return run

        @in_app
        def on_tokens(sess):
            xpeng_app_accounts.store_tokens(acc_id, sess)
            live = xpeng_app_live.get_feed(self.handle)
            if live is not None:
                # The stored session changed on purpose — this feed stays.
                from models.database import VendorAccount, db
                row = db.session.get(VendorAccount, acc_id)
                if row is not None:
                    live._stamp = _stamp(row.session_enc, profile)

        @in_app
        def on_ended():
            if xpeng_app_accounts.mark(acc_id, 'expired', 'session_ended'):
                logger.warning('XPENG live: the sign-in of vehicle %s has ended — '
                               'sign in again in "Add XPENG"', vehicle_id)

        def on_event(kind):
            try:
                from services.vehicle.sync_service import request_force_refresh
                request_force_refresh(f'xpeng_live:{kind}', vehicle_id)
            except Exception:  # noqa: BLE001
                logger.debug('xpeng live: refresh request failed', exc_info=True)

        # Read through the class: a plain function stored as a class
        # attribute would otherwise be bound to this instance.
        cls = type(self)
        client = xpeng_app_api.XpengAppClient(profile, session, sender=cls.SENDER,
                                              on_tokens=on_tokens, extra_ca=cls.EXTRA_CA)
        feed = xpeng_app_live.LiveFeed(client, session.get('vin') or '',
                                       vehicle_type_code=session.get('vehicle_type_code'),
                                       factory=cls.MQTT_FACTORY, on_event=on_event,
                                       on_ended=on_ended)
        feed._stamp = stamp
        xpeng_app_live.put_feed(self.handle, feed)
        if cls.MQTT_FACTORY is not None or _paho_available():
            feed.start()
        return feed

    def _ensure_vehicle(self, feed) -> None:
        """Learn VIN and type code once (account with one car, or the stored VIN)."""
        from services import xpeng_app_api
        sess = feed.client.session
        if feed.vin and feed.vehicle_type_code:
            return
        cars = feed.client.vehicles()
        car = xpeng_app_api.pick_vehicle(cars, feed.vin or None)
        if car is None:
            raise XpengAppError('error', _t('xpa.err_pick_vehicle' if cars else 'xpa.err_no_vehicle'))
        feed.vin = str(car.get('vin') or '').upper()
        feed.vehicle_type_code = str(car.get('vehicleTypeCode') or '') or None
        feed.state.vin = feed.vin
        feed.car_name = car.get('nickName') or None
        feed.car_model = car.get('seriesName') or car.get('vehicleTypeName') or None
        sess['vin'], sess['vehicle_type_code'] = feed.vin, feed.vehicle_type_code

    # .. VehicleConnector ..............................................
    def get_status(self, force=False):
        from services import xpeng_app_accounts, xpeng_app_api
        acc = self._account()
        profile = self._profile()
        feed = self._feed(acc, profile)
        if feed.ended:
            raise XpengAppError('token_expired', _t('xpa.err_signin_again'))
        try:
            self._ensure_vehicle(feed)
            feed.poll_cloud(force=force or not feed.state.has_data())
        except xpeng_app_api.SessionEnded:
            feed._end()
            raise XpengAppError('token_expired', _t('xpa.err_signin_again')) from None
        except xpeng_app_api.TransportError as exc:
            if not feed.state.has_data():
                raise XpengAppError('vendor_error', _t('xpa.err_unreachable')) from exc
        except xpeng_app_api.XpengAppError as exc:
            if not feed.state.has_data():
                raise XpengAppError('vendor_error', _t('xpa.err_vendor', code=exc.code or '?')) from exc
        if feed.ended:
            raise XpengAppError('token_expired', _t('xpa.err_signin_again'))
        if not feed.state.has_data():
            raise XpengAppError('vendor_error', _t('xpa.err_nothing_yet'))
        if (acc.last_session or 'new') != 'ok':
            xpeng_app_accounts.mark(acc.id, 'ok')
        status = feed.state.to_status(name=getattr(feed, 'car_name', None),
                                      model=getattr(feed, 'car_model', None) or 'XPENG')
        status.raw_data['live_connected'] = bool(feed.connected)
        return status

    def authenticate(self) -> bool:
        try:
            self.verify_credentials()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.info('XPENG live check failed (%s)', getattr(exc, 'kind', type(exc).__name__))
            return False

    def test_connection(self) -> bool:
        return self.authenticate()

    def verify_credentials(self) -> str:
        """Raise with the reason, or say what XPENG's cloud holds right now."""
        status = self.get_status(force=True)
        soc = '—' if status.soc_percent is None else f'{status.soc_percent} %'
        odo = ('—' if status.odometer_km is None
               else f'{status.odometer_km:,} km'.replace(',', ' '))
        msg = _t('xpa.test_found', soc=soc, odometer=odo)
        if status.is_charging:
            msg += ' ' + _t('xpa.test_charging_now')
        return msg

    @staticmethod
    def credential_fields() -> list:
        return CREDENTIAL_FIELDS

    @staticmethod
    def brand_name() -> str:
        return 'XPENG (live)'


# Standard library plus ``cryptography`` (already a dependency); the live feed
# needs paho-mqtt and falls back to cloud reads without it.
register('xpeng_app', XpengAppConnector)
