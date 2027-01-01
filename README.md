# EV Charge Tracker

> [!NOTE]
> **Help wanted: not every car model is fully supported yet.** The tracker talks
> to 15 brands, but each one can only be tested on the cars at hand. If something
> does not work for yours — the connection test fails, values are missing, numbers
> look wrong — please [open an issue](https://github.com/robeertm/ev-charge-tracker/issues/new)
> and paste the error message together with your brand, model, region and the
> app version (bottom of every page). Log lines help too — remove your e-mail
> address and passwords first.
> Every report makes the app better for everyone who drives that car.

> **Self-hosted dashboard for tracking your electric vehicle charges** — costs, kWh, CO2, recuperation, charging losses, live vehicle status, a self-generated **battery-health certificate**, and in-browser **OBD/ELM327** cell readout. Multi-vehicle / fleet support, connects to 15 EV brands via API. Available in 6 languages.

[![Latest Release](https://img.shields.io/github/v/release/robeertm/ev-charge-tracker)](https://github.com/robeertm/ev-charge-tracker/releases)
[![License: Source-available](https://img.shields.io/badge/license-source--available-blue.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Self-Hosted](https://img.shields.io/badge/self--hosted-yes-green)

Built for EV owners who want **full control over their charging data** — runs locally on your laptop, NAS, or Raspberry Pi. No cloud account, no tracking, no subscription. Your charge data stays on your machine; the few optional outbound connections are listed under [Network connections](#network-connections).

> ### ⚠️ Please read before installing
>
> **This project is written with AI assistance.** Code, documentation and this
> README are largely AI-generated and reviewed by a human, not the other way
> round. Treat it as a hobby project, not as audited software.
>
> **It is provided "as is", with no warranty and no liability of any kind** —
> for errors, for wrong numbers, for lost or corrupted data, for damage to your
> vehicle or its battery, or for anything that follows from using it. **You use
> it at your own risk.**
>
> Three things deserve saying plainly, because they touch real hardware and real
> decisions:
>
> - **Remote control moves a real car.** The app can start and stop charging and
>   climate control and, for some brands, lock and unlock the vehicle. It is off
>   by default and must be enabled per vehicle. Enable it only if you accept
>   that consequence.
> - **The battery certificate is a self-assessment, not an appraisal.** It is
>   computed from this app's own recorded data and does not replace an
>   accredited battery test. Do not use it as the basis of a sale or a warranty
>   claim without an independent measurement.
> - **It talks to manufacturer APIs with your account credentials or API keys.**
>   Those interfaces are outside this project's control and may change, throttle
>   or refuse access at any time; some are not officially supported by the
>   manufacturer. Costs, CO2 figures and consumption values are estimates
>   derived from your own inputs and may be wrong.
>
> Not affiliated with, endorsed by, or supported by any vehicle manufacturer.
> Product and brand names belong to their respective owners. Names are used only
> to identify compatibility; trademarks belong to their owners.

---

## Screenshots

Every image below is one real screen of the running app, filled (all but the first)
by the demo seeder (`tools/seed_demo.py`) — two years of one fictional car, 306 charges,
42 765 km. No real installation and no real person's data appears here.

Desktop shots are 1920 × 1080, phone shots 390 × 844 (2×). Both are exactly
one screenful, so what you see is what you get when you open the page.

### First start
![Start page of a new installation](docs/screenshots/start.png)
*A new installation, nothing entered yet: connect the car, take the suggested
electricity price of your country, enter or import the first charge. Each step
can be skipped, and the estimates marked "≈" are there right away. The page
makes room for the dashboard as soon as there is a charge or a drive.*

### Dashboard
![Dashboard](docs/screenshots/dashboard.png)
*State of charge and range first, with whether the car charges, drives or stands;
then this month in four figures. Everything else sits in sections that fold —
the car's daily energy report, month by month, totals, highlights, CO2 — and
the page remembers which ones you leave open. Only what the car's data source
can fill is shown.*

### Dark mode
![Dark mode](docs/screenshots/dashboard-dark.png)
*One toggle, remembered across tabs and pages.*

### Live vehicle status
![Vehicle](docs/screenshots/vehicle.png)
![Vehicle, dark](docs/screenshots/vehicle-dark.png)
*Battery, range, odometer, 12 V, state of health — pulled from the car over the
vehicle API, cached or refreshed on demand.*

### Driving log
![Driving log](docs/screenshots/trips.png)
*Built from GPS pings: trips, distances, stops and the map of where the car has been.*

### New charge
![New charge](docs/screenshots/input.png)
*AC / DC / **PV** in one row. State of charge, odometer and grid CO2 are filled in
for you; start/stop asks the car directly.*

### History
![History](docs/screenshots/history.png)
*Filter by year and type, edit inline, export to CSV.*

### Report
![Report](docs/screenshots/report.png)
*Any period in four tabs — costs, consumption, charging, trips. Tab and period
are part of the address, the PDF holds everything on paper.*

![Comparison with the fuel car](docs/screenshots/report-fuel.png)
*The cost tab compares with the fuel car: fuel price per charge over time, cost
per 100 km of both cars, saving per month, the price areas with their accuracy
and sources (demo data).*

*A tab of its own holds the year in review: one calendar year on a page, compared
with the same days of the year before, to keep as an image or PDF.*

### Energy per day
![Energy per day](docs/screenshots/report-energy.png)
*A further tab of the report, for cars that deliver the manufacturer's daily
energy report: driving vs. parked energy per day with the consumption line,
consumption against outside temperature, where the energy went, the comparison
with the period before, a month-by-month table, the daily log and CSV export.*

### Maintenance log
![Maintenance](docs/screenshots/maintenance.png)
*Inspections, tyres, parts — with cost and a reminder by date or by odometer.*

### Car data: next service, tyres, software
![Next service, tyre pressure, charge limit and software of the car](docs/screenshots/vehicle-extras.png)
*For cars whose data source delivers more than charge and range (for example a car read through Home Assistant): when the next service is due, in days and kilometres with a progress bar; tyre pressure per wheel; charge limit, estimated end of charge, 12 V voltage and battery temperature where the car reports them; software version and update state; how fresh the data is and whether it matches the last odometer entered by hand. The cards appear only for the readings a car actually delivers, a reminder shows in the app when a service is due or close (nothing is sent anywhere), and tyre pressure, 12 V voltage, the service target and the software version are kept as a sparse history.*

### Discounts
![Discounts](docs/screenshots/discounts.png)
*Vouchers, credit, free kWh, percentage coupons and points of your charging
providers. A charge redeems one in its dialog; the cost figures then count at
the net price and the saving is shown per month, per year and per provider.*

### OBD
![OBD](docs/screenshots/obd.png)
*Read the battery management system over a dongle: cell voltages, pack values,
state of health — and a battery certificate as a PDF.*

### Live log viewer
![Logs](docs/screenshots/logs.png)
*Auto-refreshing log window with level filter, search and CSV download.*

### Export, edit, import back
![Export and import of charges](docs/screenshots/export-import.png)
*Export charges to CSV or XLSX, fix them in a spreadsheet, and import the file
again: a preview lists what is new, changed (old → new), to be deleted or
invalid before anything is saved — and the last import can be undone.*

### Import the XPENG data export
![Import of the XPENG data export](docs/screenshots/data-act-import.png)
*Upload the export requested under the EU Data Act (ZIP or the CSV files). The tracker
derives trips and charges from the raw signals and shows what is new before anything is
saved; the same export imported twice adds nothing.*

### Add XPENG: the manufacturer's daily energy report
![The "Add XPENG" assistant with the sign-in window](docs/screenshots/xpeng-connect.png)
*Sign in once on XPENG's own page inside the tracker — you type and solve the slider puzzle
yourself — and the tracker fetches the daily energy report by itself from then on. Read-only;
the password is never stored and the phone app stays signed in.*

### Leapmotor via Leapmotor Mate (experimental)
![Setting up a Leapmotor read from Leapmotor Mate](docs/screenshots/leapmotor-mate.png)
*Pick "Leapmotor (Mate)" in the car wizard, enter the address of your Leapmotor Mate, and the
test says what Mate holds. Finished charges and trips are filed automatically, never twice.*

### Settings
![Settings](docs/screenshots/settings.png)
*Vehicle API, sync window, GHG quota, ENTSO-E, HTTPS, PV — all from the UI, no
config file to edit.*

### On a phone

The layout is not a shrunken desktop: cards stack, the table becomes a list,
and the charts keep their labels.

It also installs as an app. On Android (Chrome, Edge, Samsung Internet) and on
desktop Chromium the footer shows "Install as app", one tap. On iPhone and iPad
Apple offers no install call, so the same link opens a three-step guide (Share,
Add to Home Screen, Add). The link stays hidden once the page runs as an app, and
can be dismissed. The service worker caches nothing: live data always comes from
the server.

<table>
<tr><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/dashboard.png" width="150" alt="Dashboard on a phone"><br><sub><b>Dashboard</b></sub></td><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/dashboard-dark.png" width="150" alt="Dark mode on a phone"><br><sub><b>Dark mode</b></sub></td></tr>
<tr><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/input.png" width="150" alt="New charge on a phone"><br><sub><b>New charge</b></sub></td><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/history.png" width="150" alt="History on a phone"><br><sub><b>History</b></sub></td></tr>
<tr><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/trips.png" width="150" alt="Driving log on a phone"><br><sub><b>Driving log</b></sub></td><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/vehicle.png" width="150" alt="Vehicle on a phone"><br><sub><b>Vehicle</b></sub></td></tr>
</table>

<details>
<summary>8 more pictures</summary>

<table>
<tr><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/report.png" width="150" alt="Report on a phone"><br><sub><b>Report</b></sub></td><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/report-energy.png" width="150" alt="Energy per day on a phone"><br><sub><b>Energy per day</b></sub></td></tr>
<tr><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/maintenance.png" width="150" alt="Maintenance on a phone"><br><sub><b>Maintenance</b></sub></td><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/settings.png" width="150" alt="Settings on a phone"><br><sub><b>Settings</b></sub></td></tr>
<tr><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/vehicle-dark.png" width="150" alt="Vehicle dark on a phone"><br><sub><b>Vehicle, dark</b></sub></td><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/obd.png" width="150" alt="OBD on a phone"><br><sub><b>OBD</b></sub></td></tr>
<tr><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/logs.png" width="150" alt="Logs on a phone"><br><sub><b>Logs</b></sub></td><td width="50%" align="center" valign="top"><img src="docs/screenshots/mobile/discounts.png" width="150" alt="Discounts on a phone"><br><sub><b>Discounts</b></sub></td></tr>
</table>

</details>


<details>
<summary>Try it with the same data</summary>

```bash
docker exec ev-charge-tracker python tools/seed_demo.py
```

Only works on an installation that has no charges yet — demo numbers must
never mix with a real history.
</details>

---

## Why this app?

| Problem | Solution |
|---|---|
| Apps from your carmaker only show last 30-90 days | **Lifetime tracking** in your own database |
| No privacy / data sold to third parties | **Your data stays local** — SQLite file on your machine, no telemetry; optional [outbound connections](#network-connections) are listed |
| Cant compare AC vs DC vs PV cost & CO2 | Built-in **AC/DC/PV split** with separate tariffs |
| GHG quota payouts not tracked | **THG quota** card deducts payouts from total cost |
| Manual logging is tedious | **Vehicle API** auto-fills SoC, odometer, charging status |
| ENTSO-E grid CO2 not integrated | **Hourly CO2 intensity** auto-fetched, missing values backfilled |

---

## Features

### Multi-vehicle / fleet (v3.0+)
- **Track any number of cars in one install** — every charge, sync, parking event, trip and maintenance record is anchored to one specific vehicle for life. Sold a car? Archive it; its lifetime kWh / km / cost stays in fleet aggregates
- **Navbar fleet picker** — flip between "whole fleet" view and a single vehicle from any page; dashboards, history, trips, maintenance, report and the new-charge form all respect the selection
- **Per-vehicle hardware** — battery kWh, SoH baseline, battery production CO₂, max-AC kW, power and curb weight, recuperation rate, comparison fuel car (CO₂/km), color, icon
- **Per-vehicle API credentials** — every car has its own brand / user / password / pin / region / VIN; the daily API quota counter (200/day for Kia/Hyundai), smart-sync window, force-refresh queue and SDK trip-info reconcile are all per-vehicle so a 5-car fleet doesn't share a single quota
- **Per-vehicle THG-Quote** — German EV emissions certificate payouts are bound to the right car; the year-end reminder warns only when a non-archived vehicle is missing the previous year's payout
- **Setup wizard step 3** — first-install flow lets you register multiple vehicles in one shot before the app opens

### Tracking
- **Mobile-friendly input form** — quickly log charges from your phone, with Cancel button, native operator `<select>` (datalist-free so iOS Safari works), and optional GPS-captured station location
- **"My Location" uses the car's last GPS, not the phone** — pulls from the most recent `VehicleSync` row with coordinates so the station position reflects where the charge actually happened, even if you're back home when logging it. Phone GPS remains a secondary option
- **Operator detection from open charging-station data** — the operator of a charge is suggested from your own earlier charges, then from open data kept locally: OpenStreetMap (ODbL) worldwide, the national registers of Germany (Bundesnetzagentur, CC BY 4.0) and France (IRVE, Licence Ouverte 2.0), optionally Open Charge Map with your own key. Only a coarse tile of about 25 km is ever requested; the nearest station within 50 m names the operator and, by its power, AC or DC. Switch *Load charging-station data* in Settings
- **Operator price auto-fill** — configure per-operator `€/kWh` prices in Settings; picking an operator on the charge form auto-fills the price field (only while you haven't typed anything, so manual overrides are never lost)
- **Start/Stop charge tracking** — force-refresh from vehicle, auto-fill date/time/SoC/odometer, auto-stop when charge limit reached
- **Live vehicle status widget** on dashboard — SoC, range, odometer, doors, tires, climate, SoH, location
- **Vehicle history** — every sync persists SoC, range, odometer, 12V, SoH, recuperation, 30-day consumption, GPS. Stored only when a tracked value changes (compact, audit-friendly history)
- **Raw data viewer** (`/vehicle/raw`) — pretty-prints the full API dump for every sync, per brand, for debugging unusual SoH/range values
- **History** with filtering, inline km editing, CSV export
- **Full edit form** — every stored charge field (location, operator, coordinates, map picker) editable after the fact via `/edit/<id>`

### Driving log / Fahrtenbuch
- **Auto-detected parking events** — every vehicle sync hooks into a parking-event log; >100 m means "moved", new event opened, previous closed with arrival/departure odometer + SoC
- **The odometer decides, not a frozen position** — while the odometer keeps climbing the car is driving, whatever position the source reports; a position older than the car's latest movement (some sources only fix GPS while parked) never names a stop, and the first fresh fix after the car stopped becomes the destination
- **Home / Work / Favorites** — pick locations on a Leaflet/OpenStreetMap card in Settings; events are auto-classified (home / work / favorite / other) within a 200 m radius. Favorites are inline-editable (rename, reposition via map, delete) with per-row action buttons
- **Trips page** at `/trips` — KPI cards (count, km, drive time, commute km), marker-cluster map, full table with from/to/km/duration/avg-speed/SoC
- **Full trip editor** — click the pencil on any trip row to open a two-column modal (Start / End) with every `ParkingEvent` field: label, favorite name, address, arrival/departure times, odometer and SoC at arrival/departure, coordinates. A shared Leaflet map below has draggable markers (blue = start, red = end) plus a "pick on map" button per side. Derived values (trip km, SoC used, recuperation) recompute automatically from the stored fields
- **7-day safety gate** on trip edits — entries older than 7 days require an explicit confirmation checkbox; server-enforced via 409 response, so hand-crafted requests can't bypass it
- **CSV + GPX export** — `/api/trips/export.csv` for the tax advisor, `/api/trips/export.gpx` for Google Earth / Komoot / OsmAnd
- **Smart sync mode** — runs cached by default but auto-upgrades to a force-refresh when GPS is older than 6 h and the car is not charging, so the Fahrtenbuch stays current without burning the daily API quota
- **Backfill** — replays existing vehicle syncs through the parking hook to retroactively rebuild the driving log

### Tariffs
- **A price for every charge** — known operator and tariff: filled in at once, one tap confirms. No price known: estimated from your price at home on that day, the named place, your own earlier prices, your tariffs or the usual price in the country (57 countries built in, no internet needed), always marked with ≈, a reason and "of which estimated" in the sums. An estimate never replaces a known price; confirm it once for a place and it counts for all open and future charges there. Electricity prices: Eurostat (CC BY 4.0) and national statistics
- **Prices by time of day** — a tariff price can be limited to hours; the start of the charge decides
- **Charging & prices page** (`/pricing`, main menu) — five tabs: **Month** (charging cost + base fee = sum, effective price per kWh including the fee, a table per tariff, and "is the base fee worth it" when both an own and a roaming price exist), **Tariffs** (one card per tariff with its price history, "New price from …" ends the running price the day before, edit, archive, add), **Places & operators**, **Discounts** and **Invoices**. The matching sections in Settings are one-line links to it.
- **Price per kWh by period** — per provider a price with a first and an optional last day. A charge that waits for review, has a known provider and no price yet gets the price valid on its day, tagged "Price from tariff". Typed-in and confirmed prices are never changed, earlier charges are not re-priced; a switch on the Tariffs tab turns it off.

### Base fees
- **Monthly base fee per provider, with periods** — a start day, an optional last day, an amount per month; end or pause a fee when the plan is cancelled and resume it later. The fee counts in the cost total, price per kWh, cost per 100 km, the monthly and yearly figures, the report and the PDF (part months by days). A flat fee entered before is carried over once as "please check" and counts only after you confirm it

### Discounts
- **Discounts tab** (`/pricing?tab=discounts`; `/discounts` redirects there) — vouchers or credit in money, free kWh, percentage coupons (with an optional cap per use) and points with a value per point, each with a provider, a note and a "valid until" date. The balance is the sum of a ledger of grants, credits and redemptions, so it always adds up
- **Redeem on a charge** — the charge form lists the open discounts of its provider (an expired one is not offered, the date of the charge counts); exactly one fit is preselected, and nothing is booked before the charge is saved with a choice. The charge keeps its gross price, the discount and its net price; a remainder stays on the voucher or points account; deleting the charge gives the discount back
- **Everything counts net** — cost per 100 km, price per kWh, monthly cost, the report and the PDF use the net price; the saving is its own figure (month, year, total, per provider). Charges without a discount are unchanged
- **Export and import** — the accounts and their ledger as CSV (importing the same file twice changes nothing); the discount of a charge is a column of the charge CSV; the backup carries everything. A discount that ends within two weeks is shown on the page and in a line on the dashboard — no push message

### Maintenance log / Wartungs-Logbuch
- **`/maintenance` page** — track inspections, tires, brakes, wipers, 12V battery, cabin filter, MOT/TUEV with date, odometer, cost and notes
- **The car's own service date** — when the car's data source reports when the next service is due (days, kilometres, the car's own pre-warning), the maintenance page and the dashboard show it with a progress bar and a reminder in the app; the sparse history of the service target tells when a service was done
- **Smart reminders** — entries can have a `next_due_km` and/or `next_due_date`; due-soon / overdue banner with sensible defaults per item type (e.g. inspection = 12 months / 30 000 km)

### Analytics
- **Dashboard** with KPI cards, Chart.js visualizations, and up to 7 vehicle-history mini time-series (SoC, range, odometer, 12V, SoH, recuperation, consumption)
- **Cards by capability** — tiles, history plots and cards are chosen per car from what its data source can deliver and has delivered (a car read through Home Assistant shows no 12 V or tyre tiles it never had); plots and map always fill their rows
- **Energy per day** — for cars with the manufacturer's daily energy report (XPENG via `tools/xpeng_energy_fetch.py`): an energy card on the dashboard (newest day, 30-day chart) and an "Energy per day" tab in the report with temperature trend, energy split, period and month comparison, daily log and CSV export
- **Click-to-fullscreen on every plot** — each mini-chart is its own framed card with a fullscreen icon; click opens a Bootstrap `modal-fullscreen` with a larger version (thicker line, more axis ticks, grid, data-point circles). Time-range selector in the card header: 24h / 7d / 30d / 90d / 1y / all. Chosen range persists per-user in `AppConfig`
- **Last-known GPS** — the dashboard location card walks the vehicle-history series backwards to find the most recent GPS-bearing sync, so the map still renders under Kia/Hyundai cached mode where the latest sync typically has no coordinates
- **Range calculator** card — uses live SoC + battery capacity + 30-day consumption + outdoor temperature (Open-Meteo at home location), with a temperature penalty curve
- **Consumption and temperature** — kWh/100 km per month next to the mean outdoor temperature of the days driven, and the coldest against the warmest month in one line
- **Highlights / fun facts** — cheapest/most expensive charge, biggest single charge, longest trip, fastest trip, longest park
- **PDF Report** — multi-page report with 10 charts, KPI overview, monthly/yearly/AC-DC-PV tables, vehicle-history time-series, Fahrtenbuch (last 80 trips with home<->work km for the German Pendlerpauschale), Wartungs-Logbuch, highlights page
- **CO2 break-even chart** — cumulative savings vs. battery production CO2 (well-to-wheel)
- **Comparison fuel car, suggested** — the CO₂ saving is measured against a fuel car of similar power and size instead of a flat EU mean. The car wizard and the vehicle form suggest three cars from a fuel-car catalogue (power band around the car's own power, mass corrected for the battery, wheelbase; one per make), each with the reason ("similar power, similar weight") and its WLTP g/km; a search finds any other one, and an own value can still be typed. Own power, weight and size come from the bundled EV spec table (or what you enter; several versions → the dialog asks which). A car still on the EU mean picks its comparison car by itself (safe matches only, no confirmation needed; "change" under the CO₂ chart opens the choice, the search and "back to the EU mean"); a value you set yourself stays until you pick another. A small table ships with the app, so the choice also works offline. The line under the CO₂ chart names the comparison car
- **Fuel-car catalogue with its own updater** — not part of the image: the app fetches it from the European Environment Agency's public data on new passenger cars (CO₂ monitoring under Regulation (EU) 2019/631, licence CC BY 4.0), grouped on the server to one small row per make, model, fuel and power (plug-in hybrids and electric cars left out). Checked monthly, downloaded only when the source lists newer registration years, checked before the swap (row and make counts, plausible figures, not suddenly much smaller), the previous table kept as a backup and restorable in Settings. Offline it keeps the last table and tries again a day later. While those services are down and there is no table yet, it falls back to the French environment agency's open "Car Labelling" table of new cars on offer (ADEME, Licence Ouverte / Open Licence: same WLTP figures, plus body style, no registration counts); a fallback table never replaces an EEA table and is swapped for one as soon as the EEA answers again (checked weekly while on the fallback). A first-run dialog that finds no table starts the fetch at once and says so, the own value stays possible. Switch off in Settings or with `EV_ICE_CATALOG=off`; `EV_ICE_CATALOG_URL` points it at a mirror, `EV_ICE_CATALOG_FALLBACK=off` / `EV_ICE_CATALOG_FALLBACK_URL` control the fallback
- **Fuel price per charge** — the money comparison with the fuel car uses the fuel price of each charge's day and place (nearby stations where official station histories exist, else region, country, a world figure or an estimate; the fixed value only when nothing is known), weighted by the kWh of the charges in the same window as the kilometres. The report names how many charges still use the fixed value and lists the price sources. A background run fills in all charges after the update (it waits for a confirmation, or starts by itself after seven days), stoppable and resumable; new or changed charges follow by themselves. A stop holds until you start it again, also across a restart. The run only writes the fuel price of a charge, never its cost: a typed or confirmed amount, an invoice or a frozen tariff price stay as they are. A figure already stored is only replaced when the charge itself changed or a more exact one arrived (not at all on a billed charge, never a price typed by hand); every replacement is logged with the old and the new value, a copy of the database is taken before the first run, and a second run over the same charges changes nothing. During a charge the vehicle card shows what the same energy would have cost as distance in the fuel car so far, and the saving (an estimate). `EV_FUEL_BACKFILL=off` switches the run off
- **Comparison with the fuel car** — a section of the report (Cost tab): fuel price over time, cost per 100 km of the electric and the fuel car, saving per month (below zero when driving electric was dearer), the price areas of your charges, how accurate the prices are and where they come from, with licence and link. Also a page of the PDF report
- **Recuperation stats** — total energy recovered, extra km, recuperation charge cycles
- **Cost & consumption per 100km** — net of GHG quota payouts
- **THG quota reminder** — banner Jan 1 - Mar 31 if no quota is logged for the previous year

### Battery health certificate & OBD readout
- **Self-generated battery-health certificate** — a signed-style PDF you can hand a buyer when you sell or archive a car, runnable on demand at any time. Its SoH comes from the battery management system (OBD register) where a read exists; without one it is reconstructed from your history: the **energy per displayed 100 %** of every metered charge (wallbox meter, receipt; ≥ 25 % SoC window), compared half-year against the **same half-year of an earlier year** so the winter charging loss is not mistaken for ageing. A coulomb count whose loss was derived from the configured capacity only measures the setting and is refused as such
- **A–F grade + benchmark** — certified SoH (BMS register via OBD, otherwise the conservative end of the window range), an age/mileage benchmark against the ~2.3 %/yr fleet mean, warranty-floor headroom (70 %), charging-stress factors (DC share, equivalent full cycles, deepest discharge, avg window) and an honest data-basis/limitations note
- **Net, gross and the hidden buffer** — net (`battery_kwh`) is the displayed 0–100 % and drives kWh/cost/CO₂/loss; with the **gross** size entered, the certificate shows the buffer and a SoH *range* (buffer untouched … buffer already spent), and with an OBD read how much of the buffer the manufacturer has already used to hide ageing. Cell chemistry and cells in series are configurable per vehicle
- **In-browser OBD/ELM327 read** (`/obd`) — connect a cheap ELM327 dongle straight from the browser via **Web Serial (USB)** or **Web Bluetooth (BLE)**, no app or terminal: plug in → button → values. Reads BMS SoH, per-cell voltages (min/max/avg + spread in mV with a traffic-light), pack voltage/current, temperatures and the 12 V battery. Raw frames are stored so a PID offset can be re-decoded later. (Chrome/Edge on desktop + Android; iOS can't do Web Serial/BLE)
- **Adapter picker** — a curated dropdown of compatible dongles (OBDLink SX/EX/CX, Vgate vLinker & iCar Pro, Veepeak OBDCheck, generic ELM327 USB/BLE). Picking one presets the USB baud rate, points you at the right connect button, and is remembered as your preferred adapter. Classic-Bluetooth / WiFi adapters are listed but flagged as unreachable from a browser
- **Robust Bluetooth discovery** — the BLE reader probes the common ELM327 service UUIDs and, if none match, enumerates every service the dongle exposes to find a usable one, so almost any BLE ELM327 works. It retries the first (often-rejected) connect, and once an adapter is granted it reconnects directly on later visits — no device chooser each time (a "choose a different device" link is there when you need it)
- **OBD feeds the certificate** — the battery gets its own pages: a **heat map of every cell** (voltage and deviation from the mean, weak cells named by number), the cell deviation **across all reads** (a cell that is low every time is the weak one), displayed SoC against the BMS's own SoC, and a **capacity from the BMS's own Ah counters** between two reads far apart in SoC — no charging-loss assumption at all
- **Certificate inline on the OBD page** — the real PDF is embedded live under the OBD readout (not an HTML rebuild, so preview and export never drift), with a grade badge and an "export as PDF" button

### Integrations
- **17 vehicle brands** via API plus any car Home Assistant knows (see table below) — auto-fetch SoC, odometer, charging status
- **Brand feature matrix** in Settings — 10-item green/yellow/red grid per brand (SoC, GPS, 12V, SoH, recuperation, 30-day consumption, doors, climate, tires, live status). No more "wait, why isn't my car showing X" surprises.
- **ENTSO-E integration** — fetch hourly CO2 grid intensity for Germany, auto-backfill missing values
- **Open-Meteo** — daily mean temperatures for the range calculator and weather correlation, with DB cache (no key, no rate limits)
- **Nominatim reverse geocoding** — for street addresses on parking events and charge locations, with permanent DB cache and ToS-compliant rate limiter
- **Spreadsheet round trip for charges** — Settings > Database exports every charge (optionally one vehicle or a date range) as CSV (UTF-8 with BOM, `;` separator, the decimal mark of your language) or XLSX, each row with its stable `id`. Edit the file anywhere and import it back: rows are matched by `id`, rows without one become new charges, and a charge is deleted only when its `delete` column says yes — rows missing from the file are kept. The preview shows new / changed (field: old → new) / unchanged / invalid (row + reason) before you confirm. Checks: required fields, numbers and ranges (kWh and costs ≥ 0, start SoC ≤ end SoC, hours 0–23), date formats, duplicate IDs and duplicate charges. Cost, loss and CO₂ are recalculated the way the edit form does. Every import first copies the database and writes a journal, and **Undo last import** puts every touched charge back. Text cells starting with `=`, `+`, `-` or `@` are prefixed with `'` on export so a spreadsheet does not run them as formulas
- **XPENG Data Act import (v3.0.193)** — Settings > Database links to a page that takes the export requested at the manufacturer's data portal (ZIP or the three CSV streams, 7/14/30 days, large files are streamed and the upload is deleted after analysis). The export holds raw signals once a second and no GPS, so trips (distance, SoC, consumption, regeneration) and charges (kWh as the integral of charging power, SoC from/to, peak power, AC/DC) are derived from them. Overlapping exports and live data are never counted twice: a charge or trip that overlaps one already there is skipped, completed (only empty fields are filled) or extended, nothing is overwritten. Preview first, database copy before applying, undo for the last import. A file in a layout the importer does not know is refused with a clear message and a short head of it (VIN masked) is kept in the data folder so the importer can be improved
- **XPENG live values (experimental, unofficial)** — brand *XPENG (live)*: state of charge, range, odometer, charging and charging power and the position with the age of its last valid fix, from the XPENG app's cloud with a second account, strictly read-only, filed like every other brand; set up in *Add XPENG* by choosing an existing xpengtoolkit folder, one tick and one button (see footnote ⁷ under *Vehicle APIs*)
- **XPENG energy report, fetched by the tracker (v3.0.221)** — Settings > Manufacturer's energy report > *Add XPENG* opens an assistant: pick the vehicle, press *Open sign-in window* and sign in on XPENG's own page, shown inside the tracker by the sign-in helper (a small browser container that comes with the Docker stack, see *Install with Docker*). You type e-mail and password and solve XPENG's slider puzzle yourself; there is no captcha solver and the password is never stored. The tracker keeps only the resulting web session, encrypted (key file outside the database), and reads the daily figures several times a day — km, driving and parked energy, recovered energy, average speed and outside temperature. XPENG cuts its days at midnight China time (17:00 / 18:00 in Central Europe); the tracker splits each of them at local midnight by the odometer, marks a day *provisional* until the second half is in, and every average is total kWh ÷ km of the same days (Report > *Energy per day* and the energy card on the dashboard). Only the vehicle owner's account receives these figures from XPENG. When the sign-in expires the page says so with a button back to the assistant. Without the helper (native install, or removed on purpose) the page explains the case in plain words and offers, folded away as a fallback, to take over a sign-in saved on another computer. Live values (charge level, odometer, charging) keep coming from the vehicle connection
- **Leapmotor via Leapmotor Mate (v3.0.195, experimental)** — reads a self-hosted Leapmotor Mate directly over the home network (no Home Assistant, no MQTT broker): SoC, odometer, charging state, and every finished charge filed automatically from Mate's own detection, never twice; since v3.0.197 Mate's finished trips fill the trip log too (start and end time, duration, distance, SoC used and Mate's place names — Mate's trips have no GPS position)
- **CSV import with live preview** — upload your Google Sheet or exported CSV in Settings, get a dry-run preview showing detected delimiter, column mapping (per-column dropdown to correct misdetections), per-row action badges (`new` / `update` / `duplicate` / `empty` / `error`), and an error list with line numbers. Only when you hit "Import" does the data actually land in the DB. Automatic dedup by (date, hour, kWh) with 0.1 kWh tolerance
- **OBD/ELM327 via the browser** — Web Serial / Web Bluetooth transport with a data-driven PID table per vehicle family: `kia_hyundai_ext` (7E4, Kona/e-Niro/Soul), `xpeng`, `jaguar_ipace`, `mg_saic` (ZS EV/MG5) + `mg_mulan` (MG4), `byd_atto` (Atto 3/Dolphin, little-endian), `nissan_leaf` (LBC, KWP service 21), `renault_zoe_ph1` + `renault_zoe_ph2` (ZE50, 29-bit), `vw_meb` (ID.3/4/5, Enyaq, Born, Q4 — 29-bit), plus a generic `generic_ev` fallback on standard PID 015B. ISO-TP frame reassembly, service 0x21/0x22 + 11-bit/29-bit addressing, raw frames persisted for re-decoding. (Tesla omitted — no standard UDS battery PIDs; needs raw-CAN sniffing)
- **PV charging support** — third charge type with auto-calculated CO2 from PV system specs
- **Wallbox link (v3.0.127)** — pulls finished home charges from a [Shelly Energy Analyzer](https://github.com/robeertm/shelly-energy-analyzer) and files them against the matching charge entry: the kWh the meter really saw, the split into sun / house battery / grid, the real cost of that mix, and the charge curve rendered exactly as the analyzer draws it. Read-only and pull-only — the analyzer never writes here, and the link token never reaches the browser. Each car is bound to the wallbox it charges on; where two cars have a charge in the same window the reading is filed as *ambiguous* for a person to settle rather than guessed. Past charges are backfilled in the same pass. Adopting the measured figures into an entry is reversible, and a price entered by hand is never overwritten by default
- **Operator price directory** — Settings has an editable table of charging operators (19 built-ins + your customs) with per-operator `€/kWh`. Stored as JSON in `AppConfig` and consulted by the charge-entry form to auto-fill the price

### Security / HTTPS
- **Self-signed certificate** auto-generation via `cryptography` (or `openssl` CLI fallback). SAN entries cover `localhost`, `127.0.0.1`, and the LAN IP, so the same cert works on desktop AND smartphone
- **Three modes** in Settings: `off` (HTTP), `auto` (self-signed), `custom` (paths to your own Let's Encrypt cert)
- **Cert metadata viewer** + downloadable `.crt` to install on your phone via Profile (kills browser warnings permanently)
- HTTPS is required for the Geolocation API on smartphones — the auto mode gets you there in two clicks
- **Auto-hide** of the HTTPS card in Settings when the request comes from a Tailscale peer (100.64.0.0/10), since the VPN already provides transport encryption — less clutter for VM deployments

### Web-UI login (optional password gate)
- **Opt-in** front gate with username/password, shown before any route when enabled in Settings → Zugangsschutz
- **Werkzeug password hashing** (bcrypt-compatible), credentials in `AppConfig`
- **Flask signed session cookie** with a per-install random 32-byte secret that's generated on first boot and persisted — sessions survive restarts and updates
- **Use case**: when the Tailscale share link is known to other devices but you still want a password in front of your charge data

### Changes only from the app's own pages
- **Every request that changes something** (forms, buttons, uploads, asking the car) is a `POST` and is taken only from the app's own pages. A page of another website open in the same browser is answered with `403` and a plain message, and nothing is changed. This works with and without the web login
- **Reading changes nothing:** opening an address (`GET`) stores nothing, does not ask the car and does not count towards its daily limit. `GET /api/vehicle/status` returns the last stored readings; the same address with `POST` asks the car (`?force=1` wakes it). What the app still does by itself while reading: it keeps outside temperatures and map pictures it has fetched, and remembers country and currency of the very first browser
- **Nothing to set up** for a direct address with a port, Tailscale, an app on the home screen or a proxy that passes the host name on (`Host` or `X-Forwarded-Host`)
- **Proxy that replaces the host name:** let it forward the original one, or name your own address in `EV_ALLOWED_ORIGINS`. The message shows both addresses, and Logs has a line for it
- **Your own scripts and home automation** send the header `X-EV-Request` with any value when they change something, for example `curl -X POST -H 'X-EV-Request: 1' http://<address>:7654/api/update/install`. The imports with their own token (`/api/energy-days/import`, `/api/import/charging-invoice`) and `/api/readonly/vehicle` depend on the token alone, `/api/health` stays open
- **Page still open from before an update:** the first change asks you to open it again
- **Not a replacement for the web login:** whoever can open the app without a login can use it. Switch the login on when others share your network or the app has a public name

### Read-only API token (for assistants and dashboards)
- **`GET /api/readonly/vehicle`** with `Authorization: Bearer <token>` returns, per vehicle, the state of charge, range, charging / plugged in, charge power, target, odometer, when the car reported it (`data_ts` — with `data_source` = `poll` for a fresh poll or `stored` for the newest stored status row, so old values come with their age), when the app last polled it (and whether that worked) and the last logged charge (`start`, `end`, `kwh`, `soc_from`, `soc_to`, `location_kind` = `home` / `public` / `null`), and for a car on the Pleos API the days its key has left (`key_expires`: `key_expires_days`, `source`). Values the app does not have are `null`
- **Read-only and narrow**: no GPS coordinates, no VIN, no plates, no place names or addresses, no credentials, no account or tariff data. It cannot change anything
- **Its own token**, separate from the web login: the endpoint is exempt from the login for this one exact path and checks the token itself. Without a token it does not exist (`404`); a missing or wrong token gets `401`; more than 10 failed attempts within a minute switch it to `429` for everyone until the minute has passed
- **No web UI** — the token is managed in a shell (in a container: `docker exec <container> python3 -m services.readonly_token …`):
  - `new` prints a new token on stdout and nothing else, so it can be piped straight into a file; the previous token stops working
  - `off` switches the endpoint off, `status` says `on` / `off` and never shows the token
- Only a SHA-256 hash of the token is stored. Protection is the token alone: behind a container bridge every request comes from the same address, so the source address is not used as a safeguard

### Charging invoices in
- **`POST /api/import/charging-invoice`** takes a provider's invoice as JSON (versioned schema), gives matching charges the billed price, creates the missing ones, lists unclear lines to confirm and ignores an invoice it has seen before; `dry_run` writes nothing. Its own token, created, renewed and deleted under *Settings → Invoice import*, stored only as a hash. Details: [Import from charging invoices](#import-from-charging-invoices-with-postwache)

### First-run Setup Wizard (VM deployments)
- **Browser-based wizard** that appears on first access to a freshly provisioned VM (triggered by a `/srv/ev-data/.setup_pending` marker)
- **Web login + at least one vehicle** — the two mandatory steps; the web credentials replace the old SSH-password step and gate every subsequent request
- **LUKS passphrase change is optional** — shown only when the data volume actually sits on an encrypted `/dev/mapper/evdata` mapping (`sudo cryptsetup luksChangeKey` under the hood). New, unencrypted installs skip it entirely; existing encrypted installs keep it
- **Resume-safe**: progress is tracked in a state file so a mid-wizard reload doesn't reset the user
- **Result**: an end user can take ownership of a VM without touching a terminal — no SSH, no `cryptsetup`, no manpages

### Self-hosting / updates
- **In-app updater** — "Update available" button in Settings actually rolls out the new release on your machine (download zip, stage, detached helper swaps files, pip install, restart). No `git pull`, no terminal. **Container installs take a different route to the same button**: a sibling container pulls the new image and recreates the app, because a file swap inside a container is discarded the next time it is recreated (see the Docker section).
- **Version history** — the version number (footer, top bar, Settings → About) opens a window with what changed in every version, newest first, in the app's language; every release since the first one is written up in all six languages. Maintainers: each user-visible change adds one fragment under `static/whatsnew/unreleased/`, see [docs/whats-new.md](docs/whats-new.md).
- **Check vehicle data** — Settings can list readings that cannot belong to the vehicle they are filed under (an odometer only ever rises) and remove them after you have looked at each one. Useful after any mix-up between two cars; nothing is deleted without you ticking it.
- **systemd-aware**: under systemd the file swap is done inline in the running process and the supervisor restarts the service; outside systemd the legacy detached-helper flow is used
- **Automatic rollback on a broken update** — before every swap, a backup of the files that would be overwritten is written to `updates/backup_pre_v<OLD>/` along with a `UPDATE_PENDING.json` marker. On each boot, a pre-flight state machine checks the marker: three failed boots in a row (or a port-7654 bind timeout within 60 seconds of launch) trigger an automatic restore of the previous version plus a `LAST_ROLLBACK.json` note for the UI. Works under any supervisor that restarts on crash. `data/`, `venv/`, `.git/`, `logs/`, `updates/` are never touched by the backup/restore.
- **Update hold for a single installation** — a machine that must not move to the next version yet can say so, and say why: `UPDATE_HOLD.json` beside `app.py` (or `EV_UPDATE_HOLD` in the environment) with a `reason` and an `until` of `forever` or `container`. `POST /api/update/install` then answers `409 update_held` and `apply_update` refuses before downloading anything — the button is refused, not merely hidden, and neither the charging override nor the in-container override lifts it. There is deliberately no way to lift a hold from the web UI; that takes filesystem access or an edit to your compose file. `until: "container"` lifts itself once the app really runs in a container, which is what makes it usable while migrating a host. The settings page still names the new version and links the release notes, and shows the reason in place of the button.
- **Dashboard update banner** — a visible banner appears on the dashboard when a newer release is available; clicking jumps directly to `Settings → #updaterCard`. If the last update auto-rolled back, a second banner explains which versions were involved and offers a one-click dismiss (`DELETE /api/update/last-rollback`). Update-check response is cached in `sessionStorage` for 30 minutes so page-hopping doesn't hit the GitHub API on every view.
- **Restart button** in Settings for applying HTTPS changes or new certs
- **API rate limiter** — tracks daily API calls (Kia EU: 190/200 limit), counter on dashboard

### VM deployment (multi-user rollout)
- **Templated VM image** for DS1621+ / Synology VMM and other hypervisors: Debian base with Xvfb + x11vnc + noVNC for the Kia token capture flow, XRDP for occasional maintenance, UFW restricted to the `tailscale0` interface, systemd unit with `Restart=always` and `ConditionPathExists=/srv/ev-data/app/venv/bin/python` so it skips cleanly while the LUKS volume is locked
- **`ev-provision` script** on each clone — auto-detects the data disk, formats LUKS with a temporary passphrase, registers with Tailscale via a pre-auth key, sets up sudoers entries for the wizard, enables UFW, prints handover info
- **`ev-unlock` helper** — one command after VM boot, opens the LUKS volume, mounts it, starts the app
- **End-to-end flow**: admin clones the template → runs `ev-provision` once → shares the VM via Tailscale device sharing → user runs through the browser wizard → done

### UX
- **Dark/Light mode** — toggle in navbar, synced across all tabs via localStorage
- **6 languages** — German, English, French, Spanish, Italian, Dutch, all kept at **full parity** (every user-facing string translated in all six, not just de/en)
- **Kilometres or miles, any currency** (v3.0.155) — distances, speeds and consumption in km or miles (kWh/100 km or kWh/100 mi), and the currency sign of your choice (€, $, £, CHF, kr …; prices are never converted, only the sign). A new install picks language, units and currency from the browser's language and country; everything can be set in Settings → Language · Units. Data is always stored in km, the API stays in km.

---

## Install with Docker (recommended on Linux)

One command. It installs Docker Compose's config, generates a private secret
key, pulls the ready-built image and starts the app — nothing is compiled on
your machine.

```bash
curl -fsSL https://raw.githubusercontent.com/robeertm/ev-charge-tracker/main/deploy/docker-install.sh | bash
```

Then open `http://localhost:7654` — or `http://<your-server-ip>:7654` from
another machine — and the start page takes it from there in three steps.

Images are published for **amd64 and arm64**, so this works on a normal server
as well as on a Raspberry Pi or an ARM NAS.

<details>
<summary>Prefer to do it by hand?</summary>

```bash
mkdir ev-charge-tracker && cd ev-charge-tracker
curl -fsSL https://raw.githubusercontent.com/robeertm/ev-charge-tracker/main/docker-compose.yml -o docker-compose.yml
printf 'SECRET_KEY=%s\n' "$(openssl rand -hex 32)" > .env
docker compose up -d
```

`SECRET_KEY` signs the session cookie. Without your own value the app falls
back to a key that is published in this repository, which would let anyone
forge a session on an install that is reachable from outside.
</details>

The image has its own health check (`/api/health`), so `docker ps` shows
`healthy` / `unhealthy` even if you run it without this compose file.

**Everyday commands**

```bash
cd ~/ev-charge-tracker-docker
docker compose pull && docker compose up -d   # update to the latest version
docker compose logs -f                        # watch the log
docker compose down                           # stop (your data stays)
```

Charge history, settings and exports live in the named volume
`ev-tracker-data`. They survive updates, restarts and `docker compose down` —
only `docker compose down -v` deletes them.

**A container updates by pulling its image, not from inside the app.** The
application code lives in the image; only the data directory is a volume. An
update applied from within the container would land in the container's
writable layer and be discarded the next time the container is recreated —
putting the app back on the version the image carries, with nothing to say so.

You do not have to run that command yourself, though. The compose file ships a
small `ev-updater` sibling container: press "Install now" in Settings and it
pulls the new image and recreates the app for you — from your phone, with no
shell on the server. The app never gets Docker access; it drops a marker into a
shared volume and the sibling, which can only ever do that one fixed job, picks
it up. Your data stays in its volume throughout.

If you would rather not run the sibling, delete the `ev-updater` service from
your compose file: the update card then shows the command above instead, and
nothing else changes. Installations created before this existed gain the
sibling by re-running the same one-line installer.

**The sign-in window for "Add XPENG".** The compose file also runs a small
browser container that the "Add XPENG" assistant shows as its sign-in window, so
signing in is one tap and no command. Between sign-ins it is a small idle web
server (a few tens of megabytes of memory, no CPU): the virtual screen and the
browser start only for a sign-in and are closed right after it. The image takes a
few hundred megabytes on disk. It publishes no port, runs as an unprivileged user
on a read-only file system, its browser may only load XPENG's sign-in and report
pages and the slider-puzzle provider, and its screen reaches you only through the
tracker, with a short-lived token per sign-in. The in-app update button updates
it together with the app.

The in-app update replaces the app image, not your compose file. An installation
set up with 3.0.221 or later already starts the window by itself when it is
needed; an older one gains it by re-running the one-line installer once (data and
`.env` are kept), and the "Add XPENG" page says so in plain words when that is
the case. Don't want the window? Delete the `ev-signin-helper` service from the
compose file: the assistant then offers to take over a sign-in from another
computer instead, and re-running the installer brings the service back.

**Options** — put them in `.env` next to the compose file:

| Variable | Default | What it does |
| --- | --- | --- |
| `EV_PORT` | `7654` | Port on the host |
| `TZ` | `Europe/Berlin` | Time zone used for timestamps |
| `ENTSOE_API_KEY` | empty | Enables the real CO2 intensity of your grid |
| `EV_PRICE_ESTIMATES` | on | `wait`: show the estimated prices under Charging & prices, fill them in only on request; `off`: no estimates |
| `SECRET_KEY` | — | Required. Signs the session cookie |
| `EV_ALLOWED_ORIGINS` | empty | Further addresses of your own the app may be used from, e.g. `https://ev.example.org`. Only needed behind a reverse proxy that replaces the host name (see [Changes only from the app's own pages](#changes-only-from-the-apps-own-pages)) |
| `EV_TRUSTED_PROXIES` | this machine and private networks | Addresses or networks whose `X-Forwarded-Host` is believed |

> The app speaks plain HTTP. Put it behind a reverse proxy, a VPN or Tailscale
> before exposing it to the internet.

---

## Quick Start

```bash
# Clone
git clone https://github.com/robeertm/ev-charge-tracker.git
cd ev-charge-tracker

# Quick start (recommended)
# macOS:   double-click start.command
# Linux:   ./start.sh
# Windows: double-click start.bat

# Or manually:
pip install -r requirements.txt
python app.py
```

Open `http://localhost:7654` in your browser.
From your phone (same network): `http://<your-pc-ip>:7654`

---

## Vehicle API — Supported Brands

Connect your car to automatically fetch SoC, odometer, and charging status.

**Docker: nothing to install.** Every connector below is baked into the image, so all
brands are ready the moment the container starts, and `docker compose pull` brings
newer connectors with the new image. (This is also why it has to be the image: a
connector installed from the running app would live in the container's writable
layer, which the next pull discards.)

**Native install:** `deploy/install.sh` installs the same list, one package at a time,
and skips anything the local Python cannot satisfy — the Kia/Hyundai SDK needs Python
3.12, so on Raspberry Pi OS bookworm (3.11) that one line is skipped and every other
brand still works. Anything skipped can be installed later from Settings, no terminal
needed.

| Brand | Package | Auth |
|-------|---------|------|
| **Kia** | `hyundai-kia-connect-api` | Username / Password ¹ |
| **Hyundai** | `hyundai-kia-connect-api` | Username / Password ¹ |
| **Kia / Hyundai / Genesis (Pleos)** | none — official Pleos Vehicle Data API (Europe) | Client ID / Secret from pleos.ai ⁴ |
| **Volkswagen** | `carconnectivity` + connector | Username / Password |
| **Škoda** | none — official MyŠkoda Public API | API key (MyŠkoda app) + VIN ² |
| **Škoda (old access)** | `carconnectivity` + connector | Username / Password ³ |
| **Seat** | `carconnectivity` + connector | Username / Password |
| **Cupra** | `carconnectivity` + connector | Username / Password |
| **Audi** | `carconnectivity` + connector | Username / Password |
| **Tesla** | `teslapy` | OAuth Refresh-Token |
| **Renault** | `renault-api` | Username / Password ⁸ |
| **Dacia** | `renault-api` | Username / Password ⁸ |
| **Polestar** | `pypolestar` | Username / Password |
| **MG (SAIC)** | `saic-ismart-client-ng` | Username / Password |
| **Smart #1/#3** | `pySmartHashtag` | Username / Password |
| **Porsche** | `pyporscheconnectapi` | Username / Password |
| **XPENG** | *(none — built-in)* | Enode Client ID / Secret |
| **Home Assistant** (any car HA knows) | none — reads HA's REST API | HA address + long-lived token + entity prefix ⁵ |
| **Leapmotor (Mate)** — experimental | none — reads a self-hosted Leapmotor Mate | Mate address + Mate password if one is set ⁶ |
| **XPENG (live)** — experimental, unofficial | `paho-mqtt` (in the image) — reads the XPENG app's cloud | a second XPENG account; set up by *Add XPENG* or an import, never typed in ⁷ |

After installing, configure credentials in Settings > Vehicle API. Optional background sync polls your vehicle at a configurable interval (1-12h).

**¹ Kia/Hyundai:** signing in with username and password works — but only on
**Python 3.12 or newer**. The sign-in needs `hyundai-kia-connect-api` ≥ 4.41.1,
and every release of that SDK from 4.23.1 onward declares `Requires-Python
>=3.12`. The Docker image ships 3.12, so a container install signs in like
every other brand here. This direct route is **unofficial and fragile**: on
14 Oct 2026 the maker tightened its login (HTTP 400 code 9035) and the SDK had
to be fixed (4.35.3) to get past it — it can break again. For a route the maker
sanctions, use the **Pleos** brands (footnote ⁴).

A **native** install on an older interpreter cannot install that SDK at all —
Raspberry Pi OS bookworm still ships Python 3.11, where `pip install
'hyundai-kia-connect-api>=4.26.5'` simply finds no matching distribution.
There the app falls back to fetching a refresh token once through a browser
("Fetch Token" in Settings, valid about a year). It detects which of the two
cases it is in and offers only the one that can actually work, instead of
pointing at an upgrade that cannot happen.

**⁴ Kia/Hyundai in Europe — use Pleos:** since 14 October 2026 Kia and Hyundai Europe
refuse every sign-in by third-party programs, Home Assistant included. The password check
still passes; the token exchange right after it answers `HTTP 400` with code **9035**
("Unusual activity has been detected so you've been logged out"), and each attempt also logs
the owner out of the official app. The app recognises this, says so plainly instead of
pointing at the password, and stops signing in by itself (only *Test connection* asks again).

The way out is the manufacturer group's official
[Pleos personal Vehicle Data API](https://document.pleos.ai/en/api-reference/vehicle-data-api/getting-started/for-private-users/request-my-vehicle-api-key):
on [pleos.ai](https://pleos.ai/) open the account menu → *My Vehicle Data API* → pick the
brand → *Get API Key* → sign in with your Kia/Hyundai account, and copy the Client ID and
Client Secret. A car that hit the block gets a switch-over form in Settings → Vehicles; the
key is checked with Pleos before anything is stored, and everything recorded so far stays.
Pleos serves what the car last reported: state of charge, charging and plug state, AC/DC
targets, time to full, range, odometer, position, doors and lock, climate and outside
temperature. Not available: 12 V battery, state of health, charging power, remote control
and waking the car; trips are derived from parking events. Pleos says data flows fully
24 hours after consent.
A Pleos key runs out at the end of its validity period, which the portal shows under
*API key status*. Enter that date as *Key valid until* in the vehicle's settings; without it
the app estimates the date (first use + 90 days) and marks it "approx.". The vehicle list
mentions the date from 14 days before and clearly from 3 days before; `/api/sync/health`
reports `login.key_expires` (`date`, `source` = `read` / `entered` / `estimated`,
`days_left`), and a key refused close to that date is reported as `key_expired` rather than
as wrong credentials.

**⁵ Home Assistant:** for a car without a vendor API you can use — for example an
XPENG G6 (no public XPENG API yet) — the tracker can read the car from Home Assistant.
Whatever brings the car into HA works: the core Tibber integration (state of charge,
target, range, plug and charging state), an OBD dongle such as the WiCAN Pro over MQTT
(state of charge, odometer, pack values, 12 V), or a later official integration. Give the
car's entities one shared start (e.g. `sensor.xpeng_g6_soc`, `sensor.xpeng_g6_odometer`,
`device_tracker.xpeng_g6`) and enter that prefix; *Test connection* lists the entities it
picked. The community XPENG integration for Home Assistant is understood as well (device
renamed so every entity starts with `xpeng_g6`): state of charge, odometer, range, charging
state and power, plug, position, and the integration's own *last data update* as the data
time. A real charging entity always wins over the pack-current guess made for dongles. A container on a NAS may not resolve `*.ts.net` names — use the LAN address.

**⁶ Leapmotor (Mate), experimental:** Leapmotor has no public API for private owners. If you
run the open-source self-hosted app [Leapmotor Mate](https://github.com/Protossblaster/leapmotor-mate)
(e.g. as a container on a NAS), the tracker reads the car straight from Mate's web server — no
Home Assistant, no MQTT broker. Enter Mate's address, e.g. `http://192.168.1.20:4000`, and Mate's
login password only if you set one in Mate. Without a password Mate answers only to home-network
addresses (an IP address, a single-label name, `.local`/`.lan`), so use the IP address.
The tracker reads Mate's finished charges and trips (the same CSV exports Mate offers in its
settings) and its charge-in-progress panel; it never writes to Mate, and reading never makes Mate
call the manufacturer's cloud or wake the car. You get SoC and odometer as of the last finished
drive or charge, charging state with live SoC and power while a charge runs, and every finished
charge filed automatically (SoC from/to, AC/DC, peak power, odometer, position, kWh — the charger
figure typed into Mate, else the wallbox meter, else the battery side). Each filed charge carries a
marker, so nothing is filed twice, and a charge that overlaps one you already have is left alone.
Finished trips land in the trip log with start and end time, duration, distance, the SoC used and
the start and destination as Mate names them (text only, so they do not appear on the map).
No range (not in Mate's exports), no remote control. If you already run Home Assistant with Mate's
MQTT discovery, the **Home Assistant** brand (footnote ⁵) works too; vehicle-to-load power is
never mistaken for charging power there.

**⁷ XPENG (live), experimental and unofficial:** live values of an XPENG car without Home
Assistant: state of charge, range, odometer, plugged in / charging and charging power, and the
position together with the time of its last valid GPS fix (a car parked where GPS cannot reach
keeps its last position and says how old it is). They are filed like every other brand, so the
dashboard, the charge watcher, parking events and the trip log work as usual.

*Please read this first.* XPENG offers no public interface for private owners. This brand talks to
the cloud of XPENG's own phone app, the way the open-source Home Assistant integration
[xpengtoolkit](https://github.com/xpengtoolkit/xpengtoolkit) (MIT) does, from which the protocol
was learned. It is unofficial: XPENG can change or close it at any time, and it is meant for
reading **your own car's data** only.

- **Strictly read-only.** The tracker listens to the car's live feed and reads the cloud's last
  known state. It never sends the car a command and never wakes it: there is no command and no
  wake-up in this connector at all.
- **A second XPENG account.** XPENG allows one active app session per account, so the phone keeps
  your main account and the tracker uses a second one that you share the car with in the XPENG
  app. Sign in with that second account anywhere else and XPENG ends the tracker's session: the
  XPENG card in Settings then says *Please sign in again* once, with a button, and the last values
  stay. The session renews itself silently as long as XPENG allows it.
- **Nothing of XPENG's in this project.** The app's identity (its client certificate and signing
  key) is not part of this repository or the container image. An install brings it in itself, from
  a source its owner provides, and keeps it encrypted in the data volume. The sign-in of the second
  account is stored encrypted as well (key file outside the database) and never written to a log.

The live access is set up from an existing xpengtoolkit installation, in *Add XPENG* under *Live
values*: choose xpengtoolkit's folder (or its files, or a zip or tar of them), tick that the Home
Assistant integration is stopped, press *Take over*. The browser sends only files the tracker knows,
and the tracker takes them by name: the three certificate files and `xpeng_api.py` (the app
identity, needed once), and either `xpeng_tokens.json` + `xpeng_tenant.json` (+ `device_id.txt`) or
Home Assistant's `core.config_entries` (the sign-in; with several XPENG entries the one matching the
car's VIN). It checks the whole set before it stores anything, names a missing file in plain words,
and switches the car to the live access. Nothing is written to disk unsealed and nothing is executed.

The same without a browser, with the container named `ev-charge-tracker` (files are read from
standard input, never from the command line):

```bash
# 1. the app's identity: xpengtoolkit's certificate folder and its xpeng_api.py
#    (the file is parsed, never executed)
tar -C <xpengtoolkit-certs> -cf - ca-chain.crt client-cert-0.pem client-key.pem \
    -C <xpengtoolkit-integration> xpeng_api.py \
  | docker exec -i ev-charge-tracker python3 -m services.xpeng_app_profile import-xpengtoolkit

# 2. the second account's sign-in, here from Home Assistant's config entries.
#    Stop the xpengtoolkit integration first: one session cannot serve two clients.
docker exec -i ev-charge-tracker python3 -m services.xpeng_app_accounts import-ha \
    --vehicle-id 1 --move --use-for-car < core.config_entries
```

`import-xpengtoolkit` on the accounts module takes `xpeng_tokens.json`, `xpeng_tenant.json` and
`device_id.txt` as a tar instead. Without `--use-for-car` the car keeps its current source until
you switch; `switch-back --vehicle-id 1` returns a switched car to the source it had before, and
`remove --vehicle-id 1` deletes the stored sign-in.

**Škoda note:** Škoda is retiring the unofficial app API in October 2026. The app now
speaks the official [MyŠkoda Public API](https://public.api.connect.skoda-auto.cz/docs):
create an API key in the MyŠkoda app (under *API keys*), bound to the vehicles you pick,
and enter it with the VIN. Settings shows a one-form changeover for cars still on the old
access, and keeps everything already recorded. Two limits worth knowing: the official API
allows **20 requests per hour per vehicle** (the app budgets them and keeps a few back for
your own manual refresh), and it has **no trips or charging-history endpoints** — trips are
derived from parking events, as they are for other brands.

**Remote control:** for Škoda (official API) and Kia/Hyundai the app can start and stop
charging and climate control, set a charge limit, and — Kia/Hyundai only — lock and unlock.
It is **off by default and enabled per vehicle** in Settings; unlocking asks for a separate
confirmation. Commands are reported as *sent*, because these APIs queue the request and the
car acts afterwards.

**XPENG note:** XPENG has no public brand SDK, so it connects through the [Enode](https://enode.com) aggregator (the same route the community Home Assistant integrations use). Create an Enode app (Client ID + Secret), link your XPENG account once via Enode's hosted flow, then enter the keys under Settings > Vehicle API — brand *XPENG*, Client ID as username, Client Secret as password. Needs no extra package (rides on `requests`). Provides SoC, range, odometer, charging status and location.

**⁸ Renault / Dacia charging log:** besides the live values the tracker reads the charging sessions
the car itself reported to Renault — start, end, battery level and energy — and files them
automatically: up to 90 days back the first time, afterwards new sessions every 6 hours, or at once
with *Sync now* on the trip log. A session is filed once; one you corrected stays corrected, one you
deleted stays deleted. An entry you typed or confirmed, one with a wallbox reading or an invoice is
never touched; a charge the tracker had only estimated and you have not confirmed takes Renault's
times and kWh. New entries wait for your review, because Renault knows neither place nor price.
Renault does not say AC or DC either: a charge is filed as DC when its average power is clearly above
the car's AC charger, so enter *Max AC (kW)* for your car (Settings → Vehicles; empty counts as 22 kW,
for a Twingo E-Tech electric with 27.5 kWh as 11 kW). A DC charge slower than that is filed as AC —
change the type in the history.
The energy is the figure Renault reports. Renault does not document where it is measured; on a
Twingo E-Tech it matched the rise of the battery level, so it is most likely the energy that reached
the battery — the socket delivers noticeably more, above all a household socket. Correct the kWh when
you know the meter's figure. Not every model keeps this log —
without it, charges are found from the live values as before.

---

## Edit charges in a spreadsheet

1. Settings > Database > **Export charges** > CSV or XLSX
2. Edit the file. Keep the `id` column; leave it empty for a new charge; write `yes` (or `ja`, `oui`, `sí`, `sì`, `x`, `1`) in `delete` to remove a charge
3. Settings > Database > **Import edited file** > Preview > Apply

Column names are fixed English keys, independent of the app language. `soc_charged`, `loss_pct` and `co2_kg` are calculated and ignored on import; `total_cost` is recalculated whenever price and kWh are set. Dates may be `YYYY-MM-DD` or `DD.MM.YYYY` (what a spreadsheet writes back); a date like `03/04/2026` that reads both ways is refused unless it matches the stored value. Upload limit 5 MB.

## Import from Google Sheet

**Via Web UI (recommended):**
1. Open your Google Sheet > File > Download > CSV
2. In the app: Settings > Database > CSV Import > Upload

**Via CLI:**
```bash
python import_gsheet.py downloaded_file.csv
```

The importer handles German number format (comma as decimal separator) and various date formats. Missing CO2 values are automatically fetched from ENTSO-E in the background after import.

## Import from charging invoices (with Postwache)

Charging providers bill by email. The tracker can take those invoices in and put the billed price where it belongs:

- a session on the invoice that matches a charge gives that charge the **billed price** (shown as *Price from invoice* in the history),
- a session the tracker never saw becomes a **new charge** (*From invoice*),
- a session that fits more than one charge, or only half fits, waits in *Settings → Invoice import* for you to confirm — nothing is guessed,
- the **same invoice sent twice changes nothing**, and a base fee on the invoice is offered as a fee period of that provider for review.

**Set up:** *Settings → Invoice import → Create token*, then copy the token and the address shown there into the sending program. The token is shown once and stored only as a SHA-256 hash; *Renew* replaces it, *Delete* switches the import off.

**The interface** is one request: `POST /api/import/charging-invoice` with `Authorization: Bearer <token>` and a JSON body that follows a versioned schema — provider, a hash of the invoice number, billing period, and per session start, end, kWh and price (optional location, charging point id, fees). `dry_run` shows what would happen without writing. The answer lists every line as `accepted`, `changed`, `duplicate` or `unmatched`.

- Schema: [`docs/charging-invoice.schema.json`](docs/charging-invoice.schema.json)
- Guide with matching rules, answers, error codes and a curl example: [`docs/charging-invoice-import.md`](docs/charging-invoice-import.md)

**Postwache and the tracker on the same Docker host.** Give them a network of their own instead of a published port or a tunnel. Create it once (`docker network create ev-link`), then add the overlay [`docker-compose.postwache.yml`](docker-compose.postwache.yml) to this compose file and the matching one of Postwache's repository to its own. Both name the network in the compose file — that is what keeps it: a container joined by hand (`docker network connect`) is outside again the next time it is recreated by an update or `docker compose up`. Make it permanent with `COMPOSE_FILE=docker-compose.yml:docker-compose.postwache.yml` in `.env`. In Postwache the address is then `http://ev-tracker:7654`; *Check connection* turns green and stays green after every update. Nothing is published, and only the containers you put on `ev-link` can reach the tracker.

**With [Postwache](https://github.com/robeertm/Postwache)**, our self-hosted mail assistant, the invoices of your charging providers arrive here automatically. Anything else that can send JSON works just as well — a script, a home automation, a spreadsheet macro.

---

## ENTSO-E Setup

1. Register at [transparency.entsoe.eu](https://transparency.entsoe.eu/)
2. Request an API token via email
3. Enter the token in Settings within the app
4. Optionally select the charging hour for hour-specific CO2 data

---

## Vehicle Settings

Configure in Settings > Vehicle:

| Setting | Default | Description |
|---------|---------|-------------|
| First registration (Erstzulassung) | -- | Calendar date the battery actually ages on — drives age + degradation benchmark on the certificate |
| Battery capacity (net) | 64 kWh | Usable net size — basis for cycle, loss, cost, CO2 and SoH |
| Battery capacity (gross) | -- | Optional gross/buffer size — informational, printed on the certificate |
| Max AC power | -- | Max AC charging power |
| Battery production CO2 | 100 kg/kWh | For break-even calculation (MY2021) |
| ICE CO2 WTW | 164 g/km | Well-to-wheel comparison (DE average) |
| Recuperation | 0.086 kWh/km | Energy recovered per km |

### PV System (Settings > PV)

| Setting | Default | Description |
|---------|---------|-------------|
| System size | -- | kWp of your PV system |
| Annual yield | 950 kWh/kWp | Annual yield per kWp (DE average) |
| Lifetime | 25 years | Expected system lifetime |
| Manufacturing CO2 | 1000 kg/kWp | Production CO2 incl. transport & installation |
| PV electricity price | 0.00 EUR/kWh | Self-consumption cost |

---

## Languages, units and currency

Language, distance unit (km or miles) and currency sign are set in Settings > Language · Units — or, on a new install, detected from the browser (`en-US` → English, miles, US dollars). Language and units follow the device; the currency is detected once and then kept. An install that already has data keeps exactly what it showed before v3.0.155.

Languages:

- Deutsch
- English
- Francais
- Espanol
- Italiano
- Nederlands

1772 translated strings per language, kept at full parity across all six (standing order — every user-facing string is translated in all languages, not just German/English). German is the source and remains the fallback if a key is ever missing. New languages can be added by dropping a `<lang>.json` file into `translations/`.

---

## Tech Stack

- **Backend:** Python 3.10+, Flask, SQLAlchemy, SQLite
- **Frontend:** Bootstrap 5.3 (with dark mode), Bootstrap Icons, Chart.js, Leaflet — all bundled under `static/vendor/`
- **PDF:** matplotlib + fpdf2
- **Data:** ENTSO-E Transparency Platform API
- **Vehicle APIs:** hyundai-kia-connect-api, teslapy, renault-api, pypolestar, saic-ismart-client-ng, pySmartHashtag, pyporscheconnectapi, carconnectivity; XPENG via the Enode aggregator (REST over `requests`, no extra package); Leapmotor via a self-hosted Leapmotor Mate (plain HTTP, standard library)

---

## Contributing

Pull requests welcome! Areas where help is appreciated:
- More vehicle API connectors
- Additional language translations (just add `translations/<lang>.json`)
- Charts and analytics ideas
- Mobile UX improvements

Your commits show your name and e-mail to everyone. Use the address you want public (GitHub's no-reply address works). Pushes are checked by `scripts/check_commit_identity.py` (in CI, and locally after `git config core.hooksPath .githooks`); it only refuses the maintainer's own identities and machine placeholders such as `agent@host`.

---

## Network connections

The pages, scripts, styles, fonts and icons of the web interface are served by the app itself (the browser libraries are bundled under `static/vendor/`); no page loads a script or stylesheet from a CDN. Your charge database, settings and credentials stay on your machine. There is no telemetry, no analytics and no crash reporting, and the app does not contact any server of the developer.

**What does connect out** (verified in the code):

| Connection | From | When | What is sent |
|---|---|---|---|
| Map tiles from the OpenStreetMap tile servers (`tile.openstreetmap.org`) | **the tracker server** (your browser only talks to the tracker, `/tiles/…`) | the first time an area is shown; tiles are cached on the server for 7–30 days | the tile coordinates, the server's IP address and the app name/version as user agent; your browser's address never reaches the tile provider, but the provider can see which area is looked at |
| Reverse geocoding with Nominatim | the server | for the coordinates of charge and parking locations, to fill in street addresses (results cached permanently, at most one request per second) | the coordinates (5 decimals) and the interface language |
| Weather history from Open-Meteo | the server | for the weather correlation and range calculator, when home coordinates are known (cached) | the home coordinates (4 decimals) and the date range |
| Grid CO₂ from ENTSO-E | the server | only after you enter an API token | the token and the bidding zone |
| Charging-station data from OpenStreetMap (Overpass API, `overpass-api.de`) | the server | while *Load charging-station data* is on (default on, Settings): the first time a charge lies in a tile that is not stored yet, then at most every 90 days per tile | the coarse tile (a 0.25° square of about 25 km, two decimals), never a charge's position |
| National charging-point registers (Bundesnetzagentur for Germany, data.gouv.fr for France) | the server | while that switch is on, after a charge lies in that country; at most once a month | an ordinary download of the whole public file, the same for every install |
| Charging stations from Open Charge Map | the server | only after you enter an API key, and while that switch is on | the coarse tile (as above) and your key |
| Update check on GitHub (`api.github.com`) | the server | when the dashboard or the settings page is opened (the browser caches the answer for 30 minutes per tab); installing an update downloads the release from GitHub | an ordinary HTTPS request for the latest release of this project; your IP address is visible to GitHub |
| Notifications through ntfy (default server `ntfy.sh`, changeable) or a Telegram bot | the server | only when you enable that channel | the notification text and your topic, or bot token and chat |
| Vehicle connector | the server | only for the brand you configure | your login or token for that carmaker's cloud service (for XPENG, the Enode aggregator) and the vehicle queries |
| XPENG app cloud (`apps-global.xiaopeng.com`, live feed `iot-app-global.xiaopeng.com`) | the server | only for a car set up as *XPENG (live)* | the second account's sign-in, the device identity the install made up for it and read requests for that account's cars; nothing is sent to the car |

Connections to a Shelly Energy Analyzer, Home Assistant or Leapmotor Mate on your own network stay on that network.

**The update check cannot be switched off in the settings.** To keep the app from contacting GitHub, block outbound access to `api.github.com` for it; the settings page then reports that the check could not be made. `EV_UPDATE_MODE=auto` only silences the "update available" notice, and `EV_UPDATE_HOLD` only stops installs; both still check.

---

## License

**Source-available — free to run, not for redistribution.** © 2021-2026 Robert Manuwald,
all rights reserved. You may download and run EV Charge Tracker for your own personal or
internal use, and adapt the configuration to your own vehicles and tariffs. Modifying,
redistributing, or hosting it for others is not permitted without written permission.
The charge data *you* record is yours. See [LICENSE](LICENSE).

### Disclaimer

This software is provided **"as is", without warranty of any kind**, express or
implied, including but not limited to the warranties of merchantability,
fitness for a particular purpose and non-infringement. In no event shall the
author be liable for any claim, damages or other liability arising from the
software or its use.

**Large parts of this project — code, tests and documentation — are
AI-generated.** They are reviewed before release, but reviewing is not the same
as auditing: mistakes are possible anywhere, including in the parts that read
from or send commands to a vehicle. Anyone relying on this software for
something that matters should verify it themselves.
