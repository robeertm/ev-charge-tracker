# Evaluation: `juherr/awesome-ev-charging` for EV Charge Tracker

**Repo:** https://github.com/juherr/awesome-ev-charging (curated "awesome" list, ~155 stars)
**Question:** Is the list useful for the Charge Tracker? Can we adopt anything from it?
**As of:** 2026-08-04 · checked against app version 3.0.70 (follow-up: second adoption added)

---

## Summary

The list is well maintained, but it is an **infrastructure/protocol list**. It targets people who
build *charging stations, backends and roaming networks* (CPO/EMSP side). Our tracker is a
**consumption log on the vehicle side**: it pulls telemetry from the carmaker's app and records
charges, costs, CO₂, PV, trips and maintenance. The two domains barely overlap.

**About 90 % of the list is irrelevant for us** (OCPP, OCPI, ISO 15118, OICP/eMIP, calibration law,
wallbox firmware, CPO/EMSP backends, battery emulators, Zephyr/RTOS, DATEX II …). These items assume
you operate a charging station or a charging network yourself, which we do not.

**Two entries are real, immediately actionable wins, and both have since been adopted:**
1. **Open Charge Map** (v3.0.70): operator auto-detection in the charge form via GPS.
2. **open-ev-data** (this commit): prefill battery kWh and AC/DC power when adding a vehicle.

Both plug straight into features we already have (GPS capture of the charging location and the
provider price autofill; and the manual `battery_kwh`/`max_ac_kw` field from which every charged kWh
is computed). Both are implemented **offline / no-cloud**, in line with the app's basic stance.

There are also 2–3 "interesting, but later/bigger" candidates (above all **evcc** as a data source
for home charging) and a few pure references.

---

## Systematic classification of the list

| Area of the list | Examples | Relevant for us? |
|---|---|---|
| OCPP (station ↔ backend) | 21 servers, 14 simulators, libraries in 10 languages | **No**: we run no station or backend |
| OCPI / OICP / eMIP (roaming) | CPO/EMSP servers, hubs | **No**: roaming between networks is not our topic |
| ISO 15118 / Plug&Charge | RISE V2G, PLC sniffer | **No**: vehicle↔station handshake, close to hardware |
| Calibration law / OCMF | transparenzsoftware, OCMF spec | **Edge case**: see below (signed meter values from charging receipts) |
| Wallbox/EVSE firmware | OpenEVSE, esp32-evse, SmartEVSE | **No**: hardware firmware |
| Energy management | evcc, OpenEMS, SolarNetwork | **Partly**: evcc as a data source, see below |
| Home automation / EEBUS | Homey-SmartEVSE, eebus-go | **No**: control, not tracking |
| Battery | Battery-Emulator, open-battery-information | **No**: second-life storage |
| **Charging-location registries / datasets** | **Open Charge Map**, **open-ev-data**, chargeprice, EVMap, cars-dataset | **YES**: this is where the value is |
| Specs / error codes / DATEX II | schema-irve, unified-error-codes | **No**: for CPO data exchange |

---

## What we adopt, sorted by benefit

### 1. Open Charge Map: operator auto-detection  ✅ implemented
- **Repo:** `openchargemap/ocm-system`, export `openchargemap/ocm-export`, API `api.openchargemap.io/v3`
- **What it is:** a free, community-maintained open registry of ~600k charge points worldwide, with
  operator name, coordinates, connector type/power and sometimes price per station.
- **Why it fits:** The charge form already captures the GPS position (from the last vehicle position
  or the phone GPS) and turns it into an address via Nominatim. For the *same coordinate* OCM also
  returns the **CPO**, which is exactly the field that triggers the price autofill.
- **Implementation (this commit):**
  - `services/openchargemap_service.py` mirrors `geocode_service.py`: rate limiter, permanent DB
    cache (`OcmCache`), every error path returns `None` (the form must never hang on a third-party
    API). The pure core logic (haversine, nearest station, operator extraction, distance gate) is
    unit-tested offline: `tests/test_openchargemap.py`.
  - Read-only endpoint `GET /api/locations/operator?lat=&lon=` (analogous to `/api/locations/reverse`).
  - Charge form (`input.html`): after the GPS lookup the operator is suggested, but **only** if the
    field is empty and the station is less than 150 m away; a manually chosen provider always wins.
    Purely additive, wrapped in `try/catch`.
  - Settings: optional **OCM API key** (`AppConfig['ocm_api_key']`). OCM now requires a (free) key;
    without one the feature simply does nothing, so there is no regression.
  - i18n in all 6 languages.
- **Effort/risk:** small, built on an existing pattern; no DB migration needed (`create_all()`
  creates `ocm_cache` automatically).

### 2. open-ev-data: prefill vehicle master data  ✅ implemented
- **Repo:** `open-ev-data/open-ev-data-dataset` (license **CDLA-Permissive-2.0**), listed under
  "Data & Analytics".
- **What it is:** a versioned open dataset of ~1,200 EV variants with, among other things, the
  **usable battery capacity (net kWh)** and the **maximum AC/DC charging power** per car.
- **Why it fits:** When adding a vehicle, the user so far typed `battery_kwh` and `max_ac_kw` by hand
  (default 64). But **every** charged kWh, and with it every cost, CO₂ and loss figure, is computed
  from `battery_kwh` × SoC delta; a wrong capacity skews everything. The dataset provides exactly
  these two numbers for lookup. (Sanity check: Ioniq 5 → 72.6 kWh, Enyaq → 77 kWh match the real fleet.)
- **Why open-ev-data instead of cars-dataset (candidate from the previous round):** open-ev-data is
  **EV-specific** (net/gross kWh, AC/DC instead of generic car specs), **permissively licensed** and,
  above all, **fully bundleable offline**: no API key, no cloud, in line with the app's no-cloud
  stance. cars-dataset depends on a REST API. Hence this dataset.
- **Implementation (this commit):**
  - Slim extract `services/vehicle/ev_specs.json` (~120 kB, only make/model/variant + net_kwh/ac_kw/
    dc_kw): the upstream release is ~3 MB with dozens of unused fields that not every VM needs.
    Reproducible via `services/vehicle/build_ev_specs.py` (dev tool, needs network).
  - `services/vehicle/ev_specs_service.py` loads the bundle once (`lru_cache`) and does an
    accent-tolerant substring search (`skoda` finds `Škoda`); if the bundle is missing or broken it
    returns `[]` and the form keeps working. Unit-tested offline: `tests/test_ev_specs.py`.
  - Read-only endpoint `GET /api/vehicles/spec_search?q=` (analogous to the OCM pattern).
  - Vehicle form (`settings.html`): lookup field with a datalist; picking an entry fills
    `battery_kwh` and `max_ac_kw`, make/model only if empty. Purely additive; the user edits and
    saves as before.
  - i18n in all 6 languages.
- **Effort/risk:** small, additive; no DB schema, no migration, no network at runtime.

### 3. evcc: data source for home charging  🔶 candidate, bigger
- **Repo:** `evcc-io/evcc` (Go, very popular, PV surplus charging)
- **Idea:** If evcc runs on the wallbox, it records **every home charging session** including kWh,
  cost and **solar share**. That is exactly what we currently type in **manually** for home charging.
  evcc has a REST/MQTT API with session history, so an automatic import of home charges (including
  the PV split we otherwise estimate) is possible.
- **Why not now:** depends on whether and how evcc runs; needs its own connector plus dedup against
  existing charges; a UX decision on how auto-import and manual entry coexist. Worth its own small
  spike, not a blind build.

### 4. cars-dataset: prefill vehicle master data  ⤳ superseded by #2
- **Repo:** `vbalagovic/cars-dataset` (global car specifications + REST API)
- **Status:** The same idea (suggest battery kWh/AC when adding a vehicle) is implemented with
  **open-ev-data (#2)**: more EV-specific, permissively licensed, offline. cars-dataset remains only
  a fallback in case individual models are missing from open-ev-data (e.g. Kia Niro EV is currently
  not included there, so the field stays manual).

### 5. Calibration law / OCMF: import signed charging receipts  🔷 niche
- **Repo:** `SAFE-eV/OCMF-Open-Charge-Metering-Format`
- **Idea:** Public charging receipts carry cryptographically signed meter values (OCMF). Whoever has
  that file/QR code could import the **exact calibrated kWh** instead of the car's SoC estimate. Very
  accurate, but a niche workflow (the OCMF data of the receipt would have to be captured).

### 6. chargeprice: tariffs/prices per station  🔷 commercial
- **Repo:** `chargeprice/chargeprice-api-docs`
- **Idea:** automatic €/kWh per station. But it is a commercial API requiring approval/registration,
  which means more friction than our existing provider price directory. Only if OCM prices are not
  enough.

### Pure references (nothing to adopt)
- **EVMap** (Android app), **Pumperly** (route planner): finished apps, not integrable; at most a
  source of UX ideas.
- **OpenEMS / SolarNetwork / EEBUS / OpenEVSE**: control/hardware world, they belong in the home
  automation/wallbox setup, not in a tracking tool.

---

## Conclusion

The list is valuable as a *bookmark collection for the e-mobility ecosystem*, but it is not tailored
to consumption trackers. The two direct hits are now implemented and tested: **Open Charge Map**
(operator auto-detection, v3.0.70) and **open-ev-data** (battery/charging-power prefill when adding a
vehicle, this commit). Both work offline or with only an optional free key and cannot break anything.
The most interesting *next* step remains **evcc as an auto-import for home charging**, if evcc runs
on the wallbox: a small project of its own, not a by-product.
