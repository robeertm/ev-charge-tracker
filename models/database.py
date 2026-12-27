import logging

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.orm import Session
from datetime import datetime, date

logger = logging.getLogger(__name__)

db = SQLAlchemy()


def request_refs(name):
    """A dict that lives as long as the current request, or None outside one.

    It holds strong references to rows the request has already loaded, so the
    session answers the next ``session.get`` from its identity map. Background
    threads get None: they run for days and must see what others write."""
    try:
        from flask import g, has_request_context
        if not has_request_context():
            return None
        return g.__dict__.setdefault('_row_refs', {}).setdefault(name, {})
    except Exception:  # pragma: no cover - flask is always there
        return None


def init_sqlite_pragmas(app, busy_timeout_ms: int = 30000) -> str:
    """Put the SQLite file into WAL mode and give every connection a
    generous busy timeout. Returns the journal mode actually in force.

    v3.0.111. Why this matters: the default journal mode is ``delete``
    (a rollback journal), where a write transaction that outgrows the
    page cache escalates to an exclusive lock on the *whole database* —
    every concurrent reader is then blocked and, once pysqlite's 5 s
    default busy timeout expires, fails outright with
    ``sqlite3.OperationalError: database is locked``. This app has
    four writer threads (request handlers, the vehicle sync loop, the
    nightly maintenance loop, the geocode maintenance loop) hitting one
    file on a Pi's SD card, so that was a matter of when, not if: a
    dashboard load would 500 on *every* endpoint at once because even
    the ``_auth_guard`` before-request hook does an AppConfig read.

    In WAL mode readers never block on a writer and a writer never
    blocks readers — they see the last committed snapshot while the
    write goes to the -wal sidecar. Writer-vs-writer contention remains,
    which is what ``busy_timeout`` covers.

    Deliberately NOT set here:
      * ``synchronous=NORMAL`` — it's the common companion to WAL and
        would speed writes up on SD storage, but it trades away
        durability of the last commits on a power cut. WAL alone already
        fixes the lock problem; charge records are worth the fsync.
      * ``foreign_keys=ON`` — SQLite has always ignored FK constraints
        here, so turning enforcement on now would change delete/insert
        behaviour on historic rows. Out of scope for a locking fix.

    WAL needs shared memory next to the DB file, which a few exotic
    mounts (some network filesystems) don't provide. If the pragma
    doesn't take we log it and carry on — the busy timeout still
    applies, so the failure mode is "slow" rather than "broken".
    """
    from sqlalchemy import event, text

    uri = app.config.get('SQLALCHEMY_DATABASE_URI', '')
    if not uri.startswith('sqlite'):
        return ''

    engine = db.engine

    @event.listens_for(engine, 'connect')
    def _apply_pragmas(dbapi_conn, _connection_record):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        try:
            cur.execute(f'PRAGMA busy_timeout = {int(busy_timeout_ms)}')
            cur.execute('PRAGMA journal_mode = WAL')
        finally:
            cur.close()

    # Force one connection through the listener now so the file-level
    # journal mode is switched at boot (it is persistent, but a fresh
    # DB file starts in delete mode) and so we can report it.
    mode = (db.session.execute(text('PRAGMA journal_mode')).scalar() or '').lower()
    db.session.commit()
    if mode == 'wal':
        logger.info(f'SQLite: WAL mode active, busy_timeout={busy_timeout_ms} ms')
    else:
        logger.warning(
            f'SQLite: WAL mode unavailable (journal_mode={mode!r}) — falling back '
            f'to busy_timeout={busy_timeout_ms} ms only. Concurrent reads may '
            f'block while a background sync writes.'
        )
    return mode


def _clock(hour, minute):
    """``HH:MM`` for a stored hour and (possibly empty) minute, else None."""
    from services.charge_time import clock
    return clock(hour, minute)


class Vehicle(db.Model):
    """Fleet vehicle. Multi-vehicle support landed in v2.29.0 — every
    Charge / VehicleSync / ParkingEvent / VehicleTrip / MaintenanceEntry
    row carries a vehicle_id FK that anchors the data to one specific
    car for life. Aggregate "fleet" stats sum across all vehicles;
    per-vehicle stats filter by vehicle_id.

    Lifecycle: ``is_archived = True`` retires a vehicle (sold / replaced)
    without losing its history. Archived vehicles still contribute to
    fleet-wide aggregates so the sold Kia's lifetime kWh / km / cost
    stays visible.
    """
    __tablename__ = 'vehicles'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(64), nullable=False)        # display name (e.g. "Robert's Niro")
    brand = db.Column(db.String(32))                       # "Kia", "Hyundai", "Skoda", ...
    model = db.Column(db.String(64))                       # "Niro EV 64kWh MY21"
    color = db.Column(db.String(7))                        # hex like "#0d6efd" — UI badge / chart color
    icon = db.Column(db.String(40))                        # bootstrap-icon class without the "bi-" prefix

    # Hardware — falls back to AppConfig defaults when NULL during
    # the migration window, but new vehicles should always set these.
    # ``battery_kwh`` is the *usable / net* capacity (what actually cycles
    # between 0–100 % usable SoC). Every kWh-from-SoC, cost, CO2, loss and
    # SoH figure is derived against this net number — it MUST be the net
    # value (e.g. 64.0 for a Kia e-Niro), never the gross pack size.
    battery_kwh = db.Column(db.Float)
    # v3.0.74: gross / brutto pack size (e.g. 67.3 kWh). Purely
    # informational — the manufacturer keeps a top/bottom buffer the car
    # never exposes, so SoH is *always* referenced to the usable net
    # capacity above. We store gross only to print it on the battery-health
    # certificate (a buyer expects to see both numbers) and to show the
    # buffer share. NULL = not entered → certificate simply omits it.
    # v3.0.154: gross is no longer only printed — with it the certificate can
    # say how much of the hidden buffer may already be spent (see
    # services/battery_analysis.capacity_picture).
    battery_kwh_gross = db.Column(db.Float)
    # v3.0.154: cell chemistry key (services/battery_analysis.CHEMISTRIES,
    # e.g. 'nmc622') and the number of cells in series — the battery page
    # draws the cells as a block and names the chemistry's top voltage.
    # Both optional; NULL = not entered.
    battery_chemistry = db.Column(db.String(16))
    battery_cells_series = db.Column(db.Integer)
    # v3.0.155: the unit this car's cloud reports distances in ('km'|'mi',
    # NULL = not judged yet). Stored values are ALWAYS km — the connector
    # converts on arrival. history_unit_fixed_at = when the history this
    # car had recorded in miles before v3.0.155 was converted to km
    # (services/unit_history; NULL = never, or undone).
    distance_source_unit = db.Column(db.String(2))
    history_unit_fixed_at = db.Column(db.DateTime)
    battery_soh_baseline = db.Column(db.Float)
    battery_co2_per_kwh = db.Column(db.Float)
    max_ac_kw = db.Column(db.Float)
    fossil_co2_per_km = db.Column(db.Float)
    # Comparison fuel car: name as shown under the CO2 chart (from the
    # downloaded catalogue, services/ice_catalog) and where the value came
    # from: 'catalog' | 'manual' | NULL (never chosen → default/EU mean).
    fossil_ref_label = db.Column(db.String(120))
    fossil_ref_source = db.Column(db.String(16))
    # Fuel of that car (petrol/diesel/lpg/cng) and an optional own consumption
    # in L/100 km; both NULL = derived from the CO2 figure as petrol.
    fossil_ref_fuel = db.Column(db.String(12))
    fossil_l_per_100km = db.Column(db.Float)
    # The electric car's system power and curb weight - what the comparison
    # suggestion matches on. NULL = taken from the spec table when needed.
    power_kw = db.Column(db.Float)
    curb_kg = db.Column(db.Float)
    recuperation_kwh_per_km = db.Column(db.Float)

    # API credentials — same shape as the legacy AppConfig.vehicle_api_*
    # keys, just per-vehicle. ``auto_sync`` gates whether the background
    # sync loop polls this vehicle (Phase 2 will wire this fully; in
    # Phase 1 only the primary still syncs from AppConfig).
    api_brand = db.Column(db.String(32))                    # 'kia' | 'hyundai' | 'vw' | 'mg' | ...
    api_username = db.Column(db.String(120))
    api_password = db.Column(db.String(120))
    api_pin = db.Column(db.String(40))
    api_region = db.Column(db.String(8))
    api_vin = db.Column(db.String(40))
    # Pleos only: the key's end date as typed from the portal ('YYYY-MM-DD').
    # Its own column, not the unused PIN box: a car switched from Kia keeps
    # its old PIN there for the way back.
    api_key_valid_until = db.Column(db.String(10))
    auto_sync = db.Column(db.Boolean, default=True)
    # v3.0.121: remote control (Škoda official API) is OFF unless the owner
    # turns it on for THIS car. Reading a vehicle's state and moving its
    # hardware are different permissions, and a connector that can do the
    # second one by default would make every stored API key a remote
    # control for a real car. Default False, and the API layer refuses the
    # command as well — a hidden button is not a safety property.
    remote_control_enabled = db.Column(db.Boolean, default=False, nullable=False,
                                       server_default='0')

    # ── Which wallbox at home this car charges on (v3.0.127) ──────────
    # The home energy meter can say how many kWh went through the wallbox
    # and how many of them came from the sun; it can never say WHICH car
    # was plugged in. That is the one thing we know and it does not, so
    # the binding lives here, per car, and is off until someone sets it.
    wallbox_link_enabled = db.Column(db.Boolean, default=False, nullable=False,
                                     server_default='0')
    # Empty = whichever wallbox the analyzer itself is configured for.
    # Set it only in a household with more than one box, where "the"
    # wallbox is not an answer.
    wallbox_device_key = db.Column(db.String(64))
    # v3.0.148: the owner declares that nothing else is ever plugged into
    # this box. The meter cannot know that and the car cannot prove it —
    # only the person who lives there can say it. Off by default, because a
    # wrong yes books a stranger's energy onto this car.
    wallbox_exclusive = db.Column(db.Boolean, default=False, nullable=False,
                                  server_default='0')

    # Lifecycle
    is_archived = db.Column(db.Boolean, default=False, nullable=False)
    # v3.0.74: Erstzulassung — the date the car was FIRST registered (new),
    # not when Robert bought it. This is the calendar clock the battery has
    # actually aged on, so the certificate's age / degradation benchmark is
    # driven by this. ``acquired_at`` stays the *ownership* start (used for
    # the "Besitzzeitraum" line and for how long WE have data). For a car
    # bought new the two coincide; for a used car they differ by years.
    first_registered_at = db.Column(db.Date)
    acquired_at = db.Column(db.Date)
    retired_at = db.Column(db.Date)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.now)

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'brand': self.brand,
            'model': self.model,
            'color': self.color,
            'icon': self.icon,
            'battery_kwh': self.battery_kwh,
            'battery_kwh_gross': self.battery_kwh_gross,
            'battery_chemistry': self.battery_chemistry,
            'battery_cells_series': self.battery_cells_series,
            'battery_soh_baseline': self.battery_soh_baseline,
            'battery_co2_per_kwh': self.battery_co2_per_kwh,
            'max_ac_kw': self.max_ac_kw,
            'fossil_co2_per_km': self.fossil_co2_per_km,
            'fossil_ref_label': self.fossil_ref_label,
            'fossil_ref_source': self.fossil_ref_source,
            'power_kw': self.power_kw,
            'curb_kg': self.curb_kg,
            'recuperation_kwh_per_km': self.recuperation_kwh_per_km,
            'distance_source_unit': self.distance_source_unit,
            'history_unit_fixed_at': (self.history_unit_fixed_at.isoformat()
                                      if self.history_unit_fixed_at else None),
            'api_brand': self.api_brand,
            'api_username': self.api_username,
            'api_pin': self.api_pin,
            'api_region': self.api_region,
            'api_vin': self.api_vin,
            'api_key_valid_until': self.api_key_valid_until,
            'remote_control_enabled': bool(self.remote_control_enabled),
            'wallbox_link_enabled': bool(self.wallbox_link_enabled),
            'wallbox_device_key': self.wallbox_device_key or '',
            'wallbox_exclusive': bool(self.wallbox_exclusive),
            'auto_sync': self.auto_sync,
            'is_archived': self.is_archived,
            'first_registered_at': self.first_registered_at.isoformat() if self.first_registered_at else None,
            'acquired_at': self.acquired_at.isoformat() if self.acquired_at else None,
            'retired_at': self.retired_at.isoformat() if self.retired_at else None,
            'notes': self.notes,
        }


class Charge(db.Model):
    __tablename__ = 'charges'

    id = db.Column(db.Integer, primary_key=True)
    # v2.29.0: per-vehicle scoping. Nullable for the migration window
    # (legacy rows written before vehicles existed); the startup hook
    # backfills every existing row to vehicle_id=1 (Vehicle#1 seeded
    # from AppConfig). Going forward the input form sets it from the
    # currently-active vehicle picker.
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), index=True)
    date = db.Column(db.Date, nullable=False, index=True)
    charge_hour = db.Column(db.Integer)  # 0-23, hour of charging start
    # v3.0.64: charging-end hour. Used to compute a time-weighted CO2
    # intensity across the whole charge window (start..end) instead of
    # just the start-hour snapshot. NULL = legacy / single-hour entry
    # (callers must fall back to ``get_co2_intensity`` for those).
    charge_end_hour = db.Column(db.Integer)  # 0-23, hour of charging end
    # v3.0.200: the minute inside those hours (0-59). NULL = "not known",
    # read as :00 — every row written before this version, and every source
    # that only knows the hour. The hours stay the unit the CO2 figure is
    # calculated in; the minutes only make the clock time exact.
    charge_start_min = db.Column(db.Integer)
    charge_end_min = db.Column(db.Integer)
    odometer = db.Column(db.Integer)  # km-Stand bei Ladung
    eur_per_kwh = db.Column(db.Float)
    kwh_loaded = db.Column(db.Float)
    total_cost = db.Column(db.Float)
    charge_type = db.Column(db.String(2))  # AC or DC
    soc_from = db.Column(db.Integer)
    soc_to = db.Column(db.Integer)
    soc_charged = db.Column(db.Integer)
    loss_kwh = db.Column(db.Float)
    loss_pct = db.Column(db.Float)
    co2_g_per_kwh = db.Column(db.Integer)
    co2_kg = db.Column(db.Float)
    # v3.0.92: how many times the ENTSO-E backfill has failed to find
    # grid data for this charge's date/time. Bounds retries so genuinely
    # unavailable dates stop being polled, while recent charges (ENTSO-E
    # publishes with a delay) get re-tried across boots until filled.
    co2_attempts = db.Column(db.Integer, default=0)
    # v3.0.116: True while the value is a fallback estimate from this
    # install's own history, written when the grid platform cannot be
    # reached. The backfill keeps such rows in its sights and replaces
    # them with the real number as soon as ENTSO-E answers again.
    co2_estimated = db.Column(db.Boolean, default=False)
    notes = db.Column(db.Text)
    location_lat = db.Column(db.Float)
    location_lon = db.Column(db.Float)
    location_name = db.Column(db.String(200))
    operator = db.Column(db.String(64))  # Anbieter/CPO of the charging station
    # Zusatzkosten — added v2.28.59 so providers with start fees /
    # contract base fees / blocking penalties can be tracked alongside
    # the per-kWh price. Both fees roll into total_cost so cost/100km
    # and similar aggregates reflect the true wallet impact.
    start_fee_eur = db.Column(db.Float)     # Vorgangs- oder Grundgebührenanteil
    blocking_fee_eur = db.Column(db.Float)  # Strafgebühr fürs Blockieren
    # v3.0.18: True on auto-detected charges (user forgot to start a
    # session; reconstructed from the is_charging window). The History
    # view marks these red and editing+saving clears the flag.
    needs_review = db.Column(db.Boolean, default=False)
    # v3.0.127: the home energy meter's record of this same charge, when one
    # was found. A row, not a set of copied numbers: the measurement belongs
    # to the meter and stays reversible, and an entry that could not be
    # matched to any car has to stay visible somewhere too.
    # Deliberately a plain integer and not a ForeignKey: wallbox_charges
    # already points back here, and a second constraint the other way makes
    # the two tables circular — which SQLite cannot create in one pass.
    wallbox_charge_id = db.Column(db.Integer, index=True)
    # v3.0.231: why an auto-detected charge wants checking, as codes
    # (``dc_power:106,price_unknown`` …, ``ok`` = nothing in particular).
    # Written by services/charge_kind.py, shown translated in the history.
    review_reason = db.Column(db.String(120))
    # v3.0.245: where the price per kWh came from. ``'tariff'`` = the
    # provider's tariff for that day (services/operator_tariffs.py); NULL =
    # typed in, read from the car or the old provider list. Cleared as soon as
    # a person changes the price.
    price_source = db.Column(db.String(16))
    # Tariff tables: the tariff behind the price (services/tariff_store.py).
    # ``price_source`` values: 'manual' | 'tariff' | 'invoice' | 'flat' |
    # 'place' (the price confirmed for this place) | 'estimate' (see below);
    # NULL on older rows = typed in, from the car or the old provider list.
    # ``price_snapshot_json`` is the rule as it was applied, so a charge keeps
    # its price when the tariff is changed later. Plain integers, no foreign
    # keys (a tariff can be deleted, the charge keeps its snapshot).
    tariff_id = db.Column(db.Integer, index=True)
    tariff_price_id = db.Column(db.Integer)
    price_snapshot_json = db.Column(db.Text)
    # Nobody knows this price: ``eur_per_kwh`` and ``total_cost`` hold an
    # estimate (services/price_estimate.py), like ``co2_estimated`` does for
    # the grid figure. Then ``price_source`` is 'estimate', ``price_quality``
    # 'sure' | 'likely' | 'rough' and ``price_basis_json`` says what it rests
    # on. A confirmed, typed, tariff or invoice price always replaces it.
    cost_estimated = db.Column(db.Boolean, default=False)
    price_quality = db.Column(db.String(8))
    price_basis_json = db.Column(db.Text)
    # Where the provider of the station came from and how sure that is:
    # history | osm | register:<cc> | wallbox | place | manual; sure | guess.
    operator_source = db.Column(db.String(24))
    operator_confidence = db.Column(db.String(8))
    # The currency the cost of this charge is in (ISO 4217): the tariff's
    # currency when the price came from a tariff (services/tariff_pricing.py).
    # NULL = the app's currency. Never converted; sums keep currencies apart.
    currency = db.Column(db.String(3))
    # v3.0.232: discounts. ``total_cost`` is what the charge really cost
    # (net), so every figure built on it — cost per 100 km, €/kWh, monthly
    # cost, the report — is net without being touched. ``gross_cost`` is the
    # price before the discount (NULL = no discount was ever applied, gross
    # equals total_cost) and ``discount_eur`` the amount taken off (NULL = 0).
    gross_cost = db.Column(db.Float)
    discount_eur = db.Column(db.Float)
    # Charging-invoice import. ``invoice_mark`` = 'price' (the
    # price came from the provider's invoice) or 'new' (the whole charge was
    # created from an invoice line); ``invoice_item_id`` the line it came
    # from (plain integer, released when the charge is deleted).
    invoice_mark = db.Column(db.String(8))
    invoice_item_id = db.Column(db.Integer, index=True)
    created_at = db.Column(db.DateTime, default=datetime.now)

    # The inputs a derived loss depends on. ``calculate_fields`` only derives a
    # loss while none is stored, so when one of these changes behind a stored
    # loss the number silently keeps describing a charge that no longer exists
    # (v3.0.223: a metered kWh figure replaced the estimate, the loss stayed).
    _LOSS_BASIS = ('kwh_loaded', 'soc_from', 'soc_to', 'charge_type',
                   'vehicle_id')

    def loss_basis(self):
        """Snapshot of everything the loss is derived from, plus the loss."""
        return {k: getattr(self, k) for k in self._LOSS_BASIS + ('loss_kwh',)}

    def drop_stale_loss(self, before):
        """One rule: a loss nobody retyped is re-derived when its basis moved.

        ``before`` is :meth:`loss_basis` taken before the change. A loss the
        person edited by hand (it differs from ``before``) always wins; one
        that is merely carried along unchanged is cleared so
        :meth:`calculate_fields` derives it again from the vehicle's own
        battery. Returns True when the loss was cleared.
        """
        if before.get('loss_kwh') is None or self.loss_kwh != before['loss_kwh']:
            return False
        if all(getattr(self, k) == before.get(k) for k in self._LOSS_BASIS):
            return False
        self.loss_kwh = None
        self.loss_pct = None
        return True

    @property
    def gross_total(self):
        """Price before any discount (equals ``total_cost`` without one)."""
        if self.gross_cost is not None and self.discount_eur:
            return self.gross_cost
        return self.total_cost

    @property
    def loss_estimated(self):
        """True where the loss is a rough estimate rather than a measurement.

        An LFP pack's state-of-charge is nearly flat over most of the range
        and the last stretch up to 100 % is balancing, not storing: the
        displayed percentage there says little about the energy that landed
        in the pack, so ΔSoC × capacity is not a trustworthy net figure.
        """
        if self.soc_to is None or self.soc_to < 100 or not self.vehicle_id:
            return False
        v = db.session.get(Vehicle, self.vehicle_id)
        return bool(v is not None and (v.battery_chemistry or '').lower() == 'lfp')

    @staticmethod
    def loss_estimated_clause():
        """SQL twin of :attr:`loss_estimated` (for averages in queries)."""
        from sqlalchemy import and_, func as _f
        lfp = db.session.query(Vehicle.id).filter(
            _f.lower(_f.coalesce(Vehicle.battery_chemistry, '')) == 'lfp')
        return and_(Charge.soc_to.isnot(None), Charge.soc_to >= 100,
                    Charge.vehicle_id.in_(lfp.subquery().select()))

    def calculate_cost(self):
        """``total_cost`` (and ``gross_cost``) from price, kWh, fees and
        discount. Leaves both alone when none of them says anything."""
        gross = None
        if self.eur_per_kwh is not None and self.kwh_loaded is not None:
            base_cost = self.eur_per_kwh * self.kwh_loaded
            base_cost += float(self.start_fee_eur or 0)
            base_cost += float(self.blocking_fee_eur or 0)
            gross = round(base_cost, 2)
        elif self.start_fee_eur is not None or self.blocking_fee_eur is not None:
            # Charge with no kWh-based cost (e.g. PV at €0 with only a
            # Grundgebühr-Anteil) — total still reflects the extras.
            gross = round(
                float(self.start_fee_eur or 0) + float(self.blocking_fee_eur or 0), 2
            )
        if gross is not None:
            # v3.0.232: the price is the gross figure; a discount comes off it
            # and never takes the charge below zero.
            disc = float(self.discount_eur or 0)
            if disc > 0:
                self.gross_cost = gross
                self.total_cost = round(max(gross - disc, 0.0), 2)
            else:
                self.gross_cost = None
                self.total_cost = gross
        elif self.discount_eur and self.gross_cost is not None:
            self.total_cost = round(
                max(float(self.gross_cost) - float(self.discount_eur), 0.0), 2)

    def calculate_fields(self, battery_kwh=None, efficiency=None):
        """Auto-calculate derived fields.

        ``efficiency`` (0<e<1) is the per-vehicle AC/PV charge efficiency
        (net energy in battery ÷ gross energy from the wall). v3.0.15
        uses it to recover a sensible loss when ``kwh_loaded`` was filled
        from the *theoretical* SoC delta (live timer / SoC-delta path
        write the loss-free figure, so ``gross − net`` collapses to ~0
        and the old guard then froze a false ``loss_kwh = 0.0`` in place
        forever via the intermediate-save round-trip).
        """
        self.calculate_cost()
        if self.soc_from is not None and self.soc_to is not None:
            self.soc_charged = self.soc_to - self.soc_from
            # v3.0.15: treat a stored 0.0 as "not set". A real charge
            # never has exactly zero loss; the only way loss_kwh becomes
            # 0.0 is the auto-calc collapsing (theoretical kwh_loaded) —
            # so re-deriving is strictly better than freezing a false 0.
            loss_unset = self.loss_kwh is None or self.loss_kwh == 0.0
            if loss_unset and battery_kwh and self.kwh_loaded and self.soc_charged and self.soc_charged > 0:
                kwh_in_battery = self.soc_charged / 100 * battery_kwh
                calculated_loss = round(self.kwh_loaded - kwh_in_battery, 3)
                if (calculated_loss <= 0.05
                        and efficiency and 0.0 < efficiency < 1.0
                        and (self.charge_type or 'AC') in ('AC', 'PV')):
                    # kwh_loaded ≈ theoretical net → derive gross loss
                    # from the vehicle's measured charge efficiency
                    # instead of recording a physically-impossible 0.
                    calculated_loss = round(
                        kwh_in_battery * (1.0 / efficiency - 1.0), 3
                    )
                if calculated_loss <= 0.05 and self.charge_type == 'DC':
                    # v3.0.231: a DC charge whose kWh is only the SoC jump
                    # has no measured loss. The AC model does not apply
                    # (no on-board charger) and 0 % would be a claim —
                    # without the charging point's meter it is unknown.
                    self.loss_kwh = None
                    self.loss_pct = None
                else:
                    self.loss_kwh = max(calculated_loss, 0.0)
        if self.loss_kwh is not None and self.kwh_loaded and self.kwh_loaded > 0:
            self.loss_pct = round(self.loss_kwh / self.kwh_loaded * 100, 2)
        if self.co2_g_per_kwh is not None and self.kwh_loaded is not None:
            self.co2_kg = round(self.kwh_loaded * self.co2_g_per_kwh / 1000, 2)

    def to_dict(self):
        return {
            'id': self.id,
            'date': self.date.isoformat() if self.date else None,
            'charge_hour': self.charge_hour,
            'charge_end_hour': self.charge_end_hour,
            'charge_start_min': self.charge_start_min,
            'charge_end_min': self.charge_end_min,
            'start_clock': _clock(self.charge_hour, self.charge_start_min),
            'end_clock': _clock(self.charge_end_hour, self.charge_end_min),
            'odometer': self.odometer,
            'eur_per_kwh': self.eur_per_kwh,
            'kwh_loaded': self.kwh_loaded,
            'total_cost': self.total_cost,
            'gross_cost': self.gross_total,
            'discount_eur': self.discount_eur or 0.0,
            'charge_type': self.charge_type,
            'soc_from': self.soc_from,
            'soc_to': self.soc_to,
            'soc_charged': self.soc_charged,
            'loss_kwh': self.loss_kwh,
            'loss_pct': self.loss_pct,
            'loss_estimated': self.loss_estimated,
            'review_reason': self.review_reason,
            'co2_g_per_kwh': self.co2_g_per_kwh,
            'co2_kg': self.co2_kg,
            'co2_estimated': bool(self.co2_estimated),
            'notes': self.notes,
            'location_lat': self.location_lat,
            'location_lon': self.location_lon,
            'location_name': self.location_name,
            'operator': self.operator,
            'start_fee_eur': self.start_fee_eur,
            'blocking_fee_eur': self.blocking_fee_eur,
            'invoice_mark': self.invoice_mark,
            'price_source': self.price_source,
            'cost_estimated': bool(self.cost_estimated),
            'price_quality': self.price_quality if self.cost_estimated else None,
            'tariff_id': self.tariff_id,
            'currency': self.currency,
        }


@db.event.listens_for(Charge, 'before_update')
def _estimate_ends_when_replaced(_mapper, _connection, c):
    """One rule for every writer (forms, imports, wallbox, invoices): the
    moment somebody else sets the price, it is no estimate any more. Only
    services/price_estimate.py writes estimates (it marks the object)."""
    if c.__dict__.pop('_estimate_write', False):
        return
    state = db.inspect(c)
    if c.price_source == 'estimate':
        if state.attrs.price_source.history.has_changes():
            c.cost_estimated = True         # an undone change put it back
            return
        if not state.attrs.eur_per_kwh.history.has_changes():
            return
        c.price_source = None
    elif not c.cost_estimated:
        return
    c.cost_estimated = False
    c.price_quality = None
    c.price_basis_json = None


class Discount(db.Model):
    """A voucher, credit, free-kWh grant, percentage coupon or points account
    of one charging provider (v3.0.232).

    ``kind`` decides what the balance counts: ``voucher`` euros, ``kwh`` free
    kilowatt-hours, ``percent`` uses of a percentage coupon, ``points`` points
    worth ``points_eur`` euros each. The balance is never stored: it is the
    sum of the ledger (:class:`DiscountEntry`), so it cannot drift from what
    was actually granted and redeemed.
    """
    __tablename__ = 'discounts'

    id = db.Column(db.Integer, primary_key=True)
    uid = db.Column(db.String(16), unique=True, index=True)
    operator = db.Column(db.String(64), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)
    label = db.Column(db.String(120))
    note = db.Column(db.Text)
    #: percent: the percentage; others: unused (the balance lives in the ledger)
    percent = db.Column(db.Float)
    #: percent: optional ceiling of one redemption in euros
    max_eur = db.Column(db.Float)
    #: points: euro value of one point
    points_eur = db.Column(db.Float)
    valid_until = db.Column(db.Date)
    created_at = db.Column(db.DateTime, default=datetime.now)


class DiscountEntry(db.Model):
    """One line in a discount's ledger: ``delta`` is in the discount's own
    unit (+ granted/credited, − redeemed). ``eur`` is the euro effect of a
    redemption, kept so the saving stays readable if the rate changes."""
    __tablename__ = 'discount_entries'

    id = db.Column(db.Integer, primary_key=True)
    uid = db.Column(db.String(16), unique=True, index=True)
    discount_id = db.Column(db.Integer, db.ForeignKey('discounts.id'),
                            nullable=False, index=True)
    #: grant | credit | redeem | adjust
    entry_type = db.Column(db.String(10), nullable=False)
    date = db.Column(db.Date, nullable=False)
    delta = db.Column(db.Float, nullable=False)
    eur = db.Column(db.Float)
    #: plain integer, not a ForeignKey: the entry must survive its charge
    #: being deleted only long enough for the service to release it
    charge_id = db.Column(db.Integer, index=True)
    note = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.now)



class InvoiceImport(db.Model):
    """One charging-provider invoice that came in over
    ``POST /api/import/charging-invoice``. ``invoice_key`` is the
    SHA-256 of the normalised provider name and the hash of the invoice
    number, so the same invoice sent twice is recognised and changes nothing.
    The invoice number itself is never stored."""
    __tablename__ = 'invoice_imports'

    id = db.Column(db.Integer, primary_key=True)
    invoice_key = db.Column(db.String(64), unique=True, index=True, nullable=False)
    provider = db.Column(db.String(64), nullable=False)
    number_sha256 = db.Column(db.String(64), nullable=False)
    invoice_date = db.Column(db.Date)
    period_from = db.Column(db.Date)
    period_to = db.Column(db.Date)
    currency = db.Column(db.String(3))
    total = db.Column(db.Float)
    #: JSON {"accepted": n, "changed": n, "duplicate": n, "unmatched": n}
    counts_json = db.Column(db.Text)
    #: JSON {"status": ..., "monthly": ...} or NULL
    base_fee_json = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.now)


class InvoiceItem(db.Model):
    """One session line of an imported invoice and what became of it.

    ``status``: accepted (a new charge was created from it), changed (an
    existing charge took its price), unmatched (waiting for the user),
    assigned / created (the user settled an unmatched line), dismissed.
    ``item_key`` (provider, start, end, kWh) recognises the same session on
    a later invoice."""
    __tablename__ = 'invoice_items'

    id = db.Column(db.Integer, primary_key=True)
    import_id = db.Column(db.Integer, db.ForeignKey('invoice_imports.id'),
                          nullable=False, index=True)
    idx = db.Column(db.Integer, nullable=False)
    item_key = db.Column(db.String(64), index=True, nullable=False)
    ref = db.Column(db.String(64))
    start_at = db.Column(db.DateTime, nullable=False)
    end_at = db.Column(db.DateTime)
    kwh = db.Column(db.Float, nullable=False)
    price = db.Column(db.Float, nullable=False)
    session_fee = db.Column(db.Float)
    blocking_fee = db.Column(db.Float)
    unit_price = db.Column(db.Float)
    charge_type = db.Column(db.String(2))
    location = db.Column(db.String(200))
    evse_id = db.Column(db.String(64))
    vehicle_id = db.Column(db.Integer)
    status = db.Column(db.String(12), nullable=False, index=True)
    reason = db.Column(db.String(32))
    #: comma-separated charge ids that came into question (unmatched only)
    candidates = db.Column(db.String(200))
    #: plain integer like DiscountEntry.charge_id: released when the charge goes
    charge_id = db.Column(db.Integer, index=True)
    #: JSON of the charge fields before the invoice changed them
    prev_json = db.Column(db.Text)
    resolved_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.now)

class WallboxCharge(db.Model):
    """One charge as the home energy meter saw it.

    Kept as its own row rather than a handful of extra columns on
    :class:`Charge`, for three reasons that each showed up while building it:

    * **A measurement is not an entry.** The charge row is the user's — they
      may edit the price, correct the odometer, confirm or delete it. The
      meter's reading is a fact about a wallbox between two timestamps and must
      not be quietly rewritten by an edit, nor lost by one.
    * **Not every charge finds a car.** With two cars on one wallbox the meter
      cannot say which was plugged in; where the match is not unambiguous, the
      reading has to stay *somewhere visible* instead of being dropped on the
      floor. ``match_state`` names why.
    * **Adoption must be reversible.** When the meter's kWh and cost are taken
      over into the charge row, whatever stood there before is kept here, so
      "undo" is a real operation and not an apology.

    ``source_id`` is the id the analyzer gave the charge. It is stable once the
    charge is over — which is the only time the link hands one out — so a
    re-poll of the same window re-finds this row instead of duplicating it.
    """
    __tablename__ = 'wallbox_charges'

    id = db.Column(db.Integer, primary_key=True)
    source_id = db.Column(db.String(64), nullable=False, index=True)
    device_key = db.Column(db.String(64), nullable=False, default='')
    start_ts = db.Column(db.Integer, nullable=False, index=True)
    end_ts = db.Column(db.Integer, nullable=False)

    energy_kwh = db.Column(db.Float)
    # NULL, never 0.0, where no supply meter covered the window: a zero would
    # read as "no sun that day", which is a different statement from "nobody
    # measured".
    solar_kwh = db.Column(db.Float)
    battery_kwh = db.Column(db.Float)
    grid_kwh = db.Column(db.Float)
    cost_eur = db.Column(db.Float)
    cost_model = db.Column(db.String(16))     # 'source' (split) | 'fixed' (flat tariff)
    coverage = db.Column(db.Float)            # 0..1 of the window the meters saw
    avg_power_w = db.Column(db.Float)
    peak_power_w = db.Column(db.Float)
    session_count = db.Column(db.Integer)

    # ── The match ─────────────────────────────────────────────────────
    charge_id = db.Column(db.Integer, db.ForeignKey('charges.id'), index=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), index=True)
    # 'matched'  — exactly one charge of one car fits this window
    # 'unmatched'— no charge fits (car charged elsewhere, or none logged yet)
    # 'ambiguous'— more than one car could have been the one plugged in
    match_state = db.Column(db.String(16), default='unmatched', index=True)
    match_note = db.Column(db.String(200))
    match_delta_s = db.Column(db.Integer)     # start-time distance of the match

    # What stood in the charge row before the meter's numbers were taken
    # over. NULL = nothing was ever taken over from here.
    prev_kwh_loaded = db.Column(db.Float)
    prev_total_cost = db.Column(db.Float)
    prev_eur_per_kwh = db.Column(db.Float)
    # A home charge also loses its "please check" flag and may be re-typed as
    # PV, so both belong to the same undo. Without them, taking a measurement
    # back would restore the numbers and silently keep the rest.
    prev_needs_review = db.Column(db.Boolean)
    prev_charge_type = db.Column(db.String(2))
    # The grid intensity the entry carried before the measured mix replaced
    # it. Kept for the undo — and as the base every recomputation starts from,
    # so mixing never happens twice on top of itself.
    prev_co2_g_per_kwh = db.Column(db.Integer)
    applied_at = db.Column(db.DateTime)
    # Somebody pressed "undo" on this reading. The catch-up pass must never
    # argue with that: an automatic rule that quietly re-does what a person
    # has just undone is not an automatism, it is a fight.
    undone_at = db.Column(db.DateTime)

    fetched_at = db.Column(db.DateTime, default=datetime.now)
    matched_at = db.Column(db.DateTime)

    __table_args__ = (
        db.UniqueConstraint('device_key', 'source_id', name='uq_wallbox_charge'),
    )

    @property
    def split_known(self):
        """Do we know where these kilowatt-hours came from?

        🔴 NOT the same question as ``cost_model == 'source'``. That one says
        how the PRICE was worked out. A house with no PV and no battery has no
        split to measure and is billed at a flat tariff — and yet its mix is
        known exactly: all of it came off the grid. Asking the wrong one of the
        two hid the red bar on precisely the houses whose charge is all red.
        """
        return (self.energy_kwh is not None and self.energy_kwh > 0
                and self.solar_kwh is not None and self.battery_kwh is not None
                and self.grid_kwh is not None)

    @property
    def solar_share(self):
        """Sun + battery as a fraction of the charge, or None if unmeasured."""
        if self.cost_model != 'source' or not self.energy_kwh:
            return None
        own = float(self.solar_kwh or 0) + float(self.battery_kwh or 0)
        return round(own / float(self.energy_kwh), 4)

    def to_dict(self):
        return {
            'id': self.id,
            'source_id': self.source_id,
            'device_key': self.device_key,
            'start_ts': self.start_ts,
            'end_ts': self.end_ts,
            'duration_s': max(0, int(self.end_ts or 0) - int(self.start_ts or 0)),
            'energy_kwh': self.energy_kwh,
            'solar_kwh': self.solar_kwh,
            'battery_kwh': self.battery_kwh,
            'grid_kwh': self.grid_kwh,
            'cost_eur': self.cost_eur,
            'cost_model': self.cost_model,
            'measured': self.cost_model == 'source',
            'split_known': self.split_known,
            'coverage': self.coverage,
            'solar_share': self.solar_share,
            'avg_power_w': self.avg_power_w,
            'peak_power_w': self.peak_power_w,
            'session_count': self.session_count,
            'charge_id': self.charge_id,
            'vehicle_id': self.vehicle_id,
            'match_state': self.match_state,
            'match_note': self.match_note,
            'applied': self.applied_at is not None,
            'undone': self.undone_at is not None,
            'fetched_at': self.fetched_at.isoformat() if self.fetched_at else None,
        }


class AppConfig(db.Model):
    __tablename__ = 'app_config'

    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.Text)

    @staticmethod
    def get(key, default=None):
        if key is None:
            return default
        # The session only holds rows weakly: without a reference every call
        # of a page asked the database again (2 000 reads per dashboard).
        refs = request_refs('app_config')
        if refs is not None and refs.get(key, 0) is None and not db.session.new:
            return default              # known to be unset in this request
        entry = db.session.get(AppConfig, key)
        if refs is not None:
            refs[key] = entry
        return entry.value if entry else default

    @staticmethod
    def set(key, value):
        entry = db.session.get(AppConfig, key)
        if entry:
            entry.value = str(value)
        else:
            entry = AppConfig(key=key, value=str(value))
            db.session.add(entry)
        db.session.commit()


@event.listens_for(Session, 'after_flush')
def _forget_unset_settings(session, _ctx):
    """A setting written in this request is no longer "known to be unset"."""
    if any(isinstance(o, AppConfig) for o in session.new):
        refs = request_refs('app_config')
        for key in [k for k, v in (refs or {}).items() if v is None]:
            del refs[key]


# ── Tariffs ───────────────────────────────────────────────────────────
# One place for "what does charging cost me": a tariff is a charging card /
# contract, it has dated prices and dated base fees. Until 3.0.284 this lived
# in three JSON keys of ``app_config`` (``operator_prices``,
# ``operator_tariffs``, ``operator_fee_periods``); services/tariff_store.py
# carries them over once and keeps those keys untouched as the way back.
class Tariff(db.Model):
    __tablename__ = 'tariffs'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    # The provider that issues the card. A charge at a station of the issuer
    # is "own network", anywhere else "roaming".
    issuer = db.Column(db.String(64), index=True)
    # Further providers whose stations count as the tariff's own network
    # (one name per line, comma separated or a JSON list). NULL = only the
    # issuer and the operator:<name> prices (services/tariff_pricing.py).
    network = db.Column(db.Text)
    currency = db.Column(db.String(3), nullable=False, default='EUR')  # ISO 4217
    tax_note = db.Column(db.String(200))
    # No longer offered for new charges. History keeps counting: its prices
    # and fees stay valid for the days they cover.
    archived = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.now)


class TariffPrice(db.Model):
    __tablename__ = 'tariff_prices'

    id = db.Column(db.Integer, primary_key=True)
    tariff_id = db.Column(db.Integer, db.ForeignKey('tariffs.id'), nullable=False, index=True)
    # own | roaming | operator:<name> | place:<id> | home | work
    scope = db.Column(db.String(96), nullable=False, default='own')
    kind = db.Column(db.String(3), nullable=False, default='any')   # any | ac | dc
    per_kwh = db.Column(db.Float)
    per_min = db.Column(db.Float)
    per_session = db.Column(db.Float)
    idle_per_min = db.Column(db.Float)      # blocking fee per minute …
    idle_after_min = db.Column(db.Integer)  # … after this many minutes
    idle_cap = db.Column(db.Float)          # … at most this much per charge
    # Time of day the price applies to, in minutes after midnight (start of
    # the charge counts); both NULL = all day. ``time_to`` before
    # ``time_from`` runs over midnight.
    time_from = db.Column(db.Integer)
    time_to = db.Column(db.Integer)
    # Both days included. ``valid_from`` NULL = an undated price taken over
    # from the old flat provider list; it is never used for a dated lookup.
    valid_from = db.Column(db.Date, index=True)
    valid_to = db.Column(db.Date)
    note = db.Column(db.String(120))
    created_at = db.Column(db.DateTime, default=datetime.now)


class TariffFee(db.Model):
    __tablename__ = 'tariff_fees'

    id = db.Column(db.Integer, primary_key=True)
    tariff_id = db.Column(db.Integer, db.ForeignKey('tariffs.id'), nullable=False, index=True)
    amount = db.Column(db.Float, nullable=False)
    interval = db.Column(db.String(8), nullable=False, default='month')  # month | year
    valid_from = db.Column(db.Date, nullable=False)
    valid_to = db.Column(db.Date)   # NULL = still running
    note = db.Column(db.String(120))
    # Carried over from somewhere (old flat fee, invoice) and not looked at
    # yet: shown for review, does not count. Column name avoids the SQL
    # keyword CHECK.
    check = db.Column('needs_check', db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.now)


class VehicleSync(db.Model):
    __tablename__ = 'vehicle_syncs'

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), index=True)  # v2.29.0
    timestamp = db.Column(db.DateTime, nullable=False, default=datetime.now, index=True)
    soc_percent = db.Column(db.Integer)
    odometer_km = db.Column(db.Integer)
    is_charging = db.Column(db.Boolean)
    charge_power_kw = db.Column(db.Float)
    estimated_range_km = db.Column(db.Integer)
    # Extended history columns
    battery_12v_percent = db.Column(db.Integer)
    battery_soh_percent = db.Column(db.Float)
    total_regenerated_kwh = db.Column(db.Float)  # rolling 3-month window (Kia/Hyundai)
    regen_cumulative_kwh = db.Column(db.Float)   # monotonic total since first sync
    consumption_30d_kwh_per_100km = db.Column(db.Float)
    location_lat = db.Column(db.Float)
    location_lon = db.Column(db.Float)
    # ECU timestamp from the payload's vehicleLocation.time — when the car
    # actually reported this GPS fix. Different from `timestamp` (which is
    # just when we polled). On Hyundai, cached-mode responses often echo
    # the last-known GPS long after the car last pinged; this field is
    # how the parking-event state machine detects stale echoes.
    location_last_updated_at = db.Column(db.DateTime)
    # When the car itself captured this data (naive local time), for the
    # connectors that state it. Not in TRACKED_FIELDS: it must never decide
    # whether a poll counts as unchanged.
    captured_at = db.Column(db.DateTime)
    # v3.0.231: the last poll that answered with exactly these values (naive
    # local). An unchanged poll writes no row, so without this a row says
    # nothing about how long its state lasted — a car read every hour looked
    # unobserved for 44 h and a charge in between was never filed. Not in
    # TRACKED_FIELDS.
    confirmed_at = db.Column(db.DateTime)
    raw_json = db.Column(db.Text)

    # Fields used for change detection (any difference triggers a new row).
    # regen_cumulative_kwh is derived from total_regenerated_kwh and must NOT
    # be in this list, otherwise rollover-zero deltas would still trigger rows.
    TRACKED_FIELDS = (
        'soc_percent', 'odometer_km', 'estimated_range_km',
        'battery_12v_percent', 'battery_soh_percent',
        'total_regenerated_kwh', 'consumption_30d_kwh_per_100km',
        'location_lat', 'location_lon',
    )

    @property
    def seen_until(self):
        """Until when this row's state is known to have held: the last poll
        that confirmed it unchanged, else the row's own time."""
        c = self.confirmed_at
        if c is not None and self.timestamp is not None and c > self.timestamp:
            return c
        return self.timestamp

    def differs_from(self, other):
        """Return True if any tracked field differs (None counts as different)."""
        if other is None:
            return True
        for f in self.TRACKED_FIELDS:
            a = getattr(self, f)
            b = getattr(other, f)
            if a is None and b is None:
                continue
            if a is None or b is None:
                return True
            # Floats: tolerate tiny noise
            if isinstance(a, float) or isinstance(b, float):
                if abs(float(a) - float(b)) > 1e-4:
                    return True
            elif a != b:
                return True
        return False


class VehicleExtras(db.Model):
    """The latest extra readings of one car (v3.0.270): next service, tyre
    pressures, 12 V voltage, charge limit, software version ... — whatever the
    car's data source delivers beyond the core sync fields. One row per car,
    one JSON object; an unknown key is simply not shown. Written by
    ``services/vehicle/extras.py``."""
    __tablename__ = 'vehicle_extras'

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), unique=True, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.now)
    data_json = db.Column(db.Text)


class VehicleExtraPoint(db.Model):
    """A sparse history point of one extra reading (tyre pressure, 12 V,
    service target, software version). Only written when the value moved
    noticeably and a minimum time has passed — never one row per poll."""
    __tablename__ = 'vehicle_extra_points'

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), index=True, nullable=False)
    key = db.Column(db.String(32), nullable=False, index=True)
    timestamp = db.Column(db.DateTime, nullable=False, default=datetime.now, index=True)
    value = db.Column(db.Float)
    text = db.Column(db.String(80))
    odometer_km = db.Column(db.Integer)


class ThgQuota(db.Model):
    __tablename__ = 'thg_quotas'

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), index=True)  # v3.0
    year_from = db.Column(db.Integer, nullable=False)
    year_to = db.Column(db.Integer, nullable=False)
    amount_eur = db.Column(db.Float, nullable=False)


class ParkingEvent(db.Model):
    """A single parking spell. Created when the vehicle stops at a new
    location, closed when it moves >100m away."""
    __tablename__ = 'parking_events'

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), index=True)  # v2.29.0
    arrived_at = db.Column(db.DateTime, nullable=False, index=True)
    last_seen_at = db.Column(db.DateTime)  # Most recent sync confirming this position
    departed_at = db.Column(db.DateTime, index=True)  # NULL = currently parked
    lat = db.Column(db.Float, nullable=False)
    lon = db.Column(db.Float, nullable=False)
    label = db.Column(db.String(32))   # 'home' | 'work' | 'favorite' | 'other'
    favorite_name = db.Column(db.String(120))  # name of matched favorite, if any
    address = db.Column(db.Text)
    odometer_arrived = db.Column(db.Integer)
    odometer_departed = db.Column(db.Integer)
    soc_arrived = db.Column(db.Integer)
    soc_departed = db.Column(db.Integer)


class VehicleTrip(db.Model):
    """Individual trip as a source reports it (Kia/Hyundai day trip list,
    MySkoda, Leapmotor Mate trips export, Data Act import).

    Secondary source, see ``docs/data_paths.json``: the driving log is built
    from pairs of ``ParkingEvent`` rows (a trip is the gap between two
    stops). These rows fill days without stops, add minutes and speeds to a
    paired trip, and are the km basis of the report. For Kia/Hyundai the car
    uploads a trip record at the end of every drive (unrelated to our
    polling) and `update_day_trip_info` pulls the list for a date from the
    endpoint the mobile apps use — server-side, no car wake-up, no 12V drain.

    `start_time` is derived from (date + hhmmss) in the vehicle's local
    timezone as reported by the server; we store it as naive datetime to
    match the rest of the schema. Trips without a parseable hhmmss are
    skipped at ingest time (should not happen in practice).
    """
    __tablename__ = 'vehicle_trips'
    # v3.0.109: uniqueness is per vehicle, not global. Two cars in a
    # fleet legitimately start a trip at the same wall-clock second, so a
    # bare UNIQUE(start_time) wrongly rejected the second car's trip and
    # rolled back the whole daily reconcile. The ingest code already
    # scopes its existence check by vehicle_id; the constraint now matches.
    __table_args__ = (
        db.UniqueConstraint('vehicle_id', 'start_time',
                            name='uq_vehicle_trips_vehicle_start'),
    )

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), index=True)  # v2.29.0
    trip_date = db.Column(db.Date, index=True, nullable=False)
    start_time = db.Column(db.DateTime, index=True, nullable=False)
    drive_minutes = db.Column(db.Integer)
    idle_minutes = db.Column(db.Integer)
    distance_km = db.Column(db.Float)
    avg_speed_kmh = db.Column(db.Float)
    max_speed_kmh = db.Column(db.Integer)
    # v3.0.55: MySkoda trip statistics expose recuperation and electric
    # consumption only as a daily aggregate (StatisticsEntry), not per
    # Trip. We carry the day's averages on every Trip row of that day —
    # callers attribute the trip's regen as ``distance_km × regen / 100``
    # and the trip's consumption likewise. Kia/Hyundai populate the
    # consumption side via the consumption_30d rolling average in
    # VehicleSync, so these two columns stay None there.
    regen_kwh_per_100km = db.Column(db.Float)
    consumption_kwh_per_100km = db.Column(db.Float)
    # v3.0.199: state of charge and place names at both ends. Only Leapmotor
    # Mate's trips export carries them (place names as text, no
    # coordinates); every other source leaves them empty.
    start_soc = db.Column(db.Float)
    end_soc = db.Column(db.Float)
    start_place = db.Column(db.String(120))
    end_place = db.Column(db.String(120))
    source = db.Column(db.String(32), default='sdk_day_trip_info')
    fetched_at = db.Column(db.DateTime, default=datetime.now)


class MaintenanceEntry(db.Model):
    """Maintenance log: inspections, tires, brakes, etc., with optional reminders."""
    __tablename__ = 'maintenance_log'

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), index=True)  # v2.29.0
    date = db.Column(db.Date, nullable=False, index=True)
    item_type = db.Column(db.String(40), nullable=False)  # 'inspection','tires','brakes','wiper','battery_12v','other'
    title = db.Column(db.String(120))
    odometer_km = db.Column(db.Integer)
    cost_eur = db.Column(db.Float)
    notes = db.Column(db.Text)
    next_due_km = db.Column(db.Integer)
    next_due_date = db.Column(db.Date)
    created_at = db.Column(db.DateTime, default=datetime.now)


class GeocodeCache(db.Model):
    """Reverse geocoding cache (Nominatim) — keyed by rounded lat/lon to avoid
    re-querying for nearby coords."""
    __tablename__ = 'geocode_cache'

    id = db.Column(db.Integer, primary_key=True)
    lat_key = db.Column(db.String(20), nullable=False, index=True)
    lon_key = db.Column(db.String(20), nullable=False, index=True)
    address = db.Column(db.Text)       # short form: "POI, PLZ Stadt" or "Straße Nr, PLZ Stadt"
    raw_json = db.Column(db.Text)      # full Nominatim response, lets us re-derive short form if format evolves
    fetched_at = db.Column(db.DateTime, default=datetime.now)


class OcmCache(db.Model):
    """Open Charge Map nearest-station lookup cache — keyed by rounded
    lat/lon (same scheme as GeocodeCache) so repeated charge-form GPS
    presses at the same spot don't re-hit the OCM API (which is rate-
    limited and key-gated). ``operator`` is the derived CPO name or NULL
    when OCM knows the station but not its operator; ``raw_json`` keeps
    the picked POI so the formatting can evolve without a refetch."""
    __tablename__ = 'ocm_cache'

    id = db.Column(db.Integer, primary_key=True)
    lat_key = db.Column(db.String(20), nullable=False, index=True)
    lon_key = db.Column(db.String(20), nullable=False, index=True)
    operator = db.Column(db.String(128))   # derived CPO name, e.g. "IONITY"
    title = db.Column(db.String(200))       # station title, e.g. "IONITY Berlin"
    distance_m = db.Column(db.Integer)      # metres from query point to the POI
    raw_json = db.Column(db.Text)           # the picked OCM POI object
    fetched_at = db.Column(db.DateTime, default=datetime.now)


class StationCache(db.Model):
    """Charging stations of one coarse tile, from one open data source.

    ``tile_key`` is a 0.25° grid cell ("48.25:11.50", the south-west
    corner) — the only place information that ever leaves the install
    (services/station_data). ``stations_json`` is the compact station list
    of that cell: ``[{"lat", "lon", "operator", "name", "power_kw",
    "kind", "capacity"}]``. ``status`` is ``ok`` / ``empty`` / ``error``
    (an error row only throttles the next attempt)."""
    __tablename__ = 'station_cache'
    __table_args__ = (
        db.UniqueConstraint('source', 'tile_key', name='uq_station_cache_tile'),
    )

    id = db.Column(db.Integer, primary_key=True)
    source = db.Column(db.String(32), nullable=False)
    tile_key = db.Column(db.String(16), nullable=False, index=True)
    fetched_at = db.Column(db.DateTime, nullable=False, default=datetime.now)
    status = db.Column(db.String(8), nullable=False, default='ok')
    count = db.Column(db.Integer, default=0)
    stations_json = db.Column(db.Text)


class WeatherCache(db.Model):
    """Daily mean temperature cache from Open-Meteo, keyed by date+coords."""
    __tablename__ = 'weather_cache'

    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False, index=True)
    lat_key = db.Column(db.String(20), nullable=False)
    lon_key = db.Column(db.String(20), nullable=False)
    temp_mean_c = db.Column(db.Float)
    fetched_at = db.Column(db.DateTime, default=datetime.now)


class ObdReading(db.Model):
    """A single cell-level battery snapshot read straight from the car's BMS
    over an ELM327 OBD-II dongle (v3.0.74).

    This is the data the charge-history-based certificate explicitly *could
    not* see: individual cell voltages, the cell-voltage spread (the single
    best imbalance / weak-cell indicator), pack temperatures and the BMS'
    own SoH register. Robert reads it with CarScanner today; now the tracker
    reads the very same PIDs itself — the browser talks to the dongle
    (Web Serial / Web Bluetooth), ships the raw hex frames here, and the
    server decodes + stores them so the certificate and the vehicle page can
    show a Flash-Test-grade cell report.

    Every decoded scalar is nullable — a profile that only answers some PIDs
    (or a decode that can't find a field) still stores what it got. The full
    per-cell arrays and the raw frames live in the JSON blobs so nothing is
    lost and a future decoder revision can re-parse historical captures.
    """
    __tablename__ = 'obd_readings'

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), index=True)
    timestamp = db.Column(db.DateTime, nullable=False, default=datetime.now, index=True)
    source = db.Column(db.String(32), default='elm327')  # transport used
    profile = db.Column(db.String(48))  # decoder profile key, e.g. 'kia_hyundai_ext'

    # Pack-level
    soc_bms_pct = db.Column(db.Float)        # BMS "real" SoC (before display buffer)
    soc_display_pct = db.Column(db.Float)    # dashboard SoC, if reported
    soh_pct = db.Column(db.Float)            # BMS State-of-Health register
    pack_voltage_v = db.Column(db.Float)
    pack_current_a = db.Column(db.Float)     # raw, sign per profile: Kia/Hyundai - = charge; XPENG disputed (majority - = charge), the consumer decides
    aux_battery_v = db.Column(db.Float)      # 12 V auxiliary battery

    # Cell voltages (V) — summary + full array in cell_voltages_json
    cell_count = db.Column(db.Integer)
    cell_min_v = db.Column(db.Float)
    cell_max_v = db.Column(db.Float)
    cell_avg_v = db.Column(db.Float)
    cell_delta_mv = db.Column(db.Float)      # (max-min) in millivolts — the imbalance number

    # Temperatures (°C) — summary + full array in cell_temps_json
    temp_min_c = db.Column(db.Float)
    temp_max_c = db.Column(db.Float)
    temp_avg_c = db.Column(db.Float)

    # Optional counters some BMS expose
    cumulative_charge_ah = db.Column(db.Float)
    cumulative_discharge_ah = db.Column(db.Float)
    # v3.0.167: the BMS energy counters. Until 3.0.166 the Kia/Hyundai
    # profile wrote THESE into the *_ah columns above.
    cumulative_charge_kwh = db.Column(db.Float)
    cumulative_discharge_kwh = db.Column(db.Float)
    odometer_km = db.Column(db.Integer)

    cell_voltages_json = db.Column(db.Text)  # JSON list[float] volts
    cell_temps_json = db.Column(db.Text)     # JSON list[float] °C
    raw_json = db.Column(db.Text)            # {pid: "raw hex response", ...} — audit / re-decode

    def to_dict(self):
        import json as _json
        def _arr(blob):
            try:
                return _json.loads(blob) if blob else None
            except (ValueError, TypeError):
                return None
        return {
            'id': self.id,
            'vehicle_id': self.vehicle_id,
            'timestamp': self.timestamp.isoformat() if self.timestamp else None,
            'source': self.source,
            'profile': self.profile,
            'soc_bms_pct': self.soc_bms_pct,
            'soc_display_pct': self.soc_display_pct,
            'soh_pct': self.soh_pct,
            'pack_voltage_v': self.pack_voltage_v,
            'pack_current_a': self.pack_current_a,
            'aux_battery_v': self.aux_battery_v,
            'cell_count': self.cell_count,
            'cell_min_v': self.cell_min_v,
            'cell_max_v': self.cell_max_v,
            'cell_avg_v': self.cell_avg_v,
            'cell_delta_mv': self.cell_delta_mv,
            'temp_min_c': self.temp_min_c,
            'temp_max_c': self.temp_max_c,
            'temp_avg_c': self.temp_avg_c,
            'odometer_km': self.odometer_km,
            'cumulative_charge_ah': self.cumulative_charge_ah,
            'cumulative_discharge_ah': self.cumulative_discharge_ah,
            'cumulative_charge_kwh': self.cumulative_charge_kwh,
            'cumulative_discharge_kwh': self.cumulative_discharge_kwh,
            'cell_voltages': _arr(self.cell_voltages_json),
            'cell_temps': _arr(self.cell_temps_json),
        }


class DiscardedReading(db.Model):
    """A wallbox reading somebody threw away, remembered so it stays away.

    🔴 Discarding used to delete the row and nothing else — and ``store_charges``
    finds a charge by ``(device_key, source_id)``, so with the row gone the very
    next fetch that covers the window files it again as new. A routine sync only
    asks for what is new and never noticed; a *full* one (the backfill window,
    or the first sync after a long outage) brings every discarded reading back
    at once. Ten readings cleaned up by hand on 2026-10-01 would have reappeared
    the first time somebody pressed the big button.

    The end is kept alongside the id because a meter cannot end two sessions on
    one device in the same second: that is what identifies the charge even when
    the analyzer offers it again with a later start and therefore a different id.

    Nothing is lost by remembering — the rows here are the record of what was
    thrown away, and a reading can be let back in by deleting its entry.
    """
    __tablename__ = 'discarded_readings'

    id = db.Column(db.Integer, primary_key=True)
    device_key = db.Column(db.String(64), index=True)
    source_id = db.Column(db.String(64), index=True)
    end_ts = db.Column(db.Integer, index=True)
    start_ts = db.Column(db.Integer)
    energy_kwh = db.Column(db.Float)
    discarded_at = db.Column(db.DateTime, default=datetime.now)

    def to_dict(self):
        return {
            'id': self.id,
            'device_key': self.device_key,
            'source_id': self.source_id,
            'start_ts': self.start_ts,
            'end_ts': self.end_ts,
            'energy_kwh': self.energy_kwh,
            'discarded_at': (self.discarded_at.isoformat()
                             if self.discarded_at else None),
        }


class EnergyDay(db.Model):
    """One day of the vendor's own energy report for one car (v3.0.218).

    Filled by ``POST /api/energy-days/import`` from a helper that reads the
    vendor's daily energy report outside the container (today: the XPENG
    car-owner web report). One row per vehicle, day and source — a second
    import of the same day updates the row instead of adding one, because the
    vendor's cloud corrects the last days when the car uploads late.

    All figures are the vendor's, unchanged: ``kwh_drive`` is net of
    ``kwh_recovered`` (the vendor defines drive energy as output minus
    recovery), ``kwh_total = kwh_drive + kwh_park``.
    """
    __tablename__ = 'energy_days'
    __table_args__ = (
        db.UniqueConstraint('vehicle_id', 'day', 'source',
                            name='uq_energy_days_vehicle_day_source'),
    )

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), index=True,
                           nullable=False)
    day = db.Column(db.Date, index=True, nullable=False)
    source = db.Column(db.String(32), nullable=False, default='xpeng_web')
    km = db.Column(db.Float)
    kwh_per_100km = db.Column(db.Float)
    kwh_total = db.Column(db.Float)
    kwh_drive = db.Column(db.Float)
    kwh_park = db.Column(db.Float)
    kwh_recovered = db.Column(db.Float)
    avg_speed_kmh = db.Column(db.Float)
    avg_temp_c = db.Column(db.Float)
    #: JSON {"drive": [{"type", "kwh"}], "park": [...]} — vendor categories.
    categories_json = db.Column(db.Text)
    source_updated_at = db.Column(db.DateTime)
    imported_at = db.Column(db.DateTime, default=datetime.now)


class VendorAccount(db.Model):
    """A vendor web session the tracker reads a report with (v3.0.220).

    Today one kind: the XPENG car-owner web energy report (``source =
    'xpeng_web'``). One row per tracker vehicle and source; several XPENG
    accounts or cars per install are several rows.

    ``session_enc`` is the session document (cookies of the vendor's web
    sign-in) sealed by ``services.session_vault`` — never plain, never in a
    log, never in an export. ``report_vehicle_key`` tells the cars of one
    account apart without storing the VIN (``xpeng_web.vehicle_key``).
    """
    __tablename__ = 'vendor_accounts'
    __table_args__ = (
        db.UniqueConstraint('vehicle_id', 'source', name='uq_vendor_accounts_vehicle_source'),
    )

    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), index=True,
                           nullable=False)
    source = db.Column(db.String(32), nullable=False, default='xpeng_web')
    session_enc = db.Column(db.Text)
    report_vehicle_key = db.Column(db.String(32))
    report_vehicle_type = db.Column(db.String(64))
    report_vin_tail = db.Column(db.String(8))
    #: JSON list of days already fetched (only the last 3 are fetched again).
    known_days = db.Column(db.Text)
    enabled = db.Column(db.Boolean, default=True, nullable=False)
    #: ok | expired | error | new
    last_session = db.Column(db.String(16), default='new')
    last_detail = db.Column(db.String(200))
    last_run_at = db.Column(db.DateTime)
    last_ok_at = db.Column(db.DateTime)
    expired_since = db.Column(db.DateTime)
    #: set when a run is wanted soon (new sign-in, button) — cleared by the run
    run_requested_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now)


# ── fuel prices for the combustion-car comparison (services/fuel_price) ──
class FuelPrice(db.Model):
    """One published fuel price: a station, an area around a point, a
    region, a country or a world/estimate figure for one period.

    Filled only by the fetch loops of the sources (``FuelSource``
    adapters); read offline by ``services.fuel_price.core.resolve``.
    ``region`` is an ISO 3166-2 code or the source's own code (PADD,
    département, province); ``station_key`` is set only for one station.
    ``lat``/``lon`` are the station or the centre of an area (``station``
    and ``area`` rows only, never a charge's coordinate). ``price`` is per
    ``unit`` (l, gal or kg) in ``currency`` (ISO 4217), as published.
    A day is ``period_start == period_end``; a week or month spans it.
    """
    __tablename__ = 'fuel_prices'

    id = db.Column(db.Integer, primary_key=True)
    source = db.Column(db.String(32), nullable=False)
    country = db.Column(db.String(2), nullable=False)
    region = db.Column(db.String(16))
    station_key = db.Column(db.String(64))
    fuel = db.Column(db.String(8), nullable=False)       # petrol|diesel|lpg|cng
    grade = db.Column(db.String(8), nullable=False)      # e5|e10|regular|premium|diesel|lpg|cng
    period_start = db.Column(db.Date, nullable=False)
    period_end = db.Column(db.Date, nullable=False)
    price = db.Column(db.Float, nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    unit = db.Column(db.String(3), nullable=False, default='l')  # l|gal|kg
    level = db.Column(db.String(8), nullable=False)      # station|area|region|country|world|estimate
    lat = db.Column(db.Float)
    lon = db.Column(db.Float)
    fetched_at = db.Column(db.DateTime, default=datetime.now)


# The natural key. SQLite treats NULLs in a UNIQUE constraint as distinct,
# so the key reads region/station_key through IFNULL.
db.Index('uq_fuel_prices_key', FuelPrice.source, FuelPrice.country,
         db.func.ifnull(FuelPrice.region, ''), db.func.ifnull(FuelPrice.station_key, ''),
         FuelPrice.grade, FuelPrice.period_start, unique=True)
db.Index('ix_fuel_prices_lookup', FuelPrice.country, FuelPrice.fuel, FuelPrice.level,
         FuelPrice.period_start)


class FxRate(db.Model):
    """A reference exchange rate: 1 ``base`` = ``rate`` ``currency`` on
    ``day`` (ECB euro reference rates, working days only)."""
    __tablename__ = 'fx_rates'
    __table_args__ = (
        db.UniqueConstraint('day', 'base', 'currency', 'source', name='uq_fx_rates_day'),
    )

    id = db.Column(db.Integer, primary_key=True)
    day = db.Column(db.Date, nullable=False, index=True)
    base = db.Column(db.String(3), nullable=False, default='EUR')
    currency = db.Column(db.String(3), nullable=False)
    rate = db.Column(db.Float, nullable=False)
    source = db.Column(db.String(16), nullable=False, default='ecb')


class ChargeFuelRef(db.Model):
    """The fuel price a charge is compared with, as last worked out by
    ``services.fuel_price.core.resolve``: the value, where it came from and
    how exact it is. One row per charge; ``inputs_hash`` tells whether the
    inputs (charge, car, settings, price data) changed since.

    ``price_local`` is per ``unit`` (l or kg; gallons converted) in
    ``currency``; ``price_app`` the same in the app's currency (``fx_day`` =
    day of the exchange rate used, NULL when no conversion was needed).
    ``stage`` 1-5 of the cascade, ``level`` station|area|region|country|
    world|estimate|fixed. ``future`` marks a value from after the charge
    day (allowed only for stage 4 and 5)."""
    __tablename__ = 'charge_fuel_ref'

    charge_id = db.Column(db.Integer, db.ForeignKey('charges.id', ondelete='CASCADE'),
                          primary_key=True)
    fuel = db.Column(db.String(8), nullable=False)
    grade = db.Column(db.String(8))
    price_local = db.Column(db.Float, nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    unit = db.Column(db.String(3), nullable=False, default='l')
    price_app = db.Column(db.Float)
    app_currency = db.Column(db.String(3))
    fx_day = db.Column(db.Date)
    stage = db.Column(db.Integer, nullable=False)
    level = db.Column(db.String(8), nullable=False)
    source = db.Column(db.String(32), nullable=False)
    country = db.Column(db.String(2))
    region = db.Column(db.String(16))
    period_start = db.Column(db.Date)
    period_end = db.Column(db.Date)
    distance_km = db.Column(db.Float)
    future = db.Column(db.Boolean, default=False, nullable=False)
    computed_at = db.Column(db.DateTime, default=datetime.now)
    inputs_hash = db.Column(db.String(64))


class ChargeFuelRefLog(db.Model):
    """Every time the background recalculation replaced a stored fuel price
    of a charge: when, why (``inputs`` = the charge, car or currency changed;
    ``better`` = a more exact level arrived; ``data`` = an estimate or the
    fixed value gave way to a figure), the old and the new value (price in
    the app's currency, level, source). Kept values and first fills are not
    logged; the copy of the database taken before the first run holds those."""
    __tablename__ = 'charge_fuel_ref_log'

    id = db.Column(db.Integer, primary_key=True)
    charge_id = db.Column(db.Integer, db.ForeignKey('charges.id', ondelete='CASCADE'),
                          index=True, nullable=False)
    at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    reason = db.Column(db.String(8), nullable=False)
    old_price = db.Column(db.Float)
    old_level = db.Column(db.String(8))
    old_source = db.Column(db.String(32))
    new_price = db.Column(db.Float)
    new_level = db.Column(db.String(8))
    new_source = db.Column(db.String(32))
