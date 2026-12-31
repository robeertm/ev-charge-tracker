# Data paths: which page reads which table

This page answers one question: **when a page or API shows a number, which function reads it and from which table?** It exists because the trip data lives in two tables and it is easy to read the wrong one. `docs/data_paths.json` is the same map in machine-readable form; `tests/test_data_paths.py` parses the source (no network, no database) and fails when the map and the code drift apart: a listed function that is gone, a table a function no longer names, a route that moved, a new function that touches `vehicle_trips` without being listed here.

Nothing in this page changes behavior. It only describes it.

## Tables

| Table | Model | Role | What it holds |
|---|---|---|---|
| `charges` | `Charge` | primary | Every charging session (typed in, imported, detected, or written by a brand feed). |
| `vehicle_syncs` | `VehicleSync` | primary | One row per poll of the car: SoC, odometer, position, raw payload. Everything live reads it. |
| `parking_events` | `ParkingEvent` | primary | Stops (arrived/departed, place, odometer, SoC). The driving log is built from pairs of these; a trip is the gap between two stops. |
| `vehicle_trips` | `VehicleTrip` | secondary | Trips as a source reports them (Kia/Hyundai day trip list, MySkoda, Leapmotor Mate trips export, Data Act import). Not dead and not removed: it fills days without stops, adds minutes and speeds to a paired trip, and is the km basis of the report. The driving log itself does not start from it. |
| `energy_days` | `EnergyDay` | primary | Vendor energy report per day (XPENG app/web import, file import). Feeds the energy page, the report headline figures and the PDF. |
| `wallbox_charges` | `WallboxCharge` | primary | Measured wallbox sessions kept next to the charges they were matched with. |
| `thg_quotas` | `ThgQuota` | primary | Yearly quota income added to the cost figures. |

Roles: **primary** is what the pages are built from. **secondary** is a feed that is still read and written, next to a primary one. **legacy** would be a table kept only for old data that no current page reads; the test enforces that rule (see below).

## Pages and APIs

Read this as: page or API, the function that serves it, then the functions that do the reading and the tables they name directly. A function that calls another one is listed with that one's reads, not its own.

| Page / API | Route function | Reading function | Tables |
|---|---|---|---|
| `/` | `app.py:dashboard` | `services/stats_service.py:get_summary_stats` | `charges`, `thg_quotas` |
|  |  | `services/vehicle_figures.py:_readings` | `vehicle_syncs` |
|  |  | `services/stats_service.py:get_chart_data` | `charges` |
|  |  | `services/stats_service.py:get_ac_dc_stats` | `charges` |
|  |  | `services/stats_service.py:get_yearly_stats` | `charges`, `thg_quotas` |
|  |  | `services/stats_service.py:get_vehicle_history` | `vehicle_syncs` |
|  |  | `app.py:_dashboard_cards` | `energy_days` |
|  |  | `services/drive_cost.py:_trip_rows` | `vehicle_trips` |
|  |  | `services/drive_cost.py:_charge_rows` | `charges` |
|  |  | `services/drive_cost.py:_sync_rows` | `vehicle_syncs` |
|  |  | `services/drive_cost.py:car_ids` | `charges`, `vehicle_syncs`, `vehicle_trips` |
| `/history` | `app.py:history` | `app.py:_build_charges_query` | `charges` |
| `/trips` | `app.py:trips_page` | `services/trips_service.py:_get_trips_uncached` | `parking_events`, `vehicle_trips` |
|  |  | `services/trips_service.py:get_parking_events` | `parking_events` |
|  |  | `services/poll_gaps.py:_inside_one_stop` | `parking_events` |
| `/api/trips/export.csv` | `app.py:trips_export_csv` | `services/trips_service.py:_get_trips_uncached` | `parking_events`, `vehicle_trips` |
| `/api/trips/export.gpx` | `app.py:trips_export_gpx` | `services/trips_service.py:get_parking_events` | `parking_events` |
| `/report` | `app.py:report` | `app.py:report` | `charges`, `vehicle_trips` |
| `/api/report` | `app.py:api_report` | `services/report_range.py:resolve_range` | `charges`, `vehicle_trips` |
|  |  | `services/report_range.py:build_report` | `charges`, `vehicle_trips`, `parking_events` |
|  |  | `services/report_range.py:_km_basis` | `charges`, `vehicle_syncs`, `vehicle_trips` |
|  |  | `services/drive_cost.py:_trip_rows` | `vehicle_trips` |
|  |  | `services/drive_cost.py:_charge_rows` | `charges` |
|  |  | `services/drive_cost.py:_sync_rows` | `vehicle_syncs` |
|  |  | `services/drive_cost.py:car_ids` | `charges`, `vehicle_syncs`, `vehicle_trips` |
| `/report/export.pdf` | `app.py:report_export_pdf` | `services/report_service.py:generate_report` | `energy_days` |
|  |  | `services/drive_cost.py:_trip_rows` | `vehicle_trips` |
|  |  | `services/drive_cost.py:_charge_rows` | `charges` |
|  |  | `services/drive_cost.py:_sync_rows` | `vehicle_syncs` |
|  |  | `services/drive_cost.py:car_ids` | `charges`, `vehicle_syncs`, `vehicle_trips` |
| `/report/energy` | `services/energy_days_web.py:energy_days_page` | `services/energy_days.py:all_rows` | `energy_days` |
| `/api/stats` | `app.py:api_stats` | `services/stats_service.py:get_summary_stats` | `charges`, `thg_quotas` |
|  |  | `services/vehicle_figures.py:_readings` | `vehicle_syncs` |
|  |  | `services/energy_days.py:all_rows` | `energy_days` |
|  |  | `services/drive_cost.py:_trip_rows` | `vehicle_trips` |
|  |  | `services/drive_cost.py:_charge_rows` | `charges` |
|  |  | `services/drive_cost.py:_sync_rows` | `vehicle_syncs` |
|  |  | `services/drive_cost.py:car_ids` | `charges`, `vehicle_syncs`, `vehicle_trips` |
| `/api/highlights` | `app.py:api_highlights` | `services/highlights_service.py:get_highlights` | `charges`, `parking_events` |
| `/api/vehicle/history` | `app.py:api_vehicle_history` | `services/stats_service.py:get_vehicle_history` | `vehicle_syncs` |
| `/vehicle/raw` | `app.py:vehicle_raw_list` | `app.py:vehicle_raw_list` | `vehicle_syncs` |
| `/api/range` | `app.py:api_range` | `app.py:api_range` | `vehicle_syncs` |
| `/api/readonly/vehicle` | `app.py:api_readonly_vehicle` | `services/readonly_api.py:_vehicle_entry` | `vehicle_syncs` |
|  |  | `services/readonly_api.py:_last_charge` | `charges` |
|  |  | `services/readonly_api.py:_charge_times` | `wallbox_charges` |

Notes:

- `/energy` is a permanent redirect to `/report/energy` (since 3.0.220).
- `get_trip_summary` (the figures above the log) and the log itself take their trips from `get_trips`, so they read what `_get_trips_uncached` reads.
- `/trips` and both trip exports start from stops (`parking_events`). `_get_trips_uncached` reads `vehicle_trips` too, but only to fill a day that has no stops at all and to add drive minutes and speeds to a trip that has a matching row. A car without a trip source simply has no rows there and nothing is missing.
- The report is where `vehicle_trips` still counts for numbers: `resolve_range` (earliest date for "all"), `build_report` (trips in range) and `_km_basis` (kilometres driven before the range). `/report` itself only checks whether any row exists.
- `/api/readonly/vehicle` writes nothing and reads the latest poll, the latest charge and the measured wallbox times.

## Where the data comes from, per brand

Each brand fills the tables through the functions below. Every car's poll lands in `vehicle_syncs` through `_save_vehicle_sync` in `app.py`, and `update_parking_from_sync` turns the polls into stops.

| Brand / source | Writing function | Tables |
|---|---|---|
| Kia / Hyundai (cloud SDK) | `services/vehicle/trip_log_fetch.py:fetch_day_trip_info` | `vehicle_trips` |
|  | `services/trip_reconcile.py:reconcile_day` | `parking_events`, `vehicle_trips` |
|  | `services/trips_service.py:update_parking_from_sync` | `parking_events` |
| Skoda (MySkoda) | `services/vehicle/skoda_trip_fetch.py:fetch_skoda_trips` | `vehicle_trips` |
|  | `services/vehicle/skoda_charging_fetch.py:fetch_skoda_charging` | `charges` |
|  | `services/trips_service.py:update_parking_from_sync` | `parking_events` |
| XPENG through Home Assistant | `services/trips_service.py:update_parking_from_sync` | `parking_events` |
| XPENG app / web (energy report) | `services/energy_days.py:apply_import` | `energy_days` |
| Renault and other poll-only brands | `services/trips_service.py:update_parking_from_sync` | `parking_events` |
|  | `services/trip_reconcile.py:synthesize_day` | `parking_events`, `vehicle_trips` |
| Renault / Dacia (charging log) | `services/renault_charge_import.py:import_sessions` | `charges` |
| Leapmotor Mate (CSV exports) | `services/leapmotor_mate_import.py:import_trips` | `vehicle_trips` |
|  | `services/leapmotor_mate_import.py:import_sessions` | `charges` |
| XPENG Data Act file | `services/data_act_apply.py:apply_plan` | `charges`, `vehicle_trips` |
|  | `services/data_act_apply.py:undo_last` | `charges`, `vehicle_trips` |

Other functions that touch `vehicle_trips` without serving a page or a brand feed (`create_app` holds the schema migration of the table; the others guard deletes, make stops from a trip row, import files or probe what a car reports):


- `app.py:create_app`
- `app.py:_save_vehicle_sync`
- `app.py:api_setup_save_vehicles`
- `app.py:vehicles_delete`
- `app.py:api_trip_sdk_create_pes`
- `services/data_act_apply.py:make_plan`
- `services/start_guide.py:placeholder`
- `services/trip_cost.py:_own_figures`
- `services/trips_service.py:_cars_with_trips`
- `services/trips_service.py:_records_own_trips`
- `services/vehicle/capabilities.py:observed`
- `services/vehicle_archive.py:last_data_at`
- `services/vehicle_data_heal.py:_tables`

## Legacy tables

No table is legacy today. The one that looks like it is `vehicle_trips`, and it is not:

- It was the trip store of the Kia/Hyundai server list (its model docstring still says "truth source"), which is why it reads like the main one. Since the stop-based driving log (2.24) the log is built from `parking_events`; `vehicle_trips` is the second feed next to it.
- It is **still written** by four sources (Kia/Hyundai day trips, MySkoda trips, Leapmotor Mate trips, XPENG Data Act import) and **still read** by the driving log (gap days, minutes and speeds), the report (km basis, range, earliest date) and the capability probe.
- A car whose brand has no trip list (XPENG through Home Assistant, Renault, most others) never gets rows there. Empty or ending months ago for such a car says nothing about whether it drove: look at `parking_events` (stops) and `vehicle_syncs` (odometer), which is where "did the car drive" is answered.

If a table is ever retired, mark its `role` as `legacy` in `docs/data_paths.json`. The test then fails as long as any page in the map still reads it, so the map cannot call a table legacy while a page uses it. Nothing is deleted or migrated by this page.
