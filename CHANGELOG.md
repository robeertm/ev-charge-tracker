
## [Unreleased]

## v3.3.3 (2027-01-01)

### Fixed
- The yearly reminder about the GHG quota came back on every page until an amount was entered, although the amount is often known only months later. It now has an answer "Already applied, amount follows" that is kept per vehicle and year; the settings list the year as open until the amount is there. The close button is kept as well. No amount is counted before one is entered.

## v3.3.2 (2027-01-01)

### Fixed
- Fuel price per charge: a charge without a position was compared with the fixed price per litre whenever no home country was saved, although other charges showed where the car is charged. It now takes the price of the country most located charges were in; a saved home country still goes first. Figures worked out with the fixed value are renewed by the background run.

## v3.3.1 (2027-01-01)

### Fixed
- Report, comparison with the fuel car: the accuracy card keeps its column when no price source is listed, so its frame no longer reaches past the page edge.
- Outdoor temperature: a failed request was stored as "no temperature" for good, so the day was missing in the comparison with the temperature and the range estimate of that day did not know the cold. Failures are no longer stored, existing gaps are filled by themselves, and a day is no longer asked for before it has begun at the weather service (it counts in UTC, so every request failed in the first hour after midnight in Central Europe).

## v3.3.0 (2026-12-31)

### Added
- One-time window after the update to fuel prices per charge: one sentence on what is new with a small preview, the fuel of each comparison car (taken from the catalogue where known), the home country only if no charge has a position, and an optional Tankerkönig key for Germany. "Recalculate now" starts the background run and shows its progress; the window can be closed, the run goes on. It opens at most once per installation (marker `fuel_intro_v1`), never together with the "What's new" window, and not at all on a new installation.
- "Later" leaves a slim line in the report, "Fuel prices not recalculated yet · Recalculate now".
- Settings → Fuel prices: comparison fuel and own litres per 100 km of each car, fixed price per litre, home country/region (moved here from the language card), every price source with its switch, licence, coverage and last fetch, the Tankerkönig key, and recalculate/cancel with progress. A switched-off source is no longer asked and not used for new figures; figures already measured stay.
- Optional real-world surcharge on the consumption worked out from the WLTP CO2 figure (default off, 20 % prefilled with the source). It affects the money of the comparison only, not CO2, and never a consumption typed by hand; the report says so when it is on.

### Changed
- A comparison fuel chosen by hand is kept: the catalogue picks only among cars of that fuel.

## v3.2.2 (2026-12-31)

### Fixed
- Renault / Dacia charging log: a slower DC charge of a Twingo E-Tech electric (27.5 kWh) was filed as AC when "Max AC (kW)" was empty, because the tracker then assumed 22 kW. Every version of this car takes at most 11 kW on AC, so a charge whose average power is clearly above that is now filed as DC. The figure entered for the car always goes first; other models are unchanged. Entries already in the history keep their type.
- The same log: a jump of the battery level alone no longer makes a charge DC; Renault's kWh over the duration must be above the car's AC charger as well. Otherwise the entry stays AC with the note to check it.

## v3.2.1 (2026-12-31)

### Fixed
- Renault / Dacia charging log: when Renault splits one charge into several sessions and the tracker had already filed that charge with a later start (the first poll that saw the car charging), the earlier parts were added as extra charges for review. They now count as parts of the existing entry. If 3.1.4 or 3.2.0 added such parts, delete them; they do not come back.

## v3.2.0 (2026-12-31)

### Added
- Report, Cost tab: new section "Comparison with the fuel car" over the full width. What the fuel car would have cost, what driving electric cost and the difference; the fuel price over time (dashed where it is estimated, fixed or carried over a month without a charge); cost per 100 km of both cars; the saving per month (per week within two months), below zero when the electric car was dearer; a table of the price areas by name with charges, average fuel price, accuracy level and source; the share of the charges per level as a bar with a sentence; the sources with their licence line and link. The tile "Saved vs. fuel car" names the price, the grade and the consumption. Same figures as the summary of the chosen period, in all six languages, gallons with miles and US dollars.
- PDF report: a page with the saving and the fuel price as charts, one sentence, the accuracy and the sources.
- `/api/report` carries the section as `fuel_compare`; the summary has `fuel_grade` and `fuel_grade_label`. The demo data has charges in four countries with weekly fuel prices.

### Fixed
- The fuel price sources are named with their licence line also on the first report after a restart, not with their internal short name.
- With miles the consumption of the comparison car is no longer labelled "L/100 km" in the tile "Saved vs. fuel car".
- The tile "Saved vs. fuel car" no longer stops at zero: when driving electric was dearer it says so, with the same amount as the new section and the PDF.
- Opened with a period in the address (`/report?range=all`), the report marks that period instead of "Month".
- The number of charges is written out ("297 charges") instead of a bare multiplication sign.

## v3.1.4 (2026-12-31)

### Added
- Renault / Dacia: the charging sessions the car reported to Renault are imported automatically, with start, end, battery level and Renault's own energy figure (issue #6). The first time up to 90 days back, then new sessions every 6 hours, or at once with "Sync now" on the trip log. No session is filed twice, one you deleted does not come back, and an entry that was typed, confirmed, billed or measured by a wallbox is never changed. A charge the tracker had estimated itself and nobody confirmed takes Renault's times and kWh. New entries are marked for review: Renault knows neither place nor price. A model without this log keeps the detection from the live values, and an error of the log never disturbs the reading of the car.

## v3.1.3 (2026-12-31)

### Fixed
- Kia, Hyundai and Genesis via Pleos: after a first successful read, later reads could fail with "HTTP 0" until the app was restarted. The access token is now renewed before it is an hour old, and when a whole read fails on a token that was used before, the app fetches a new one and reads once more, whatever the error code was (at most once every five minutes). The error message shows the real HTTP status instead of 0, and the log names status and code per endpoint, without VIN, token or key. (#7)

## v3.1.2 (2026-12-31)

### Added
- Fuel price per charge for the combustion-car comparison. A background run gives every charge its fuel price from the cascade (station/area around the charge, region, country, world figure or estimate, else the fixed value) and stores it per charge. It forms the demand first and then asks every source once: the countries of all charges go to the weekly country check, the days and places in France, Spain and Italy go to the station-history files in one call per country; a point already read is remembered and never loaded again. Order: active car first, newest charges first, archived cars last; small batches, the database stays free. Stoppable and resumable (`GET /api/fuel/backfill`, `POST /api/fuel/backfill/start`, `POST /api/fuel/backfill/stop`). After the update the run waits for the confirmation and starts by itself after seven days without an answer. Its beat: every vehicle sync, every saved or moved charge (form, sync, import, wallbox), a change of the comparison car or fuel, and a slow loop of its own. Off with `EV_FUEL_BACKFILL=off`.
- Report: "a fuel car would have cost" is now kilometres of the basis window x litres per 100 km x the kWh-weighted fuel price of the charges in the same window. Charges without a price count with the fixed value and are named ("3 of 10 charges at the fixed value"); the price sources are in the tooltip. New summary fields `fuel_price_avg`, `fuel_levels` (station, area, region, country, world, estimate, fixed), `fuel_sources`, `fuel_charges_n`, `fuel_fixed_n`. Without any stored price the figure is unchanged.
- Fuel price run: a stop holds while the run is busy and across a restart of the app; no beat, sync or saved charge starts it again, only start lifts it. A start right after a stop goes on. Two triggers at the same moment make one run. A charge that fails no longer throws away the rest of its batch and is tried again six hours later.
- Fuel price run, what it may change: it writes the fuel price of a charge only, never the charge (cost, typed or confirmed amount, invoice, frozen tariff price; checked before every write). A stored figure stays when only new price data arrived; it gives way when the charge itself was edited, the comparison fuel or the currency changed, or a more exact level arrived (on a billed charge not even then; a price typed by hand always stays). Every replacement leaves a line with the old and the new value (`charge_fuel_ref_log`), a copy of the database (`backups/ev_tracker-pre-fuel-price-…`) is taken before the first run and nothing is recalculated without it. A second run over the same charges changes nothing.
- Estimated electricity or fuel prices in the live line and the report are marked with "≈"; a confirmed electricity price is used before an estimated one. The live line follows the dark theme.
- Dashboard, vehicle card: during a charge a line shows what the same energy as distance in the comparison car would have cost so far (today's fuel price at the charging place from the cascade, else region or country), with the saving against the electricity price of the last charge at that place; marked as an estimate, source in the tooltip (`GET /api/fuel/live`). For six hours after the end the stored charge takes over with the same price. All six languages.

### Fixed
- Year in review: the button of an empty year shows its label in all six languages instead of the key.

## v3.1.1 (2026-12-30)

### Fixed
- Top bar at 1400-1479 px: the car name in the picker gets a narrower maximum width (full name as tooltip), so a long name no longer pushes the bar past the window edge in French.

## v3.1.0 (2026-12-30)

### Added
- Start page for an installation without data: three steps, connect the car (pick the make), electricity price (the usual one of the country is suggested), first charge or import. Each can be skipped and made up for later; estimates marked with "≈" (cost per 100 km, one full charge, range, CO₂) are there from the first minute. It leaves once a charge or a drive exists; an installation that has data never sees it.
- Year in review (`/report/year`, a new tab of the report): distance, energy, cost, CO2, number of charges and average price of a calendar year, the cheapest and the most expensive charge, the most used places and the energy per month, as an image (drawn on the device, handed to the share sheet or downloaded) or as PDF through the print dialog. All sums come from the calculation of the report page (`report_range.build_report`), so review, report and dashboard show the same figures.
- Estimated prices: the cost carries ≈ and "of which estimated" as on the dashboard, an estimate is never the cheapest or the most expensive charge. Costs in another currency are named, not added.
- A running year says "As of" with the day; from 1 January the finished year comes first. The change against the year before covers the same days of both years and is left out when that year was not recorded from its start. Without an odometer reading the distance is "–", without a comparison.
- Maintenance says what comes next: a line on the dashboard when something is due within 30 days or 1000 km, or when the driving of the last 90 days reaches the kilometre limit within 30 days ("tyre change due in 600 km (about 2 weeks)"). No notification.

### Changed
- Charge list, driving log, prices, tariffs, discounts, report and maintenance say in one sentence what will be there and offer one button, instead of an empty table or a blank card.
- The tabs of "Charging & prices" fade at the edge on a phone and carry an arrow while there is more to the side.
- The car wizard opens where it is asked for, no longer by itself over the settings on the first visit.
- Estimated driving costs use your own price at home when you entered one, before the usual price of the country.
- The tabs of the report stay in one line on a phone.
- An entry without a next date or km is due after the usual interval of its type. A newer entry of the same kind replaces the older due date (summer and winter tyres count as one). With several cars every car is measured by its own odometer. The distance limit is 1000 km (was 1500).
- Due dates are written out ("due in 1 day", "due in 5 days", "due today") with the right singular in all six languages. On a phone they stand under the title in the list of what is due, and a number never parts from its unit.
- The estimated price of a charge at home uses your own price at home, the one that was valid on the day of the charge (start page, provider list, price per period or a contract with a price for home), instead of the usual price of the country. The reason says "your price at home", the charge stays marked with "≈". Solar charges, confirmed and typed prices stay as they are, a second home keeps its own price. While no home is set, an AC charge at an unknown place uses it as well ("place unknown, your price at home"); once a home is set, only charges there do. Existing estimates change only where they came from the price of the country; before the first change a copy of the database is made (`backups/ev_tracker-pre-home-price-…`) and the old and new figures are kept.

### Fixed
- Two browsers with different languages at the same moment no longer mix: a page that was being built could switch to the other language halfway.

## v3.0.338 (2026-12-29)

### Changed
- Tests of the origin check work out their example address from the address range. The app itself is unchanged.

## v3.0.337 (2026-12-29)

### Security
- Requests that change something are only taken from the app's own pages: one check in front of all routes (`services/origin_guard.py`) replaces the single checks of the XPENG assistant. It goes by what the browser says about the sender (`Sec-Fetch-Site`, `Origin`, `Referer`) and by a mark the app's pages add to what they send (`static/js/own_page.js`). Anything else gets `403` with a plain message in all six languages and a line in the log. Direct addresses with a port, Tailscale, the app on the home screen and the imports with their own token work as before.
- Reading requests (`GET`) have no effect any more. `tests/test_reads_have_no_effect.py` opens every one of them and checks it.

### Added
- `EV_ALLOWED_ORIGINS` and `EV_TRUSTED_PROXIES` for a reverse proxy that replaces the host name. `X-Forwarded-Host` counts only from this machine, a private network or the listed proxies.

### Changed
- For your own scripts: a request that changes something needs the header `X-EV-Request` (any value). The imports with a token and `/api/readonly/vehicle` do not.
- `GET /api/vehicle/status` returns the last stored readings (`stored: true`, with or without `force`); `POST` asks the car as `GET` did before.
- `POST` instead of `GET` where something is stored or looked up elsewhere: `/api/co2/<date>`, `/api/co2/range`, `/api/locations/reverse`, `/api/locations/operator`, `/logout`. `/api/vehicle/history` keeps the chosen range, `/api/vehicle/token/status` keeps the captured token, `/api/ice/suggest` fetches a missing catalogue and `/api/update/check` asks for a new version only with `POST`; `GET` reads.
- Missing addresses of stops are looked up when the driving log shows one, the comparison car is chosen when a car is saved.
- While waiting for a restart the settings page asks `/api/health` instead of checking for an update every few seconds.

## v3.0.336 (2026-12-29)

### Fixed
- Browser tests: the phone profile now has 2 device pixels per CSS pixel instead of 1. WebKit 26.0 for Linux crashes in phone mode with a factor of 1, on any page (a page of plain text as often as `/history`): 50 of 80 loads with 1, none of 160 with 2 or 3. `tests/test_phone_profile.py` keeps the factor in every test and tool. The app itself is unchanged.

## v3.0.335 (2026-12-29)

### Added
- A price for every charge (`services/price_estimate.py`). A charge nobody priced gets an estimate in a fixed order: solar price from the settings, price of the named place, last confirmed price at the same spot, household / business electricity at home / at work, the own tariff for the operator, last confirmed price at the same operator, the only roaming card, the price published for the station, the usual AC / DC price of the country, household electricity. Each carries a quality (sure, likely, rough) and one sentence saying what it rests on. Estimates are marked with ≈ in the charge list, dashboard, driving log, standing, report, PDF and month view ("of which estimated"), are left out of the charge sheet export and of cheapest / most expensive, never feed another estimate and never replace a typed, confirmed, tariff or invoice price. Charges with no kWh take the energy from the state of charge and the battery.
- Estimates are made at the first start after the update for all cars and all years, renewed after every relevant change and once a day, and can be switched off (which removes them) under Charging & prices → Places & operators. With `EV_PRICE_ESTIMATES=wait` in the environment an installation only shows there what would be filled in and writes nothing until "Fill in the prices" is pressed (`off`: no estimates).
- Built-in prices for 57 countries (`services/bundled/charge_prices.json.gz`, built by `tools/build_charge_prices.py`: household and small-business electricity by half-year, usual public AC / DC price) in the currency of the app, usable without internet; an average for every other country.
- Price dialog: tap an estimated price, enter the real one, name the place (home, work, favourite) and take it over for all other open charges there; the last confirmation can be undone. The page suggests a name for spots where the car charges often with no public charger nearby.
- Charges filled in from the tariff are shown as "filled in automatically" with one tap to confirm, instead of as an error to check. When several operators are in reach, the dialog lists them with distance and power.
- Tariff prices can be limited to hours of the day (start of the charge counts, may run over midnight).

### Changed
- Station lookup: a charger weaker than the power the car took is ruled out, among several operators the one known from a tariff or earlier charges wins when it is about as near, and a fast charger up to 150 m away is offered as a guess.
- Driving cost and estimated charge prices use one price table; the household prices in `services/typical_values.py` are gone. A result kept across pages is worked out again when station data, reference rates or the country of a place change.
- Charges without a price or without kWh show "–" in the list instead of 0.00.

### Fixed
- A tariff did not apply when the station register writes the operator with its legal form ("Brand AG & Co. KG"): names are now compared by `services/operator_match.py`.
- The price field of the edit window refused prices above 2 per kWh, which many currencies need.

## v3.0.334 (2026-12-29)

### Changed
- Driving log on a phone (up to 640 px): each trip is a card. Time and duration, the distance large on the right; the way as a line with start and destination in one line each (name before street before town, no postcode); below it consumption and cost, battery, recuperation and cost per 100 km. All figures on the right end on one edge. A tap opens the full addresses, "Edit trip" and "Split trip".
- The day in the driving log carries its weekday and stays in sight on a phone while its trips scroll past.
- Charge list on a phone in the same style: energy, cost and price on one edge, place in one line, a coloured edge instead of a filled row.
- Menu on a phone and tablet: overview, charging, trips and report are only in the bar at the bottom; the button at the top and "More" open the same short menu. With a sign-in it also holds "Sign out".

## v3.0.333 (2026-12-29)

### Fixed
- The app ends by itself when it is told to stop (SIGTERM, SIGINT), normally in under a second and at the latest after 8, with exit code 0. As PID 1 of its container it ignored the signal: every stop and every update waited for the full grace period, then the app was killed while it may have been writing. Now it refuses new requests, finishes running requests and open write transactions (up to 5 seconds), folds the write-ahead log into the database and exits; a hanging download no longer holds it up. Works with the image alone, without `init` in the compose file (`services/shutdown.py`).
- The sign-in helper container stops at once as well.

### Changed
- `docker-compose.yml`: `stop_grace_period: 15s` for the app, `init: true` for the updater.

## v3.0.332 (2026-12-29)

### Added
- Dashboard, section "Battery and range": the range at 100 % week by week over up to two years, with the outside temperature, the best and the weakest week and, once there is one, the comparison with the same season a year before. It is the range the car states divided by its state of charge; a car that states none gets it from battery size and consumption, marked ≈ (`services/full_range.py`).
- Same section: what the car uses while parked, per night and per place, in kWh and money, for the last 30 days. With a daily energy report of the maker it is that figure, else what the state of charge lost. A hint appears only for a night far out of line for this car (`services/standing.py`).

### Fixed
- Some cars report the state of charge after a drive some minutes before the odometer. The drop was booked as used while parked; now it belongs to the drive.

## v3.0.331 (2026-12-29)

### Fixed
- "Consumption and temperature" no longer disappears when its figures arrive before the page has finished loading.

## v3.0.330 (2026-12-29)

### Added
- Driving log: what every single trip used and cost (kWh, kWh/100 km, cost, cost per 100 km), also in the pop-ups of the map and in the CSV. A line over the trips of a day holds its total, and the trips, the time parked, drives missing in the log and the base fee add up to it to the cent; it is the same figure as in the report. The driving of a day is shared out by the consumption a source states for the trip, else by the drop of the state of charge, else by distance; ≈ marks what is estimated (`services/trip_cost.py`).

### Fixed
- Driving log of all cars together: the stop of one car and the next stop of another were taken for a trip, and a day with stops of one car hid the trips of the others. Every car now has its own log, merged by time.
- The pop-up of a stop on the map says "now" in the page language.

## v3.0.329 (2026-12-29)

### Changed
- Dashboard in a new order: state of charge and range large at the top, with whether the car charges, drives or stands and how old the reading is; below it this month (cost of driving, consumption, distance, paid); everything else in sections that fold. What you open or close is remembered on the device, `/?open=all` shows everything once, `/#records` opens one section.
- Dashboard, report, energy per day and driving log use the same tile, figures of one row stand on one line, charts and tables of one row end together, up to 2000 px.
- Report: costs, consumption, charging and trips are four tabs instead of sixteen charts one below the other. Tab and period are in the address (`/report?tab=charge&range=year`), so a link or a reload shows the same thing. The PDF still contains everything.
- Menu: dashboard, charging, trips, report, prices, maintenance; OBD, logs and settings stand on the right, on a phone at the end under "More". The bar is side by side from 1200 px (was 1400); below, the tab bar at the bottom is shown.
- Maintenance and raw data on a phone: one block per entry instead of a sideways scroll. The odometer in the maintenance list follows the page language.
- Running text in settings and on the energy page is about 80 characters wide.

### Fixed
- The cheapest charge in the report says "free" instead of 0.0000 per kWh.
- A charge at a place that has the operator's name shows the name once, not twice.
- The car keeps its name on the dashboard; the first live reading replaced it with the model.
- The footer keeps the page margin on a phone.
- Warnings in the log are readable on a light background (contrast 4.5:1).

## v3.0.328 (2026-12-29)

### Fixed
- "Km by recuperation" is one figure: the card with the periods and the PDF divided by the consumption with recuperation, the tile by the one without. Its start date and the note about an expired sign-in follow the page language.

### Changed
- Consumption and temperature: the dashboard card shows kWh/100 km per month (the report's figure) against the mean temperature of the days driven, and names the coldest and the warmest month. It used to show the kWh charged, which mostly followed the kilometres. Without two months to compare the card is left out.
- Demo data (`tools/seed_demo.py`): the last weeks are a driving log that holds together, home, work and a few invented places with matching times, kilometres and charge levels; nothing lies in the future. New screenshots of the driving log and the charge history; `tools/readme_screenshots.py --only` renews single views.

## v3.0.327 (2026-12-29)

### Changed
- Dashboard, driving log, report and history open in well under a second of computing time, however long the history. The driving log and the books of the battery used to be worked out from all rows on every page; now the result is kept until a row changes (`services/kept.py`) and is renewed right after a sync. Every write counts, whether through the models or plain SQL; when in doubt it is worked out again.
- Doors and tyres are named in the page language (FL, FR, RL, RR in English) instead of the German short forms, and the button that fetches the last known state says "Refresh".

## v3.0.326 (2026-12-29)

### Fixed
- Cost per 100 km reads the same on the dashboard and in the report over all time. Both form it over everything ever charged, and never over more kilometres than the odometer shows; a year that covers all tracked kilometres uses the same consumption as the dashboard.
- Report: when a car's own trip feed covers only part of the period, the remaining days come from the driving log. One trip in the feed used to hide every other day.
- The average price per kWh leaves out charges without a known price (dashboard, months, AC/DC/PV table, report, PDF). A kind of charging nobody ever priced shows a dash, not 0.00.
- Charges in another currency are in no monthly, yearly, AC/DC/PV or report sum any more; the dashboard total already kept them apart.
- Range calculator: the season is no longer counted twice. The consumption comes from the last 30 days out of the battery, and only the difference between their weather and today's corrects it.
- A day of a few kilometres no longer reads 60 kWh/100 km: under 20 km the figure is that of the road alone and says so; the energy of the whole day stays as it is.
- Recuperation of a period in the report never exceeds the car's total on the dashboard. The old fixed rate of 0.086 kWh/km that earlier versions stored by themselves counts as the default it is, so an unknown car gets a rate that fits its own consumption.
- Calendar week 1 carries the year it belongs to.

### Changed
- Odometer, registration day and last update on the dashboard follow the page language; a free charge says "free" instead of 0.000; one cycle is "1 cycle".
- `tests/test_no_private_names.py` runs under pytest as well and knows the class names of the stylesheet.

## v3.0.325 (2026-12-29)

### Changed
- Driving log and charge list on a phone: every entry is one block with date, places, distance, cost, kWh and price in sight. Before, the columns with cost and price were cut off behind a sideways scroll.
- Dates and numbers follow the chosen language in all lists: 28.12.2026 (de), 28 Dec 2026 (en), 28/12/2026 (fr, es, it), 28-12-2026 (nl), with decimal comma or point to match. New template helpers `day`, `when` and `pct` in `services/units.py`.
- A charge without a known price shows a dash instead of 0.00.
- Charge list: type and year apply at once, without a filter button. Estimated values in the driving log carry the same ≈ as everywhere else instead of an asterisk.
- Tables in cards line up with the card's text edge; the car badge uses white text wherever it is readable; four report charts said "bucket" in German, English, French and Dutch, now they name the period.

### Fixed
- Trips fetched before the car was set up get their car on the next start. One trip that existed twice (once without, once with the car) used to block the assignment of all others on every start, so weeks of driving were missing from the car's log and report. Duplicates are merged, the removed copy is kept in `data_heal_log`.
- Opening the report no longer writes to the database (fuel of the comparison car), so a busy database cannot make the page fail.

### Security
- After signing in, the page to return to can only be a page of this app; a crafted link with a backslash led to another site before.
- Eight wrong passwords from one address within a minute pause the sign-in for that address until the minute is over (message in all six languages). A wrong user name takes as long to refuse as a wrong password.

## v3.0.324 (2026-12-28)

### Fixed
- Report: cost, consumption, fuel saving and CO2 of a period are formed from the energy **used**, not from the energy charged. A day of driving without a charge read "0.0 kWh/100 km", cost nothing but the base fee and "saved" the whole fuel bill.
- The weekday pattern, the trip lengths and the kilometres per period use the driving log and the odometer when the car has no trip feed of its own (the trip count already did).
- Dates in the report, the dashboard tiles and the PDF follow the page language (28.12.2026, 28 Dec 2026, 28/12/2026, 28-12-2026); labels and weekdays exist in all six languages. The longest trip no longer prints "– min".
- Cost per 100 km no longer counts charges without a price as free, and a single odometer reading long before the rest no longer turns into kilometres driven.
- The fuel comparison line says "L/100 mi" when the app is set to miles.
- The petrol price of the fuel comparison was 1.65 in every currency; without an own price it now is what a litre usually costs in the currency of the app.
- A new installation no longer gives its first car a 64 kWh battery nobody entered; the size follows the model until one is typed. Where that default is still stored and the model says otherwise, the model counts.
- Report charts: titles say "per period" instead of "per bucket", series without data are left out, whole numbers of trips on the axis, an odd last card takes the full row.

### Added
- `services/drive_cost.py`: the books of the battery. Energy used per day from the best source (daily report of the maker, else state of charge x usable capacity plus what was charged, else kilometres x the car's own average at a similar temperature), a mixed price of the energy in the battery (losses included, solar at its configured value) and the check that paid and used differ only by what is in the battery. Nothing is stored: all past data is recalculated by itself, and a maker's report replaces the estimate of its day.
- Report: "Used", "Driving cost" (electricity used + base fee), a card that sets the driving cost against what was paid, and a stacked cost chart (driving, standing, base fee). Dashboard month tile, yearly table, PDF and `/api/stats` (`drive`) carry the same figures.
- `services/typical_values.py`: figures without any input. Household electricity price of 58 countries (Eurostat 2026 where available) with a fast-charging factor, grid CO2, battery size and consumption by model or class, all built in and usable offline. Such figures are marked with ≈ and say why.
- Dashboard of a car without a logged charge: driving cost, energy used, CO2 and its saving (estimated, marked ≈) instead of a row of zeros and empty charts.
- When the battery size entered does not fit the car, the difference between consumption and state of charge is booked as its own line instead of letting the value in the battery run below zero.
- `tools/seed_demo.py` carries one state of charge through the days, so the demo figures add up like those of a real car.
- A charge whose price is only an estimate (`cost_estimated`) counts with its price but is kept apart from what was paid.

## v3.0.323 (2026-12-28)

### Security
- `security-exceptions.json`: CVE-2026-137940 (Pillow 13.0.0, crash in `ImageMath` integer division/modulo) is accepted until 2027-01-31. No fixed release exists, and neither the app nor any of the packages in the image uses `ImageMath`. The image audit checks both facts on every release: the exception stops counting as soon as something uses `ImageMath` or a fixed Pillow is out.

## v3.0.322 (2026-12-28)

- What's new: faster pages

## v3.0.321 (2026-12-28)

### Changed
- Dashboard, driving log and settings answer three to six times faster on installations with a long history: a setting is read once per page instead of once per charge (about 2,200 database reads per dashboard became about 100), the driving log looks up drives, stops and charges through sorted lists instead of comparing every one with every other, and the raw vendor payload of the vehicle readings is no longer loaded where only two numbers are needed. The figures are unchanged, field by field.

## v3.0.320 (2026-12-28)

### Fixed
- Dashboard position map recalculates its size after layout and on resize, so tiles never spill past the card frame on the phone.

## v3.0.319 (2026-12-28)

### Added
- Import test bench (`tests/test_import_pruefstand.py`, sample files in `tests/daten/import/`): one table of every import path (own backup, legacy CSV, charge sheet, invoice, Data Act, app import, Mate) against its failure cases: wrong columns, decimal comma/point, zone-offset dates, duplicates, empty/binary files, all-or-nothing on apply, rejected backups leaving the live database untouched, and the error messages present in all six languages. Two known gaps (hard-coded German texts in the backup import and CSV row errors) are pinned as non-strict xfail findings.

## v3.0.318 (2026-12-27)

### Fixed
- Safari walk-through (390 / 1440 / 2000 px): vehicle picker entries are 44 px tap targets on the phone, the unit list in settings no longer runs past ~90 characters per line, and a failed fuel-car catalogue check with no network shows a plain sentence instead of the raw error text (six languages).

## v3.0.317 (2026-12-27)

### Added
- Station-level fuel price sources for the combustion-car comparison (not shown in the report yet): France (prix-carburants.gouv.fr, Licence Ouverte 2.0, yearly files since 2007 and daily files), Spain (MITECO, per province and day) and Italy (MIMIT Osservaprezzi, IODL 2.0, quarterly archive since 2015). Only countries and days the user charged in are loaded; each file is condensed while it is read into the median of the stations within 5 km of the charge (15 km as a fallback) and the median per département / province and day, then deleted. The position of a charge stays on the device (bulk files, no request carries a position). About 2.2 KB per charge day in the database.
- Germany: live price from Tankerkönig (CC BY 4.0), only with the user's own key and the switch turned on (both off by default): one request per new charge, 1-10 minutes after it was saved at random, never faster than one per minute, position rounded to 0.05 degree, radius 10 km, fuel of the comparison car, no history. The key is never logged. Each source carries its attribution and link.

## v3.0.316 (2026-12-26)

### Added
- Test `tests/test_kennzahlen.py`: consumption per 100 km, cost per 100 km, charging loss and CO2 pinned against hand-worked fixed series (gapless odometer, gap, backward reading, partial charge, foreign charge without price, other currency, missing or too short distance). No code change: every case already behaved correctly.

## v3.0.315 (2026-12-26)

### Added
- Test `tests/test_zeitzuordnung.py`: charges over midnight, month end, year end, leap day and the two clock-change nights are counted exactly once, in the month/year of their start (monthly, yearly and total sums against a hand calculation); UTC timestamps are converted to the server zone (zone set by the test, not by the machine). Finding, unchanged: the charge window uses the wall clock, so a duration derived from it is one hour off on the two clock-change nights; kWh and cost come from the meter and are not affected.

## v3.0.314 (2026-12-26)

### Added
- Test `tests/test_sicherung_rund.py`: a backup made through the app's own path (SQLite online backup, never a file copy) is restored into a fresh instance and compared table by table (all tables filled, count and content); a backup from before the newest tables and columns is restored, the current version boots on it and its migrations lose no row.

## v3.0.313 (2026-12-26)

### Fixed
- Driving log, official Skoda API: "Unknown location" stops are gone. A poll while the car drives (state `IN_MOTION`, no position) no longer files a placeholder stop in the middle of the drive; the stop ends there and the first parked poll opens the real one. The parked position of this API is also no longer taken for a cache echo when the car drives back to a place it just left (the evening at home stayed unknown). The boot/after-sync self-heal now removes such mid-drive placeholders and names stays whose parked polls carry the position.

## v3.0.312 (2026-12-26)

- Data-path map: the summary figures now read `vehicle_syncs` through `vehicle_figures._readings`; `last_data_at` and `_tables` are listed as `vehicle_trips` touchers (docs/data_paths.json, docs/data-paths.md).

## v3.0.311 (2026-12-25)

### Added
- Groundwork for real fuel prices in the combustion-car comparison (not shown in the report yet). Three new tables: `fuel_prices` (a cache of published prices per source, country, region or source code, station, grade and period, with level station/area/region/country/world/estimate), `fx_rates` (ECB euro reference rates) and `charge_fuel_ref` (the price a charge is compared with, its stage, level, source, period, distance and an inputs hash). Before the tables are added to an existing install, one consistent copy of the database is taken with SQLite's online backup API.
- `services/fuel_price/core.py`: `resolve(charge, vehicle)` picks the best value from the local cache: stations/area around the charge on the charge day, then region (day/week), country (week), world figure or estimate (month), then the fixed price of the user. Daily data is the mean of the charge day; weekly/monthly data is the period containing the day, else the last one published before it, at most 21 days old. A value from after the charge day is only used for the world/estimate stage and is flagged. Prices in another currency are converted with the ECB rate of the day (fallback: last rate at most 7 days old); gallons become litres. `resolve` never uses the network. A `FuelSource` adapter interface (name, licence, attribution, link, key needed, levels, countries, history start, `fetch`, `region_keys`) is ready for the sources.
- ECB exchange rates are fetched once a day (history only back to the first charge); switch off with `EV_FX_RATES=off`. Source: European Central Bank.

## v3.0.310 (2026-12-25)

### Added
- Fuel price source adapters (`services/fuel_price/sources/`): EU Weekly Oil Bulletin (CC BY 4.0), UK DESNZ (OGL v3.0), US EIA bulk file (public domain; nation, oil districts, 9 states, 10 cities), Statistics Canada 18-10-0001-01, New Zealand MBIE, Japan ANRE (47 prefectures), Malaysia data.gov.my (market or subsidised price) and the World Bank Global Fuel Prices Database (ODbL) as stage 4, then a Brent-ratio estimate that is always marked as an estimate. Pure fetchers and parsers returning rows in one format; every adapter carries its licence and attribution.
- Weekly check with a random offset, only for the countries charged in plus the home country, checked before the swap (rows, plausible 0.3-4 EUR per litre, not suddenly smaller); a failed fetch keeps the old data. Switch `fuel_prices_auto` in Settings or `EV_FUEL_PRICES=off`. Excluded sources and the known limits are in `docs/fuel-prices.md`.

## v3.0.309 (2026-12-25)

### Fixed
- Report "saved vs. a combustion car": the money comparison no longer uses a fixed 7 L × 1.65 per litre. It uses the comparison car of the vehicle: litres per 100 km from its WLTP CO2 and fuel (petrol 23.8, diesel 26.5, LPG, CNG; hybrids as their base fuel; an own value in L/100 km wins) times the fuel price (setting `fuel_price_fallback`, default 1.65). The sub-line names the assumption. A former custom `ice_cost_per_100km` stays in force until a price is set.

## v3.0.308 (2026-12-25)

### Added
- Base fee shown the same way everywhere: dashboard tile line "of which base fee" (links to the monthly view), average price per kWh also without the base fee, monthly cost chart with the fee as its own stacked part, and report/PDF line "charging cost + base fee = total". All from the one source `operator_fees.by_month`.

# Changelog

## v3.0.307 (2026-12-24)

### Added
- Country and region of a charge are worked out on the device (`services/geo_region.py`, `region_of(charge)` -> country, region, how): first from a Nominatim answer already in the geocode cache (no new request), then by point-in-polygon against a local border file, then - for a charge without a coordinate - from the home settings. No coordinate is sent to anyone.
- The border file is Natural Earth Admin-1 (public domain), simplified to about 1 km, fetched by the app itself into the data folder like the fuel-car table (checked before the swap, the old file stays on a failed check, never part of the image); countries-only fallback from Natural Earth Admin-0 110m. Switch in the environment with `EV_GEO_BORDERS=off`.
- Settings: "Home country and region" (suggested from the browser language and the currency, only stored when saved) in all six languages. It answers for charges at home or at work and for any charge without a coordinate.
- `country_of_point(lat, lon)` is the one place for "country from a coordinate", for the charging-station files per country as well.

## v3.0.306 (2026-12-24)

### Added
- Automatically detected charges now go through the operator chain: operator, matching tariff and price are filled in; an unsure operator is marked "guessed" for review. The source and confidence of the operator are stored; confirming a charge marks its operator as confirmed, and it feeds the detection of the next charge at that spot.
- Once, open auto charges without a price that never ran through the chain get operator, tariff and price (confirmed or priced charges are never touched).

## v3.0.305 (2026-12-24)

### Fixed
- Charge, Driving Log and history on wide screens: the list no longer sits in its own scroll box (which cut off the last row and added a second scrollbar); the page scrolls and the table head stays in view below the top bar.

## v3.0.304 (2026-12-24)

### Fixed
- An archived car has no due services: the maintenance page, the service banner from the vendor data and the "due" counters show nothing for it, while its maintenance history stays visible.
- OBD page on a phone: the per-cell voltage strip of a large pack (about 100 cells and more) was wider than the screen and made the page scroll sideways; the bars now shrink with the cell count and the header line wraps.
- Recuperation: the "by period" card, the dashboard tile and the report use one total (energy on the kilometres before the vendor counter started plus the counter itself, or tracked km x rate without a counter); a period (year, 30 days, ...) can no longer exceed it ("year 934 kWh, total 722 kWh" before).
- The start-up data-repair log line carries the running version instead of a fixed label.

### Changed
- Driving log: the list shows 40 trips first with a "show more" button (steps of 40, up to 200); a phone page of 200 trips was about 13 000 px tall.

## v3.0.303 (2026-12-24)

### Added
- Charge forms (new charge, edit page, edit window): the operator of the station and "Your tariff" sit together, followed by one line with everything that decides the price, e.g. "Operator · place · 0,37 €/kWh (your tariff, valid since 16.12.2026) · detected at the position". A suggestion that is only a guess shows a "guess" badge with "Correct" / "Other operator". The price field is locked while it comes from the tariff; "Only this charge differs" opens it and stores the price as set by hand (`price_source` = manual). The price column of the history shows a symbol for tariff, invoice or hand. All six languages.

### Changed
- The old provider list in the charge forms is only the fallback when no tariff exists; with a tariff the list is the tariffs' networks (plus Home and Work). `/api/operator-price` also names the tariff.

## v3.0.302 (2026-12-24)

### Fixed
- Dialogs and sheets on a phone (edit charge, edit trip, split trip, maintenance, new discount, new charge, car wizard, confirmations): all share one look and width (inset, rounded; the long edit forms no longer run edge to edge), inputs, selects and buttons reach 44 px, the button row wraps with an even gap instead of squeezing, long words wrap inside the sheet, and header and footer lines follow the theme in dark mode.

## v3.0.301 (2026-12-24)

### Fixed
- Demo data: the demo vehicle carries no connector brand or credentials and has auto-sync off, so the demo no longer shows "Unknown vehicle brand" errors.

## v3.0.300 (2026-12-24)

### Added
- New page "Charging & prices" (`/pricing`, main menu) with five tabs. **Month**: charging cost + base fee = sum, the effective price per kWh including the base fee, a table per tariff, a month picker, and "is the base fee worth it" (fee ÷ (roaming price − own price), only when both prices exist). **Tariffs**: one card per tariff with its price history (valid / where / price), the running base fee, "New price from …" (ends the running price of the same kind the day before; charges that already carry a price keep it), edit, archive and "+ tariff". **Places & operators**: where charges happened and which operator they were assigned to (sure or guess), plus the charging-network list. **Discounts** and **Invoices** embed the former discounts page and the invoice import. Base fees that were carried over and still need a check are confirmed in the Tariffs tab. All six languages.

### Changed
- Settings: the sections "Charging network providers", "Price per kWh by period", "Base fees" and the invoice import are now one line each with a link to the new page; their forms post to the same handlers as before. `/discounts` redirects to `/pricing?tab=discounts`.
- Top bar: entries never wrap; the menu opens as a list below 1400 px (it was 992 px) so the longer entry fits on one line.

## v3.0.299 (2026-12-24)

### Added
- Charging-station data as stage 2 of the operator detection (`services/station_data/`): one adapter per source with name, licence, attribution, URL and whether a key is needed. OpenStreetMap (ODbL) worldwide through Overpass, always for a whole 0.25° tile (about 25 km, key with two decimals), never the charge's position; tiles are kept 90 days in the new table `station_cache`. National registers as local country files: Germany (Bundesnetzagentur, CC BY 4.0) and France (IRVE consolidation on data.gouv.fr, Licence Ouverte 2.0), downloaded at most once a month and only after a charge lies in that country, then searched locally. Netherlands, Great Britain, United States and Norway are described but stay off (licence or format not verified, the registry closed, or a key needed); OpenStreetMap covers them. The nearest station with an operator within 50 m names the operator (sure when every station in reach agrees, otherwise a guess) and, by its power, AC or DC (50 kW or a DC plug = DC). Fetching runs in one background worker; a lookup never writes to the database and without network the chain falls back to stage 1.
- Settings: switch "Load charging-station data" (default on; off = only own earlier charges, home and work) with the licence notices of the sources in use (all six languages). The notices are a partial (`_station_sources.html`) for the "Places & operators" view as well. THIRD-PARTY-NOTICES.md names the data sources and their licences.

### Changed
- Open Charge Map no longer receives the exact position: it is asked for the whole tile (bounding box) like the other sources and only when an API key is set. The charge form's GPS suggestion uses the whole operator chain (own charges first, then station data). A guessed operator no longer wins over a later source that is sure.

### Fixed
- Settings on a phone: opening a section by link (e.g. `/settings#sec-entsoe`) now scrolls the tab strip so the active tab is fully in view; the strip is placed from the rendered boxes and without a half-finished smooth scroll.
- The new settings hints name no fixed distance unit, so a page in miles never says "km".

## v3.0.298 (2026-12-24)

### Fixed
- A fast charge seen only through SoC jumps stayed DC only until a late reading arrived: after a silence of two hours the next reading came from home, the window stretched to cover the silence and the drive, the average power dropped from about 100 kW to 19 kW, the stop with the longest overlap became "home", and healing turned the charge into AC at home with home-charger losses. Now the fastest step between two readings at the same odometer counts (`dc_peak`), the charging stop is the one the car stood at while the SoC rose (`charging_stop(..., during=)`), and a top SoC first seen after the car left ends the charge at the departure from the charger.
- A spot where earlier confirmed charges were mostly DC (also corrected by hand) makes a charge there DC (`dc_place`); home and work keep their AC rule. A confirmed charge is never touched.
- Charge notifications: one message per auto-detected charge, sent once the charge is over (not charging, SoC no longer rising and 30 minutes after its end, or the car drove on), with its final figures. Before, the message went out at the first SoC step ("29 → 45 %") while the charge went on, and every piece of a split charge sent its own.
- The grid-intensity lookup has a 30-second time limit and no longer runs while a charge row is being changed. One lookup that hung without a limit held the database write lock: no reading was stored for two hours, the restarted sync thread failed on "database is locked" and the vehicle was reported unreachable.
- New review reasons `dc_peak` and `dc_place` in all six languages.

## v3.0.297 (2026-12-24)

### Added
- New page "Charging & prices" (`/pricing`, main menu) with five tabs. **Month**: charging cost + base fee = sum, the effective price per kWh including the base fee, a table per tariff, a month picker, and "is the base fee worth it" (fee ÷ (roaming price − own price), only when both prices exist). **Tariffs**: one card per tariff with its price history (valid / where / price), the running base fee, "New price from …" (ends the running price of the same kind the day before; charges that already carry a price keep it), edit, archive and "+ tariff". **Places & operators**: where charges happened and which operator they were assigned to (sure or guess), plus the charging-network list. **Discounts** and **Invoices** embed the former discounts page and the invoice import. Base fees that were carried over and still need a check are confirmed in the Tariffs tab. All six languages.

### Changed
- Settings: the sections "Charging network providers", "Price per kWh by period", "Base fees" and the invoice import are now one line each with a link to the new page; their forms post to the same handlers as before. `/discounts` redirects to `/pricing?tab=discounts`.
- Top bar: entries never wrap; the menu opens as a list below 1400 px (it was 992 px) so the longer entry fits on one line.

## v3.0.296 (2026-12-23)

### Fixed
- Phone (390 px): the three switches on the Logs page (auto refresh, auto scroll, show requests) are full 44 px tap targets; the label belongs to the target.

## v3.0.295 (2026-12-23)

### Fixed
- Phone (390 px): charge history, trip list and maintenance rows are at least 44 px high and the row checkboxes have a 44 px tap area; the trips and vehicle maps keep a fixed aspect ratio and clip their tile pane inside the card frame; map markers and attribution links get 44 px hit boxes.

## v3.0.294 (2026-12-23)

### Fixed
- Version history data: 3.0.287 (dated the day before) had been folded into the 3.0.291 entry, which broke the check that an entry covers one day; it has its own entry again, in all six languages.

## v3.0.293 (2026-12-23)

### Added
- Operator detection as a chain of sources (`services/operator_detect.py`, `detect(lat, lon, country, kind)` → operator, source, distance, confidence, power). Stage 1: a wallbox measurement or a stop labelled home → private home charger, a stop labelled work → work (AC only, always sure); earlier confirmed charges within 50 m → sure when they all name the same operator, otherwise a guess (AC places keep the 150 m memory, as a guess beyond 50 m). Guessed operators carry the review reason `operator_guess` (all six languages). `charge_place` uses the chain and the tariff calculator.

## v3.0.292 (2026-12-23)

### Changed
- Price calculator: a tariff can name further providers as its own network (`tariffs.network`, one name per line, comma separated or a JSON list); their stations get the tariff's own price instead of roaming.
- The blocking fee is now worked out from the charging stop: the minutes the car still stood there after charging ended (start and end minute and a departure are needed); without a departure no blocking fee is added.
- The review reasons "price open, start or end minute missing" and "price open, energy not known yet" now have their texts in all six languages.

## v3.0.291 (2026-12-23)

### Changed
- Every tab uses the full width like the dashboard. One page shell holds every page; width and side margins live in two CSS variables. The energy report, the data-export import, the XPENG assistant, the settings, the OBD page, the charge edit form and the e-mail code form no longer sit in their own narrower, centred box, so left and right edges line up on every tab at every window size (measured at 1440, 2000 and 390 px); on ultra-wide screens (≥ 2200 px) every tab shares the same centred 2000-px column. The edit form uses two columns on wide screens. A test lists every page template and checks the edges in a browser, so a new tab cannot drift again.
- A more modern look, from one set of design tokens: 8-px spacing, cards with 12-px corners, a hairline border and a crisp 1 px shadow, transparent card headers, one page-title style, the system font (nothing loaded from the network). Key figures keep their colour in a small dot next to the label instead of a thick coloured frame. Tables have a quiet header (also where the header used to be black), faint zebra rows and tabular figures; charge-type rows are lighter with a coloured marker on the left; on wide screens the long charge and trip lists keep their header in view. Charts share one look (font, muted axes, hairline grid, rounded tooltip). Dark mode follows the same tokens.
- Arrangement: the dashboard opens with four tiles — last charge, charged this month, cost this month and the average price per kWh, each next to the month before; the charge pages show the same strip; the maintenance page opens with entries, total cost and what is due (the duplicate count in the list header is gone); the dashboard's key figures now come before the range and highlights cards.
- Phones and tablets get a tab bar at the bottom (overview, charges, trips, report, more); "More" opens the full menu. All six languages.
- A text line in the energy report's key figures no longer runs past its tile on a phone.
- Running text keeps a readable line length on wide screens; page-head buttons move under the title on a phone instead of squeezing it; cards side by side end on the same line; the "show more" link of the raw vehicle data is a full-size tap target; the certificate buttons on the OBD page wrap instead of breaking their labels.
- README screenshots renewed; `tools/readme_screenshots.py` takes them again from the demo data set.

### Fixed
- Battery reading page: the short read result keeps its natural height next to the tall connect card, and the certificate preview has a bounded height. Where the browser cannot show the PDF inline, the empty sheet gives way to the hint and an export button inside the card.
- Cards and bars use crisp 1 px shadows instead of blurred ones; the soft shadows made phone browsers repaint the chart cards noticeably slower.

## v3.0.290 (2026-12-23)

### Added
- Version history: the version number (footer, top bar, Settings → About, setup page) is a button that opens a dialog (a sheet from the bottom on a phone) with what changed in every version, newest first, the installed one marked. Esc, the close button, a tap outside and a swipe down close it. Every version since the first release is written up for users in all six languages (`static/whatsnew/`, one entry per version or per run of small versions of the same day, older entries behind "show older versions").
- From now on every change that users can see brings its own sentence: one file `static/whatsnew/unreleased/<shortname>.json` (date + 1-4 sentences in every language). `tools/whats_new_check.py` checks the data (tests/test_whats_new.py) and `--branch` asks for a fragment when a branch changes anything visible; the merge collects the fragments under the new version (`werkstatt-merge.json`), a version without any gets one "behind the scenes" sentence. See `docs/whats-new.md`.

## v3.0.289 (2026-12-23)

### Changed
- Loss figures marked "≈" (a charge up to 100 % on an LFP battery, where the last stretch is cell balancing) and "?" (fast charge without meter reading) are now explained in plain sight: a short legend under the charge list shows whenever such values are on the page, and tapping a "≈"/"?" value (or the summary line on a phone) jumps to it. Before, the reason lived only in a hover tooltip, invisible on a phone. Texts in all six languages.
- Average loss no longer counts the estimated values: the dashboard AC/DC table, the monthly statistics and the report average use measured charges only and say how many were left out ("n measured, e estimated (not counted)").

## v3.0.288 (2026-12-23)

### Fixed
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.
- Width review (390–2560 px): running text in Settings, Maintenance/OBD and Discounts is capped at ~68 characters per line on wide screens; headings, buttons and KPI sub-lines no longer leave a single word or unit alone on the last line; KPI numbers keep their unit on one line; the log level filter no longer cuts off "INFO+" on phones.

## v3.0.287 (2026-12-22)

### Changed
- One price calculator for tariffs (`services/tariff_pricing.py`, `price_charge`): it picks the rule of the charging day (a price for this spot, then for this provider, then home/work, then the tariff's own network when the station belongs to the issuer or to a provider named in the tariff, else roaming; an exact AC/DC price before one for both; an undated price from the old provider list only when no dated price applies) and adds kWh × price per kWh, minutes × price per minute, the session fee and the blocking fee (minutes still plugged in after charging beyond the free minutes, at most the cap). It returns the total, the parts, the rule and the currency. A price per minute without a known start and end minute leaves the price open with the review reason `duration_unknown`; a price typed by hand or taken from an invoice is never touched.
- Open charges are priced through it, and so is the place and price of an auto-detected charge (its own stop): session and time fees go into the start fee, the blocking fee into the blocking fee, the parts into the price snapshot.
- Charges remember the currency of their cost (`charges.currency`, the tariff's currency; empty = the app's currency). Nothing is converted: the dashboard total counts only the app's currency, and costs in another currency are named under it ("+ 14.44 USD in another currency (not converted)"). One new text in six languages.

## v3.0.286 (2026-12-22)

### Changed
- Safari/phone speed: charts are drawn only when their card is near the screen (`evLazyChart` in `chart-setup.js`). The report page built all 16 charts at load and again at every range switch although on a phone none is in view at first; the dashboard did the same for its charts. Less work in the one main thread at load and per range tap, so taps are answered sooner. Charts that scroll into view are drawn before they are visible; without `IntersectionObserver` they are drawn at once as before.
- Trip map: marker popup texts are built when a marker is opened instead of for every stop at page load.

## v3.0.285 (2026-12-22)

### Changed
- Tariffs get their own tables: `tariffs` (a charging card or contract: name, issuing provider, currency from the app setting, tax note, archived), `tariff_prices` (scope own/roaming/operator/place/home/work, AC/DC/any, per kWh, per minute, per session, blocking fee per minute after N minutes with a cap, valid from/to, note) and `tariff_fees` (amount per month or per year, valid from/to, note, review flag). Charges get `tariff_id`, `tariff_price_id`, `price_snapshot_json` (the rule as it was applied, so an old charge keeps its price when a tariff changes later), `operator_source` and `operator_confidence` (all empty until set).
- One-time carry-over on start: per provider one tariff from the flat provider price list, the price periods and the base fee periods. A flat price without a date is taken over as an undated price only when the provider has no price period. A copy of the database is taken first through SQLite's backup API (`backups/ev_tracker-pre-tariff-tables-*.db`); a marker makes it run once; the old settings keys are left untouched as the way back. Charges priced from a tariff get their tariff and a snapshot of the rule.
- Price periods and base fees are read and written from these tables only (one source). All figures stay the same: base fees per year, month, car and provider, the tariff price of every charge and the review list were compared old against new on copies of five real installs, without a difference. Saving the provider list in Settings mirrors its flat prices into the tables. When a person or an invoice changes a charge's price, the rule reference and snapshot are dropped. No new texts.

## v3.0.284 (2026-12-22)

### Fixed
- Report tab links reach AA contrast (4.5:1) in light mode again (darker blue); fixes `test_text_contrast_aa_light_and_dark`.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.283 (2026-12-21)

### Fixed
- All maps (trip log, trip edit, charge location, dashboard position, home/work location in Settings) showed "Access blocked – app is not following the tile usage policy" instead of the map. The public tile servers refuse requests without a referer, and the app deliberately sends `Referrer-Policy: same-origin`. Tiles now come through a small proxy in the app (`/tiles/{z}/{x}/{y}.png`, behind the web login): the server fetches them from the tile server with an identifying user agent (app name, version, project page) and keeps them in a disk cache (7–30 days following the server's cache headers, 200 MB cap, least recently used removed first, stale copy served if a refresh fails). After a refusal (403, 429, 5xx, timeout) the proxy pauses upstream requests for 1 minute, doubling up to 15 minutes, and shows a "Map tile unavailable" tile meanwhile. Only integer z/x/y inside the tile grid are accepted and the upstream host is fixed. The OpenStreetMap credit stays on every map. The privacy table in the README is updated (the browser no longer contacts the tile servers). No new texts.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.282 (2026-12-21)

### Fixed
- A charge at home or at work is no longer turned into "DC" because the polls that saw it were close together. The self-heal counted the power over the charging run alone (51 minutes for 47 % of the pack = 32 kW) instead of over the time since the last poll before it, like the detector does, and re-typed a correct AC charge as DC. A DC charge is never offered a wallbox reading, so the measurement was never asked for and the entry stayed "wallbox missing". Now the self-heal uses the same bracket as the detector, and at home / work the power of a poll window is only a hint (`power_unsure`); the power the car itself reports remains the proof of DC. Charges already mis-typed are corrected by the next self-heal pass, after which the open wallbox reading is asked for again and applied. No new texts.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.281 (2026-12-20)

### Fixed
- An archived vehicle is a single, central state ("archived since <date>, last data from <date>"): picking it no longer asks the manufacturer account on every dashboard load (that produced "no vehicle found in the account" and could have written a new reading into the old car's history), shows no sync chip, no cached/live buttons, no 12 V or "position and trip log stalled" banner and no sync button in the trip log. The dashboard shows a calm card with the car's last stored state of charge, range and odometer; the map says from when the last position is; "the last 30 days" of an archived car are the last 30 days it had data. Manual vendor calls (trip log sync, server trip backfill, the fleet sync button) are refused for an archived car. All six languages.
- Log page: log lines now carry the vehicle they are about. With one car picked the page leaves out lines about other cars; with an archived car it says "No live data – vehicle archived" and lists the car's last stored live readings (and its own log lines, if any), with a link to the full app log.
- Data of one car only, also when an archived car is picked: consumption vs. temperature chart (was every car's charges), operator/odometer hint and battery size on the charge form and history, OBD page (followed the first active car), daily energy report (showed the active car's days), "last vehicle sync" in the settings, trip log CSV/GPX export, maintenance log in the PDF report, and the trip log's stops (were cut to the newest 200 of the whole fleet before filtering). Remote controls on the dashboard belong to the car on screen.
- State of health: a Kia/Hyundai sync without a native SoH stored a three-month energy counter divided by the battery size as "SoH" (80-158 % that moved with the seasons). No longer stored; existing values are cleared by a self-heal only when the stored raw answer proves it (vendor SoH empty, counter present, counter/value equals the battery size the install had configured). Every cleared value is kept in the new table `data_heal_log` (old value, row) and a database copy is taken before the first change. The SoH chart no longer caps at 100 % and no chart tile can draw outside its own frame (an out-of-axis SoH line used to land in the range tile above it).
- Self-heal for rows of an archived car dated after its retirement: moved to the car that replaced it only with proof (exactly one active car that day and an odometer below the archived car's last reading); everything else stays and is counted. Idempotent, logged in `data_heal_log`.
- Two leftover legacy `Query.get()` calls replaced (service banners, a wallbox test).
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.280 (2026-12-20)

### Fixed
- Operator price unit label follows the chosen currency instead of a fixed euro sign.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.279 (2026-12-19)

### Fixed

- Charge forms (add, edit, history edit window): picking an operator no longer fills the flat price from the settings over a tariff. The price comes from the new `/api/operator-price` (tariff valid on the charge day, otherwise the flat price) and is asked again when the operator or the date changes. A line under the field says where the figure comes from ("Tariff valid since ..." or "Flat price from the settings"). The settings hint now describes this correctly. All six languages.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.278 (2026-12-18)

### Fixed

- Wallbox link: a reading that tells an already filed charge more completely (same end, an earlier start, more energy) no longer becomes a second, loose reading. It hangs on the charge of the older reading as a proposal, "fuller reading available", with its own badge and a "Take over" button in the open readings list (all six languages). Nothing of a taken-over or hand-confirmed charge is overwritten: only on that click the older reading takes the fuller numbers, a charge a person had saved keeps its figures until they apply them, and "Discard" keeps the proposal gone. A reading spanning several filed charges and a thinner one are never proposals. Loose readings of this kind from before are filed the same way on the next pass.
- Taking over a measurement that brings a price now clears the stale "price unknown" review reason on the charge; entries taken over earlier are cleaned on the next pass.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.277 (2026-12-17)

### Added

- Installable as an app on iPhone, iPad and Android: web app manifest, app icon (charge ring with a bolt; PNG 180/192/512, maskable 512, favicon 16/32 and .ico, source SVG in `static/icons/`), and a service worker that caches nothing. The footer shows "Install as app" (one tap where the browser supports it, a short three-step guide on iPhone/iPad), only when the page does not already run as an app, and it can be dismissed. Safe-area insets keep the navigation clear of the notch and home bar in full screen. All six languages. Manifest, service worker and icons are reachable without signing in; the sign-in works in the installed app like in a browser tab.

## v3.0.276 (2026-12-16)

### Fixed

- Wallbox link: a reading refused as incomplete (the meter reported less energy than the battery gained) was never asked about again, so the complete reading the analyzer had later never arrived. The routine poll now reaches back to every reading that is still open and to every home charge without a reading from the last three days.
- Wallbox link: the complete reading of a charge whose first reading lacked its start (different start, end a few seconds apart) replaces the open reading instead of becoming a second one. Only when exactly one reading overlaps and one window lies inside the other, so two real charges in a row stay two, and a matched reading is never rewritten by a thinner answer. A discarded reading also stays discarded when its end comes back rounded to the minute.
- Wallbox link: a reading that arrives after the charge was confirmed by hand is linked (curve and measured figures visible) but no longer overwrites what was saved.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.275 (2026-12-15)

- Vehicle extras page test: the expected service date follows today's date instead of a fixed day (it failed from the day after it was written)

## v3.0.274 (2026-12-15)

### Fixed

- Report: a car whose trips exist only in the driving log no longer shows "0 trips" and no longest trip; the report counts the driving-log rows in the selected period
- Dark theme: chart axis and tick text on the report and dashboard use a lighter grey (the Chart.js default was about 2.9:1 on the dark cards)
- Maintenance log: "70 d overdue" no longer breaks between the number and its unit on narrow screens (non-breaking space in the due/overdue day texts, all six languages)
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.273 (2026-12-14)

- Chart picture test: scroll the chart to the middle of the screen (the fixed navigation bar covered its top edge)

## v3.0.272 (2026-12-14)

### Fixed

- Dashboard, report and energy charts on phones (WebKit, pixel density 3) sometimes showed axis labels three times too big and no line, or stayed empty until scrolled. Two causes, both measured with screenshots of the screen, not the chart's internal state (which looked healthy): (1) Chart.js draws an animated chart only inside animation-frame callbacks, which a loading or busy browser delivers late or at the wrong scale; (2) the GPU-backed canvas drew a chart redrawn from a timer or frame callback (window resized, phone turned) at pixel density x pixel density. Charts now draw without animation, on a plain canvas, and once more when the page comes back from the back/forward cache. Measured on a phone-sized WebKit, cold start, the same ways before and after (load, reload, theme switch both ways, turned to wide and back, tab hidden and shown, back navigation): before, most checks failed; after, none.
- The small vehicle-history tiles print round axis values (for example 30 / 60 / 90 % or 120 / 270 / 420 km) instead of padded values like 103 %; percent tiles (charge level, 12 V, health) never go above 100 % or below 0, in the tile and in its fullscreen chart.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.271 (2026-12-14)

### Added

- **Car data beyond charge and range: next service, tyres, charge limit, software.** A data source can now deliver extra readings per car (`VehicleStatus.extras`, keys and units fixed in `services/vehicle/extras.py`). The Home Assistant connector maps the XPENG integration's entities onto them: the next service (days, kilometres, date, the car's own pre-warning of 60 days / 3000 km), the four tyre pressures (kPa, bar or psi), charge limit, remaining charge time and charge-current limit, software version and update state, parked consumption, and, where a setup has them, 12 V voltage and battery temperature. The mapping is one table per source: a car without such entities gets no card and no empty tile.
- **Next service on the dashboard and the maintenance page**: "in N days · date", "N km to go · at X km", a progress bar and the state (on schedule / due soon / due). When a service is due or close there is a reminder at the top of the dashboard (also in the fleet view, per car) — inside the app only, nothing is sent. The progress restarts from the odometer at the moment the car moves its service target; until then it is counted from 0 km and from twelve months before the due date. The sparse history of service targets is listed once there is more than one.
- **Cards for tyre pressure per wheel** (flagged below 2.0 bar or when the wheels differ by more than 35 kPa), **charge and battery** (charge limit, end of charge, current limit, 12 V, battery temperature, parked consumption) and **software and data** (version and since when, update state, age of the data, whether the source's sign-in is valid, the car's odometer against the last one entered by hand). All six languages, light and dark, 390 and 1440 px.
- **Sparse history** of tyre pressure, 12 V voltage, the service target and the software version (`vehicle_extra_points`): a point only when the value moved noticeably and a minimum time has passed, never one row per poll. `GET /api/vehicle/extras` returns the picture of a car. The new tables are created by the app's own migration at start; nothing existing is changed.
- A car whose source reports a charge limit now also fills the charge-limit tile and the read-only API's target value.

### Fixed

- Dashboard vehicle card at phone width: when the car's data source reported an error, the message was written into the refresh button, which squeezed the sync chip, the message and the live button into one cramped row (message on four lines, the live button cut off at the edge). The message now has its own full-width line below the buttons; the chip and buttons wrap instead of overflowing.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.269 (2026-12-13)

### Fixed

- Chart axes never repeat a label any more: on a small axis (for example -3 to 2 kg of CO2 savings) the tick labels were rounded to whole numbers and read "2 kg, 2 kg, 1 kg, 1 kg …". The number of decimals now follows the tick step (CO2, cost, kilometre, consumption and vehicle-history charts on the dashboard and the report page).
- Driving log map: the count on a cluster bubble ("4", "2", "20") inherited the page text colour and was light on a pale green bubble in dark mode (about 1:1). It now uses a fixed dark text colour on the bubble.
- Charts follow the window: a chart drawn on a wide window and then shown narrow (phone turned upright, window resized) kept its wide canvas and desktop-sized labels, so it stuck out of its card. Charts now resize on window and orientation changes and pick the phone label sizes, point sizes and tick counts for the width they have at that moment.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.268 (2026-12-13)

### Fixed

- Dark mode: grey figure tiles (cycles, km from recuperation and every other `text-secondary` text) were about 3.6:1 against the card; they now use the shared muted text colour (at least 4.5:1).
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.267 (2026-12-13)

### Fixed

- The ENTSO-E API takes its token as a URL parameter, and the HTTP client repeats the full URL in its error text, so a failed grid-mix request wrote the token into the application log. All ENTSO-E log lines (key test, CO2 lookups, backfill) now mask the token.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.266 (2026-12-13)

### Fixed

- Driving log: the "GPS … ago" hint never shows negative minutes when a position timestamp lies slightly in the future (clamped to 0).
- Energy card: the "driving only" figure in the calculation line now carries its unit (kWh/100 km or the miles equivalent) in all six languages.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.265 (2026-12-13)

### Fixed

- **CO2 card: the saved amount in the sentence under the chart is now the last point of the curve** (one source instead of two sums), so both always agree.
- **CO2 curve: a stray early charge no longer stretches the axis over years of empty points.** One or two charge days followed by a gap of more than six months are left off the axis; they still count in the running sum.
- **Comparison fuel car names from the catalogue show in normal spelling** ("Kia Picanto", "Alfa Romeo Giulia", "BMW X3") instead of capitals, in the CO2 card, the chart footer and the selection dialog. Known abbreviations (BMW, VW, DS, MG, GTS, GTI, AMG ...) stay capitals. Stored data is unchanged.
- **The automatic comparison fuel car is also chosen for archived cars.** Their old charges are part of the CO2 saving, and the comparison car applies to the whole curve, back in time.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.264 (2026-12-12)

### Fixed

- Tariff card: price placeholder is now a localized example instead of `0.0000`, prices show 2–4 decimals without trailing zeros (0.39, not 0.3900), and the settings tab strip scrolls the active tab fully into view with soft edge fades instead of cutting words.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.263 (2026-12-12)

### Fixed
- **The automatic comparison fuel car now also works for cars without an entered power.** It stayed on the EU mean for cars whose power was empty: the spec table did not know the model (some small city cars, several common compact and family models), listed several versions (the version was not asked), or the model name carried extra words ("... AWD LR 72,6 kWh MY21") that the search did not understand. Now the power comes from the value on the car, else from the spec table narrowed by what the name says (drive, "long range", battery size, whole-word model match so "Ioniq 5" no longer returns "Ioniq 6" rows), else from a built-in table of common electric cars the spec table lacks. When versions of different power remain, the weakest one is taken (a stronger comparison car would flatter the saving). Every car writes one log line: "chosen X, because ..." or "no match, because ...". Test with four cars as they exist on real installs.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.262 (2026-12-12)

### Fixed
- **A base fee of a month nobody charged in is no longer split with a car that came later.** In the single-car view a month without a charge at that provider was shared equally between *all* cars of the database, so a second car bought years later took half of the fee of 2023 or 2025. Now only the cars that already had a charge by the end of that month count. The fleet view was always right.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.261 (2026-12-12)

### Added
- **The comparison fuel car chooses itself.** A car that is still on the EU mean — nobody picked a fuel car, nobody said "no thanks", nobody went back to the EU mean — gets the best catalogue match (same power band, mass, size, body) when the app starts, when the catalogue arrives, when a car that was connected later becomes known, and on the dashboard. No push, no confirmation button. Only a safe match is taken (within 30 % of the car's power); unknown model or power, empty catalogue → the EU mean stays. A car with a value of its own is never touched. `EV_ICE_AUTO=off` switches it off.
- **"Comparison car: <car>, <g> g/km (WLTP, chosen automatically) · change"** under the CO₂ chart, for every car. "change" opens the suggestions for that car, the free search in the whole catalogue (works when the model is not recognised) and "Back to the EU mean" — which stays that way.
- **A small fuel-car table ships with the app** (a snapshot of the open fallback source), so the choice works offline and before the first download. A downloaded table replaces it; the download is still started on first use.
- All six languages.

### Changed
- The CO₂ saving follows the comparison car for every past charge and trip at once: the figure is computed from the car's value when it is read, nothing is stored per charge, so there is no cut-off date.
- A car created with the seeded 164 g/km and no recorded choice counts as "EU mean", not as an own value.

## v3.0.260 (2026-12-12)

### Fixed
- **"Internal Server Error" on every page after an update, until a restart.** Safety copies of the live database (before settling invoice lines at start, before a CSV replace, a backup import, a factory reset, new fee periods) were plain file copies. Closing that file handle dropped every SQLite lock the app held, so the next program that opened the database read-write and closed it again deleted the `-wal`/`-shm` files under the running app; from then on every new database connection failed with "disk I/O error". Copies now go through SQLite's backup API (consistent, includes what is still in the WAL, leaves the locks alone). The database download in Settings sends such a snapshot instead of the live file.
- **The app heals itself from a "disk I/O error".** The error now drops the whole connection pool and the session (connections other threads still hold are closed when they come back), and a failed GET/HEAD request runs once more; other requests answer 503 instead of repeating a write. "Database disk image is malformed" is only logged and counted — a new connection does not repair a file. No notification, the log and the counters are the record.
- **`/api/health` reads the database for real** (`select 1` plus an `app_config` read, healed and asked once more) and answers 503 with `"db": "io_error"` or `"malformed"` when it cannot, so the container health check turns `unhealthy`. It also reports `db_heals` and `db_io_errors`. A test runs the image's health probe against 200, 500 and 503.
- `python3 -m services.readonly_token status` opens the database read-only.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.259 (2026-12-12)

### Fixed
- **No English default texts left in the German interface.** The close button of every dialog (12 places), the zoom buttons of the maps, the *Home* and *Work* placeholders, the "automatic" placeholder of the recuperation field and the error fallbacks in the scripts now come from the language files in all six languages. The page's `lang` attribute follows the interface language instead of being fixed to German. A test (`tests/test_no_untranslated_literals.py`) keeps new bare literals out of templates.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.258 (2026-12-12)

- Test only: `test_in_miles_no_page_says_km` allows the unit list in the Settings units hint (it is explanatory text, like the other allowed phrases).

## v3.0.257 (2026-12-12)

- Invoice import card: kWh follow the language's decimal separator like the amounts; test for all languages

## v3.0.256 (2026-12-12)

### Added
- **`docker-compose.postwache.yml`:** an overlay that joins the tracker to a named network (`ev-link`) shared with a Postwache on the same Docker host, under the alias `ev-tracker`. The network is written into the compose file, so the link survives every recreation of the container (update, `docker compose up`, a watcher) — a connection made by hand does not. README: *Postwache and the tracker on the same Docker host*.

## v3.0.255 (2026-12-12)

### Added
- **Invoice lines with one clear charge settle themselves.** Open lines of imported charging invoices no longer wait for a click when the answer is clear: exactly one free charge of the same day whose energy fits (within 3 % or 0.5 kWh) and whose operator is the provider or empty takes the invoice price and the "price from invoice" mark. One day off only counts when no charge of the day fits and the price is the same. It runs at the start and after every import (with a database backup first when it is more than a few lines), and each line can be undone in *Settings → Invoice import* (the old values come back and the line is not settled again). `scripts/invoice_auto_settle.py` shows the result on a database first (counts, reasons, sums per year) and can run it with a backup.
- **Every line that stays open says why:** several charges fit, energy differs, one charge fits a day off but at another price, two lines for one charge, no charge near, another operator.

### Changed
- **The list to confirm shows all open lines, 20 per page** (it was cut off at 100).
- **Numbers in the invoice import card follow the language** (decimal comma except in English) instead of a raw point next to the amounts in money.
- **"Last import" sums up the whole run:** all invoices that came in one after the other — invoices, taken over (of them by itself), to confirm, rejected, duplicates — instead of only the last invoice.

## v3.0.254 (2026-12-12)

### Added
- **Price per kWh by period, set automatically.** Settings has a new card "Price per kWh by period": per provider a price with the first and last day it applies (open end allowed), several periods per provider, no overlaps, same layout as the base fee periods. A charge that still waits for review, has a known provider and no price yet gets the price valid on its day and shows a small tag ("Price from tariff") in the history and in the edit dialog. Typed-in prices, confirmed charges, charges that already carry a price and charges before the first period are never touched; the tag disappears as soon as a person changes the price. The tariff of the day wins over the flat price of the provider list and over the price of an older charge at the same spot. A switch in the card turns the automation off; it is on by default and does nothing without a stored tariff. Adding or changing a period also prices the open charges that were waiting. Texts in all six languages, amounts through the money formatter.

## v3.0.253 (2026-12-12)

### Fixed
- **A car named with its model year finds its power again.** A vehicle named like "<model> 2026 <version>" only matched the newest model-year row of the bundled EV table, which carries no power yet, so the comparison fuel-car suggestions asked for the power or stayed empty. The lookup now tries the name without year numbers when the first hit knows no power and takes the same version of the other years (power, curb weight, body).
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.252 (2026-12-12)

### Added
- **Charging invoices in: `POST /api/import/charging-invoice`.** A program that reads your charging providers' invoices (for example the self-hosted mail assistant Postwache) sends the sessions as JSON following a versioned schema (`docs/charging-invoice.schema.json`, guide in `docs/charging-invoice-import.md`). A session that matches a charge (start within 45 minutes or overlapping, kWh within 20 % or 1.5 kWh) gives it the billed price, fees and kWh, marked "Price from invoice"; a session without a charge becomes a new charge marked "From invoice"; several or half-fitting candidates go to a list to confirm (assign, create, discard). The same invoice twice changes nothing, the same session on a later invoice is skipped, a charge that already has an invoice price is never matched again. `dry_run` answers without writing. A base fee on the invoice is offered as a fee period of the provider for review. New settings card "Invoice import" with token (create, renew, delete; stored only as a hash), the address to copy, the last import and the lines to confirm. All 6 languages.

## v3.0.251 (2026-12-12)

### Fixed
- **An install without a fuel-car catalogue fetches it right after the start.** A failed attempt recorded before the fallback source existed (every EEA service answered "temporarily unavailable") set the next check a day ahead, and the new version kept to that date, so instances updated from the previous version showed no suggestions until the next day. The first round after the app starts now ignores that date while there is no table at all; with a table the monthly rhythm stays.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.250 (2026-12-12)

### Added
- **CO₂ saving chart: readable for a young car, and it says what it is measured against.** A car three weeks into tracking showed a flat green line next to a 6 000 kg battery line, with only two month points. Now: one point per week while the history is at most a year old (per month beyond that), running up to today; the battery-production line is drawn only when it is within reach of the saving (up to four times the saving so far), otherwise a slim progress bar under the chart shows "1.7 % offset (106 of 6,060 kg)" and the tooltip still names what is left. The curve is monotone, so a flat stretch no longer dips below itself. The existing comparison-car line under the chart now also carries the car's own km per kWh the distance is derived from, as its tooltip. Measured on a real installation: the saving of a car with 277 kWh charged was 25 kg against the 164 g/km default and 106 kg against a 260 g/km comparison car (844 km paid for by the charges at the car's own 3.05 km/kWh, minus 113 kg of electricity CO₂). Only the calculation and display change, no vehicle data. All 6 languages.

## v3.0.249 (2026-12-12)

### Added
- **Fuel-car catalogue: a fallback source while the EEA is down.** The EEA's data services have been answering every request with "temporarily unavailable" for days, so a fresh install had no catalogue and no suggestions. When the EEA fails and there is no table yet (or only a fallback one), the updater now takes the French environment agency's open "Car Labelling" table of new cars on offer (ADEME, Licence Ouverte / Open Licence, read through its open data API): same WLTP CO₂ type-approval figures, maximum power and mass in running order, plus the body style; no registration counts and no wheelbase. Plug-in hybrids and electric cars stay out, versions listed once per option are counted once. A fallback table never replaces an EEA table; while on the fallback the EEA is looked for weekly and wins as soon as it answers. Settings name the active source, its date and licence. `EV_ICE_CATALOG_FALLBACK=off` switches the fallback off, `EV_ICE_CATALOG_FALLBACK_URL` points it at a mirror.
- **Suggestions match the body style.** When both sides know it (the bundled EV table and the fallback catalogue do), a fuel car of another body class (SUV / car / van) counts as further away, and a suggestion of the same class says so ("same body style"). A fuel car stronger than the electric car counts as further away than an equally distant weaker one, so the comparison does not flatter the saving.
- **The dialog never looks empty.** With no catalogue yet, opening the vehicle step starts the first fetch at once (not after the background check's 10-minute start delay) and shows "the database is loading, your own value is possible any time" with a spinner until the suggestions arrive; without network it says so and keeps the own value open. All 6 languages.

### Fixed
- An unreachable source is no longer probed table by table: an HTTP error, a network error or a maintenance page ends the EEA attempt at once (it used to wait for the same error up to 40 times before giving up).
- Settings > Vehicles: the "sync automatically" checkbox has a 44 px tap zone (the whole line), and "checking …" shows once instead of twice while the first catalogue loads.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.248 (2026-12-12)

### Added
- **Comparison fuel car, suggested from a catalogue of real new cars.** The CO₂ saving used to be measured against the EU mean of 164 g/km unless someone typed a better value. The car wizard (vehicle step) and the vehicle form now suggest three fuel cars of similar power and size, each with its reasons and WLTP g/km, plus a search and the own-value box. The electric car's power, curb weight, drive and wheelbase come from the bundled EV spec table (now carrying these fields) or from two new fields (power kW, curb weight); when a model has versions with different power the dialog asks which one. Matching: power within ±20 % (widened to 30/45 % when fewer than three models fit), mass compared with a fuel car about 3.5 kg per battery kWh lighter, wheelbase, one row per model and different makes first. The line under the CO₂ chart names the comparison car (or "own value" / "EU mean"). Cars without a picked comparison get one dismissable suggestion on the dashboard; a value already set is kept until a suggestion is taken. All 6 languages.
- **Fuel-car catalogue with its own updater.** Fetched by the app from the European Environment Agency's public data on new passenger cars (CC BY 4.0), grouped on the server; never part of the image or the repository. Monthly check, download only when the source lists newer registration years, check before the swap, previous table kept and restorable, offline-proof (last table stays, next try after 24 h). Status, monthly switch, "check now" and "restore" in Settings > Vehicles. `EV_ICE_CATALOG=off` switches it off, `EV_ICE_CATALOG_URL` points to a mirror.

### Fixed
- **Saving a car through the wizard no longer clears its make or its comparison value.** The vehicle save wrote an empty make and an empty fuel-car value whenever the submitting form did not carry those boxes (the wizard has none for them); both are now only written when the form sends them.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.247 (2026-12-12)

### Fixed
- **A home charge waits for its wallbox reading instead of asking to be checked.** When a car bound to the wallbox ends a charge at the wallbox's place (home, or where earlier wallbox readings were filed), the charge is filed as "Wallbox reading pending" (blue hourglass, no red row) and the wallbox link is asked at once, then every two minutes while anything waits, instead of every 30 minutes. The reading (ready about 20 minutes after the charge ends, when the analyzer releases it) then fills in the measured kWh, cost and the meter's start and end time. Only when no reading has come 30 minutes after the charge ended (90 while the analyzer still reports a session settling) does the charge turn into "please check", with the reason "the wallbox delivered no reading for this charge"; a late reading still completes it. Measured on a real charge: it asked to be checked for 32 minutes before the reading was fetched.
- **Flag and note always say the same.** Confirming an auto-detected charge in the edit form now replaces the app's own "please check" note with "confirmed" (a note somebody typed stays as it is); entries confirmed earlier are brought in line once. A charge the meter was adopted into from today on shows the meter's times instead of the poll times.
- **Shared wallbox: a reading this car cannot have taken is named as such and never filed.** With two households' cars on one box, a reading is now refused for a car whose own readings rule it out: had it taken the energy (minus 5 kWh for preconditioning or standby), its battery would have gained at least that × 0.75 minus what the km it drove can have cost, minus 10 points. The open reading says why ("did not take it: its battery went 64 -> 58 % over 6 km"). A charge that stood at work, or under an operator never seen at this wallbox, is never matched to a home reading, however well the clock fits. Unclear readings stay open as before.
- All 6 languages.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.246 (2026-12-12)

### Fixed
- Reading the last-rollback notice no longer creates the updates folder or fails with a server error when the install folder is read-only; the dashboard's rollback check now answers an empty result instead, so the page settles again.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.245 (2026-12-12)

- Settings base fees: the monthly amount goes through the app's money formatter (locale and currency), like every other figure

### Fixed
- **CO₂ saving chart reaches the latest charge.** A weekly point used to carry the date of the Monday that opened its week, so the curve seemed to stop days before the newest charge. A point now stands for the end of its period (the last one for today), and the tooltip names the period ("07.12. – 12.12.2026", or the month for a monthly point).
- **Chart numbers follow the app language.** Axis ticks and tooltips formatted numbers with the browser's default (an axis read "6,000 kg" next to "4.651 kg" in the text below). All charts now take the page language through one setting, and the few axis labels that glued a raw number to a unit (dashboard CO₂ axes, report distance, CO₂, consumption and energy axes) use the same formatter.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.244 (2026-12-12)

### Fixed
- **A provider's base fee is now visible where you look for it.** The total-cost tile on the dashboard shows the fee line ("incl. 0.39 € base fees") whenever a fee counts, also next to the THG quota and the discount line (before, it was hidden behind them); amounts under 10 € are shown with cents. In Settings, every fee period says what it has cost so far: "this month pro rata 0.39 € (1 of 31 days)" and "total since the start 0.39 €", taken from the same calculation as all other figures. The report's "Additional costs" tile now includes the base fees that its sub-line names (it showed 0 € above "Base fees 0.39 €"). All 6 languages.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.243 (2026-12-12)

### Fixed
- **Driving log: a drive from a thinly polled source no longer looks like a 0-minute drive.** When departure and arrival fall on the same second and the last sighting at the origin lies more than 30 minutes before, the list says "Duration unknown" with "between 07:12 and 08:40" underneath instead of nothing or an invented time; no speed, no per-hour figure. The CSV export leaves the duration empty and gets a column with the period. Other sources are unchanged. All 6 languages.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.242 (2026-12-12)

### Fixed
- **Driving log: a car that keeps saying "Active" after it stopped no longer arrives minutes late.** Measured on a Home Assistant XPENG: after three drives on one afternoon the arrival was the poll time, 5.7 to 9.9 minutes after the odometer reached its reading and 4.7 to 8.1 minutes after the position had changed to the destination (the integration reports "Active" with speed 0.0 for minutes after parking, so the odometer rule of 3.0.238 never applied). A poll that shows a fresh position (changed after the car left its last stop, at most 15 minutes old), at least 300 m from that stop, with a reported speed of zero, now dates the arrival at the position's own stamp. It also applies when the stop opened at the poll before is carried forward to the next one. Replayed on the real afternoon: 15:35 becomes 15:27, 17:05 becomes 17:01, 18:16 becomes 18:10; every other drive since 09.12. stays as it was. The rule only dates a stop that is opened anyway: standing in a jam is counted from the poll, so a car that drives on is still carried forward and never leaves a stop behind. No stamp, no speed, a stamp from before the drive or older than 15 minutes, or a position near the old stop keep the older order (odometer stamp, then poll time); sources without a position stamp (cloud sources) are unchanged.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.241 (2026-12-11)

### Fixed
- **Driving log map: every marker has a 44 px tap zone and the map credit no longer carries the library link.** Cluster bubbles are 44 px, single stops sit in an invisible 44 px zone around the small dot, and the trip, split and edit maps show only the OpenStreetMap credit. The layout measurement of the trips page now ends with two documented exceptions (the map tile pane, which is wider than its frame by design, and repeated place names in the trip table) instead of ten. New test keeps the map inside its frame at 390 px.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.240 (2026-12-11)

### Added
- **"Position 18 min old" hint.** For Home Assistant sources the age of the car's coordinate (when latitude/longitude last changed) now shows as a small grey line in the dashboard vehicle card and in the driving-log toolbar, so a stale position is recognised before acting on it. Quiet when the position is 5 minutes old or less, and for a parked, quiet car (reports standing, or odometer unchanged since the position changed). Push and live sources are untouched. All six languages.

## v3.0.239 (2026-12-11)

### Fixed
- **Driving log: a drive whose destination never got a fresh position no longer ends as a ten-minute "place unknown" hop.** Measured on a Home Assistant XPENG: after an 18 km commute the integration delivered one reading (odometer +18 km, car parked) but kept the coordinate of home from before the drive, and no new position came for hours. The stop was rightly opened without a place, but three things were wrong around it:
  - The departure came out 20 minutes late: the car was already driving (state "Escalated") while its data stayed frozen, and every unchanged poll during the drive still counted as "seen standing at home". An unchanged poll now proves the stop only up to its own data stamp when the source says the car is awake and not parked. Sources without a state word behave as before.
  - The arrival was the poll time (seven minutes late). A poll that shows the car parked now dates the arrival back to the moment the odometer reached its reading.
  - The destination stayed "place unknown". When at least three earlier drives from the same start with the same distance (±1 km, the integer odometer) all ended at one and the same place, and none of that length went elsewhere, the driving log shows that place with an approximate sign (≈) and a tooltip saying it is an estimate (all six languages); the CSV export prefixes it the same way. The drive out of the stop is checked the same way and must agree. Nothing is stored: the stop stays unknown in the database, a real position that arrives later (changed after the car stood still) names it, and the place can be set by tapping it as before.
- **Coming back to a place after a stop without position is recognised again.** The guard against a cloud echoing the previous place ("the car cannot be back where it left") also fired when the car had driven on from the placeholder and the source said its position changed after that drive, so the evening at home stayed "place unknown" as well.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.238 (2026-12-11)

### Added
- **Driving log: a stretch without data is shown instead of missing silently.** When two or more polls in a row of a car's source failed (Home Assistant reads, cloud polls) and no read got through in between, the list shows one thin grey line between the stops, e.g. "No data 15:38–16:05 — query failed", in all six languages. No alarm, no banner. Nothing is shown when the whole window lies inside one stop of the car (parked, nothing can have been missed), for sources that are not polled (XPENG live/push, imports, typed-in data) or for single failures. The facts come from the existing `poll_errors.log` (Home Assistant) and a small sibling file `poll_failures.log` for cloud sources (error kind only, same size limit with one older generation); no table, no migration. Both files now also write one `resumed` line when the first read works again, which gives a run its end. Older stretches than the files hold are simply no longer shown.

### Changed
- The `VehicleTrip` docstring no longer calls the table the "truth source"; it now matches the data-path map (secondary source, the driving log is built from stops).

## v3.0.237 (2026-12-10)

### Added
- **Data-path map.** `docs/data-paths.md` (with a machine-readable copy in `docs/data_paths.json`) lists, for each page and API (`/`, `/trips`, `/history`, `/report`, the PDF, `/report/energy`, `/api/stats`, `/api/readonly/vehicle`, the trip exports and more), the function that reads and the tables it reads, plus which function of which brand feed writes which table. It states plainly that `vehicle_trips` is a live second trip feed (the driving log is built from `parking_events`), so an empty or old `vehicle_trips` for a car says nothing about whether it drove. `tests/test_data_paths.py` keeps the map true by parsing the source: listed functions and routes must exist, a function must name the tables listed for it, no page may read a table marked legacy, and any new function that touches `vehicle_trips` must be added to the map. Documentation and test only, no change in behavior.

## v3.0.236 (2026-12-10)

### Fixed
- **A short trip to the shop no longer disappears from the driving log, and the stop at home gets its place.** Measured on a Home Assistant XPENG: the odometer went 713 → 714 → 715 over two polls (a 2 km drive in five minutes) while the polls read "Silent" and speed 0; each step alone looked like the parked car's odometer catching up by one, so the stop at home simply grew and the drive plus the stop at the shop were gone. Catch-up steps now count from the reading the car arrived with (one step in total), and a step taken a few minutes before the odometer climbs on is counted as the first kilometre of that drive.
- **Home Assistant: the position carries its own change stamp.** The integration's "last data update" keeps moving while the coordinate stays frozen (here the shop position stayed for hours after the car was home). The connector now records when the latitude/longitude entities last changed (`position_changed_at`); the driving log treats a position that changed before the latest odometer advance as old, however fresh the data time looks, and a position that changed after the car stood still names the stop at once, even hours later. The healing pass reads the same stamp. Sources without such entities behave exactly as before.
- **No stop opens while the car is still driving.** A poll with the status "Active" counts as moving (like a reported speed of 5 km/h or more): a stop that opened there moves along with the car instead of becoming a stop of its own, and a +1 km step on it is the drive going on, not a catch-up.
- Stops of about 20 minutes stay stops, traffic lights and one-poll passes stay out (short-stop rule unchanged, covered by the existing tests).
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.235 (2026-12-10)

### Changed
- **Fresh base image on every build.** The app image and the sign-in helper image upgrade the operating-system packages of their Python base in the build (`BASE_REFRESH` build argument, set to the build date by the image workflows), so a rebuild no longer ships an old cached base layer. No change to the app itself.

### Fixed
- **Settings: two selects no longer cut off their chosen text.** The wallbox "Adopt the measured values" select and the import mode select now carry short option texts in all six languages (the long explanation stays in the line below the select). The distance unit select shows just the unit name; the units (km, km/h, kWh/100 km or the mile ones) moved into the hint line. Checked in light and dark theme at phone and wide width.
- **The driving log reads SoC and regeneration per car.** The readings behind a trip's start/end SoC, consumption and regeneration were one series for all cars, so with two active cars (switching cars, a second car) a trip could pick up a reading of the other car whenever it was closer in time. Each trip now looks only at the readings of its own car; installs with one car are unchanged.
- Base fees tab checked in the dark theme at phone and wide width.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.234 (2026-12-10)

### Added
- **Monthly base fee per provider, with periods** (Settings → Base fees): each fee has a start day ("valid from"), an optional last day, an amount per month and a note. End or pause a fee from a day on (it counts up to the day before), resume it later (amount prefilled), edit or delete a period, add past periods in one go. Several periods per provider are fine, overlapping ones are refused with the clashing days named.
- **The fee now counts in every figure.** Until now the flat fee was only stored. One rule in `services/operator_fees.py` feeds the cost total, price per kWh, cost per 100 km, the monthly and yearly figures and charts, the report (summary, plots, per provider) and the PDF: a month the fee covers completely costs the full amount, a part month costs amount × covered days ÷ days of the month, a running fee counts up to today. A month with only a fee and no charge shows up as a month. Discounts are untouched and combine with fees. In a single-vehicle view the fee is shared by that vehicle's kWh at the provider that month.
- **Existing flat fees are carried over once** as an open period starting at the provider's first charge, marked "please check". They do **not** count until confirmed (the start day can be corrected first), so no existing sum changes silently. The old setting and a copy of the database are kept; the carry-over runs once.
- All texts in the six app languages.

### Changed
- The "Monthly base fee" column is gone from the provider table; the new section replaces it. Saving the provider list no longer touches the fees.

## v3.0.233 (2026-12-10)

### Fixed
- **The Report entry in the top navigation is named "Report" in every language.** In French, Spanish, Italian and Dutch it still read "Download PDF report" (from the time the entry was only the PDF), which wrapped the menu onto two lines and promised a download the page does not start. It now reads Rapport / Informe / Rapporto / Rapport.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.232 (2026-12-09)

### Added
- **Discounts** (new page `/discounts`): vouchers or credit in money, free kWh, percentage coupons (optional cap per use) and points with a value per point, each with a provider, a note and a "valid until" date. The balance of an account is the sum of its ledger (grants, credits, redemptions), never a stored number. Points are credited by hand or for a charge, and can be redeemed on a charge or paid out.
- **"Apply a discount" in the charge form** (new charge, edit page and the history dialog, shown once the install has any discount): the open discounts of the charge's provider, the one that fits preselected only when it is the only one, a preview of the saving and the net price. Nothing is booked before the charge is saved with a choice; a remainder stays on the voucher or points account; an expired discount is not offered (the date of the charge counts) and is refused if posted anyway; saving again with another choice (or none) first gives the old redemption back, and deleting the charge returns it.
- **Charges keep gross, discount and net**: `total_cost` stays the price really paid, so cost per 100 km, price per kWh, monthly cost, the report and the PDF count at the net price without further changes; `gross_cost` and `discount_eur` are new. A charge without a discount is exactly as before.
- **The saving is its own figure**: this month, this year, in total and per provider on the discounts page, on the dashboard cost card, in the report summary and in the PDF. A discount that ends within two weeks is listed on the discounts page and in a line on the dashboard (no push message).
- **Export and import**: the accounts with their ledger as CSV (importing a file twice changes nothing, a foreign or damaged file writes nothing), a `discount_eur` column in the charge CSV/XLSX, and the database backup carries the new tables.
- All texts in the six app languages, a short how-it-works help on the page, screenshots in the README.

## v3.0.231 (2026-12-09)

### Fixed
- **A fast charge is recorded as DC, at the place where it happened** (every brand). Measured on a car read every ten minutes whose source never reports "charging" during a fast charge and keeps its position frozen at the last parking place: 36 % → 81 % within about 20 minutes (more than 100 kW on average) was filed as an AC charge "at work" with the work tariff and an AC loss of 17 %. Now:
  - **AC or DC from the power the charge needed**: ΔSoC × usable capacity ÷ time (counted conservatively: SoC two steps smaller, the time between the polls that bracket the charge), or the power the car reports (or voltage × current). Above what an AC point delivers (22 kW, or the car's AC charging power from Settings) it is DC. At home, at work or where earlier confirmed charges were AC, only a power no AC point can deliver turns a charge into DC; a borderline figure stays AC and says why.
  - **Place, operator and price come from the stop the charge happened at**, never from a frozen coordinate or the stop before. A DC charge never gets the home or work tariff. A charging point with earlier confirmed charges suggests their operator and the operator's current price; otherwise the price stays empty instead of wrong. A stop nobody named is called "Fast charging · <place>" ("Charging stop · <place>" for AC).
  - **DC without a meter reading has no loss** ("?" with an explanation in the history) instead of the AC model or a claimed 0 %.
  - The SoC-jump detector **ends the charge at the first poll at the top SoC**: polls at home after the charge no longer move the end on, and the drive home is no longer taken off the start SoC.
  - **Every auto-detected charge says why it wants checking** (DC from power, borderline power, only two polls, DC at a wallbox place, place unknown, price unknown), in the history row and in the edit dialog, in all six languages.
- **A charging stop is left with the SoC the charge reached**, not the last poll taken while it was still running (53 % → 81 %); the drive after it starts with that SoC.
- **Driving log: charging stops say so** — a stop without a name where a charge happened shows "Fast charging" / "Charging stop" with its address, also when the car reported no position there.
- **A name given to a stop in the driving log is recognised the next time the car stops within 150 m**, and re-classifying all stops after changing home/work no longer drops such names or turns a placeholder without a position into a place.
- **Open auto charges are healed with the same rules** on every start (last 30 days) and after every sync (last 2 days): type, end time, place, operator, price and loss. Only charges nobody confirmed, written by the app's own detectors, with minute times and without a meter reading; a type somebody changed by hand stays. Idempotent.

- **A charge between two polls is filed from the SoC jump** (every brand without its own charge records). Measured on a small car read every hour: it stood at 53 % for two days, every poll answered "unchanged" and wrote no row, then it charged for half an hour at the home wallbox between two polls; the next poll showed 67 % at the same odometer and nothing was filed. The SoC-jump detector looked back 36 h for the reading before the rise, and the last stored row was 43.5 h old. Now:
  - **an unchanged poll is a confirmation**: the row keeps the time of the last poll that answered with the same values, so the look-back knows how long a state lasted, and the charge window starts at the last poll that still showed the low SoC;
  - **at an unchanged odometer a rise of 3 % (and at least 1 kWh) is a charge**, with readings up to a week apart; a car that moved keeps the old rules (8 %, 36 h). A small rise that only brings the SoC back to where it stood before a dip is the battery management re-estimating, not a charge;
  - **a wallbox reading inside the window gives the charge its real start and end**, also when the reading arrives after the jump; a window longer than a day is cut to its last 23 h and says so;
  - every such charge stays to be checked until the wallbox measures it, and says why ("only the state of charge rose", "start and end only known between two readings"), in all six languages.
- **The wallbox link proves which car charged from the SoC jump too.** A reading was refused as "nothing shows which car was the one charging" because the proof wanted a stored reading at most 90 minutes before the start. The reading before now counts while its state was confirmed by a poll within that time, and a new route accepts a reading when the car stood at home with the same odometer before and after, its battery was fuller afterwards and this reading is the only one of the box in between. Two cars with a jump in the same window are still never guessed between; an instance whose car showed no jump leaves the reading open.
- **One wallbox charge is no longer stored twice.** The analyzer answered about one charge first from its live samples (end to the second) and later from its minute data (end to the minute): two ids, two rows. A reading with both ends within five minutes of a stored one is the same charge (the fuller answer stays); partial readings inside a matched or single-session reading are folded; a reading spanning several sessions is never merged into one of them. Existing twins are folded on the next wallbox pass.
- **Renault/Dacia: the capture time of a poll is the newer of battery and position.** The position keeps the stamp of the day the car arrived, so a poll bringing the SoC of a fresh charge was stamped two days earlier. The position's own stamp stays in the raw data and still dates a stop's arrival.
- **A car is read while it stands and while it charges.** Smart mode used to stop reading completely outside its active window; it now reads the cloud at the sync interval there (never waking the car). While a car is plugged in or charging, it is read every 15 minutes (cloud only, within the daily API budget).
- **Charges missed in the last 30 days are filed once** on the first start of this version, from the stored readings, with the same rules. It only adds: anything already filed near a jump — typed in, corrected, measured or detected — is never touched, and a charge deleted afterwards does not come back.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

### Added
- **Test bench for charges between two polls** (`tests/test_ladung_aus_soc_sprung.py`): the hourly polls of the real case through the sync path, the stored rows without confirmations (43.5 h), a car that moved, small rises and a dip that recovers, the wallbox reading before and after the jump, the new proof route, two linked cars with one jump, the second instance without a jump, two cars with a jump, the Renault capture time and the arrival stamp, twins told twice and stored twins, the look-back (once, never over a typed charge) and the cadence at night and while plugged in. Dates and coordinates are invented.
- **Test bench for AC/DC and the charging stop** (`tests/test_dc_erkennung_ladehalt.py`): the real fast-charge afternoon poll by poll (known charging point, charging point without a position, a charging point with an earlier confirmed charge), an AC wallbox at 11 kW, AC at 22 kW, a short DC charge with only two polls, the primary detector with reported power, the departure SoC of the charging stop, healing (open yes, confirmed never, twice without change), the AC/DC figures of report and dashboard, the driving log, the place memory and the reasons in all six languages. Coordinates, places and the date are invented, the odometer offset.

## v3.0.230 (2026-12-09)

### Fixed
- **A Home Assistant that is briefly slow or away no longer tears a poll apart** (every car read through Home Assistant). On the live instance the network path is fine (about 50 ms for the 1 MB state list over the LAN address); the failed reads fall into minutes when Home Assistant itself is stalled (its own integrations timing out, event loop busy: "timed out" at 06:31, the same on the afternoon before). The read tried once with a 20 s limit and a failure left a hole in the driving log. Now a read that fails in a way that can pass (no answer, 5xx, body cut off) is tried again inside the same poll — after 10 s, then after 30 s, with a 30 s limit — at most three reads per poll, never a loop. A rejected token is not retried, and the test button still answers at once.
- **Failed Home Assistant reads are logged in a file that survives a restart and a container rebuild** (`<data>/homeassistant/poll_errors.log`, one JSON line per failed attempt plus one line when a later attempt got through or the poll gave up; 256 KB, one older generation; no address, token or entity name). Failures per day: `python3 -m services.vehicle.ha_poll_log 7`.
- **Driving log: drives are no longer cut at short stops, and one stop is no longer split in two** (all brands whose source reports the car while it drives; cars whose manufacturer reports trips — Kia, Hyundai, Skoda — keep their trip list as before). Measured on a 10-minute source with live data:
  - a poll that caught the car at 71.8 km/h became a "stop" of 5 seconds, because the next poll failed and the one after came 20.5 min later (limit 20). A stop that began with the car moving now rolls forward across one failed poll (up to 60 min), and a poll at walking pace or faster is never where the car stopped;
  - the integer odometer stepped up by 1 km minutes after parking while the car reported "Silent"/"Parked". Read as a drive, it shrank one stop to 50 seconds and split another stop in two. A 1 km step on a parked car (speed 0, parked status, no new position elsewhere) now keeps the stop;
  - after failed polls a stop ended at the last successful poll (35 min too early). When the source tells when its odometer reached the new reading, the departure is dated back from there at 20 km/h, never earlier than the last poll at the stop.
- **The stored log is healed with the same rules** on every start (last 30 days) and after every sync (last 2 days), idempotent: two stops in a row at the same place with at most 1 km and at most an hour between them become one; a stop shorter than 3 minutes melts into the drive unless parked status, charging or a charge record proves it (only for sources that report the car while driving — a source that sends a position only when parked proves a stop by sending it); an arrival delayed by an odometer step moves back to the poll that already showed the car parked there.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

### Added
- **Test bench for short and doubled stops** (`tests/test_kurzhalt_regel.py`): the two real cases (a commute cut in two by a mid-drive poll and a failed poll; an afternoon with a 50-second stop and a doubled stop at home), replayed live and healed from the stored log (twice, to prove nothing changes the second time), plus a real 5-minute stop, a traffic-light stop, a charging stop, a parked-only source and a car with its own trip source. Coordinates are moved and mirrored, the odometer offset, the date changed.
- `tests/test_fahrtzeit_seltene_abfrage.py` knows that Polestar reports the car's own time stamp (since 3.0.228).

## v3.0.229 (2026-12-09)

### Added

- **Number invariants test bench** (`tests/test_zahlen_invarianten.py`). One demo database with two cars (car 2's cloud reports miles, it has the daily energy report) is read through the dashboard, Report → Energy per day, the statistics service, the report feed, the PDF export and the API, in km and in miles. It pins: a period is the sum of its days (months, years, AC/DC, cumulative chart, every range of the energy report and its export); kWh/100 km is kWh ÷ km of the same sums; kilometres by recuperation are worked out with the consumption the tile names; every page prints the same figure to the printed digit; in miles each value is the km value ÷ 1.609344; the API stays in km.

### Fixed

- **A car with a vendor energy report prints one consumption, one recuperation and one km-by-recuperation.** The dashboard tiles showed the report's figures while the PDF export still printed the charge-based ones (e.g. 20.4 against 11.1 kWh/100 km, 71.5 against 126 kWh recovered). Dashboard, PDF and API now take them from one function; the PDF also drops the trip-estimated recuperation-by-period page for such a car, like the dashboard.
- **`/api/stats` follows the vehicle picker** like the dashboard, report and PDF (it always answered for the whole fleet), accepts `?vehicle_id=<id>|all` and carries the report car's headline figures as `energy_report`.
- **Fleet report: kilometres per car, added up.** In the fleet view the report page formed one kilometre span over all cars' odometers (two cars of 1 350 and 1 400 km tracked gave 1 400 km and 20.9 kWh/100 km, the dashboard said 10.6). Each car now has its own span and its own charges for the ratios; the kilometres add up.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.228 (2026-12-09)

### Fixed

- **Settings page, phone layout (390 px) and wide: zero open layout findings.** Switch and checkbox rows are now one label, so the whole row (at least 44 px high) is the tap target while the control keeps its size; the button-group radios of the HTTPS mode no longer count as tiny targets; the map pins are tappable in a 44 px box with the same 18 px dot; inline links in running text sit in their sentence; the map drops the library link in its corner; the two "send test" buttons and the built-in charging-station operator rows are distinguishable for screen readers; "Add operator" and "Save operators" sit side by side instead of at opposite ends.
- **Polestar, MG and Smart read their figures again.** Found by putting the remaining brands through the same test bench as the first ones, against each vendor library's own answer objects:
  - *Polestar:* the connector still called functions the library dropped (every release since 1.3), so no value ever arrived. It now reads the library's telematics and battery (plug, power) data; the range is the distance to empty (it used to take the charging time), the charge limit is a percentage (it used to take the current in amps), and the car's own time is kept as UTC. The minimum library version is now 1.3.
  - *MG:* the answers were read under names the library does not have, and the state of charge was taken from the 12 V voltage. It now reads the traction battery's state of charge (tenths of a percent, the "no value" marker is dropped), odometer and range (tenths of a km), the plug and the charging state from the library's own status codes.
  - *Smart:* "not charging" and "waiting for charging" contain the word "charging" and read as charging. Only the exact states "charging" and "DC charging" count now; the plug comes from the connection code, and the charging power and the model name are filled in.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

### Added
- **Figures of the other brands pinned in the test bench** (`tests/test_marken_zahlen.py`, fixtures under `tests/fixtures/marken/`): Tesla (miles to km, plug = port door AND latch), Polestar, MG, Smart, Porsche, VW group (km and miles from the library's own units), Leapmotor via Mate and the official Pleos API. Where an answer does not state a unit, zone or state (Porsche charging mode, MG charging power and time, Tesla time stamp, ...), the gap is listed with its reason in the test file instead of guessing. The library-backed tests skip where the vendor library is not installed.

## v3.0.227 (2026-12-08)

### Added

- **One test bench for the figures of every brand** (`tests/test_marken_zahlen.py`, fixtures under `tests/fixtures/marken/<brand>/`). The same questions are put to each brand's own answer shape and the results are pinned in one table: state of charge, odometer and its unit (km or miles), range, plugged in / charging, charging power, the time zone of the stamps, the battery size of the car from the offline spec bundle, and from the XPENG daily report the kilometres and kWh/100 km of a local day (China-time vendor days cut at local midnight, kilometres of a day from one source). Covers the XPENG app feed and report, XPENG through Home Assistant, Hyundai/Kia (km and miles clouds) and Renault/Dacia (parsed by the library's own schemas). Fixtures are made-up values without identifiers or places; the clock is fixed and nothing touches a network. No change to the app itself.

## v3.0.226 (2026-12-08)

### Fixed

- **A local day takes its kilometres from one source.** The day before a vendor boundary could show too many km (e.g. 12.6 km instead of ≈ 9): the end of a charge, stored to the hour only ("17:00" for a charge that ended earlier), was read as an odometer reading at the boundary, and the day mixed the vendor's km with odometer km. Now charge times only count as odometer readings with a known minute; a vendor day with odometer readings on one side of midnight only gives that side its odometer km and the other side the rest of the vendor's distance (57.1 km in the report, 56.7 km after midnight → 0.4 km before); the km of a day are either the odometer's (when it covers the whole day) or the vendor's km of its parts, never a mix, and the parts of a vendor day never add up to more than it drove.
- **km by recuperation names its rate.** The tile now says which consumption the km are worked out with (used + recovered per distance, i.e. without recuperation), so recovered kWh ÷ that figure gives the km shown; the average beside it is after recuperation.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.225 (2026-12-08)

### Fixed

- **Averages that add up.** Every consumption average of the daily energy report (dashboard energy card, the consumption tile, Report → Energy per day, months, the export, the range calculator) is now sum kWh ÷ sum km of exactly the days it names, with the sums printed next to it, so the figure can be checked with a calculator. Before, the "30 days" block showed the km-weighted mean of the vendor's daily figure (e.g. Ø 21.2 next to 148.6 kWh / 540 km = 27.5). The main figure counts everything the battery gave (driving + parked); "driving only" is shown beside it. The vendor's own figure counts only the energy while the car moves (speed above 0) and cannot be recomputed from the report; it is no longer shown as a value, the page explains the difference in a footnote, and the export keeps it in its own column. "km by recuperation" uses the gross rate (used + recovered per km), like the charge-based tile. The car's 30-day value on the live card is labelled as the car's.
- **The vendor's day ends at midnight in China.** The XPENG report cuts its days at midnight UTC+8 — 17:00 here in winter, 18:00 in summer — and writes a day in the evening (about 20:40–22:20 local). Measured on a real car: 57.1 km in the report against 95 km on the odometer for the local day, but ≈ 57–60 km from 17:00 to 17:00. Each vendor day is now split at local midnight by the odometer (drive and recovered energy by the kilometres on each side, parked energy by the hours) and the two parts are added to the local days they belong to; nothing is dropped or counted twice. Without odometer readings around a boundary the vendor day stays whole and the day shows the hours it covers.
- **Provisional days.** A local day needs two vendor days, so it is marked *provisional* until the second one is in: odometer kilometres of the whole day straight away (live), energy so far ("up to 17:00"), no average. When the next report arrives the day recalculates itself and the mark disappears. Summaries and charts add up finished days only.
- The report is also fetched at 23:20 (besides 07:40 and 21:40), so a vendor day written late in the evening completes yesterday the same night.
- *Add XPENG* → *Live values*: while *Take over* is locked, a line below it says why ("First choose the files", "First tick the box"), in all six languages.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.224 (2026-12-07)

### Added

- **Live values set up with a file picker**: in *Add XPENG* → *Live values* the xpengtoolkit way is now three steps — *Choose files* (or *Choose folder* on a computer; a zip or tar works too), tick *I have stopped the Home Assistant integration*, *Take over*. The browser sends only file names the tracker knows; the server collects them by base name from folders and archives (links, oversized entries, broken archives and packed bombs are refused within fixed limits, nothing is written to disk unsealed, `xpeng_api.py` is parsed, never executed), checks the whole set before it stores anything, names missing files in plain words, stores profile and sign-in sealed, switches the car to the live access and asks for a first refresh. Home Assistant's `core.config_entries` works as well; with several XPENG entries the one matching the car's VIN is taken. The shell commands stay, folded away under *For advanced users*.

### Changed

- **The sign-in window is part of the Docker stack**: the compose file runs `ev-signin-helper` by default (it idles as a small web server; the virtual screen and browser start only for a sign-in), so signing in for the energy report is two taps — *Add XPENG*, *Open sign-in window* — plus XPENG's own puzzle, with no command. The updater keeps it running and updates it with the app; older compose files that keep it in the profile `signin-helper` are still started on demand and updated when present. When the service was removed on purpose the updater reports that, and the page says so instead of offering a button. The installer restarts the updater after fetching its script, so a re-run takes effect at once.
- "Add XPENG" without commands in view: when the sign-in window cannot open here, the page names the case in plain words (installation without Docker, installation older than the window, window switched off) and keeps the installer line and the compose command folded under *For advanced users*. The fallback "take over a sign-in from another computer" is always folded and worded without technical terms, in all six languages.
- The two live-value ways sit one below the other, the xpengtoolkit card split into explanation and form, so no card stands next to an empty one at desktop width.

### Fixed

- **Every figure about a car now comes from that car.** With two cars in one installation (one archived), the new car's "CO₂ saved vs. a combustion car" chart divided the old car's odometer by the new car's charged energy and showed about 15 t saved after a few hundred km, so the battery break-even read as reached. Each month now counts the km the month's charges paid for (charged kWh × the car's own km per kWh) × the car's own fuel-car reference, minus the CO₂ of that electricity.
- **Battery production CO₂ per car and cell chemistry**: the break-even line is the car's own pack (gross size when known) × its own kg CO₂/kWh, or a documented default when none is entered: LFP 75, NMC 85 kg CO₂e/kWh (unknown chemistry: NMC, labelled as assumed), instead of a flat 100 for every car. Below the chart a line names the battery figure, its source and what is left to offset, with roughly how many km that takes at the average so far; the sources (IVL 2019, Nature Communications 2024, a 2026 LFP pack life-cycle study) are in its tooltip and in the settings hint. The settings field said g/kWh while the value was kg/kWh; the label now says kg/kWh.
- **Recuperation from the car's own data**: a car with a vendor energy report takes its rate from it (recovered energy ÷ km of the last 30 days with a drive, implausible days left out) and keeps it current after every import and on start. A value typed into the vehicle settings is never overwritten. Without a counter, report or setting the default is 20 % of the car's own consumption, not one particular car's 0.086 kWh/km, and a rate measured on another car (an archived one) is no longer shown for this one.
- **Kilometres while tracked, not the odometer**: consumption, recuperation and "km by recuperation" divide by the km driven since the car's first odometer reading, with the energy still stored in the battery left out (state of charge at both ends). A car whose tracking began at 56 000 km showed 2.8 kWh/100 km; with too few charges between two readings the tiles show "—" with a hint instead of an impossible value. Cost per 100 km covers all recorded charges over the km they paid for. Charge cycles count the energy that reached the battery (losses left out). The odometer tile shows the newest reading, including vehicle syncs.
- Highlights (cheapest / most expensive / biggest charge, longest trip, longest stop), the PDF report, the range calculator, the vehicle history range switch, the "my position" button and the sync status follow the vehicle picker instead of mixing in other cars, an archived one included; Report → "All" starts with the selected car's first entry. In the fleet view a month's km is each car's own odometer span.
- Settings that only describe the primary car (the flat legacy settings) no longer answer for another car: an archived first car no longer reads the new car's values, and a second car without a capacity no longer gets the primary car's battery. A fresh install no longer shows one particular car model as its default vehicle name.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.223 (2026-12-07)

### Added

- **XPENG (live), experimental and unofficial**: a new brand that reads an XPENG car from the XPENG app's own cloud, without Home Assistant, with a second XPENG account (XPENG allows one app session per account, so the phone keeps the main one). It delivers state of charge, range, odometer, plugged in / charging, charging power, voltage and current, and the position with the time of its last valid GPS fix: a fix the car marks invalid keeps the previous position and its age. Values come from the car's live feed while it is awake and from the cloud's last known state while it sleeps (every 5 minutes while driving or charging, hourly while parked, and only while the feed is older than 5 minutes; an older snapshot, door/window/mode sections and a range in a different standard are never merged over newer values). Changes of plug, charging or driving ask for an immediate sync, so charge detection, parking events and the trip log follow within seconds. Strictly read-only: the connector only subscribes and its client cannot publish, so it can neither send a command nor wake the car. The sign-in renews itself silently; when XPENG ends it for good the account is marked once, the sync pauses this car instead of retrying every tick, and Settings shows *Please sign in again* with a button. No XPENG certificate, key or app constant is part of the project or the image: an install imports them from its own xpengtoolkit installation (`python3 -m services.xpeng_app_profile import-xpengtoolkit`, the integration's file is parsed and never executed) and keeps them encrypted next to the database, as is the sign-in of the second account (`python3 -m services.xpeng_app_accounts import-ha|import-xpengtoolkit --move`, `switch-back` returns the car to its previous source). The protocol was learned from xpengtoolkit (MIT, credited in THIRD-PARTY-NOTICES.md). All six languages.
- **The sign-in window of "Add XPENG" starts by itself**: one tap on the sign-in button and the updater sibling downloads (once) and starts the sign-in helper while the page shows the progress; it is stopped again after the sign-in, a cancel, or 30 minutes without use. The app only drops a fixed marker file into the updater's inbox; the updater never reads its content. Installs whose updater predates this keep the manual line or the sign-in file upload.
- **"Add XPENG" explains the live values too**: below the energy report sits a short section *Live values (charge level, charging, trips)*. It says why these need a second XPENG account (XPENG keeps one account signed in on one device, so the phone would otherwise be signed out), lists the three steps to prepare that account (create it with a new e-mail, share the car with it as a co-user in the XPENG app, sign in once), and offers the two ways to connect it: through Home Assistant, or by taking over an existing xpengtoolkit sign-in (the second account's password never reaches the tracker). No technical terms, all six languages.

### Changed

- "Add XPENG" texts in all six languages without technical terms (no container, helper, session or cookie); every error message says what to do next.

### Fixed

- Settings no longer reopens the car wizard on every visit for a car whose connection needs no password (a Leapmotor Mate without a Mate password, XPENG (live)): a car counts as connected when it has everything its brand needs, not only when a password is stored.
- **Trips from a source that reports about every ten minutes** (the XPENG integration in Home Assistant is one) come out as whole drives. Replayed on a real afternoon that showed as nine pieces ("work → work", "city → city" …, arrival at home missing): it is now four trips — work → home, home → city *via work*, city → a second stop 2 km on, that stop → home.
  - A drive that passes a saved place (home, work, favourite) with only one poll there, the next one already further on, stays one trip; the trip log names the place under the destination ("via Work"). Street names on the way are not listed. Only for cars without their own trip source.
  - The departure of such a car is the last moment it was seen standing at its stop (an unchanged poll or the last row at the stop's odometer), no longer the first poll that already shows it kilometres away with a fresh fix — measured: up to ten minutes of driving were booked as parking.
  - The state of charge at that departure counts as measured when the car was seen standing, unchanged, until then (an unchanged poll writes no row but proves nothing changed), instead of falling back to an estimate because its row is older than 30 minutes.
  - A stop that only has the coordinate frozen since the previous stop stays "unknown location" (editable in the trip dialog) instead of repeating the previous place.
- A charge's loss is always measured against the battery of the charge's own vehicle. A vehicle without a capacity entered no longer borrows the capacity of another vehicle (it used to take the first one, even an archived one): it uses the install-wide setting instead. This was the cause of a new car's first charge showing a loss of 33 % instead of about 17 %.
- A stored loss no longer goes stale. When the kWh figure of a charge is replaced (metered value taken over from the wallbox or the entry edited), the SoC corrected, the vehicle or the charge type changed, and the loss field was not retyped, the loss is derived again from the new figures. Applies to the edit form, the spreadsheet import and the wallbox adoption (and its undo); a loss typed by hand still wins. Setting the type of several charges at once and the PV price now use each charge's own battery.
- Charges up to 100 % on an LFP battery show their loss as "≈" with a hint: near 100 % the displayed percentage says little about the energy that went in, so the value is only a rough one.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.222 (2026-12-07)

### Changed

- Report → Energy per day: two or more parked days in a row are folded into one line of the daily log (date range, number of days, parked energy in total) instead of one card per day.

### Fixed

- Money amounts follow the page language everywhere (dashboard tiles and tables, highlights, chart axes and tooltips, report overview, charge input, history list): German, French, Spanish and Italian show "55 €" and "0,30 €/kWh", Dutch "€ 55", English "€55" — via `Intl.NumberFormat` in the browser and the same patterns on the server (`money()` in templates), instead of a fixed currency prefix.
- Phones with a high pixel density (WebKit): charts showed axis labels about three times too large and no line or bars, or stayed empty. Measured: a chart whose pixels change at the moment it scrolls into view is shown at the wrong scale for a fraction of a second, and a forced redraw on visibility makes it worse. The vehicle history plots (battery, range, odometer) and the "consumption by outside temperature" scatter on Report → Energy per day are now drawn as SVG (axis ticks keep the decimals their step needs, e.g. 17.5 / 20.0 / 22.5). All other charts load shared settings (`static/js/chart-setup.js`): fixed-height boxes, one resize after the page has settled instead of one per layout step, a size check when a chart becomes visible that never repaints a chart whose size is right, axis and legend text capped on narrow screens, and no animation with reduced motion.
- Lines in bar charts (monthly average, trips, consumption) are drawn on top of the bars instead of half behind them, with a line as legend symbol instead of a grey box.
- The price axis of the report no longer prints every value twice (0,33 € 0,33 € 0,32 € …); it uses three decimals when the step needs them.
- The "Charging costs" tile now carries the monthly average as a sub-line, so it is as tall as the tiles next to it on a phone; the four overview tiles of the report keep equal heights in a row.
- A negative CO₂ saving reads "0.9 % more than a combustion car" instead of "-0.9 % less than a combustion car".
- The consumption unit (kWh/100 km) no longer breaks inside the unit on narrow screens.
- The sign-in assistant's list of what is fetched names distance and consumption without a fixed unit, so it reads right in miles mode too.
- **A drive with a frozen GPS position is one trip again.** Some sources only take a GPS fix while the car is parked (the XPENG integration in Home Assistant is one): during a drive the coordinate stays at the spot the car left, with an honest fix age that is still under half an hour for the first 30 minutes, while the odometer keeps climbing. The trip log read every 10-minute poll with a higher odometer at that "unchanged" spot as an arrival and a new stop, so one 22 km drive home showed up as three drives "work → work" (4 + 14 + 4 km), and the arrival at home was never recognised although the next poll carried a fresh fix there. Now, for every source:
  - A position is only fresh if it is newer than the car's latest movement: a fix taken before the last poll that still showed the old odometer, a coordinate unchanged to the metre across an odometer advance, or (Home Assistant) a fix older than the odometer's own last change is treated like no position at all, whatever its age. Home Assistant readings now record when the odometer last changed (`odometer_changed_at` in the raw data).
  - While the odometer keeps climbing, the car is driving: a stop that was never seen standing (no poll at the same odometer at least 5 minutes after the arrival) and is followed within 20 minutes by a further odometer advance moves along with the car instead of becoming a stop of its own. Cars whose manufacturer reports trips keep their trip reconcile exactly as before.
  - The drive ends when the odometer stands; the destination is the first fresh fix after that, stamped onto the stop when it arrives. A position from before the drive never names a stop or a favourite place, also not in the self-heal of unknown stops.
  - When the position cannot be trusted, a stop ends at the last poll that still showed its odometer (cars without their own trip source), not hours earlier at its last fresh fix.
  - A drive whose departure sits on that last poll takes the poll's state of charge as its start value, so its consumption is measured instead of estimated when the car wrote no row for a while before.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.221 (2026-12-07)

### Added

- **"Add XPENG"** (Settings → Manufacturer's energy report, or `/xpeng/connect`): an assistant that connects the tracker to XPENG's daily energy report without any command line. It explains what is read (only the daily energy report, read-only, no commands to the car, the password is never stored) and that the phone app stays signed in, then opens a **sign-in window**: XPENG's own sign-in page in a real browser, shown inside the tracker through a remote screen, where the driver types e-mail and password and solves XPENG's slider puzzle themselves (there is no captcha solver). On phones a text field sends the typed text into the window. When the sign-in is done the tracker takes over the web session once, asks which car if the account has several, and closes the window. All six languages.
- **Optional sign-in helper** (`login_helper/`, image `ghcr.io/robeertm/ev-charge-tracker-signin-helper`, compose profile `signin-helper`): the small browser container behind the sign-in window, kept out of the main image so installs that do not need it stay small. Off by default; `docker compose --profile signin-helper up -d` switches it on. It publishes no port, runs as an unprivileged user with a read-only file system and no capabilities, its browser may load only XPENG's sign-in and report pages and the puzzle provider (other hosts are refused and named in the status), and its screen reaches the driver only through the tracker: noVNC files and a WebSocket pass-through that needs the short-lived token of the running sign-in and the tracker's own origin. One sign-in at a time, ending by itself after 15 minutes. Without the helper the assistant names the one command that adds it and offers the fallback below. The in-app update button updates the helper together with the app when it runs; the assistant says when the two versions differ. Each release publishes a helper with the same version, and `promote.yml` starts it before moving its `latest`.
- **The tracker fetches the energy report itself**: a loop in the app reads every connected account twice a day (07:40 and 21:40, shifted by up to ten minutes per account) — all listed days the first time, then new days plus the last three, which XPENG corrects after late uploads — and stores them through the same import as `POST /api/energy-days/import`, one row per vehicle and day. Several accounts and cars per install. When the session has expired it tries one silent renewal; if that fails the energy page and the account card say "Sign in again" with a button to the assistant, and nothing else (no repeated alarm). "Fetch now" and "Remove connection" per account.
- Sessions are stored **encrypted** (`services/session_vault.py`: Fernet, key in `data/.session-vault.key`, mode 0600, outside the database), reduced to XPENG's cookies, and never written to a log or an export; a database copy alone does not reveal them. A lost key only means signing in again.
- Fallback without the helper: upload a session file (`xpeng-web-cookies/1`, as written by a browser sign-in tool) in the assistant, or pipe it in on the host — `docker exec -i <container> python3 -m services.xpeng_session import --vehicle-id N < cookies.json` (read from standard input, never from the command line; also `list`, `run`, `remove`).

### Changed

- `tools/xpeng_energy_fetch.py` keeps its command line but uses the shared report client `services/xpeng_web.py` (install both files side by side). It stays as the path for installs that keep the session outside the tracker.

## v3.0.220 (2026-12-07)

### Added

- **Dashboard by capability**: which cards and tiles the dashboard shows is decided per car from what its data source can deliver and what it has actually delivered (`services/vehicle/capabilities.py`: declared feature matrix of the connector plus observed data, e.g. live state of charge, 12 V battery, state of health, regeneration, position, charges, trips, daily energy report). A car read through Home Assistant no longer shows the tiles of a manufacturer cloud it never had (12 V, tyres, doors, charge limits …), history plots without any value are left out, and the remaining plots and the map always fill their rows (no half-empty row, no hole). A car without a daily energy report keeps its dashboard as before.
- **Energy card on the dashboard** for cars with the manufacturer's daily energy report: the newest reported day (today, yesterday or last reported day) with kWh/100 km, distance, total energy, driving, parked, recovered and outside temperature, next to a small 30-day chart of driving and parked energy with the consumption line. Drawn as inline SVG on the server (no canvas). "Details" opens the full analysis. In the fleet view each car with a report gets its own card, labelled with its name.
- **Report → Energy per day** (`/report/energy`): the energy page is now a tab of the report (tabs "Overview" and "Energy per day"), with a comparison against the period before (shown only when the previous period is covered to at least 80 %), a month-by-month table and a CSV export of the selected range (`/report/energy.csv`). The dashboard card, the report and the export use one window function, so all three show the same numbers. The old address `/energy` redirects permanently; the separate menu entry is gone.
- Demo data (`tools/seed_demo.py`) includes 60 days of an invented daily energy report.

### Changed

- For a single car with a daily energy report, the consumption, recuperation and "km by recuperation" figures on the dashboard come from that report (labelled "by vehicle · since …") instead of being derived from charges, so they agree with the report page. The monthly "consumption vs. temperature" card and "recuperation by period" give way to the energy card for such a car; every other car keeps them.
- Numbers on the dashboard, in the energy card and on both report tabs follow the page language (the report overview always used German separators before) (decimal comma and thousands point in German, French, Spanish, Italian and Dutch; English as 1,234.5), including chart legends, the range calculator and the highlights. Time axes of the history plots use 24-hour times and day.month dates. Cards in one row of headline figures have equal heights.
- Energy card and report page follow the distance unit: in miles mode distances, speeds and kWh/100 mi are converted from the vendor's kilometre figures (texts use the unit tokens instead of a fixed "km").

### Fixed

- Recuperation by period: for a car without metered regeneration from the vehicle API the "Total" column showed 0 while the periods showed the trip-based estimate; it now shows the estimate's sum too (the headline recuperation figure is unchanged, the estimate is not counted twice).
- The range calculator no longer ends in a dash when no outside temperature is known.
- A day with less than 1 km no longer shows a consumption of 0.0 kWh/100 km in the energy report.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.219 (2026-12-07)

### Fixed

- Home Assistant connector: the vehicle card title no longer shows the raw entity prefix (`xpeng_g6`). It uses the device name from the entities' friendly names (`XPENG G6`), or a readable form of the prefix. Applies to every brand connected through Home Assistant.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.218 (2026-12-06)

### Added

- **Energy per day** (new page `/energy`, shown in the menu once data exists): the manufacturer's own daily energy report — consumption while driving (kWh/100 km), distance, total energy split into driving and parked, recovered energy, average speed and average outside temperature — per day, with 7/30/90-day and all-time totals, a stacked chart of driving vs. parked energy with the consumption line, consumption against outside temperature with a trend ("about x kWh/100 km more per 5 °C colder", needs at least five driving days of 5 km or more), where the energy went (drive system, climate, seat heating, 12 V top-up, other …) and the daily log (cards on phones, table on wider screens). All six languages.
- `POST /api/energy-days/import`: per-day figures from a helper outside the container, behind a token of its own (`python3 -m services.energy_import_token new|off|status`, stored as a SHA-256 hash, 404 while no token exists, shares the failure brake of the read-only endpoint). One row per vehicle, day and source (`energy_days`, unique), so a day imported again updates instead of duplicating — the manufacturer corrects the last days after late uploads. The helper also reports whether its sign-in still works; an expired sign-in shows a notice on the page, a helper that has not reported for 36 h shows that the figures are the last known state.
- `tools/xpeng_energy_fetch.py`: reads the XPENG car-owner web energy report (day list and day detail) with the owner's web session and posts the days to the tracker. Standard library only, read-only, never logs cookies, VIN or positions; the session file stays on the machine running the helper and is never sent to the tracker. Fetches every listed day on the first run and the newest three days on every later run, tries one silent renewal through the sign-in service when the report session has expired, and runs an optional notify command once per expiry. Account, vehicle and tracker are parameters. Secondary (shared) XPENG accounts do not receive energy data from the manufacturer, so the owner account's web session is needed.

## v3.0.217 (2026-12-06)

### Security

- Every response now carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: same-origin` and a base Content-Security-Policy (`frame-ancestors 'self'; base-uri 'self'; object-src 'self'; form-action 'self'`). Framing is limited to the app itself (not denied outright) because the OBD page previews its own certificate PDF in a frame; `object-src 'self'` for the same reason (the PDF viewer counts as a plugin). The referrer policy is `same-origin` so form posts keep their origin check. No `script-src` yet: pages use inline scripts. A route that sets one of these headers itself keeps its value.
- The session cookie is `HttpOnly` and `SameSite=Lax`; `Secure` stays off because instances are also served over plain HTTP inside a private network. `tests/test_security_headers.py` guards headers and cookie flags.

## v3.0.216 (2026-12-02)

### Changed

- Faster dashboard and driving log with years of data (measured on five years of invented data, server time per page): driving log about 10 s to 1 s, dashboard about 9 s to 4 s, charge list 1.5 s to 0.3 s. The trip feed is computed once per request instead of two or three times, the sync lookups read only the two columns they need and are indexed once instead of per trip, and the parking-event search for SDK trips no longer scans the whole timeline per trip. Pages render the same numbers (byte-identical output apart from clock text).

### Fixed

- README screenshots renewed against the current interface (phone table scroll shadow, full charge location in the history, contrast-corrected colours, focus ring): all desktop views and eleven phone views, re-shot on the seeded demo data in WebKit (1920x1080 and 390 px). The driving-log pictures are kept as they were.

- PDF report: the driving-log table no longer runs past the right page edge (columns summed to 210 mm on a 190 mm page), chart headings no longer sit alone at the foot of a page with the chart on the next, maintenance types are translated instead of showing raw identifiers, and an unknown trip place prints as a dash. `tests/test_report_pdf_layout.py` guards all four.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

### Added

- `tools/perf_measure.py` (page load at 390 px in WebKit, throttled link, median of N runs) and `EV_SEED_DAYS` for `tools/seed_demo.py` (five-year fixture). `tests/test_trips_speed_same_numbers.py` proves the indexed lookups equal the linear scans.

## v3.0.215 (2026-12-02)

### Added

- WCAG AA contrast test (`tests/test_contrast_aa.py`, `tests/contrast_lib.py`): every visible text on all main pages, light and dark, must reach 4.5:1 (3:1 for large text).

### Fixed

- Contrast in light and dark theme: status text colours (success, warning, info, primary, danger), muted outline buttons, pagination, log timestamps and filled badges now reach AA through shared design variables in `custom.css`; vehicle badges pick black or white text from the chosen colour. The yellow/cyan charge-type badges take dark text.
- Keyboard focus is a solid 3 px ring in both themes instead of Bootstrap's faint glow.
- Price scatter chart tells AC, DC and PV apart by marker shape (circle, triangle, diamond) as well as by colour; the legend shows the shapes.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.214 (2026-12-01)

### Added

- Migration rehearsal (`tests/test_db_migration_old_releases.py`, part of the image gate): databases of v3.0.190, v3.0.196 and v3.0.199 (invented rows, `tests/fixtures/old_db/`) are lifted to the current schema through the real start-up migrations. It checks record counts, kWh and cost per month, the start/end minute columns (empty stays :00, only an exact marker fills them), car assignment, that a second start changes nothing, and that the previous release still starts on an already migrated database (rollback).
- Updater proof test (`tests/test_update_rollback_datenerhalt.py`): a package without `app.py` or a corrupt ZIP changes nothing; a package whose code never boots is rolled back to the previous files after the boot attempts, with backup, marker and rollback record checked; charges, trips and tariffs in the database stay identical. Runs against a throw-away install directory only.
- Cross-language overflow test at 390 px (`tests/test_i18n_overflow_390.py`): opens the label-heavy pages and every dialog in WebKit in all six languages and fails on sideways scrolling, elements past the right edge, or clipped text.

### Fixed

- Charges, synced readings, parking events, trips and maintenance entries that carried no car (written by an older release after a rollback or by an old import) are now given the primary car on every start instead of dropping out of the per-car views.
- The spreadsheet import file picker label no longer cuts off its text at 390 px in long languages (it wraps instead).
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.213 (2026-12-01)

### Fixed

- Error and empty states now read as plain sentences with a "what now?" in all six languages: manufacturer connection unreachable / sign-in expired / rate-limited, failed file import, server unreachable, and a period without charges. No status codes, stack traces or raw JSON reach the page any more (new `services/friendly_error.py` for server messages, `evFriendly`/`evHttp` for fetch failures in the browser).
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.212 (2026-12-01)

### Added

- tools/layout_ausnahmen.json: documented, justified exceptions for the layout measurement (maps, repeated table labels, in-row switches, inline links). With it a measurement of all pages at 390/1512 px, light and dark, reports no open findings.

## v3.0.211 (2026-11-30)

### Changed

- Dependencies: SQLAlchemy 2.0.36 -> 2.0.58, pandas 2.2.3 -> 2.3.3 and entsoe-py 0.6.11 -> 0.6.19 (same major version each; the other pins were already current). The image resolves cleanly with all vehicle connectors (`pip check`), and the audit of the resolved set reports only the PyJWT and oauthlib findings that stay accepted in `security-exceptions.json` until the VAG connectors lift their `pyjwt~=2.13.0` / `oauthlib~=3.3.1` pins (latest connector releases re-checked). Major jumps (pandas 3, SQLAlchemy 2.1, gunicorn 24+, entsoe-py 1.0, pycryptodome 4) are deliberately not taken here.

### Fixed

- Phone: wide tables (charges, maintenance, trips) show an overlay shadow on the right edge while more columns are hidden by sideways scrolling; the select-all checkbox is 44 px.
- Charge history: the location name is no longer cut short when there is room.
- Settings: the companion app link shows "GitHub" instead of the repository path.
- Report: chart pixel ratio is set explicitly (guards against doubly scaled charts in some WebKit builds).
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

### Docs

- `docs/awesome-ev-charging-evaluation.md` translated to English; internal references removed.

## v3.0.210 (2026-11-28)

### Tests

- Test gaps closed in the modules that write or rewrite data and compute money/energy: `tests/test_import_csv.py` (CSV import: parsing, modes, backup, preview == import, vehicles; `import_gsheet.py` 21 % -> 78 %), `tests/test_stats_money_energy.py` (summary, monthly and yearly roll-ups, grant payouts, AC/DC, per-vehicle scoping; `stats_service.py` 52 % -> 62 %), `tests/test_trip_reconcile.py` (nightly alignment of parking events with the cloud trips, synthetic stops, daily gate; `trip_reconcile.py` 6 % -> 94 %). Each guard was checked against deliberately broken code.
- Full test run 11:45 -> 6:57 min (`-n 2`, loaded machine; CPU time 346 -> 240 s), same 1103 tests and assertions. The read-only API tests build the seeded data folder once and copy it per test instead of starting the app to seed it every time; the browser tests share one browser per file.
- Browser tests no longer wait a fixed 1.5-2 s after a click or form submit; they wait for the response, the navigation or the page's own "done" state, so a loaded machine cannot make them fail.

### Fixed

- CSV import (Settings > Database): imported charges now belong to the selected vehicle. Before, they were stored without a vehicle and stayed invisible in the per-vehicle dashboard and statistics until the next restart.
- CSV import: de-duplication and "replace" only look at the selected vehicle's charges; with two cars, importing one car's file no longer treats the other car's equal charge as a duplicate, and "replace" no longer wipes the other car's charges.
- CSV import, "replace" mode: when the database backup cannot be written, nothing is deleted any more (it deleted first and reported no backup).
- CSV import preview in "replace" mode counted a row repeated inside the file as an insert although the import skips it; the preview now matches the import.
- CSV import: numbers like `1,234.56` (English thousands separator) were read as empty; they are now read as 1234.56.
- Maintenance list: the type badge showed the stored key (for example `cabin_filter`); it now shows the translated type name in every language. The demo dataset uses real types.
- Settings on a phone: the SSL mode buttons wrap instead of widening the page (French and Dutch texts overflowed the card by up to 34 px); the modal close button and the narrow "All" and CO2 buttons reach 44 px.
- Settings on iPhone (WebKit, 390 px): the page scrolled sideways by about 100 px because the "import mode" select in the database card sized itself to its longest option; it now clips inside its box.
- Settings: the language select no longer cuts "Automatic (browser) (...)" short.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.209 (2026-11-26)

### Browser libraries are served by the app; third-party notices

- **No page loads a script or stylesheet from a CDN any more.** Bootstrap 5.3.3, Bootstrap Icons 1.11.3 (with its font files), Leaflet 1.9.4 (with its marker images), Leaflet.markercluster 1.5.3, Chart.js 4.4.6 and the Chart.js date adapter 3.0.0 now live under `static/vendor/`, in exactly the versions the pages referenced before, each with its licence file. All templates point there. The pages work without a connection to a CDN and no third party learns who opens them. Map tiles are still fetched by the browser from the OpenStreetMap tile servers; the README now says so.
- **Guard.** `tests/test_no_external_assets.py` fails when a template or stylesheet references a script, stylesheet, font or image on another host, or a vendored file is missing.
- **Third-party notices.** `THIRD-PARTY-NOTICES.md` lists every Python package (requirements, vehicle connectors and what pip installs for them), the bundled browser libraries and the container base, with licence texts. `scripts/drittlizenzen.py` generates it; `tests/test_third_party_notices.py` fails when a requirement or vendored library is missing from it. The container image carries the licence and the notices under `/usr/share/doc/ev-charge-tracker/`.
- **README: "Network connections".** Replaces the claim of a purely local app with the list of connections that remain (map tiles in the browser, Nominatim, Open-Meteo, ENTSO-E, Open Charge Map, GitHub update check, notification channels, vehicle connectors), what is never sent, and the fact that the update check has no off switch in the settings.

## v3.0.208 (2026-11-23)

### Test suite: the night-maintenance test no longer depends on machine load, slow setups shortened

Tests only, the app is unchanged.

- `test_06_nachtwartung_feuert_einmal` patched the global `time.sleep`, so any other thread sleeping during the test advanced its fake clock, and it joined a thread with a 20 s wall-clock limit. It now fakes the clock only for its own thread (stand-in for the module's `time`) and runs the loop inline, bounded by the fake clock itself.
- `test_units_miles`: the 12 report PDFs are rendered by two interpreters side by side (km / mi) instead of one after the other.
- `test_mobile_390`: waits for web fonts and a laid-out frame instead of a fixed second per page, and does not fetch map tiles (exempt from the audit anyway). All assertions unchanged.

## v3.0.207 (2026-11-23)

### Driving log: stays that were left as "Unknown location" although the syncs held a place

On one instance a few stays since the vendor library switched to its newer feed (v3.0.196) were still "Unknown location" after the self-heal. The coordinates were in the raw syncs, the address lookup was not at fault (every stay with a position had its address). The self-heal only looked at syncs inside the stay's recorded arrival-to-departure window. Those times are often the vendor's trip times, and the first sync that shows the car at the stay's odometer reading, together with the forced refresh holding the real GPS fix, can arrive a few minutes after the recorded departure. The self-heal saw nothing and left the placeholder.

- The odometer is now the boundary of a stay: syncs at the stay's reading count as evidence until the first sync that shows the car gone (at most 2 h past the recorded departure; without an odometer reading nothing past the departure counts). The proof rules themselves are unchanged (a fresh fix, an observed feed update, or a feed that proved itself for that car; echo and teleport guards stay).
- A stay labelled "unknown" that already holds a real position gets its label and an empty address slot, so the geocoder fills it.
- Missing stop addresses are now retried by the background maintenance loop (a few per pass, rate limited, back-off when the service fails) instead of only when the trips page is opened. A stop the geocoder cannot resolve no longer blocks the ones behind it.
- Stays that cannot be proven stay "Unknown location" on purpose: a feed position that equals the stop before, or a single feed reading of a car whose feed has not proven itself, could be a lagging cloud value, and a wrong place is worse than an honest gap.

No new texts, so nothing to translate. New tests: `tests/test_unknown_stop_window.py`.

## v3.0.206 (2026-11-22)

### Faster test run, faster certificate

Measured on a busy machine (`pytest -n 2`, lowest priority): the full run took 31 min before and 8.8 min after. The cause was the certificate PDF: every throw-away measuring page re-read six DejaVu font files (about 1.4 s each, 16 pages per report). Measuring pages now share the fonts of one earlier page; the page that is actually saved still loads its own, because saving subsets the font in place. A single certificate renders in a few seconds instead of minutes under load, and the certificate tests dropped from 386/258/242 s to about 10 s each. Output is unchanged.

Test setup: `tests/conftest.py` keeps every test file on one worker under `pytest -n N`. Some files are a story (a later test reads what an earlier one created), and the default distribution split them, which made the full run fail now and then.

## v3.0.205 (2026-11-21)

### Phone layout: touch targets and input size

A walk through every main page at 390 px and 1512 px (demo data, all six languages) found no sideways scrolling, but many controls below the 44 px touch size and a few inputs below 16 px (iOS zooms in on those). On phones everything tappable is now at least 44 px high: navbar brand, menu button, buttons (also icon-only ones), selects, text fields, settings tabs, page numbers, map zoom buttons, collapsible headings and the maintenance rows. Checkboxes and switches are 24 px. Coordinate fields inside small input groups (settings) and the log filters are now 16 px. Desktop is unchanged.

New test `tests/test_mobile_390.py` opens the demo installation at 390 px in all six languages and fails on page-wide sideways scrolling, targets below 44 px (checkboxes 24 px) or inputs below 16 px.

## v3.0.204 (2026-11-21)

### README screenshots renewed

The screenshots still showed the interface of v3.0.141 (version badge in the header, older settings, dashboard and charge form). All desktop (1920x1080) and phone (390x844 @2x) images except the driving log, the export/import page, the XPENG import and the Leapmotor (Mate) wizard were re-taken from a freshly seeded demo installation (`tools/seed_demo.py`, English). Only invented demo data is visible.

## v3.0.203 (2026-11-21)

### Security gate: first findings handled

The new image audit (v3.0.202) found known vulnerabilities and correctly held `:latest` back.

- **Fixed:** Flask 3.1.0 -> 3.1.3 (session cookie / `Vary` header advisories) and the image now upgrades `pip` itself during the build.
- **Accepted with an expiry (2027-02-21), listed in `security-exceptions.json`:** PyJWT 2.13.0 and oauthlib 3.3.1. Both come in only through the VAG connectors, which pin them (`pyjwt~=2.13.0`, `oauthlib~=3.3.1`) below the fixed releases; the findings concern JWK-set, HMAC-key-loading and server-side OAuth code paths the app does not use. They are re-checked when the connectors lift their pins.

## v3.0.202 (2026-11-21)

### Security gate before `:latest`

- The promote workflow now audits the packages of the published image for known vulnerabilities (`pip-audit`, via `scripts/audit_installed.py`) before `:latest` moves. Accepted findings go into `security-exceptions.json`, each with a reason and an expiry date (at most one year); expired or malformed entries do not count.
- Release gate: the maintainers' dependency and secret-history scan ran clean on the full history (no findings; unpinned requirement lines are only reported as hints).
- New test `tests/test_audit_installed.py`.

## v3.0.201 (2026-11-21)

### The six language files are checked for parity

A new test (`tests/test_translations_parity.py`, also run against the published image before `:latest` moves) requires that `translations/*.json` have exactly the same keys in all six languages, no empty values, and the same `{placeholders}` in every language.

- **One gap closed:** the hint under the reference-vehicle CO₂ field in the fleet settings lacked its `{u_co2_ref}` default value in French, Spanish, Dutch and Italian; all four now carry it like English and German.

## v3.0.200 (2026-11-21)

### A charge keeps the minute of its start and end

A charge that ran 13:05–13:52 was shown, and stored, as 13:00 to 13:00. It was reported on the Leapmotor (Mate) integration, but it was never specific to it: the charge entry only had whole hours (the CO₂ figure is worked out per grid hour), so every source — Mate, the automatic detection, the home-meter import, a data export, a spreadsheet, and the form you type into — lost the minutes. v3.0.197 only copied the real times into the note.

- **Two new, optional fields on a charge: the minute of the start and of the end.** The hours stay exactly as they were, so the CO₂ calculation, the matching of charges and every statistic work on the same numbers as before. A charge with no minute reads as `:00`, which is what it always was.
- **Filled by every source that knows the time:** Leapmotor (Mate), the automatic charge detection (from the sync times; a merged charge takes the end of the later part), the home-meter import, the data-export import and the Google-sheet / CSV import (`14:30` in the time column).
- **Charges already in the database:** the ones filed from Leapmotor (Mate) or from a data export carry their exact window in the note; their minutes are read from it once, on the first start of this version. Nothing else is touched, and a charge you typed by hand stays at `:00` until you set a minute.
- **Forms:** the new-charge dialog, the edit page and the history edit dialog have a minute field next to every hour (`13 : 05`) instead of an hour list that claimed `13:00`. The new label is translated in all six languages. Clearing an hour clears its minute, and a value outside 0–59 is dropped.
- **Where the time shows:** the charge API (`start_clock` / `end_clock`), the read-only API (start and end now carry the minutes), the spreadsheet export and import (two new columns; an older file without them leaves the minutes alone, and the range 0–59 is checked), the import preview and the pick list for a home-meter reading.

17 new tests (real app, temporary database): every source above, a charge over midnight, an install from before the columns, the forms, the APIs, the spreadsheet round trip; without the change all 17 are red. The spreadsheet route test builds its new row from the column list instead of counting semicolons.

## v3.0.199 (2026-11-19)

### Leapmotor (Mate): trips show their end, their SoC and their places

From the first real B10 trip filed via Mate: start time and distance were right, but the trip details had no end time (so the duration could not be checked), no SoC and no start/destination.

- **End time and duration.** Nothing was lost — a filed trip keeps its start and duration, and the end follows from both — but it was printed nowhere: the trip list showed only the departure, and the details dialog loaded both ends from parking events, which a trip without GPS does not have, so it opened empty. The list now shows the arrival and the duration under the departure (`→ 14:51 · 27 min`, with the date when the trip ends on another day) for every trip whose source reports start and duration (Leapmotor Mate, the car's cloud, a vehicle data export). A trip built from GPS stops shows the duration when the car's cloud has one; its arrival is when the next sync saw the car, often well after it parked, so it is not printed as an end time. The details dialog fills a side without a parking event from the trip itself: its start or end time, the place name and the SoC. Saving works as before (it creates the two stops at exactly these times).
- **SoC.** Mate's trips export carries the SoC at start and end; it was read and dropped when filing. Trips keep both now (two new, empty-by-default columns on the trip table, added by a migration that runs after the older trip-table rebuild, so an old install keeps them) and the list shows the SoC used, as for trips built from GPS.
- **Start and destination.** Mate's export names both places as text (`start_place`, `end_place`; no coordinates). They are read now (cut to 120 characters; a missing or renamed column is simply empty) and shown instead of "Unknown location". A stop the parking history already knows keeps its own place; Mate's text is the fallback. Without coordinates these trips still do not appear on the map.
- **Trips filed by v3.0.197/198** get their empty SoC and place fields filled on the next sync. A value already there is never overwritten, and a trip from another source is not touched.
- **The tooltip over a trip named the wrong source.** It said "direct from the Kia/Hyundai server" for every trip with cloud statistics. It now names where the trip came from: Leapmotor Mate, the Škoda server, or a vehicle data export (all six languages).
- **Trip CSV export:** a place name a spreadsheet would run as a formula (`=`, `+`, `-`, `@`) gets the usual leading apostrophe; place names can now come from outside.

12 new tests (end time and duration in the rendered list, over midnight, no poll time shown as the end of a GPS trip, SoC and places from a real import, escaped place text, back-filling older trips without overwriting, no back-fill from another source, the dialog fed from the row, an old install's trip table getting the columns, tooltips in all languages, the formula guard).

## v3.0.198 (2026-11-18)

### Fixed: a false "charging" flag no longer holds every update back

The charging guard (the Watchtower pre-update hook, the update button and the file updater) only looked at the age of the newest "charging" row. Kia/Hyundai library 5.2.0 reported "charging" on every cached status that carried a remaining-charge time, even with the cable out and the car being driven. Because SoC and odometer kept moving, fresh rows kept arriving and one install refused every update for a week.

- **The flag is now checked against the raw values that travel with it**, per vehicle. Any sign of a real charge (power above zero in the last three hours, or SoC rising while the odometer stands) keeps the gate shut. Four independent observations count against the flag: power reported as 0 on every flagged row of the last three hours, the vendor payload saying unplugged / connector not fastened, the odometer rising between two consecutive "charging" syncs, and SoC falling between them.
- **Conservative:** three of the four must agree to overrule the flag at once. After 24 hours of a flag without any sign of a real charge, two suffice if one of them is physical (driven, or no cable). Missing values are never evidence; mixed values keep the gate shut. Replayed against the history of the two affected installs, every real charge (AC and DC) stayed blocked and the false flag was overruled from its first drive on.
- **Every refusal and every overruled flag is written, with its reasons, to `charge_gate.log` in the data folder.**
- Every vehicle's newest row is asked now, not only the newest row of the fleet, so a newer idle row of a second car can no longer hide a running charge.
- The file updater asked a table name that does not exist and therefore never saw a charge; it now uses the same guard.

### Dependencies: every line is capped, the Kia/Hyundai floor is 5.2.1

- `hyundai-kia-connect-api>=5.2.1,<6` (5.2.0 carries the false flag above). Note: 5.3 already requires Python 3.13, so the 3.12 image resolves 5.2.x.
- Every requirement in both requirement files, the Dockerfile and the in-app installer is capped below its next major version (for 0.x packages below the next minor). A rebuilt image can no longer jump a major version unannounced, as the Kia/Hyundai library did on 2026-11-10.
- `scripts/check_dependency_bounds.py` fails the tests when a line has no upper bound or the installer and the image disagree; with `--installed` it lists what an image actually resolved. The promote workflow runs it inside the published image together with the connector tests before `latest` moves.

21 new tests; full suite 1105 passed, 33 skipped.

## v3.0.197 (2026-11-18)

### Leapmotor (Mate): trips in the trip log, real clock times on charges, honest sync message

Three findings from a real Leapmotor B10 on Mate 5.0.0:

- **The trip log stayed empty.** The log is built from GPS positions the tracker polls, and Mate's trips export has none (its charge export does). The finished trips Mate already lists are now filed as trip-log rows: date, start time, duration, distance and average speed, read on every sync (background and the trip log's "Sync now"). They show without start and destination, or with the ones the parking history can infer. A trip is filed once; a trip another source already has for the same time (vehicle cloud, data export) is left alone. Rows from impossible values (no distance, more than 3000 km, a drive over 24 h, still open) are skipped.
- **Charge times.** A charge row only has whole hours (the CO2 figure is calculated per grid hour), so a charge from 13:05 to 13:52 is stored as 13:00 / 13:00 — for Mate charges as for hand-typed ones. The exact times were already in the marker as Unix seconds; the note of every newly filed charge now also carries them readable (`13:05–13:52`, `(+1 d)` when it ends the next day). Charges filed earlier keep their marker, which holds the same information. Minutes in the database itself would touch the whole app and is a separate decision.
- **The "Sync now" message named the wrong brand.** The text shown on the trip log after a manual sync said the car's maker had returned no GPS position, whatever car was set up. It is brand-neutral now in all six languages. For a Leapmotor (Mate) car "Sync now" additionally files Mate's charges and trips right away and says what it found: trips in Mate's export, new trips filed, new charges filed — or that Mate holds no finished trip yet and that its trips carry no GPS position.

8 new tests (parsing guards, filing once, overlap with another source, two cars, the trip log showing the rows, clock text in the note, message texts in every language).

## v3.0.196 (2026-11-18)

### Fixed: Kia/Hyundai trips ended at "Unknown location" since 2026-11-10

The Kia/Hyundai library (5.x, picked up by the image build on 2026-11-10) now reads every EU car's cached status from the manufacturer's newer feed. That payload has no `vehicleLocation` block, and the connector never handed over the fix time the library had already parsed — so every sync was stored without a GPS time. For a car that normally sends one, a missing time is the cache-echo fingerprint, so the driving log filed every destination as an `unknown` placeholder. The forced refresh after a drive did carry a time, but the old raw-payload fallback read that feed's UTC clock as local time, so it looked an hour old (two in summer) and was refused as stale too. Coordinates were stored all along.

- **Connector:** passes the library's own parsed fix time on (`location_last_updated_at`), which knows which feed it read and on which clock. The raw fallback reads that parsed value first.
- **The newer feed's position never counts as a fresh fix.** Measured on live installs: right after a drive it often still reports the previous parking spot for up to two hours, its time keeps moving while the car stands (cloud contact time, not a fix), and it carries a wrong zone label. It gets no fix time at all, so a future library change cannot turn lagging positions into "fresh" ones.
- **Self-heal for the driving log** (`heal_unknown_stops`): every boot (last 45 days) and after every sync (last 3 days) the raw syncs of each `unknown` stop are read again. A stop gets its place from (1) a fresh GPS fix of the same stay, (2) a newer-feed position that changed while the odometer stood still (the cloud caught up), or (3) for a car whose newer feed has matched its own fresh fixes in at least 85 % of at least 10 recent comparisons, the feed position of the stay — never when it equals the stop right before (the lagging-feed echo). Every guard of the live upgrade applies (same odometer, agreeing fixes, no teleport echo); whatever fails one stays `unknown` rather than getting a guessed place. Only placeholders are touched; addresses come from the regular geocoder (rate-limited, cached, failed lookups retried with back-off).

15 new tests; the end-to-end one fails on v3.0.195 and passes now.

## v3.0.195 (2026-11-18)

### Leapmotor directly from Leapmotor Mate (experimental)

New brand **Leapmotor (Mate)** for owners who run the open-source self-hosted app *Leapmotor Mate* (for example as a container on a NAS) and have no Home Assistant and no MQTT broker. The tracker talks to Mate's own web server on the home network; nothing else is needed and nothing has to be installed.

- **Setup:** Mate's address (e.g. `http://192.168.1.20:4000`) and, only if one is set in Mate, its login password. *Test connection* says what Mate holds (charges, trips, latest SoC, odometer, charging right now) or explains what is wrong: wrong address or port, Mate refusing a non-home host name without a password, password missing or wrong, login brake after wrong attempts, Mate not set up yet, Mate in demo mode.
- **What is read:** Mate's finished charges and trips (the CSV exports Mate offers under its settings) and its charge-in-progress panel. These read what Mate has already stored, so polling never makes Mate call the manufacturer's cloud and never wakes the car. Nothing is written to Mate.
- **Status:** SoC and odometer as of the last finished drive or charge, with the time the car reported them; while a charge runs, charging state plus live SoC and power when Mate's panel shows them.
- **Charges are filed automatically** from Mate's own detection: start/end, SoC from/to, AC/DC, peak power, odometer, position, and energy in the order the owner can trust most (the charger's figure typed into Mate, then the wallbox meter Mate read, then the battery side the car reported, with a note saying which). Each filed charge carries a marker, so the same charge is never filed twice; a charge that overlaps one already in the tracker (typed by hand, from a wallbox, from an import) is left alone; new rows wait for review like every detected charge. For this brand the snapshot-based charge detection stands aside, so a charge is never counted twice.
- **Guards for the B10:** a SoC outside 0-100 % is no reading, an odometer of 0 or one running backwards is ignored, a "charge" whose SoC fell (vehicle-to-load) or that added nothing is skipped, an impossible peak power is dropped, a column Mate renames becomes a missing value rather than an error, and a Mate in demo mode is refused so a sample car is never filed as yours.
- Help texts and messages in all six app languages.

### Home Assistant route: vehicle-to-load power is never charging power

Leapmotor Mate's Home Assistant entities include `v2l_power` and `climate_power` next to `charge_power`. When the charging-power entity was missing, the word match took any power entity, and a positive power read as "charging": a car powering devices over V2L would have been booked as a charge. Power entities for V2L/V2H, climate, heater, motor, outlet and similar are now excluded. The Home Assistant route stays documented for owners who already run Home Assistant; the prefix help now points Mate users without Home Assistant to the new brand.

22 new tests run against a local stand-in that answers like Mate (invented data, no real car); the formats were also checked against Mate's own code running in demo mode.

## v3.0.194 (2026-11-11)

### Fixed

- The GitHub link in Settings > About showed a link text that did not match the repository it points to and carried a personal account name. The text now shows the real repository path.
- The "no private names" test now checks for forbidden identifiers without any local file: the repository carries only SHA-256 hashes of a few words that must never appear, and every word of every tracked file is compared against them. Previously the check depended entirely on a list kept outside the repository, so a fresh clone or CI run checked nothing and a missing entry went unnoticed. `EV_PRIVATE_NAMES_REQUIRED=1` turns a missing local list into a failure; `--hash <word>` prints the hash for a new entry.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.193 (2026-11-11)

### Import the XPENG data export (EU Data Act)

The export the manufacturer hands out under the EU Data Act (up to three CSV streams of raw signals, one row per second while the car is awake, 7/14/30 days up to yesterday, no GPS, about 340 MB a month) can now be uploaded and turned into trips and charges. New page `/data-act`, linked from Settings > Database.

- **Reading.** ZIP or CSV files, streamed to disk and read row by row with a progress bar; part files (`_part1`, `_part2`, ...) are joined in numeric order, duplicate seconds dropped, placeholder values ("signal not available") ignored. The upload is deleted after the analysis. Millions of rows run in seconds.
- **Charges** are found from the charging power (joined across the car's naps, split when the car drove in between): kWh as the integral of charging power (cross-checked against pack voltage x current), SoC from/to, peak and average power, AC/DC, odometer. Sessions the manual form would refuse as implausible are skipped.
- **Trips** are found from gear and speed within the awake periods: distance from the odometer, duration, average and top speed, SoC from/to, consumption and regeneration per 100 km from pack power.
- **No double counting.** Every imported charge carries a window marker. A charge or trip that overlaps one already there (an earlier export of the same days, a charge filed from live data, a trip from the vehicle cloud) is skipped, completed (only empty fields are filled, nothing the owner entered is overwritten) or extended (a longer window of the same session). Importing the same export twice changes nothing.
- **Safe.** A preview lists everything first; the database is copied before applying; the last import can be undone (new rows removed, completed rows restored). A VIN that does not match the chosen vehicle is refused unless confirmed.
- **Unknown layouts.** A file the importer does not recognise is refused with a clear message in the user's language, and the first rows (VIN masked) are kept in the data folder (`data_act/probe`) so the importer can be improved.
- All texts in the six app languages; distances follow the km/mi setting.

The layout was taken from the public descriptions of the export (file names, columns, units, placeholder values); no real export was at hand. The tests use synthetic files in that layout (20 new tests).

## v3.0.192 (2026-11-10)

### Home Assistant connector reads the community XPENG integration

For an XPENG G6 whose data reaches Home Assistant through the community custom integration (device named so that every entity starts with `xpeng_g6`), the connector now recognises that integration's entities and no longer has to guess:

- **Charging** comes from the integration's charging state (`Disconnected`, `Connected`, `Charging`, `Complete`, `Idle`, `Scheduled`). "Connected" now means a cable, not a charge. The compact layout's charging switch is used when present. A real charging entity always wins over the pack-current guess made for OBD dongles.
- **Data freshness** is the integration's own *last data update* (normalised to UTC), not the moment Home Assistant wrote the state, which keeps moving while the car's sign-in is lost. Without that entity the old behaviour stays.
- **Position time** is derived from the tracker's own fix age, so the parking-event freshness gate sees how old the fix really is.
- The sign-in flag and the integration's polling status are carried in the raw reading, so a lost account shows up next to the frozen values.
- Look-alikes are no longer picked: "range added by the last charge" is not the range, the charger's voltage and current are not the traction pack's.

28 new tests use entity ids, units and state words taken from the integration's code (version 0.6.44); every existing WiCAN and core-integration test still passes.

## v3.0.191 (2026-11-06)

### Commit identity check no longer hard-codes any personal data

The commit identity check (`scripts/check_commit_identity.py`) used to carry the maintainer's full name and mailbox form in its source.
It now knows only the GitHub handle and accepts any GitHub no-reply address (`<id>+<handle>@users.noreply.github.com` or `<handle>@users.noreply.github.com`).
Additional names that must not appear with a personal mailbox can be listed, one per line, in an optional file outside the repository (`~/.ev-tracker-maintainer`, or the path in `EV_MAINTAINER_FILE`); without that file, as on CI, only the handle is checked.
The tests use neutral example names and a temporary file.

## v3.0.190 (2026-11-06)

### The container image carries its own health check

The Dockerfile now declares a HEALTHCHECK on `/api/health` (every 30 s, 10 s timeout, 40 s start period, 5 retries).
Until now the check existed only in the bundled docker-compose.yml, so running the published image any other way (plain `docker run`, Portainer, a NAS interface) left the container without a health status.
The probe uses Python (the image has no curl) and follows `APP_PORT`, so a changed port does not make the container permanently unhealthy.
The compose file keeps the same values; a new test keeps both in step.

## v3.0.189 (2026-11-05)

### Export charges to a spreadsheet, edit them, import them back

Settings > Database exports charges as CSV (UTF-8 with BOM, semicolon, decimal mark of the app language) or XLSX, optionally for one vehicle or a date range.
Every row carries the stable charge ID; the history page's export button now hands out the same file, scoped like the table.
The new import matches rows by ID: rows without an ID become new charges, and only rows marked yes in the delete column are deleted. Rows missing from the file are kept.
A preview lists new, changed (field: old → new), unchanged and invalid rows (row number and reason) before anything is saved; applying re-checks that the data still matches the preview.
Checks: required fields, number ranges (kWh and costs not negative, start SoC not above end SoC, hours 0–23, coordinates), date formats, future dates, duplicate IDs and duplicate charges.
Cost, loss and CO2 are recalculated the way the edit form does; a changed date or start hour clears the grid intensity so the CO2 backfill fetches it again.
Before each import the database file is copied and all charges are written to a journal; "Undo last import" restores every charge the import created, changed or deleted.
Text cells starting with =, +, - or @ are prefixed with an apostrophe on export, so spreadsheets do not run them as formulas; the import removes the prefix again.
Writes need the web login like every other change, are refused without the page's own request header, and uploads are limited to 5 MB.
All texts in the six app languages. New dependencies: openpyxl and defusedxml (XLSX; CSV works without them).

## v3.0.188 (2026-11-02)

### Readable charge rows in dark mode, correct singular for the key hint, phone-friendly vehicle list

Charge-type row tints in dark mode now use muted dark tones, with readable secondary text and checkboxes.
The light theme is unchanged.
The key expiry hint says 1 day instead of 1 days in all six languages.
The vehicle list in settings turns into cards below the medium breakpoint, so no sideways scrolling is needed.

## v3.0.187 (2026-11-02)

### Pleos key expiry warning, car maker on the certificate, dark-mode buttons, quieter logs, all tests green

Pleos: the app now knows when a Pleos key runs out and warns on the vehicle list from 14 days before.
The date is read from Pleos, taken from the new "Key valid until" field, or estimated (marked approx.).
An expired key is reported as such in sync health and the stored sign-in state, not as wrong credentials.
The certificate and vehicle lists show the car maker instead of the integration name "homeassistant".
Dark mode: the certificate button on the OBD page and other outlined buttons and light boxes are readable.
The logs no longer fill up with database "Query.get() is legacy" warnings.
Tests: the 17 long-standing failures are fixed (outdated expectations, modules leaking between test files).

## v3.0.186 (2026-11-02)

### Battery certificate for packs without a BMS SoH: capacity estimate from wallbox energy, honest labels

LFP packs such as the 2026 XPENG G6 answer no SoH register and have no Ah/kWh
counters. Until now such a car got no certificate at all, and the message sent
the owner to an OBD dongle that cannot read a SoH from this pack either.
- New capacity estimate for cars without any BMS SoH: wallbox-metered energy
  x (1 - charging loss) / SoC lift. Only home charges with the meter's own
  reading (matched, not undone, >= 95 % covered, >= 3 kW where known), a lift
  of at least 30 points and not DC count; at least 5 of them, otherwise
  "too little data" and no figure. The loss is a stated assumption (12 %,

## v3.0.185 (2026-11-02)

### Home Assistant: detect charging and charge power from pack current, and stop trusting impossible odometer readings

A car that reaches Home Assistant through an OBD dongle (XPENG G6 over WiCAN) has no "charging" entity. The Home Assistant connector now recognises pack current, pack voltage and speed, and works out whether the car is charging: current of at least 1 A in the charging sense while the car stands still. Regeneration while driving has the same sign as charging and no longer counts. Without a speed entity the plug state, or two quiet polls with an unchanged odometer, must confirm it. A real charging, plug or power entity always wins.
The sign of the pack current is disputed between public sources, so negative = charging is the default and the connector turns it round for a car whose state of charge twice rose at standstill with the current in the other sense; the learned sense is remembered and shown in the diagnostics. Charge power is |V x A| when both are plausible and stays empty without the pack voltage instead of being guessed.
Odometer readings that cannot be true are dropped for that poll: 0 after a value, a value below the last one, a jump faster than 250 km/h on average, and the known false value 25 089 (a service echo read as a number).
The XPENG browser-OBD profile reads the odometer only from a reply that starts with the right service echo, ignores 0 and 25 089, and uses the 3-byte value only when its top byte is believable (else the 2-byte one). The pack-current comment no longer claims positive = charging.

## v3.0.184 (2026-11-02)

### Renault/Dacia keeps its sign-in between polls instead of signing in on every poll

The session is now kept between polls, with its token stored in a private
state file (mode 0600). An expired JWT is renewed without sending the
password again, and the account list is fetched only once a day. Saving new
credentials or pressing Test discards the kept session. A rejected password
starts the sign-in pause, as with Kia/Hyundai. Temporary sign-in failures
are retried by the background loop with growing gaps (5 min up to 4 h),
while "Sync now" is never held back. Each poll logs one line: reused,
renewed or fresh.

## v3.0.183 (2026-11-02)

### Date trips by the car's own capture time and let unchanged polls confirm a stop


## v3.0.182 (2026-11-01)

### Sign-in state per vehicle, and a pause after a rejected credential

- **Sign-in state is stored per vehicle.** Every background sync records
  whether the vehicle's sign-in works (state, since when, last successful
  sign-in, consecutive failures). The sync health endpoint shows the state,
  when it began, the last successful sign-in and the pause; the read-only
  vehicle endpoint carries the state word only. Credentials, tokens, e-mail
  addresses and VINs never appear.
- **Automatic sign-ins pause after a rejected credential.** After an expired
  token or a refused credential the background loop no longer signs that
  vehicle in on every tick; it waits 1, 3, 6, 12, then 24 hours before the
  next attempt. A paused vehicle costs no request and no daily budget, and
  the follow-up syncs after parking and at night skip it as well.
- **Retry at once when it makes sense.** Saving changed credentials, the
  Test button or a restart lift the pause immediately. The manual sync
  button is never paused.
- The existing pause after a manufacturer-side block is unchanged.

## v3.0.181 (2026-10-31)

### Neutral test wording and commit identity check

- **Neutralised comments and test texts.** Verbatim quotes and personal names
  are gone from comments and test fixtures.
- **Added a commit identity check.** A script, a pre-push hook, the CI
  workflow "Commit identity" and tests keep private or placeholder addresses
  from being published.

## v3.0.180 (2026-10-29)

### Background sync starts when the first vehicle is added

- **Fixed: a vehicle added after the container started never got synced
  until the next restart.** The background sync service was only started at
  boot, so on a freshly set-up instance the dashboard showed a sync warning
  (`bg_loop_not_yet_ticked`) until the container was restarted. Saving a
  vehicle with credentials and auto-sync now starts the service if it is not
  already running.
- **Start is idempotent and thread-safe.** The check-and-set of the running
  flag is serialised, so boot and a concurrent vehicle save can never spawn
  two sets of sync threads.

## v3.0.179 (2026-10-25)

### Kia/Hyundai EU sign-in: current SDK

- **Raised the community SDK floor to `hyundai-kia-connect-api` 4.41.1.** It
  sends a current Android Chrome User-Agent to the EU sign-in (upstream #1416)
  and keeps the full login working when the legacy device registration fails
  (4.36.1). Sign-ins that the maker's server rejected since the last rollout
  need this version; the image is rebuilt with it.
- **Image build fixed for the new SDK.** The SDK needs `pycryptodome` 4.x while
  the MG connector caps it below 4; the MG connector is now installed last
  without that cap (both only use the unchanged `Crypto` namespace).
- No code changes were needed: the app only uses the manager calls whose
  behaviour is unchanged between 4.35 and 4.41.

## v3.0.177 (2026-10-25)

### Read-only API: every value says how old it is

- **`data_ts` is no longer `null` when the values come from storage.** If the
  app has had no successful poll since it started — for example because the
  manufacturer refuses the sign-in — the answer uses the newest stored status
  row, and `data_ts` is now the time that row was stored. A reader can say
  "39 % as of Tuesday" instead of presenting old values as current.
- **New field `data_source`:** `"poll"` (values from a successful poll since
  the app started) or `"stored"` (the newest stored status row); `null` when
  the app has no values at all.
- When the connector gives no timestamp of its own, values from a poll are
  dated by when that successful poll arrived. A later **failed** attempt only
  moves `last_sync_ts` and sets `last_sync_ok` to `false` — it never re-dates
  the values.

## v3.0.176 (2026-10-25)

### Read-only API token for assistants and dashboards

A program that only needs to know the battery level no longer needs the web
login, which can also change settings and delete history.

- **`GET /api/readonly/vehicle`** with `Authorization: Bearer <token>`
  answers `{"ok": true, "version": …, "vehicles": [ … ]}`. Per vehicle: name,
  brand, model, `active` (the car the picker shows by default), `archived`,
  `soc_pct`, `range_km`, `charging`, `plugged_in`, `charge_power_kw`,
  `target_soc_pct`, `odometer_km`, `data_ts` (when the car reported the
  values), `last_sync_ts` / `last_sync_ok` (the app's last poll) and
  `last_charge` (`start`, `end`, `kwh`, `soc_from`, `soc_to`,
  `location_kind` = `home` / `public` / `null`). Anything the app does not
  have is `null`, never estimated.
- **Nothing that identifies or locates:** no GPS coordinates, no VIN, no
  plates, no place names or addresses, no credentials, no account or tariff
  data. `location_kind` is only `home` or `public` where the app itself
  recorded it (home-meter reading, the "home" operator entry, a built-in
  public network); work, custom names and unknown are `null`.
- **Its own token:** exempt from the web login for this one exact path —
  `/api/readonly/vehicleX` or `/api/readonly/other` stay behind the login,
  and the token opens nothing else. No token configured → `404`; missing or
  wrong → `401`; more than 10 failures within a minute → `429` for every
  caller until it cools down (the source address is no safeguard behind a
  container bridge). Stored only as a SHA-256 hash, compared in constant
  time.
- **Managed from a shell, no web UI:** `python3 -m services.readonly_token
  new | off | status`. `new` prints the token on stdout and nothing else, so
  it can be piped straight into a file on another machine; `status` never
  shows it. The command writes to the database the running app has open and
  never creates one.
- **The last poll is now remembered per vehicle.** A status row is only
  stored when a value changes, so its time said when the values last
  changed, not when the app last asked — and the plug state, the charge
  target and the car's own timestamp were never stored at all. Each poll now
  keeps what the connector answered in one small record; a failed background
  poll is marked there and keeps the last good values.

## v3.0.175 (2026-10-18)

### OBD: 29-bit cars (VW MEB, Renault Zoe ZE50) read with a real ELM327

Two faults kept every 29-bit battery read empty on a standard adapter:

- **Reply format.** With spaces and headers on, an ELM327 prints a 29-bit id
  as four bytes (`18 DA F1 DB 10 14 62 90 01 …`). The decoder only knew the
  glued `18DAF1DB` form, took `18` for the start of the message and decoded
  nothing. It now recognises the four id bytes — when every line carries the
  same id, or when only that reading gives the answer that was asked for.
  11-bit and headerless replies are read exactly as before; a missing frame
  is still refused, a frame from another ECU in between still skipped.
- **Request header.** The header went out as one 4-byte `ATSH18DADBF1`, which
  only STN chips and newer firmware accept; a common v1.5 ELM327 answers `?`
  and keeps its default header. It now goes out as `ATCP18` + `ATSHDADBF1`
  (VW: `ATCP17` + `ATSHFC007B`), which every ELM327 understands.
- The ECU scan lists 29-bit responders printed the same way.

## v3.0.174 (2026-10-18)

### Battery certificate: every calculation audited

A full review of the certificate (three independent audits plus a review of
the fixes) found figures that were computed right but claimed too much, and
some that were wrong. All fixed; each one is pinned by a test.

**Capacity from the BMS counters (OBD)**
- A value that contradicts the BMS's own SoH, or lies above the new pack,
  is no longer rated "passed". It is marked *not plausible* with the
  reason, the drive's own tolerance (100 ÷ ΔSoC points, not a fixed 1.5 %)
  and the expected range (net × SoH to gross × SoH). On a real Kia Niro the
  counters gave the Ah of the NEW gross pack to 1 % — the BMS seems to refer
  its SoC to a fixed capacity, so this figure cannot show ageing.
- Only independent drives count: three reads on one drive are one
  measurement (the widest), not three; a charge stop splits a drive.
- A worked calculation shows out − regeneration = net ÷ SoC points, from the
  same rounded numbers as the table and the cards.
- kWh without energy counters comes from the nominal pack voltage (or both
  endpoint voltages) and is marked "~".
- A dropped CAN frame no longer shifts every byte behind it (it once turned
  58 448 Ah into 424 million); counters that cannot be true are refused.

**SoH**
- The cloud SoH series used the first vehicle's baseline for every car;
  settings (capacity, baseline) were borrowed from another vehicle when a
  car had none. Neither happens any more.
- The "measured" SoH ignores estimated charges and charges without a logged
  loss, recognises circular data on the samples it actually uses, and is
  the newest 12 months, not a lifetime median.
- Headline SoH never above 100 %; implausible OBD reads are never printed;
  the last sync without a SoH no longer hides the BMS value; the cells
  section shows one read, not values from two.
- Battery age and fleet comparison need the first registration (no silent
  fallback to the purchase date).

**Figures and wording**
- Differences of percentages are printed as points (Pkt), not %.
- Shares add up to 100.0 % as printed; energies to 0.1 kWh; the DC share is
  the same in the grid, the bar and the table.
- Equivalent cycles count energy into the battery (grid minus logged loss).
- "Driven in the data period" instead of the odometer labelled as mileage.
- One date format; odometer with a no-break thousands space; numbers never
  separated from their unit at a line break; captions wrap instead of
  running into the next column.
- Sentences that were not always true (window "stable", "read by OBD",
  "independent cross-check", outlier rule) now depend on the data.

## v3.0.173 (2026-10-18)

### Battery certificate: footer text no longer overlaps

- The footer was cut into three fixed thirds. The report number contains the
  odometer, so with a real car (`EVBC-001-93000-…`) it ran into the longer
  footer text of v3.0.172. The footer now has two measured rows: notice, app
  and address left with the page number right; the report number below. If a
  language's text is too wide, the font shrinks instead of overlapping.
- "Page x of n" now sits flush right: the PDF is laid out twice, so the real
  page count is known (it used to be aligned by the width of a placeholder).
- New test: on every page, in all six languages, with a six-digit odometer,
  no text may cover other text.

## v3.0.172 (2026-10-18)

### Battery certificate names the app that made it

- A printed report said "a self-assessment from this app's data" — on paper
  nobody can tell which app. The first page now has a box **"Made with EV
  Charge Tracker"**: what the app is (free, open source, run by the owner,
  reads the car's connected service and the BMS via OBD) and the address
  **written out in full** to type in: `https://github.com/robeertm/ev-charge-tracker`.
- Every page footer carries the address too; the report's lead, the red
  "not an official certificate" box and the checks note name EV Charge
  Tracker instead of "this app". All six languages.

## v3.0.171 (2026-10-18)

### Renault / Dacia: find the right car, the way Home Assistant does

- **Without a VIN the tracker took the first car Renault lists.** On an
  account that also lists another car — a sold one, or one only half linked —
  every request then went to that car and Renault refused everything, while
  Home Assistant (which goes through all cars) showed the owner's car. Now,
  without a VIN, every car on every account is tried; cars Renault sends no
  details for are skipped, like Home Assistant does; the first car that
  delivers data is used **and remembered**, so it never changes by itself.
- *Test connection* says which car it connected to when the account holds
  several, and names the others.
- If Renault refuses every car, the message lists them all.
- **VIN field for Renault / Dacia** (optional): with a VIN, only that car is
  ever asked — no searching, no switching.
- The log now records **every** refusal (battery, odometer, position) with
  the account type and a masked VIN, and which cars each account lists.

## v3.0.170 (2026-10-18)

### Battery certificate: how much was charged by AC and by DC

- The usage section now shows **charged by type**: a share bar (AC / DC / PV)
  and a table with the number of charges, the energy, its share and the
  average per charge for AC (wallbox and charging post), DC (fast charger)
  and PV, plus the total. Until now only the DC share in percent was printed.

## v3.0.169 (2026-10-18)

### Battery certificate: tidy rating badges and table alignment

- Every rating badge in a column now has the same width, a tinted ground and
  properly rounded corners; the rating column is wide enough for the longest
  label ("above average" no longer runs past the edge).
- Table values start exactly under their column headings (they sat about
  1 mm to the right), and the badges line up under the "Rating" heading.

## v3.0.168 (2026-10-18)

### Battery certificate: rebuilt as a proper test report

- **Laid out like a test report:** a header with the report number and a
  stamp (grade and SoH), master data in columns, numbered sections, a verdict
  box, key-figure cards, a checkpoint table (target / actual / rating) and
  signature lines at the end. Real Unicode fonts (the DejaVu family that
  ships with matplotlib), so umlauts, °, Ø and arrows print as they are.
- **A red box on the first page** says plainly that this is not an official
  certificate and not an accredited battery test.
- **Most important first:** summary, checkpoints, then the capacity
  measurement from the BMS counters (now with a start / end table and its own
  cards, and a key-figure card on the first page), then state of health,
  cells, buffer, displayed window, usage and method.
- **One topic per page.** A second topic shares a page only when it fits
  there completely — each topic is measured in a draft PDF before it is
  placed, so no section breaks off at the foot of a page any more.
- The cell history map is left out when every cell sat on the pack mean in
  every read (it was an empty grey field); one sentence says so instead.
  Snapshots saved right after a read no longer appear twice in the cell
  history or the buffer table.
- Text fixes: no more "see annex" / "see below" pointing nowhere, German
  certificate texts with proper umlauts, the method section no longer
  describes the per-charge capacity measurement dropped in 3.0.154, and the
  warranty card no longer prints "km" for owners who chose miles.

## v3.0.167 (2026-10-18)

### OBD (Kia / Hyundai): the battery counters were read from the wrong bytes

- The Kia / Hyundai profile (Kona, e-Niro, Soul — BMS 7E4) stored the battery's
  cumulative **energy** counters (kWh) as its cumulative **charge** counters
  (Ah). The real Ah counters sit eight bytes earlier. Found on a real drive:
  216 km from BMS 94.5 % to 25.5 % without charging moved the "Ah" counter by
  49 — that is a 69 Ah, 26 kWh pack on a car with 180 Ah and 64 kWh. The
  battery certificate printed exactly that under "Capacity from the BMS
  counters".
- The offsets are fixed, and the energy counters get their own fields (also in
  the live view). Reads you already saved are decoded again from their stored
  raw frames on the first start — nothing to do.
- The capacity from two reads now takes kWh straight from the battery's own
  energy counters instead of Ah × mean pack voltage.
- A snapshot saved right after a read no longer counts as a second
  measurement of the same drive.
- The certificate shows the end date of a measurement that spans several days
  and says that the battery's state of charge is an estimate, so one
  measurement is not yet a verdict.
- README: a note asking for help — please open an issue when your car does not
  work as it should.

## v3.0.166 (2026-10-18)

### Renault / Dacia: partial data instead of a failure, and no more guessing the reason

- **Correction to 3.0.165:** when Renault refuses a car's data with
  `err.func.wired.lkcd-authorization.failure` ("Access is denied for this
  resource"), the tracker said the car's privacy mode was on. That was a guess:
  Renault gives no reason with this code, and owners with privacy mode off get
  it too. *Test connection* now says the data was refused and lists what to
  check (battery level in the My Renault app, region, connected services). Only
  Renault's own privacy-mode code still mentions privacy mode.
- **Partial data:** if Renault refuses only the battery data, the tracker still
  reads odometer and position (like Home Assistant does) instead of failing.
  *Test connection* says so next to "connected".
- **Region vs. account country:** an empty region meant Germany, so a French
  account was asked as `DE`. If Renault refuses the data and your account
  belongs to another country, the tracker asks once more with the account's
  country and remembers it when that works.
- One request less per sync: the car is set up with the details Renault already
  sent in the vehicle list (renault-api otherwise fetches them again, and that
  extra request could be refused as well).

## v3.0.165 (2026-10-17)

### Renault / Dacia: a clear message when the car does not share its data

- When the car's **privacy mode** is on, or data sharing is switched off in
  the car, Renault signs you in but refuses the car's data. Test connection
  showed Renault's raw code (`err.func.wired.lkcd-authorization.failure`,
  "Access is denied for this resource"). Now it says what to do: with the car
  parked, switch data sharing on at the car's screen, in the driver profile
  linked to My Renault / My Dacia, then test again.
- If your login has the car on more than one Renault account and one of them
  is refused, the same car is tried on the next account. It never switches
  to a different car.

## v3.0.164 (2026-10-17)

### Renault / Dacia: the setup wizard signs in at step 3 and asks for the code there

- In the setup wizard, Renault and Dacia sign in as soon as you press
  **Next** after entering e-mail and password. If Renault asks for an e-mail
  confirmation code, a code field appears right there — no separate page.
  Before, the sign-in only happened at the very last step, so nothing seemed
  to happen after entering the credentials.
- If the sign-in fails, the reason is shown and a second **Next** continues
  anyway; the details can be corrected later.
- **Region preselected from your browser language.** The region list started
  empty when the previous value wasn't one of Renault's (e.g. a Kia-style
  "EU"), and an empty region silently meant Germany. Now the browser language
  picks it (a French browser → France), otherwise the first entry. Same fix
  in the vehicle edit form.

## v3.0.163 (2026-10-17)

### Renault / Dacia: enter the e-mail confirmation code in the app

- Renault now asks some accounts for a **confirmation code by e-mail** at
  sign-in. When you press **Test connection**, Renault mails you the code
  and the app opens a small page to enter it. After that Renault remembers
  this tracker for about 30 days and the background sync signs in without
  a code.
- The background sync never requests a code on its own (no mail flood); if
  Renault asks again later, the sync error tells you to press *Test
  connection*.
- A wrong code can simply be typed again; "Send a new code" requests a fresh
  one. Pressing Test twice within a minute sends only one mail.
- Requires `renault-api` 0.6.1 or newer (included in the container image).

## v3.0.162 (2026-10-17)

### Region choices in your language

- The region list in the vehicle form (Renault/Dacia countries, Kia/Hyundai
  and MG regions) was German in every language — "Frankreich", "Europa".
  It now follows the app language: a French owner picks "France".

## v3.0.161 (2026-10-17)

### Renault / Dacia: sign-in and sync work

- **Renault and Dacia could not sign in at all.** The connector handed the
  web session to the wrong parameter of `renault-api`, so every sync failed
  with `'ClientSession' object has no attribute 'login'` and "Test
  connection" said the credentials were rejected — even when they were
  correct. Fixed, together with three misread fields behind it (account
  type and ID, the model name, and the charging state).
- **"Charging" means charging.** Renault reports a state code; only "charge
  in progress" counts now, not "waiting for a planned charge", "charge
  ended" or "flap open".
- **The car is found on any of your accounts**, and a VIN entered in the
  vehicle form selects that car when the account has several.
- **"Test connection" tells you why** it failed: wrong e-mail or password,
  no car on the account, a region mismatch, or Renault asking for an e-mail
  confirmation code (with the workaround: sign in once on the My Renault /
  My Dacia website, then test again). The generic "credentials rejected"
  message is now translated for every brand instead of always German.

## v3.0.160 (2026-10-15)

### Battery certificate: English on request, clearer SoH, layout fixes

- **Download the certificate in English** (or any of the six languages) via
  `?lang=xx`, with a "PDF in English" button on the OBD page — handy for a
  foreign buyer — without changing the whole app's language.
- **The vehicle's BMS SoH is kept but labelled honestly.** On some cars
  (e.g. a Niro) the cloud/BMS value is a *relative* figure that climbs above
  100 % and is not a true state of health. It now carries a plain caveat, the
  trend chart gets the same note, and the reliable OBD-register SoH is shown
  right beside it.
- **Layout fixes:** `Ø` and `°C` now print correctly (were `O` and `C`); a
  long key no longer runs under its value; and a note no longer spills a
  single word onto an otherwise empty page.
- **The capacity chart title is now plain language** — "Electricity for one
  full charge (0 → 100 %), metered at the wallbox, per half-year" instead of
  the old wording nobody could parse.

## v3.0.159 (2026-10-15)

### Kia/Hyundai direct sign-in works again — with a clear warning

On 14 October 2026 Kia/Hyundai Europe tightened their login and the direct
sign-in started failing with HTTP 400 code 9035. The community library that
the app already uses published a fix (`hyundai_kia_connect_api` 4.35.3), and
this release bumps the pinned version so a rebuilt image gets past the block
again — so customers can read their cars again without switching anything.

- **SDK pin raised to 4.35.3** in the catalog and in the image requirements,
  kept in step.
- **A clear warning now sits on the Kia/Hyundai password box**, in all six
  languages: this direct route is unofficial, the maker actively works
  against it and it can stop working again at any time (and a failed attempt
  can log you out of the official app). The official Pleos API stays the
  stable alternative.
- **If the block returns** (a 9035 even with the new SDK), the app still
  stops signing in by itself and its message now points at both an app update
  and Pleos, instead of the old password checklist.

## v3.0.158 (2026-10-14)

### Any car Home Assistant already knows — and the XPENG G6, prepared

Some cars have no cloud API a private owner can use. The XPENG G6 is one
(there is no public XPENG API yet, and the Enode aggregator does not take
private sign-ups), and Kia/Hyundai Europe now refuse third-party sign-ins.
What these owners often do have is the car in Home Assistant.

- **New brand: Home Assistant.** Enter the Home Assistant address, a
  long-lived access token and the shared start of the car's entity ids
  (e.g. `xpeng_g6`). The tracker reads state of charge, odometer, range,
  charge target, charging and plug state, charging power, 12 V and position
  from whatever feeds Home Assistant — the core Tibber integration, an OBD
  dongle such as the WiCAN Pro over MQTT, or a future official integration.
  Entities are recognised by device class and unit first, by name second;
  *Test connection* lists what it picked. Read-only: only `/api/states`.
- **XPENG G6 OBD profile corrected.** Checked against a profile run on a real
  2026 G6 (WiCAN Pro): pack voltage and pack current were read four bytes too
  far and could never show a real value. The odometer (220101) is now read
  too and fills an OBD reading when the form leaves it empty.
- **XPENG G6 facelift (2025/2026) in the vehicle catalog.** The upstream data
  still carried the pre-facelift 66.0 / 87.5 kWh NMC numbers; the facelift has
  LFP packs with 67.8 / 80.0 kWh usable and up to 382 / 451 kW DC. The fix is
  part of the catalog builder, so a refresh cannot bring the old rows back.

## v3.0.157 (2026-10-14)

### Kia/Hyundai in Europe: the official Pleos API, and an honest message for the block

Since 14 October 2026 Kia and Hyundai Europe refuse every sign-in by
third-party programs. The password check itself still passes; the token
exchange right after it answers `HTTP 400` with code 9035 ("Unusual activity
has been detected so you've been logged out"). Every integration in Europe
stopped the same morning, Home Assistant's included, and each attempt also
logged the owner out of the official app.

- **New brands: Kia, Hyundai and Genesis via Pleos**, the manufacturer group's
  official personal Vehicle Data API for Europe. Client ID and Client Secret
  are created once on pleos.ai; no extra package is needed. The app reads
  state of charge, charging and plug state, AC/DC targets, time to full,
  range, odometer, position, doors and lock, climate and outside temperature.
  Not available through Pleos: 12 V battery, state of health, charging power,
  remote control, waking the car. Trips are derived from parking events.
- **Switch-over in Settings → Vehicles** for a car whose sign-in was refused:
  step-by-step instructions and a form. The key is checked with Pleos first
  and only stored if that works; if a key covers several cars, they are
  offered for choice. History stays on the same vehicle.
- **Code 9035 is named for what it is.** The app used to show a five-point
  password checklist for it, so owners with a correct password doubted it.
  It now says the manufacturer blocks third-party sign-ins and points to
  Pleos — in all six languages.
- **No more knocking.** After a 9035 the app stops signing in by itself,
  because every attempt counts as more "unusual activity" and logs the owner
  out of the official app. *Test connection* (or a restart) asks again.
- Pleos client: the access token is renewed once when the API answers 403
  (its way of saying "expired"), a 429 is honoured with its Retry-After, one
  failing endpoint never hides the others, and neither secrets nor VINs end
  up in log lines or error texts.

## v3.0.156 (2026-10-14)

### The data folder is never silently swapped for an empty database

When a container was recreated for an update, SQLite's start-up write test
in the data folder failed once — and the app quietly switched to an empty
database in its home directory. The owner saw a fresh install with a new
"Mein Auto"; the real data sat untouched right next to it, and anything
entered meanwhile would have been lost with the next recreate, because that
fallback lives inside the container.

Now a failed write test is retried for about half a minute, and a data
folder that already holds a database is never replaced by an empty one: the
app refuses to start and says why, and the container's restart policy tries
again. An install whose folder never held a database still falls back at
once, as before.

## v3.0.155 (2026-10-14)

### Kilometres or miles, any currency — and it sets itself from your browser

Asked for by an owner of a US car: the app only spoke kilometres and euros.

- **Distances in km or miles**, everywhere: dashboard, history, driving log,
  maintenance, report page, PDF report, battery certificate, CSV export of the
  driving log. Speeds in mph, consumption in **kWh/100 mi** (the figure on a US
  window sticker — it points the same way as kWh/100 km, so lower is still
  better), rates such as kWh/km or g CO₂/km per mile.
- **Typed in the chosen unit, stored in km.** Odometer fields (charge, edit,
  maintenance, OBD, trip editor, trip split) take miles when miles are chosen.
  A form that is only saved, not changed, gives back the stored value
  untouched: 37 750 km shows as 23 457 mi, and 23 457 mi back would be 37 751
  km — saving an unchanged form never moves an odometer by a rounding step.
- **Currency sign**: €, $, £, CHF, kr, zł and 22 more. Only the sign changes —
  prices are never converted, they were typed in your currency in the first
  place. PDFs print the ISO code (USD, GBP …), because the PDF font cannot draw
  every sign.
- **Automatic from the browser**: a new install picks language, units and
  currency from the browser's language and country (en-US → English, miles,
  dollars; de-CH → German, km, CHF). Language and units follow the device;
  the currency is detected once and then kept, so a phone set to en-US never
  puts "$" in front of prices typed in euros. Everything can be set by hand in
  Settings → Language · Units, and a choice made there always wins.
- **Existing installs keep what they showed.** On the first start of this
  version an install with data writes down its current state — German, euros
  and km for every install that was on the German default — so nothing changes
  for anyone who did not ask for it.
- The API (`/api/...`) stays in km, so Home Assistant and other integrations
  keep working unchanged.

### A US Kia/Hyundai stored miles as kilometres

The Kia/Hyundai cloud reports the odometer, range and trips of a US account in
miles, and the app wrote those numbers into its kilometre columns as they came:
30 000 miles became "30 000 km", and every trip, km/h and kWh/100 km derived
from them was off by 1.609 without anything looking wrong. The connectors now
convert at the door (Kia/Hyundai by the unit the SDK names or by region,
VW group by the unit carconnectivity names; Tesla already did).

The history such a car recorded before is converted **once, per car**, at the
first start of this version: odometers, ranges, trip distances, speeds,
consumption, maintenance and OBD odometers. A copy of the database file is
written next to it first, the conversion is one transaction, and the car
remembers that it was converted, so it can never happen twice. A car whose
cloud first reports miles later is converted on that first sync. Anyone who
typed miles by hand into a car without an API can convert in Settings, with a
backup and an undo.

### Also fixed

- After a forced refresh that lost the odometer or range, restoring them from
  the cache handed the Kia/Hyundai SDK a bare number where it expects
  (value, unit) — the whole forced sync failed with a TypeError.
- The PDF report was German-only; it is now translated into all six languages.
- The CSV export of the driving log had German column names in every
  language.

## v3.0.154 (2026-10-13)

### The battery gets its own pages

The certificate showed the cells as two bar charts — 98 bars of nearly the same
height say nothing about where a weak cell sits or whether it is weak every
time. The battery now has its own annex pages:

- **A heat map of every cell**: one tile per cell in a block, its voltage in mV
  and its colour the deviation from the pack mean. The colour scale never
  narrows below one BMS step, so an even pack reads as one calm colour instead
  of noise blown up to full scale. The lowest and highest cells are named by
  number; cells beyond two standard deviations are listed.
- **The cells across all reads**: one row per OBD read, one column per cell. A
  cell that is low once is measuring noise; a cell that is low in every row is
  the weak cell of the pack.
- Mean, median, spread, standard deviation, module temperatures, and the BMS's
  resolution (20 mV per step on Kia/Hyundai). When every cell is level within
  one step — typical in the middle of the state of charge — the page says so
  and explains that a read near full or near empty shows more.

### The "measured SoH" only measured the setting

The charge history's coulomb count took `(energy at the wall − loss) / SoC
window`. But the loss of a charge is filled in as `energy − SoC window ×
configured capacity`, so the result was the configured capacity again, charge
after charge. On a real car with four years of metered charges, 284 of 323
samples came out at exactly 64.00 kWh while the energy per SoC point at the wall
ranged over 15 %. Such a count is now recognised (most samples sharing one value
while their raw input scatters) and refused; the certificate says why instead of
printing a reassuring 100 %.

### What the history can say: the displayed window over the years

Capacity and charging loss cannot be separated from wall energy alone — but a
CHANGE can be seen. The certificate now takes the energy per displayed 100 % of
every metered charge (wallbox meter, receipt; auto-detected estimates are left
out) and compares each half-year with the same half-year of an earlier year,
for AC and DC separately. Charging in winter costs about 5 % more energy than in
summer; comparing January with July would measure the weather. On the car above
the window moved −0.6 % from 2023 to 2026, AC and DC, summer and winter within
four points of each other.

### Net, gross and the hidden buffer

The gross pack size was printed and otherwise ignored. With it the certificate
now shows the buffer (gross − net) and turns the window into an honest range:
the upper end assumes the buffer is untouched (usable ÷ net), the lower end that
the manufacturer has already spent it to keep the displayed window constant
(usable ÷ gross). The window alone cannot tell the two apart; the BMS can: with
its SoH register the gross capacity today is gross × SoH, and what is left of
the buffer follows. On the car above: register 94.7 %, gross 67.5 → 63.9 kWh
today against a usable window of ~63.5 kWh — the buffer is almost spent. Without
an OBD read the headline SoH is the conservative end of the range.

Cell chemistry and cells in series are new optional fields per vehicle.

### Capacity from the BMS's own counters

Two OBD reads at least 25 SoC points apart and at most a week apart now give a
capacity in Ah straight from the BMS's cumulative charge/discharge counters —
no wall meter, no loss model. The certificate explains how to take such a pair
(read after charging to 100 %, drive, read again at ~20 %).

### Cells 97 and 98

The 64 kWh Kia/Hyundai pack is 98s, but the decoder read 96 cells: the last two
sit in the 220105 reply. They are read now, only where the byte reads as a
plausible cell voltage, so a smaller pack gets no phantom cells. A decode that
produced an impossible cell (5.10 V) or SoH (3481.9 %) no longer enters the
certificate's history.

## v3.0.153 (2026-10-08)

### The trip log needs one freshness rule, not two

A car whose cloud never sends a GPS timestamp lost its trip log. Stays
collapsed to zero length, one arrival was backdated by more than three hours,
and the drive in between disappeared from the book.

The cause is a leftover of an earlier correction. That correction replaced the
question "does THIS reading carry a timestamp" with "does this car ever send
one", because a missing timestamp is the fingerprint of a re-served cached
position only for a cloud that normally sends one. For a connector that never
sends one, the coordinate is all there will ever be, and refusing it buys no
safety while costing every destination.

It reached one of the two freshness tests. The branch that handles "the car is
still at the same spot" kept its own, inline copy that demanded a timestamp
outright, so for such a car it returned at every single reading and the stay's
"last seen here" time was never advanced. Measured across four installations:
where the cloud sends timestamps, that time was advanced on 373 of 624, 182 of
283 and 158 of 326 stays — on the installation without timestamps, on 7 of 194,
and six of those came from an import.

The consequence was not a missing field. Closing a stay takes its "last seen
here" time as the departure, so with that time frozen at the arrival, arrival
and departure fell together: a stay of zero seconds, and in the book a drive
that arrives and departs in the same second while the day's real drive is gone.
There is now exactly one freshness rule. The protection against re-served
positions is fully preserved: a car that normally sends timestamps and skips
one is still refused.

### A stay never has a duration of zero seconds

The first version of the correction above was not enough, which a replay of the
previous day's readings showed: there, no reading at all arrived while the car
stood at the place, so "last seen here" was still the arrival even with one
freshness rule, and the stay collapsed anyway.

Closing a stay prefers "last seen here", which never underestimates the time
spent and is not dragged past the real departure by a position delivered later.
But when that time was never advanced it still equals the arrival, and the
result is a stay of zero seconds — which is never true: the car was seen there
on arrival and elsewhere on the next reading, so it stood there for some
positive time. Without a confirmation at the place, the reading that proves the
movement is the only anchor there is. That overestimates the time spent and
leaves the drive with no duration, which is exactly the trade-off the motion
path has always made the same way. A drive without duration is the familiar
shape in the book; a STAY without duration was the exception — one in 194
entries. All four places that close a stay on odometer evidence now share one
helper for that decision.

### A placeholder is only given a name if the car actually stood there

When no usable position is available, an odometer advance opens a placeholder
and a later reading with a position fills in the name, deliberately keeping the
earlier arrival time. That is right while the position merely ARRIVES late. It
can also come from a later PLACE: measured was a placeholder opened at one
odometer reading whose next position arrived three hours and 36 kilometres
later. The stamp backdated the arrival by those three hours and the drive in
between vanished.

Both existing guards are blind to this shape by construction. One compares
coordinates and stays silent precisely when the place is a different one; the
other reads the GPS timestamps that such a car never sends. The odometer is
independent of both and says it anyway. So when the odometer has advanced since
the placeholder was opened, the placeholder is closed and a new stay is opened
at the fresh position instead of being stamped onto the old one.

### What the defect had already left in the book

Fixing the state machine and restoring the entries are two different jobs; the
second is done by two one-time repairs, each behind its own new marker. A rule
placed behind a marker that already reads "done" would never come past again.

The first pulls a zero-length stay back onto its evidence: the departure is
moved to a reading that demonstrably still shows the car at that stay — same
place, same odometer, and before the next stay began. Without such a reading
nothing is touched, because a stay of zero seconds can simply be the truth.
Dry run across four installations beforehand: 79 zero-length stays, 6 with
evidence (longest correction 23 h, shortest 5 s), 73 untouched.

The second corrects an ongoing stay whose position arrived hours and kilometres
later, and deliberately only an ongoing one. The same shape was found on two
CLOSED stays of another installation — there with a single kilometre of
difference, which is exactly the noise band this code reads elsewhere as "no
movement", and a closed stay's endpoints are already aligned against the
manufacturer's own trip data. Rewriting those would be guessing, not repairing.
Dry run beforehand: one stay affected across four installations, and every
other ongoing stay stayed as it was.

### Tests

Twenty-two new checks in the shape of the failing installation, nine of them
counter-checks. Four were red against the uncorrected code and are green now.
Every guard in the two repairs was then removed one at a time to see which
check turns red: three guards were covered by no check at all, so three more
were written. One half of one condition remains deliberately uncovered and says
so — the code cannot produce that shape.

A guard measures the property the defect hung on rather than a count: outside
the one freshness function, nothing in the parking hook may decide freshness on
its own again. It is measured on the syntax tree.

A replay of the previous day's readings against the state before the odometer
rescue was widened to every brand shows the stay untouched there, and closed
without collapsing under this version. That is what dates the change on the
affected installation: the shape that triggers it had occurred five times
before without consequence.

Full run 395 green / 14 red; baseline 373 green / 14 red, and the red lists are
identical.


## v3.0.152 (2026-10-08)

### A stay the car has long driven away from is now closed, whatever it is called

The rule that frees a stuck parking event was restricted to the placeholder
entries written when no usable position is available. That restriction never
carried any weight. What decides is the odometer: if the newest reading shows
the car is further on, it did not stay. That is just as true of a stay that
carries a real address.

Found while checking an install where a backfill had left a named stay open
since May — superseded by 176 later entries, the car 4661 km further on, and
still listed as ongoing in every view that reads parking events.

The restriction was never a safeguard either. The odometer test alone protects
the entry that is genuinely current, because a car that has not moved since the
entry opened shows a difference of zero. Checked against four live installs
before the change: exactly one entry was affected and every current one stayed
open.

The one-off repair runs under its own marker. The earlier, narrower run is
recorded as done on every existing install, so reusing its marker would have
meant the widened rule never came round again — a change that does nothing,
with nothing to show for it.

The function is renamed to match what it now does; a name that promises
something narrower than the code is the same defect one level up.

## v3.0.151 (2026-10-08)

### A GPS timestamp was relabelled instead of converted

Where a car's API hands over the time of its last position fix as a
timezone-aware value, that value was stripped of its timezone rather than
converted to local time. The clock reading stayed as it was, so a fix taken in
UTC became a "local" time exactly the UTC offset too early — two hours in
summer, one in winter.

Nothing downstream could tell. Every reader that measures how old a fix is then
measured it as that much older than it is, and a fix older than half an hour is
treated as unusable. The parking log therefore filed the sentinel entry for "no
usable position" instead of the place the car was actually standing — most
reliably for cars that are polled rarely, because there the affected reading is
more often the only one at the moment a stay begins or ends.

Measured across three live installs whose SDK returns aware timestamps: the
computed age of those rows was 120.0 to 120.1 minutes, to the tenth of a minute
and without the spread a real delay would have. On the install polled least
often, four of nine stays recorded since the last release carried the sentinel
instead of a location; its overnight stay at home was lost every night. A car
whose API supplies no timestamp at all was never affected, which is why this
stayed hidden.

The conversion now happens before the timezone is dropped. On a value that
carries no timezone this is a no-op, so rows that were already correct are
untouched, and nothing depends on a fixed number of hours: the eight new tests
set the timezone themselves and cover summer, winter and a machine running in
UTC.

## v3.0.150 (2026-10-07)

### A second electric car on the same wallbox

Everything the wallbox link does rested on a household having one electric car.
Adding a second one broke three things at once, and two of them silently.

**The link stopped filing charges at all.** Before a reading becomes a charge of
its own, the link asked "is exactly one car bound to this wallbox?" — and
refused outright from the second one on. That is the wrong question. With one
car it happens to have the same answer as "which car was it?"; with two it does
not. The question is now put to each bound car separately, and a charge is filed
when exactly one of them can be shown to have taken the energy. Two answers is
an ambiguity, and guessing between two cars is what this code has refused to do
since the matcher was written.

**The "only this car charges here" declaration outlived its truth.** That
setting states something about the *box*, so a second car in the same
installation makes it false — but it kept being honoured, and withdrawing it was
left to whoever remembered to untick it on the *first* car. It is now checked
against the fleet on every pass. A second car counts as a rival unless something
actually rules it out: it names a different wallbox, or a sync taken inside the
window places it away from home. A car that was never asked counts as a rival
too, which is the safe direction — the reading stays open instead of booking one
car's kilowatt-hours onto the other.

**And there was no way to settle what was left over.** An ambiguous reading
could only be attached to a charge that already existed, which is no help in
exactly the case where none does. The picker now also offers to file the reading
as a new charge for a car the owner names. Their word replaces the proof, not
the plausibility checks: a window that already holds an entry for that car is
still refused, and a refusal now shows its reason instead of quietly reloading
the page.

Fleet settings show a warning beside the declaration once more than one vehicle
exists, so a tick that no longer applies cannot sit there looking as if it does.

## v3.0.149 (2026-10-07)

### Correction: a measured charge is not flagged for review

The hint under "only this car charges on this wallbox" claimed the entry would
be flagged for review. It is not, and that is deliberate: `apply_measurement`
clears the flag, because the flag asks "is this entry right?" and the answer
arrived from the wire with a curve behind it. The note shipped in v3.0.148 said
the opposite in all six languages, and the release note repeated it.

The text now says what actually happens, and names the one thing that still
stops a reading: a sync taken during the charge that places the car somewhere
else. Wording only — no behaviour changed.

## v3.0.148 (2026-10-07)

### Only the owner can say what the meter cannot see

A wallbox measures energy. It cannot see cars. So before a reading becomes a
charge, the car has to confirm it took that energy: either it reported charging
inside the window, or it stood at home across the whole window and its battery
was fuller afterwards.

Both answers require the car to have been asked at the right moment. Where the
cloud is polled every few hours and a charge lasts half an hour, that moment
almost never falls inside the window. Measured on one install: of two real home
charges, **not a single sync landed inside either window**, and both were
refused while the meter had them to the watt-hour.

**New per-car setting: "only this car charges on this wallbox".** Off by
default, so nothing changes anywhere until someone sets it. Where it is set, a
reading from that box is filed even when the car could not confirm it — flagged
for review, exactly like every other entry the link creates.

It is not a weaker version of the existing rule, it is a different question put
to the only party that can answer it. The guards stay: a reading is still
refused when a sync taken **inside** the window places the car somewhere else,
because a car that is not at the box cannot be drawing from it.

🔴 Deliberately **not** inferred from the state of charge. Both real cases above
ended the window at the value they started it at. In one, the car had stood
plugged in and full for 36 hours and the box replaced about 2 kWh of standby
draw — full before, full after. In the other it drove 19 km home and then took
3.73 kWh, and the two cancelled to the percentage point. Standby draw,
preconditioning and charging losses cannot be recovered from two state-of-charge
readings, and a rule that pretends otherwise discards real charges while keeping
the appearance of rigour.

🔴 Equally deliberately **not** inferred from "only one car is linked to this
box". A visitor's car is never linked, so that test answers a different
question. Whether anything else is ever plugged in is not a fact the software
can derive — it is a fact somebody knows.

## v3.0.147 (2026-10-07)

### A missing GPS timestamp is not a stale one

Some connectors send a position together with the time that position was
taken; others send the position alone. Since v3.0.144 the trip log read both
the same way — no timestamp meant "do not trust this coordinate" — and routed
every such sync into the odometer rescue, which closes the open parking event
and files an `unknown` placeholder with sentinel coordinates.

For a car whose cloud never sends the timestamp, that is every sync. Measured
on one install: **0 of 132 syncs carried a GPS time**, so every drive after
the upgrade lost its destination, while the correct coordinate sat in the very
same database row. The log kept recording arrivals and departures; it simply
could no longer name a single place.

The guard itself is sound where it came from. A **missing** timestamp is the
cache-echo fingerprint of the clouds it was written for: the last known
position is re-served with no time of its own while the car is already
somewhere else, and stamping a destination from it invents a stop that never
happened.

So the question is no longer "does this sync carry a timestamp" but **"does
this car ever send one"**. A car that normally supplies the time and skips it
once is the echo shape the guard exists for and stays guarded, unchanged. A
car that never supplies it is trusted, because the coordinate is all it will
ever send — refusing it buys no safety and costs every destination.

The decision is made per car from its own recorded history, not per brand: the
brand says which cloud answers, not which fields that cloud fills, and the same
brand is reached through more than one connector.

🔴 Scope is deliberately narrow. Only the fresh-GPS shortcut changed. The
staleness gate on the main movement path already let a missing timestamp pass
and is untouched, and the odometer rescue added in v3.0.144 keeps working for
every car that does report GPS times — that rescue remains the only exit for a
cloud that echoes an old position with a current-looking one.

## v3.0.146 (2026-10-06)

### The trips were never lost — they were only missing from the log

Fixing the state machine stops the next gap; it does not fill the one already
there. When the log stalls, the drives after it are still complete in
`vehicle_syncs`: position, time, odometer, state of charge. On one install
that was twelve syncs with a fresh GPS fix — five trips and 61 km that the
trip log did not show, and no way to get them back short of driving again.

**A bounded replay now fills that window on startup.** `rebuild_parking_
events_since()` replays only the GPS syncs after a given moment through the
parking hook, and `replay_gap_for_every_vehicle()` finds the moment itself:
the newest parking event is **closed** and GPS syncs exist after it. That is
the exact signature of a stalled log — while the newest event is still open
the log is live and there is nothing to replay, which is what makes this a
no-op on a healthy install.

🔴 Deliberately **not** `backfill_parking_events()`. Without `wipe_existing`
it replays the whole history on top of what is already there; with it, every
label, address and favourite the owner ever set is gone. Only the window
after the last known ending is repeated, and the sync that produced that very
event is excluded — replaying it would open a duplicate of an event that is
already closed. A test asserts that exclusion.

Verified against a copy of a real 26 MB database before release: 611 parking
events became 617 — five trips with their own labels (home, favourite, work)
and odometer readings, the newest one open again, and the pre-existing
placeholder untouched.

## v3.0.145 (2026-10-06)

### Distrusting a coordinate is not the same as denying the car left

v3.0.144 released the stuck placeholders and opened the odometer rescue to
other brands — but only for syncs carrying no fresh GPS, and that turned out
to be the wrong half of the problem.

The upgrade path has two echo guards. Both exist to avoid stamping a
placeholder with a cloud cache echo, and both are right to: a teleport guard
for a coordinate matching the spot just left, and a flip guard for two
disagreeing fresh fixes inside the placeholder's own lifetime. On a refusal
the branch returned unchanged — and the move path below was therefore never
reached. Since the flip condition stays true forever once the car has driven
while the placeholder was open, such a placeholder could never be closed at
all, with or without fresh GPS. Measured: 25 hours open, 57 km driven, and on
a second install 23 placeholders stuck as far back as April.

**The odometer is independent of the coordinate.** When it has advanced past
the placeholder's own reading the car has demonstrably moved on, so the
placeholder is now closed and a new one opened — and nothing is guessed: the
distrusted coordinate is still not believed, the new event stays `unknown`.
Honest over clever means leaving the location open, not concealing the
departure. Without that odometer proof the guards keep refusing exactly as
before; a test asserts that direction too.

## v3.0.144 (2026-10-06)

### A placeholder could freeze the trip log, and nothing could unfreeze it

An `unknown` parking-event placeholder is opened when the odometer proves
the car drove somewhere but no fresh GPS fix is available to anchor the
destination. It carries sentinel coordinates and waits to be upgraded by a
later sync that does carry a fresh fix. That wait had no time limit.

On a Kia install the 12 V lockout suppressed every automatic force-refresh
for two days. The only GPS still arriving was cloud cache echo with a stale
ECU timestamp, which the staleness gate correctly discards — so no fresh
fix ever came, the placeholder was never upgraded, and because it was the
open event the whole trip log stopped at it: 25 hours open while the
odometer advanced 57 km.

**The odometer rescue is no longer Hyundai-only.** It was gated on
`brand == 'hyundai'` with the comment "Kia pushes fresh GPS with every
update, so it never hits this data shape". It does. The branch now also
runs for other brands — but only when the sync carries no fresh GPS, so
with a fresh fix the proven move path keeps deciding exactly as before.
A test asserts both directions.

**Placeholders already stuck are released once, on startup.** The odometer
is the only admissible proof: if the newest sync shows the car has driven
on, the placeholder provably belongs to the past and is closed at its
`last_seen_at`. Without that proof it stays open — a placeholder for a car
that really is still standing there must not be swept away. Labelled events
are never touched.

### The 12 V force-refresh lockout now starts at 60 %

Lowered from 70 % on the owner's explicit instruction. The guard is not
gone, it engages later: below the threshold the background loop stays on
cached reads and queued forces are dropped, while a manual force-refresh
remains possible behind its confirmation prompt.

🔴 The threshold used to be written into the chart definition **and** into
all six translations as a literal "70 %". Lowering it would have left the
interface stating a number the code no longer used. The value now comes
from the server and the label takes it as a placeholder.

### The consequence outlives the moment, so it is now said out loud

The existing low-12 V banner is visible exactly while the lockout holds.
What survives it is the effect: position and trip log stop advancing, and
after the reading recovers there is stale data and no stated reason. A
second notice therefore reports the age of the newest GPS fix whenever it
exceeds the same six hours the smart window uses for "stale", independent
of the lockout. `/api/sync/health` gained `fresh_gps_age_hours`.

### Housekeeping

- Source comments no longer name individuals; the privacy guard only ever
  checked hostnames and an external term list, so eight first-name
  mentions had been sitting in public comments.
- Two test files resolved their models at import time, which made them
  order-dependent against a suite file that clears `sys.modules`. They now
  resolve at call time; every ordering is green.

## v3.0.143 (2026-10-05)

### Updates arrive by themselves, and the charging guard comes along

Three things had to be true at once for this to be an improvement rather
than a shortcut: nobody has to click, nothing is published untested, and
a car that is charging is still left alone.

**The promote workflow now runs on a published release**, not only by
hand. It is unchanged in what it does — fetch the published image, run it
on an empty database and then on a database written by the previous
version, and move `latest` only if both come up and report their own
version. What disappears is the click, not the gate. A manual run stays
available, because rolling `latest` *back* to an older version is the one
case a human has to decide.

🔴 A release builds the image and promotes it at the same time, so the
promote run can start before the image it needs exists. The existence
check therefore waits instead of failing: up to 20 minutes, polled, with
a real error if the time runs out. The bound is measured — the last six
builds took between 0.7 and 6.3 minutes, the 6.3 with a cold cache.

**The charging guard moves into Watchtower's `pre-update` hook**
(`deploy/pre-update.sh`). An update stops the sync loop, and the loop is
what notices a charge ending; that is why the container used to be
excluded from automatic updates altogether. A non-zero exit from the hook
cancels the update — measured against a throwaway container, in both
directions, because a guard nobody has seen work is a guess.

🔴 The hook deliberately does not build the application to ask its
question. `create_app()` starts the sync loop, the wallbox poll and the
geocode loop; doing that in a short-lived process next to a running
install is a measured mistake, not a theoretical one.

### One definition of "a charge is running"

`services/charge_gate.py`. The question used to be written out inline in
`/api/update/install`; a second caller means a second copy, and in this
project a rule that lived in four places had two of those copies
disagreeing. The endpoint and the hook now ask the same code — through
the ORM where there is an application context, and straight from the
database file where there is not.

It also fixes something the inline version got wrong. **A charge END
writes no row**: rows are written when a tracked field differs and
`is_charging` is not one of them, so the newest row can keep saying
"charging" long after the cable came out. Next to a button with a force
option that is an annoyance. In front of an automatic updater it is a
silent, permanent block. A charging row older than three hours therefore
no longer claims a charge — measured, not picked: across 294 charging
rows the longest gap to the next row was 1.95 hours.

The gate still fails closed where the evidence is genuinely unclear (an
unreadable database, an unparseable timestamp), and deliberately does not
where it is simply absent — a fresh install has no car yet, and blocking
every update on day one would be the worse mistake.

### An install that updates itself stops announcing versions

`EV_UPDATE_MODE=auto` (environment, like `EV_UPDATE_HOLD`, because how an
install receives updates belongs next to the image tag) silences the push
notification and the dashboard banner, and replaces the install button
with one sentence. The settings page still names the new version and links
the release notes: knowing is useful, being nagged about something you
cannot act on is not — and it teaches owners to ignore the one channel
that should matter.

🔑 The mode decides what is **said**, never what is **allowed**. An
automatic install that is charging still waits, and a held install still
refuses. A typo in the value falls back to manual, so a misspelling
cannot quietly switch off a notice somebody relies on.

New guard `tests/test_update_kommt_von_allein.py` (20 checks), including
one that all six translations carry the same keys — a new key reaching one
file renders raw German to the other five, and nothing was watching for
that before.

## v3.0.142 (2026-10-05)

### Fix: a rejected sign-in was read as a passing glitch

A Kia install stopped syncing and logged nothing but
`Token refresh failed, retrying once: Received unexpected statusCode`,
every ten minutes for close to six hours. That text is the provider's own
`retMsg`, and the upstream package raises it as `AuthenticationError`
(`ApiImplType1._check_response_for_errors`) — but it matches none of the
substrings this connector looked for, so the classifier returned "not a
credential problem", the caller retried, and the owner was shown raw
English with nothing in it to act on.

The classifier now asks the **exception class** before it reads the words.
It reads the class off the exception rather than importing the upstream
exception types, because the package is absent on a native Python 3.11
install and a classifier must never be the thing that raises. A rejected
sign-in therefore always yields a message, which is also what stops the
retry: an expired credential cannot be revived by asking again, and every
extra attempt pushes the account toward a captcha.

Two more answers get their own wording instead of a password checklist:

- **An expired token.** Installs set up through the one-off browser flow
  store a 48-character refresh token in the password field. Once it stops
  being exchangeable, the package falls back to a full login and sends
  that token as the password, which cannot work. The hint now says the
  token expired and that an account password belongs there instead —
  decided by the shape of the stored credential, so an install that really
  does use a password still gets the password checklist.
- **The daily request quota.** Retrying is the one reaction that makes a
  rate limit worse, so it is named, and the hint says not to push a manual
  force refresh after it.

### Fix: a 12 V reading above 100 % is not a measurement

After work on the 12 V battery the car answers 255 — `0xFF`, "no value" —
until it has calibrated again. One install carried that sentinel for nine
syncs across eighteen hours, and it did damage twice over: the vehicle
history drew a 255 % spike, and `is_12v_low()` reads the newest stored
reading, so a sentinel on top of a weak battery reported "fine" and
released the force-refresh guard whose only job is to not wake a car on a
flat 12 V battery.

Percentages outside 0–100 are now dropped where they enter, the guard
ignores them in rows written earlier, and the history plot leaves a gap
instead of a spike. Deliberately a gate and not a clamp: 255 means
*unknown*, and folding it to 100 would invent a reading the car never
reported. Only the one field is dropped — every other value of that sync
is good, and the untouched payload stays in `raw_json`, so a one-off
cleanup of existing rows loses nothing.

### The name guard went green again

`tests/test_no_private_names.py` had been failing since the release
workflow gained its smoke test: three throwaway container names look like
installation hostnames to the guard. They are now listed as what they are,
which is the mechanism the guard documents for exactly this case. A guard
that is always red stops being read.

## v3.0.141 (2026-10-03)

### Fix: the settings page answered 500 on v3.0.140

The visibility map added in v3.0.140 cast its entries with a `bool`
filter. Jinja has no such filter and neither does Flask, so every request
for `/settings` ended in a `TemplateAssertionError` and a 500. Nothing
else on the page was wrong — and nothing else in the app was affected —
but the one page you need in order to change anything was unreachable.

The cast is gone; it was never needed, because the two places that read
the map ask for a truth value and nothing more.

It slipped through because the template was checked by **parsing** it,
and an unknown filter is not a parse error: `Environment.parse()` accepts
it without a murmur and only `compile()` raises. So
`tests/test_settings_sections.py` now compiles every template in
`templates/`, which is the step that would have caught this before it
left the machine.

## v3.0.140 (2026-10-03)

### Notifications: Telegram alongside ntfy, and something worth saying

Notifications existed for exactly one purpose: a push when the machine came
up waiting for a disk passphrase. That is a message almost nobody needed and
nobody could switch off, and it was the only one the app ever sent.

There are now two channels and three kinds of event, each switchable on its
own:

- **Charges** — a charge was detected and filed. Both automatic paths report
  it; a charge typed into the form does not, because whoever typed it was
  already there.
- **Trouble** — the vehicle API stopped answering. Reported after three
  failed syncs in a row, not after the first: one failed call is a car
  asleep or a flaky network. One message per outage, and one when it comes
  back.
- **Updates** — a new version is available, or one is now running. The
  second is detected by comparing the running version against the last one
  seen at startup, which is the only way a container that swapped its whole
  image can report its own update.

**ntfy stays.** It needs no account and no bot — for a fresh install that is
the lowest hurdle there is. Telegram needs one chat with @BotFather but gives
a real inbox that stays searchable on every device. Pick either, or both.

**The bot token never leaves the server.** The settings page is told whether
a token is stored, never what it is, and an empty token field on save means
"keep the stored one". Anyone who can open the settings page could otherwise
read the token out of the response and post as that bot.

The config file keeps its three original keys, so an install that upgrades
into this version keeps its ntfy settings, and a file written before this
change loads with sensible defaults instead of an error.

### An update check that could not be made no longer reports "up to date"

`check_for_update` returned the same `(None, None)` whether GitHub had
nothing newer or could not be reached at all, and the settings page
turned that into a green "you're up to date". For a flaky minute that is
merely wrong; for an installation that cannot reach the release server —
no route out, DNS pointed elsewhere, a firewall in between — it is a
standing false statement about the version it is running.

The reason for a failed check is now kept and reported, and the page has
its own message for it: whether a newer version exists is unknown, which
is not the same as being current. The return value is unchanged, so
every existing caller keeps working.

### Comments no longer name real installations or real places

Bugs get chased on real machines, and the comment explaining the fix
kept the machine's hostname — in one place the saved location labels of
a real trip log, which were a street and a district. Those comments were
accurate and useful and also other people's data, in a public
repository.

The observations stay, the identities are gone: a dated report from a
reference install explains the guard just as well as a dated report from
a named one, and a chain of three places works just as well as A → B →
C. `tests/test_no_private_names.py` keeps it that way. Every host in
this project is named `ev-<something>` out of a short, knowable list, so
a hostname that is somebody's machine stands out structurally and the
test says so; adding a legitimate new name means editing that list,
which is the point. Place and person names are not structural, so the
list of those lives in a file outside the repository — a blocklist in
the repository would publish exactly what it blocks.

### Holding updates on one installation

Some machines must not move to the next version yet. A host part-way
through a migration is the clearest case: the release is right for every
other install and wrong for this one, and "wrong" means somebody presses
"Install now" and their system stops working. Until now the only way to
prevent that was to ask people not to press it.

An installation can now carry an **update hold**: a reason, and a
condition under which it lifts.

```json
{
  "reason": "This host is being replaced by a container install.",
  "until": "container",
  "set_at": "2026-10-03",
  "set_by": "ops"
}
```

Written as `UPDATE_HOLD.json` beside `app.py`, or as `EV_UPDATE_HOLD`
(plus optional `EV_UPDATE_HOLD_UNTIL`) in the environment, which is the
natural shape for a compose file. `until` is either `forever` — only
removing it lifts the hold — or `container`, which lifts by itself once
the app really is running in a container.

The condition is re-evaluated on every check rather than decided once and
stored, and that is the point: when a host is replaced by a container,
its data directory is copied across. A hold that had stored its verdict
would arrive with that copy and freeze the very thing it was waiting
for. So the hold file lives with the application, not with the data —
also because a hold recorded on an encrypted data volume is unreadable
at exactly the moment the machine is in an odd state.

Three properties were the whole reason to build it rather than hide the
button:

- **It is refused in the API, not just missing from the page.** `POST
  /api/update/install` answers `409 update_held`, and `apply_update`
  refuses before downloading anything. Neither the charging-gate
  override nor the in-container override lifts a hold — those exist for
  questions of timing and file layout, and a hold is neither.
- **There is no way to lift it from the web UI.** A switch next to the
  button would make it a two-click update. Lifting a hold takes
  filesystem access or an edit to the compose file.
- **A release cannot delete a hold placed against it.** The file name is
  in all three update exclude lists.

The settings page still names the new version and still links the release
notes — knowing is useful either way — and shows the reason where the
button used to be. An unreadable hold file holds anyway, with a reason
saying where to look: a settings card nobody needs is untidy, but an
update that slips past a deliberate block breaks a running system.

### One place answers whether this is a container

The capability checks added above shipped with their own copy of the
container detection, and the copy was already the weaker of the two: it
missed containerd, Podman and Kubernetes, and accepted any non-empty
`EV_IN_CONTAINER` where `runtime_env` — which calls itself the one place
that answers it, and which the update path trusts to pick its
strategy — wants exactly `1`. It now forwards there.

### Settings: only what this install can actually do

The settings page grew up on one kind of machine — a Debian VM that held
its own certificate, could ask apt for security updates and could reboot
itself. It offered all of that everywhere, so a container install got a
card promising Debian security updates on a system without apt, a reboot
button with nothing to reboot, and a "fetch token" button that would
pip-install Selenium into a layer the next image pull throws away and
then fail for want of a browser.

Each of those is now shown only where it can work, decided by looking
rather than by guessing the shape of the install — the same way the LUKS
cards have been gated since v3.0.94. A native install with apt and sudo
sees exactly what it saw before.

- **Security updates** need `unattended-upgrade` *and* sudo.
- **The reboot button** needs a `shutdown` binary *and* sudo.
- **The browser token fetch** needs a browser binary. The "paste the
  token from the URL" path next to it needs nothing and stays, so an
  install without a browser still has a way through.
- **The app's own HTTPS card** is hidden when the request arrived through
  a proxy, because whatever forwards for us is also what terminates TLS.
  It replaces a rule that asked whether the *client* was on a Tailscale
  address, which answered differently for two people looking at the same
  install. Where nothing forwards, the card is shown — hiding a switch
  somebody needs is worse than showing one they do not.

### The settings sidebar and the settings cards now come from one list

They were two places saying the same thing, and they had drifted. `ssl`
sat unconditionally in the sidebar list while its card was behind a
condition, so on every install that hid the card the sidebar kept a link
to a section that was not on the page. The other direction had happened
too: the sync-audit card existed with no way to reach it from the
sidebar.

One list now carries the order, one map carries the visibility, and the
sidebar and the cards both read them. `tests/test_settings_sections.py`
fails if they ever disagree again, in either direction.

### Removed a root privilege nothing was using

`deploy/install.sh` installed this sudoers rule on every native install:

```
<service user> ALL=(root) NOPASSWD: /usr/sbin/chpasswd
```

The comment said "password change for the web-login user". That stopped
being true in v2.14, when the web login moved into the app's own database as
a hash and the wizard stopped touching unix accounts. The rule stayed behind,
and it granted far more than its comment claimed: `chpasswd` reads
`user:password` pairs from standard input and takes no argument that could be
restricted, so the account running the web app could set **root's** password.
Nothing in the code has called it for over a year.

New installs no longer get the rule. An existing install keeps it until the
installer runs again — `sudo -l` as the service user shows whether it is
still there.

### The startup banner no longer announces someone else's car

It printed `Config.CAR_MODEL`, a constant, so every install on earth
announced the same car model on startup regardless of what was configured.
Every other place in the app reads the configured value and falls back to the
constant; this one could not, because it runs before an application context
exists. The line is gone — no name is better than a wrong one.

## v3.0.139 (2026-10-01)

### Before filing a charge, ask whether one is already filed

The rule added in v3.0.136 — a meter reading nobody claims files the charge
itself — had a hole that only a full re-fetch could open, and it opened it on a
live system: two charges were filed a second time for days that already had one.

The analyzer's idea of a window moves while its samples settle. On a full fetch
it answered about two older charges again, each shifted by a few minutes and
carrying slightly different kilowatt-hours. Neither reading matched: an entry
already tied to a *different* reading is no candidate, because a reading and an
entry are one to one. So both came out unmatched — and the new rule did what it
was built to do and filed them.

`match_one` answers "which entry may this reading be attached to". Before
filing, the question is a different one: **does a charge exist here at all?** —
and an entry that already carries another reading is exactly the case that
matters. That question is now asked, without the gates the matcher applies, and
a reading whose window is already covered names the entry it belongs to instead
of becoming a second one.

A real second charge on the same day — morning and evening — is untouched; only
an *overlapping* window counts as already filed.

## v3.0.138 (2026-10-01)

### Thrown away stays thrown away — and a charge offered twice stays one charge

Discarding a reading deleted the row and nothing else. `store_charges` finds a
reading by `(device_key, source_id)`, so with the row gone the next fetch that
covers the window files it again as new. A routine sync only asks for what is
new and never noticed — but a *full* one (the backfill window, or the first
sync after a long outage) walks months, and every reading anybody ever cleaned
up would come back at once, with nothing to say why.

A discarded reading is now remembered in its own small table: device, id, start,
end, energy and when it went. A fetch leaves those out and logs how many it left
out, so "nothing new" is never confused with "something was quietly dropped".
The end is kept alongside the id because the analyzer offers one charge again
with a later start while its samples settle — a different id for the same
charge — and a meter cannot end two sessions on one device in the same second.
Nothing is lost by remembering: the rows *are* the record of what was thrown
away, and deleting one lets its reading back in.

**A second answer about a charge that is already filed is no longer filed
beside it.** That is where open lists came from: the entry is settled, and an
answer carrying *less* energy is the same charge seen incompletely — it can
never be used for anything. It is the same criterion a clean-up had to apply by
hand twice ("an open reading is superfluous once its window is covered by a
matched one"); it belongs in the code, not in somebody's afternoon.

🔴 One half of that rule must stay open, and does: an answer carrying **more**
energy than the matched reading is still filed on its own. That is exactly how
an incomplete reading gets corrected — see v3.0.135, where a matched reading
held half a charge and the complete answer arrived later. The matched reading
itself is never rewritten by a fetch, which was and remains the point.

## v3.0.137 (2026-10-01)

### A charge the meter filed gets its grid intensity too

The entry filed in v3.0.136 arrived without a CO2 figure, and on a live system
that is not a small gap: every other charge carries one, so the row looks
complete while a column is quietly empty. The car-side detector fetches the
grid intensity for its own window; the self-healing backfill otherwise only
runs at boot, so a meter-filed charge would have waited for the next restart.
The link now kicks that backfill when it has filed something — rate limited,
and a no-op when nothing is missing, exactly the call the other sync paths
already make. The counter for filed charges also reaches the result the
settings page reads.

## v3.0.136 (2026-10-01)

### A meter reading nobody claims now files the charge itself

Until now the wallbox link could only ever *decorate* an entry the car-side
detector had already found. So every weakness of that detector cost a whole
charge — while the measurement sat right next to it holding exactly what was
missing. Three times in four days, each time a different weakness: the drive
home was not subtracted from the starting state of charge; a stale charging
flag aborted the fallback detector; and finally the only sync before the
charging flag was already an hour *inside* the charge.

That last one is worth spelling out, because no threshold would have caught
it. The car reported at 07:02 and then not again until 16:40 — by which time
the wallbox had been delivering for an hour. The reading taken as "the state
of charge before the charge" was really a state of charge *during* it: 85 %,
rising to 87 % by the end. A two-percent gain, under the three-percent
threshold, charge dropped — while the meter had 4.956 kWh to the watt-hour.

Patching the fourth weakness the same way would be a treadmill, so the meter
now gets to file the charge itself. It may do so only where the car can be
**shown** to have been the one charging, by one of two independent routes:

* the car itself reported `is_charging` inside the window; or
* the car stood at home across the whole window — same odometer on both
  sides — and its battery was fuller afterwards. A battery that gains while
  the car does not move was charging; there is no other way for it to gain.

The silent half matters more than the loud one. Two of one wallbox's readings
belong to a visitor's car and look exactly like a big home charge: through the
first the house car sat at 100 % and never moved, and over the second it *lost*
charge. Neither route fires for them. Filing those would have moved a
stranger's kilowatt-hours into somebody's running costs, and nothing afterwards
would have looked wrong.

Four more gates, each one quotable:

* **Large enough to be a charge at all.** The car-side detector draws that
  line at a three-percent gain; at the wall the same gain is that share of the
  battery plus the charge losses — the same bar, measured instead of inferred.
  On one wallbox it lands at 1.89 kWh and separates eight short plug-ins
  (0.33 … 1.74 kWh, nobody ever called them charges) from every reading ever
  matched to one (4.16 kWh and up).
* **The car side goes first.** Its trigger is the sync reporting
  `is_charging=0` after a charge; until that sync exists the entry may still
  arrive from the car, and the day would end up with two.
* **One car per box.** Where more than one car is linked, nothing is guessed —
  as everywhere else in this link.
* **"Annotate only" means annotate only.** A link that may not take a number
  over must not create a whole entry either.

The entry it files carries the measured kilowatt-hours, the time window, the
place and the state of charge the car *ended* at — and leaves the starting one
**empty**, because nobody measured it. An opaque charge is a shape this app has
always supported, and an invented pair of bounds would poison the SoC
statistics and the efficiency base for good. It is also what keeps the car-side
detectors away from it: both bail out on a same-day charge without bounds, so
the same charge cannot be filed twice.

Readings that are *not* filed now say why, next to the reading, instead of only
saying that nobody claimed them.

## v3.0.135 (2026-09-30)

### Two detectors handed one charge to each other, and half an answer from the meter was taken as the truth

Three faults that fed each other, all of them silent. A car charges at
home between two cloud syncs; its brand's cloud keeps reporting
``is_charging`` for hours after the charge has ended; and the house's
energy analyzer is asked for the charge while its own data is still
settling.

**A drive inside the primary detector's window is now taken off the
start.** The detector owns every window in which the car reported
charging, and it read the state of charge from the last sync before
that window — which may be from before the car drove home. A real case:
parked at 92 %, 23 km home, 6.9 kWh charged, next sync 94 %. A gain of
2 % against a 3 % threshold, so the charge was dropped while the meter
had it to the watt-hour. The SoC-rise fallback has subtracted the drive
since v3.0.47; the primary detector now does the same, with the same
constant.

**The fallback's charging guard no longer fires beyond the rise it is
measuring.** Walking back to the SoC valley, it bailed on any charging
row it met — including one whose state of charge was above the running
minimum, which merely ends the walk and belongs to a different charge.
One stale charging row therefore cost the *next* day's charge as well.
The guard now runs only over the rows the walk actually crosses, which
is what its comment always said.

**A reading smaller than the battery's own gain is no longer adopted.**
A meter cannot have delivered less energy than the battery demonstrably
gained, so such a reading is not a small charge but an incomplete
answer: while a long charge is still moving into the analyzer's
database, a hole in the middle reads as two sessions with a pause and
only the covered parts are counted. Two charges had been halved that
way (34.8 kWh filed as 16.3, 32.7 as 18.4) with nothing to see
afterwards. The reading is now held as ``conflict``, names the entry it
belongs to and says why, and every later pass tries again — the
analyzer usually answers completely once its samples have settled.
Below 0.75 of the SoC gain; measured over 32 real charges the honest
ratio never fell under 0.88, and a high ratio is never a gate.

**One charge no longer becomes several readings.** The analyzer's id is
derived from the charge's window, and that window moves while its data
is settling: the same charge came back with a later start on every
poll, 14 ghosts among 27 open readings. Of two answers about the same
device and the same end, the one reporting more energy is kept — an
incomplete answer loses energy, it never invents any.

**New:** ``POST /api/wallbox/discard`` and a button beside each open
reading, for the ghosts an older installation already has on file. It
refuses a reading a charge entry is built on: detach it first.

## v3.0.134 (2026-09-17)

### Report: the ratios are formed only over the days that have kilometre data

v3.0.133 moved the report's kilometres from GPS trips to the charge
odometers — right for an installation that always entered a mileage,
still wrong for one that did not: two years of charges with mileage on
the last three months read 22 EUR/100 km and 134 kWh/100 km, because
the whole cost was divided by three months of kilometres.

Cost per 100 km, kWh per 100 km and the fuel-car comparison now use
only the charges inside the span that has kilometre data: from the
first odometer reading (charge or vehicle sync) or GPS trip in the
range — or the range's start, if the car was already tracked before it
— to the range's end. Totals (kWh, cost, CO2) still count every charge.
When that span is shorter than the chosen range, the cost KPI shows the
dates it refers to. The summary carries ``km_basis_from``,
``km_basis_to``, ``ratio_cost`` and ``ratio_kwh``.

## v3.0.133 (2026-09-17)

### Report: cost per 100 km now divides cost and kilometres from the same span

Picking "all time" in the report could show a cost per 100 km several
times the dashboard figure (75 EUR/100 km on a real installation). The
report summed the cost of every charge since the first entry, but took
its kilometres from GPS trips — and trips only exist from the day the
vehicle connector started logging. Years of cost were divided by weeks
of driving. The same mismatch, smaller, affected every range that
reaches back before the first trip: kWh/100 km, the fuel-car comparison
and the savings figures all used the same kilometres.

Kilometres for those figures now come from the odometer on the charges,
exactly as on the dashboard: highest reading in the window minus the
last reading before it (or the first inside it). GPS trips keep feeding
the trip plots, and remain the basis only where no odometer was ever
recorded. The summary reports which basis was used (``km_source``) and
the trip kilometres separately (``trip_km``).

## v3.0.132 (2026-09-16)

### A home charge that ended just before a poll is no longer lost

The routine poll of the wallbox link asked the analyzer for "everything
since my last poll". The analyzer withholds a charge until it has been
over for its settle window (20 minutes). Put together, that lost real
charges: a charge that ended a minute before a poll was withheld there,
and the next poll asked "since that poll" — the charge, now settled,
had ended before it, and was never offered again. At a 30-minute poll,
two charges in three went that way; only the initial backfill ever
delivered anything. Found on a 6.2 kWh PV-surplus charge that the car's
own cloud had reported too thinly to be detected on its own.

The poll now reaches back over the settle window plus an hour. Filing
is by the analyzer's id, so the overlap costs nothing and never
duplicates. Works with analyzers before 16.88.0 too; that version
closes the same gap from its side.

## v3.0.131 (2026-09-14)

### The CO2 correction reaches the entries that were already filed

v3.0.130 mixed the carbon intensity of a measured charge — but only
while taking a measurement over. An entry that had already been filed
under an older version was ticked off and never looked at again, so the
very charges on screen kept their grid mix. The catch-up now asks each
question separately, and corrects those too, once each.

### A word for the companion app

Settings › App info now carries one sentence and a link to the Shelly
Energy Analyzer — the other half of the wallbox link: it measures with
Shelly meters what really flows in the house and hands this app the
measured kWh of every charge, split into sun, battery and grid. Same
author, free, self-hosted.

## v3.0.130 (2026-09-14)

### The CO2 of a mixed charge is now mixed too

The app books one carbon intensity per charge. For a charge at a home
wallbox that was a fiction: 5.63 kWh of sunshine and 0.011 kWh of grid
were booked at the grid mix — roughly ten times too much for a charge
that was almost carbon-free.

Where the house meter measured the split, the intensity now follows it:
own generation at the PV figure from Settings (production CO2 amortised
over the system's yield and lifetime), the grid part at the grid
intensity for that window, weighted by the kilowatt-hours. A house
without PV is unaffected — all grid stays all grid.

The house battery counts as own generation, the same way the charge is
priced: what comes out of it went in from the roof. A house that charges
its battery off the grid at night is flattered by that, and the meter
cannot tell the two apart — better said out loud than papered over with
a third invented number.

Nothing is invented anywhere: no PV figure in Settings, no grid figure
for the window, or no measured split, and the entry keeps exactly what
it had. The undo restores the original intensity along with the rest.

## v3.0.129 (2026-09-14)

### A charge at your own wallbox needs no checking

A charge the app detects by itself is filed with a "please check" flag,
because nobody has confirmed the numbers. At the owner's own wallbox
somebody has: the house meter sat in the wire and recorded the whole
charge. So a measured home charge no longer asks to be checked, and the
note that asked is replaced by one that says where the numbers came
from. A note somebody typed themselves is never touched.

The meter now also fills in what the app has always had a category for
and nobody ever ticked: where nine tenths or more of a charge came from
the sun and the house battery, the entry is typed as a PV charge — the
rest as AC. Only a **known** mix may do that. A house with no PV knows
its mix exactly (all grid) even though it pays a flat tariff, while a
house whose meters saw nothing knows nothing — and an unmeasured charge
is not evidence of grid power.

Every charge the meter measured now carries its mix as a thin bar in the
history list, in the same three colours the charge curve uses: sun,
battery, grid. What a percentage says for one charge, the bar says for
the whole list at a glance.

Two consequences worth knowing:

- At home the meter now wins over a typed-in price as well. It is the
  only real measurement of the two, and every adoption stays reversible
  — the undo puts the numbers, the flag, the type and the note back.
- Adoptions from earlier versions are brought along once, so older home
  charges do not keep asking to be checked.

Also: the sync endpoint honours the `days` it is given instead of
silently dropping it.

## v3.0.128 (2026-09-14)

### A home without solar gets its charge curve too

The analyzer used to hand over a charge curve only where supply meters
could split it into sun, battery and grid. A household that simply
charges off the grid got an empty box — although the wallbox meter had
recorded every minute of the charge.

It now arrives here as well, in one colour, and the curve says which of
three things it means: a measured split, a house with no generation at
all (the whole curve is grid, stated rather than guessed), or a house
whose generation exists but could not be attributed to this window — the
course is shown, the colours are not invented. The legend follows: no
"0 min" rows for equipment the house does not have.

The kW axis no longer cuts its own labels in half either: the left
gutter was a fixed 40 px, which fits "9.9 kW" but not "11.8 kW", so a
charge that pulled eleven kilowatts was labelled 1.8. It is measured
now, with the font the labels are drawn in.

Requires the analyzer at 16.86.0 or newer for the one-colour curve;
older analyzers keep answering as before.

## v3.0.127 (2026-09-14)

### The house meter and this app now tell the same story about a home charge

Two programs knew half of a home charge each, and neither could work out
the other's half.

This one knows *which* car was plugged in, what its state of charge did
and how far it then drove. A home energy analyzer — the Shelly Energy
Analyzer — knows how many kilowatt-hours actually went through the
wallbox and, where a grid meter and a PV or battery series cover the
window, how many of them came from the sun, from the house battery and
from the grid, and what that really cost. On a sunny surplus charge those
two figures are not close: the app has a theoretical number derived from
the state of charge and prices every kilowatt-hour at the consumer
tariff, while most of them were never bought at all.

So the app now fetches the measurement and files it against the charge it
belongs to. Settings → Wallbox takes the analyzer's address and a link
token; each car is bound to the wallbox it charges on. Past charges are
pulled in the same pass, as far back as configured.

**What it does with what it finds**

* The history table marks a charge the meter measured, with the share
  that came from your own roof, and a click opens the charge curve —
  the same picture the analyzer draws, bands and all, not a second
  rendering of the same data that could tell a different story.
* The measured kilowatt-hours and the real cost are taken over into the
  charge entry, so consumption, cost per 100 km and every total built on
  them stop over-charging surplus charging. Reversible: what stood in the
  entry before is kept, and one click puts it back.
* A price somebody typed in by hand is left alone. Adopting it would
  discard a decision without saying so, which is why the default only
  overwrites entries the app detected by itself or that carry no price at
  all — and why "always" and "never" are both offered.

**Where it deliberately refuses to answer**

With two cars on one wallbox the meter cannot say which was plugged in.
Where two cars each have a charge in the same window, the reading is
filed as *ambiguous* and listed in Settings for a person to settle —
never attached to whichever one happens to be closer. Energy is used to
break a tie, never to make the decision: the meter measures at the wall
and the entry may hold a figure derived from the state of charge, so the
two legitimately differ by the charge losses. A DC charge is never
claimed at all — that happened at a fast charger.

A reading that finds no charge is kept rather than dropped: the car often
syncs later, the entry appears, and the next pass matches it cleanly.

**Other things worth knowing**

* The link is read-only and pull-only. The analyzer never writes here,
  and the token is never sent to the browser — the charge curve is
  fetched through this server, so the settings page can sit open on a
  screen without handing the key to whoever walks past.
* Where no supply meter covered a charge, the three shares are reported
  as *unmeasured* rather than as zeros. "No sun measured" and "no sun"
  are different statements and only one of them may be shown as 0 %.
* The two clocks are allowed to disagree by 90 minutes by default: a car
  cloud reports a state change long after it happened, while the wallbox
  knows to the second.
* New: one table for the meter's readings, two nullable columns
  elsewhere. An installation that never connects an analyzer carries two
  empty columns and behaves exactly as before.

Measured rather than argued: 52 checks over the matching rules, each one
from both sides — the rule fires when it should and stays quiet when it
should not — plus ten that drive a real server against a stand-in
analyzer, from the migration through the settings form to the curve the
browser receives, and a run of the two real programs against each other:
a charge the app had logged as a theoretical 16.00 kWh at the consumer
tariff came back as a measured 14.00 kWh, 100 % from the roof, at €0.00.

## v3.0.126 (2026-09-10)

### A container can now update itself, from a phone, with no shell

v3.0.125 established that a container must not swap its own files — the
new code lands in the writable layer and the next `docker compose pull`
throws it away — and left the owner with a command to type. That assumes
they are sitting at the host. They may be on another continent while the
server hums away at home.

So a small sibling container does the work. The app asks by dropping a
marker into a shared volume; the sibling pulls the new image and
recreates the app. The button is back, and this time what it does
survives.

**The app itself has no Docker access at all.** The marker is a trigger,
not an instruction: everything the sibling may do is fixed in its script,
so the worst anyone reaching the web UI can cause is "update to the
published image" — never an arbitrary container, image or command.

Existing installations gain the sibling by re-running the same one-line
installer they were set up with. Where it is absent, the update card
falls back to showing the command, exactly as in v3.0.125 — nothing
breaks for anyone who does not want another container.

Proven on a real stack rather than argued: an install on one version,
a newer image published, one button press, and 18 seconds later the app
answered on the new version — data volume untouched, and the sibling
itself never restarted.

### Finding — and removing — readings filed under the wrong car

The picker bug fixed in v3.0.125 wrote one vehicle's readings into
another vehicle's history. Stopping it could not undo what had already
been written, and there was no way to even see it: the raw-data list
showed every vehicle's rows together with nothing saying which car each
came from.

Settings now has **Check vehicle data**. The test is the vehicle's own
history judging itself — an odometer only ever rises, so a reading below
one that came earlier is impossible. It needs no brand knowledge and no
threshold anyone has to tune.

It is also honest about its limits, which is why nothing is deleted
automatically and nothing comes pre-ticked:

* every finding shows how far off it is, because a few kilometres is
  usually the car re-reporting a cached value while thousands is another
  vehicle, and only a person can judge which;
* two cars with almost identical mileage produce rows that are wrong but
  not impossible, and those are not detected — the check reports what it
  can prove.

The raw-data list now follows the picker, names the vehicle on every row
and marks the ones that do not fit.

### More places that were still answering for the first vehicle

The same sweep as v3.0.125, carried further:

* the trip log's brand buttons and GPS freshness described the first
  vehicle while the picker said otherwise;
* the SDK trip backfill read the first vehicle's brand and then walked
  its trips — the function has taken a vehicle since multi-vehicle
  support landed and nobody passed one;
* the regeneration fallback asked the legacy key what brand a trip
  belonged to while already holding the vehicle it was scoped to;
* the raw-data detail view labelled every payload with the first
  vehicle's brand.

### The fleet table now says which Škoda access a car uses

Both connectors are simply called "Škoda", so the overview showed the
same word for the current interface and for the one that stops serving
third parties in October 2026 — the one thing an owner sitting on the
old access needs to be told, and the only place they would look. The
dropdown in the form had said it all along; the table now does too.

## v3.0.125 (2026-09-10)

### The credential form now asks for what the brand actually needs

Setting up a car on the official Škoda API means an API key and a VIN — that
interface has no account, no password and no PIN. The form nevertheless
presented the same five boxes to every brand alike ("user name", "password",
"PIN", "region", "VIN"), so there was nothing to do but try which box the key
belonged in.

The information had been in the code all along: every connector implements
`credential_fields()`, and nothing read it. Now the form draws from it — which
boxes appear, what they are called, the help text under them, and whether a
value is a free text or a list to pick from. Škoda's key box links straight to
the page where the key is created. Kia's region became a list instead of a
text field, and Renault's locale — which is what that connector actually reads
— became one too.

Three consequences worth naming:

* **XPENG is selectable.** It signs in with an Enode client ID and secret, and
  was left out of the brand list precisely because both boxes were labelled for
  an account login. Now they are labelled correctly.
* **A brand can describe itself before its package is installed**, which is the
  situation anyone choosing a brand is actually in.
* **A box the brand does not use is not sent, and what is not sent is not
  overwritten**, so glancing at another brand no longer clears a stored VIN.

### Switching vehicles showed the first car's data — and stored it as the second

On an installation with two cars, the picker in the top right chose which car
the page was *labelled* for, but every live-data route read its brand and
credentials from a set of flat configuration keys that describe the **first**
vehicle only. Measured on two vehicles: with the second car selected, the
dashboard answered with the first car's state of charge, range, 12 V level and
mileage.

The damaging half was invisible: the row that came back was then credited to
the *selected* car, so one vehicle's odometer was written into the other
vehicle's history, where the trip derivation reads it.

The car that gets asked and the car that gets credited now come from one
resolution and cannot disagree. Alongside it:

* the browser-side cache is keyed by vehicle, so a page no longer paints the
  other car's values from cache before its first request goes out;
* the daily API budget is counted per vehicle for manual refreshes too — the
  background sync had done that since multi-vehicle support landed, so
  refreshing one car used to spend the other car's allowance;
* the region column is no longer forced to upper case. One column carries
  `EU` (Kia), `eu` (MG) and `de_DE` (Renault); MG's gateway table is lower case
  and fell back to Europe on a miss, so a China MG was quietly served the
  European gateway. Each connector now normalises its own value.
* Renault and Dacia read a `locale`, and no credential dictionary anywhere
  carried that key — the region picked in the form never reached them. There
  were seven hand-written copies of that dictionary; there is one now.

### A container install updates by pulling its image

Measured on the published image rather than assumed: an in-app update inside a
container does apply, and survives a restart — but the application code lives
in the image, and only the data directory is a volume. The new files therefore
sit in the container's writable layer, which is exactly what `docker compose
pull` discards when it recreates the container. The version then goes back to
what the image carries, with nothing to say so, and the updater's own rollback
copy is gone too.

So a container is told the truth instead. The check still runs and still links
the release notes; in place of the install button there is the one line that
does the job, with a button to copy it. Everything the app has written stays in
the volume and is untouched by the pull.

Native and virtual-machine installations are unaffected: the in-app update
works there exactly as before.

### Also

* The Kia/Hyundai hint still said a refresh token was needed instead of a
  password. Direct password sign-in has worked since v3.0.108 on Python 3.12;
  the browser token is the fallback for older installations, and the hint now
  says that.
* A vehicle counts as configured when it has what its own brand needs, rather
  than "any user name" — a name left behind by a previous brand is not a
  credential the current connector will ever send.

## v3.0.124 (2026-09-09)

### The "test connection" button worked for two brands out of ten

It called `connector._ensure_auth()` — a **private** method that only the
Kia/Hyundai and XPENG connectors happen to define. For VW, Škoda, Seat, Cupra,
Audi, Tesla, Renault, Dacia, Polestar, MG, Smart and Porsche the button
answered with an AttributeError instead of a verdict, and had done so for as
long as those brands existed. The XPENG connector even carried a comment
explaining that its `_ensure_auth` was named that way "so the Testen button
works", which documents the problem rather than fixing it: a private name had
become an accidental interface that every new brand had to guess.

There is a public one now, `verify_credentials()`, with a default that works
for any connector. Brands that can explain *why* a sign-in failed override it
and keep their better wording — the official Škoda API, for instance, now
answers "Missing or invalid API key" instead of a Python attribute error.

### The Škoda API key can be replaced

The key expires, and until now it could only be entered once — during the
changeover. After that no field led back to it, so a key approaching its
expiry date could not be renewed at all. The expiry line in Settings now
carries a "Replace the API key" form. The new key is checked against the car
before it is stored; if the check fails, the existing one is left untouched.

## v3.0.123 (2026-09-09)

### Half the app still talked to the Škoda API that is being switched off

A vehicle's brand is stored in two places: the row in `vehicles`, which
drives the background sync, and a flat set of `vehicle_api_*` keys in
AppConfig, which drive the single-vehicle code paths — including the
dashboard's live status.

The changeover form wrote only the row. So after switching a car to the
official API, the background sync correctly used it while the dashboard kept
calling the old one, and **each looked right on its own**: the settings page
showed the new brand, the sync history showed data from the official API, and
only the newest record — the one the dashboard had written — was still from
the retiring connector.

The copying now happens in one function that both the changeover and the
vehicle form call, and an install where the two have already drifted repairs
itself on the next start. Nobody should have to notice this themselves.

### Fixed

- The account name from the retiring Škoda access is cleared from the legacy
  keys as well. It no longer unlocks anything and only made the install look
  configured.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.122 (2026-09-09)

### The remote-control opt-in did nothing at all

Switching it on sent no request, showed no error, and was back off after
the next page load. The switch is bound by an inline script that sits in the
middle of the settings page, and an inline script runs immediately — while the
section it binds to is rendered thousands of characters further down. So
`querySelectorAll` matched nothing, no handler was attached, and there was
nothing anywhere to explain the behaviour.

The handling now lives in one file, `static/js/remote_control.js`, using event
delegation on `document`. That cannot fail the same way: the listener sits on
something that always exists and the lookup happens when the click happens.
Both pages that offer remote control share it, so there is one implementation
to get right rather than two to keep in step.

### Remote control on the dashboard

When it is switched on for a vehicle, the controls appear on the dashboard
itself instead of only in Settings. When it is not, nothing appears there —
the prominent placement must not become a way around the decision, so the
opt-in remains the condition for the card existing at all.

### Tests: the interface is now driven, not just rendered

Every test in this repo checked that the server answers correctly or that the
template produces the right markup. None of them pressed a button — which is
exactly why a control that rendered perfectly and did nothing could ship.

`tests/test_ui_behaviour.py` starts a real instance against a throwaway data
directory and drives it with a browser: it clicks the opt-in and requires that
a request reaches the server, that the switch stays on, that the command
buttons unlock and that the change survives as data; and it checks that the
dashboard shows no controls for a vehicle that never opted in. The test was
confirmed against the original defect before the fix — it fails there with
"no request reached the server".

`EV_DATA_DIR` now relocates everything the app writes, which is what lets that
test run without touching a real installation's database.

### The Škoda API key expiry is actually shown now

v3.0.121 read the key's expiry date from every response and shipped the
warning text in six languages — and then rendered it nowhere. The promise that
the app "warns before service stops rather than after" was not kept: the key
would simply have expired one morning and syncing would have stopped with a
401 and no explanation.

Settings now shows, per Škoda vehicle on the official API, when the key
expires and how much of the hourly request quota is left, and turns that into
a warning inside the last 30 days. A test keeps the strings and the template
together, because data that is collected and never displayed reads like a
feature in the code and is absent on the screen.

## v3.0.121 (2026-09-09)

### Škoda: the official API, before the old one is switched off

Škoda is retiring the unofficial app API that this app (and the community
libraries it builds on) has used for Škoda cars. The published date is October
2026. This release adds the official MyŠkoda Public API alongside it.

The official API is a different shape in three ways that matter:

- **An API key instead of an account.** The owner creates it in the MyŠkoda
  app, bound to the vehicles they choose, and it expires. The app reads the
  expiry from every response so it can warn before service stops rather than
  after.
- **One read endpoint and a hard quota.** Twenty requests per hour per
  vehicle, for reads and remote commands together. The app tracks the
  remaining budget from the response headers and keeps a few requests back, so
  a background refresh can no longer spend the last of the hour and leave a
  person's own "sync now" failing.
- **No trips and no charging history.** Those endpoints do not exist in the
  official API. Trips continue to be derived from parking events, as they
  already are for other brands; history already imported stays untouched.

**Switching over is one form.** A car still on the old access shows a notice in
Settings with the shutdown date and a field for the key and VIN. The
credentials are proved against the car before anything is written — a switch
that stored unverified credentials would take a working car offline hours
later, with the old ones already gone. Everything recorded so far stays with
the same vehicle.

Existing Škoda cars keep working until they are switched. The old access stays
selectable in the fleet form (a dropdown that cannot represent what is in the
database would silently rewrite it on the next save) but is no longer offered
when setting up a new car.

### Remote control — opt-in, per vehicle, off by default

Škoda's official API and the Kia/Hyundai SDK can both start and stop charging
and climate control; Kia/Hyundai can also lock and unlock. That is now
available from Settings, and it is **off until it is switched on for a
specific car**.

- Buttons are rendered from what the connector reports it can do, so no brand
  shows a control it cannot perform.
- Unlocking asks for its own confirmation. Allowing remote pre-heating in
  winter is not the same decision as being one stray click from unlocking the
  car in a car park.
- The opt-in is enforced in the API layer as well as the UI. A hidden button
  is not a safety property.
- Commands report "sent", never "done": these APIs answer 202 and the car acts
  afterwards.

Auxiliary heating is deliberately not included — its call requires the
vehicle's security PIN, which is a different credential with a different risk
profile than a read-only API key.

### Fixed

- Four separate places decided "is this car configured?" by asking whether a
  username was stored. The official Škoda API has no username at all, so a
  correctly configured car was told it had no credentials by the connection
  test and by the fleet table — and, worst of the four, was **skipped silently
  by the background sync**, so it simply never synced and said nothing. One
  shared answer now, with a test that stops a fifth copy appearing.
- The fleet table printed the raw brand key ('skoda_api') instead of the
  brand's name.
- An unknown lock state is no longer reported as "unlocked". The API
  documents three answers — locked, unlocked and *cannot tell* — and reading
  the third as "unlocked" puts an open-padlock warning on a car nobody can
  vouch for. Found by reading a real vehicle, not the specification.
- Range from the official API arrives in metres; reporting it unconverted
  would have claimed a range no electric car has.
- A car in motion reports no position. Reading the empty coordinates as 0/0
  would drop a pin in the Gulf of Guinea and corrupt the trip log.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.120 (2026-09-09)

### Every car brand now works out of the box in a container

The container image shipped no vehicle connector at all. Every brand tile in
the car wizard read "package needed", and the install button next to it
posted to `/api/vehicle/brand-install` — a route that has never existed in
this app. Flask answered with its HTML 404 page, the button did
`await r.json()` on it, and the user got "JSON.parse: unexpected character at
line 1 column 1". Nobody has ever been able to install a connector from the
wizard.

Both halves are gone. The image now bakes in every connector
(`requirements-vehicles.txt`), so a fresh container talks to all supported
brands the moment it starts, and a newer image brings newer connectors with
it. The button — still there for native installs — posts to
`/api/vehicle/install`, which is the route that exists.

Baking them in is not just convenience. A connector installed from the
running app lands in the container's writable layer, and `docker compose
pull` discards that layer on the next update: the car connection was lost
every single time the app was updated.

### Škoda, Seat, Cupra, Audi and Dacia were unreachable or wrong

The wizard's Škoda tile stored the brand as `vw`, so a Škoda was signed in
against VW WeConnect and could only fail. Seat and Cupra shared that tile and
that wrong value. Audi and Dacia had working connectors and no way at all to
pick them. The fleet form offered one lump entry, "VW Group (Skoda/Seat/VW)",
with the same single value behind it.

There is now one brand catalog, next to the connectors it describes, and both
the wizard and the fleet form render from it. Fourteen brands, each stored
under the key its own connector registers. Vehicles already stored as `vw`
keep working — that is still the VW connector's key.

### Smart and Porsche could never load

Both connectors imported names their libraries do not have: `SmartApi` was
dropped upstream and `SmartAccount` moved out of `pysmarthashtag.models`,
and `pyporscheconnectapi.client` no longer exists. The import failed, the
brand never registered, and the tile said "package needed" forever — while
the install button dutifully installed a package that changed nothing.

Both are rewritten against the current libraries. Note that the sign-in
itself is untested for these two brands: it needs a real manufacturer
account.

### The battery certificate crashed for any car with a Š in its name

The PDF text sanitiser had a docstring promising latin-1 safety and a
hand-written list of about ten replacements to deliver it. Anything outside
that list and outside latin-1 went straight to the PDF writer and raised —
"Škoda Enyaq" was enough. No Škoda owner could generate a battery
certificate at all.

It is now safe by construction: characters latin-1 cannot hold are reduced to
their base letter (Š → S) and, failing that, to "?". Characters latin-1 *can*
hold are untouched, so "Prüfung" and "Citroën" still read correctly.

### In-app updates now work in a container

"Check for update" and "install" worked on a systemd host and quietly could
not work in a container built from this repo's Dockerfile — which is every
container install except one private image that patches around it.

Two reasons, both fixed in the app where they belong rather than in a
Dockerfile:

- The updater picks between swapping files **in this process** and spawning a
  **detached helper** that waits for this process to die and then swaps from
  outside. It chose the helper whenever systemd was absent. In a container the
  app is PID 1, and when PID 1 exits the container stops and kills every other
  process in it — including a helper halfway through replacing files. The
  choice is now made on "is this a container" as well as "is this systemd".
- The dependency step looked only for a virtualenv next to the app. A
  container has none, so the step was skipped without a word: a release that
  shipped a new vehicle connector installed nothing, and the app came back
  reporting the new version while missing the very thing it was for. It now
  installs with the running interpreter when there is no virtualenv.

Restarting after the swap re-executes the process rather than exiting, so it
needs no init system, no supervisor and no restart policy. Marking inherited
descriptors close-on-exec first is part of that and not optional: the server's
listening socket is inheritable, and without it the replacement process finds
port 7654 already taken by a socket it inherited from itself, and the app is
gone.

Verified by running it: an update inside a container went 3.0.120 → 3.0.121
live, the container never restarted, a dependency that was new in that release
was really installed, and the pre-update backup and the crash-rollback marker
behaved exactly as they do on a systemd host.

### Fixed

- `requests` is no longer pinned to an exact version. `carconnectivity`
  requires `requests~=2.32.5`, which made the entire VW group unresolvable;
  on a native install pip quietly upgraded past the pin anyway. Now bounded
  below 3.x.
- Restarting the app was implemented three times — after a backup import,
  after a connector install, after a factory reset — and only one of the
  three had noticed that `sudo systemctl restart` does nothing in a
  container. The other two told the browser "restarting…" and then did not.
  All three now call one function that falls back to re-executing the
  process, which needs no init system, no supervisor and no restart policy.
- Fifteen `cert.*` strings were used with a German inline fallback and
  existed in none of the six translation files, so the OBD section of the
  battery certificate printed German in every language. They are translated
  now.
- The native installer and the in-app updater install the vehicle connectors
  one line at a time. A single unsatisfiable requirement — the Kia/Hyundai
  SDK needs Python 3.12 — used to be able to abort the whole file and cost
  the user every other brand as well. Deliberately without `--upgrade`: on a
  machine whose connector already works, a routine app update must not pull
  the newest release of it and change how a live car sync behaves. pip still
  upgrades when the requirement itself asks for it.
- A malformed date in `/api/co2/<date>` answered 500 with the raw parser
  text ("time data '1' does not match format '%Y-%m-%d'"), reporting the
  server as broken for what is a bad link. It answers 400 with a readable
  message now. All 57 GET routes were crawled; this was the only one.
- Five API error messages were hard-coded German and reached every language
  ("nicht eingeloggt", "Unbekanntes Paket: …"). Translated.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

### Tests

Two new suites, both static, so they run without a database, a Flask app or
any optional connector package:

- every `fetch()` in every template must resolve to a route the app
  registers (this is the check the missing `brand-install` route failed), and
  every translation key used anywhere must exist in all six languages;
- every brand offered in the UI must be registered by a connector, must have
  an installable package, and must be shipped in the image.

78 tests, up from 28.

## v3.0.119 (2026-09-09)

### German text reached every language in the car wizard

The wizard's status messages are written by JavaScript, and the template
reads them from a dictionary the server fills. Fourteen of those strings were
used; seven were ever filled. The rest fell through to the German literal
written next to them as a fallback — so a user on English, Spanish, French,
Italian or Dutch was told "Paket nötig" the moment they picked a brand that
needs a package installed, and "Verbindung OK!" when the connection worked.

The seven missing keys exist now and are handed to the page like the others.
They are not decoration: "package needed", the install button and the install
hint are the first three things anyone sees when adding a car.

### The OBD profile list said what it thinks, in German only

Three profile names carried a judgement inside the name — "experimentell,
unbestätigt", "nur SoH", "Zellen+Temp, SoC exp." — and a name is not
translated, so those words stayed German everywhere.

The judgement is now separate from the name. The name stays technical and
identical in every language ("XPENG (G6 — BMS 704/784)"); the note beside it
is translated. The list reads, for example, "XPENG (G6 — BMS 704/784) —
experimental, unverified" and says the same thing in all six languages.

### Fixed

**"Copy failed" in the raw vehicle data view** was hardcoded German.
- Ultra-wide screens (≥ 2200 px): page content stays in a centred column (max 2000 px) instead of stretching charts and tiles across the whole screen.

## v3.0.118 (2026-09-09)

### Installing with Docker is one command now

Until now the container was something you had to build yourself: clone the
repository, wait for the image, work out the port and the volume, and remember
to set a secret key. That is a lot of steps for someone who only wants to run
one app on a Linux box.

The image is now built here and published to the GitHub Container Registry for
**amd64 and arm64**, so a Raspberry Pi or an ARM NAS pulls the same one-line
install as a normal server. A compose file and an installer come with the
repository:

```
curl -fsSL https://raw.githubusercontent.com/robeertm/ev-charge-tracker/main/deploy/docker-install.sh | bash
```

It checks that Docker is present and usable, says plainly what to do when it is
not, generates a private `SECRET_KEY`, pulls the image and waits until the app
actually answers before reporting success — a started container is not the same
as a running app.

Running it again updates instead of breaking: the compose file is refreshed and
the image pulled, while the environment file and the data volume are left
alone. Rolling a new secret key on every run would have logged everyone out and
thrown away a hand-entered ENTSO-E token.

Charge history lives in a named volume and survives updates, restarts and
`docker compose down`.

The native systemd install is unchanged and remains the right choice where the
data directory has to sit on an encrypted volume.

### Encryption is opt-in now, not the default

The application stopped requiring LUKS in v3.0.94, but the installer had not
caught up: it pulled in `cryptsetup`, dropped the unlock helper into
`/usr/local/bin` and added a sudoers rule for `cryptsetup luksChangeKey` on
every machine — because the helper simply exists in the repository, not
because anyone had asked for encryption. A plain install has no use for any of
it.

The helper and its package are installed only when `EV_WITH_LUKS=1` says so.
A host that already has an encrypted `/dev/mapper/evdata` keeps them either
way: that is the same signal the application itself reads, so installer and
application can never disagree, and re-running the installer can never take
the unlock path away from a machine that depends on it to boot.


## v3.0.117 (2026-09-08)

### "Missing CO2" no longer counts charges that show a number

Making the backfill keep estimated charges on its list had a side effect on the
counter next to it: a charge carrying a fallback estimate was reported as
missing while the history showed a value for it. Two different questions were
being answered by one number.

They are separate now. What the status endpoint calls `missing` is what a user
would call missing — grid charges with no number at all. The new `pending`
counts everything that still owes a real value, estimates included, and that is
what the backfill runs on.

## v3.0.116 (2026-09-08)

### A grid outage no longer leaves the CO2 column empty

While the grid platform is unreachable there is nothing to look up, so every
charge made during the outage stayed blank. The energy side of the house solves
this by filling the gap with an estimate that carries its own label, so the real
value overwrites it on the next successful fetch. Charges now do the same.

The baseline is this install's **own** history: the median of the real values
already recorded, bucketed by the hour the charging started, over the last 120
days. Night charges are therefore estimated from night values, not from a daily
average that would flatten the difference. An hour with fewer than three real
values falls back to the overall median.

Two limits are deliberate:

- **Nothing is invented.** With fewer than five real values in the history there
  is no estimate at all and the field stays empty — that is the honest answer.
  A hard-coded constant is exactly the ghost value that was removed in v3.0.64.
- **Estimates never feed themselves.** Only real values enter the baseline, so a
  long outage cannot drift the estimate away from reality.

Every estimated value is stored with a marker and shown as `≈ 1.2 kg` in the
history, with the explanation on hover in all six languages. The backfill keeps
those rows on its list, replaces them the moment the platform answers again, and
clears the marker. Typing a value in by hand, or switching a charge to PV, also
clears it.

New: `services/co2_estimate.py`, the `co2_estimated` column with its migration,
and `tests/test_co2_estimate.py` with nine test groups covering the baseline, the
hour buckets, the filling, the replacement and the outage end to end.

## v3.0.115 (2026-09-08)

### An ENTSO-E outage no longer writes charges off

The Transparency Platform has been answering the documented REST endpoint
`https://web-api.tp.entsoe.eu/api` with a bare HTTP 404 since the end of August
2026 — the address every client of the platform uses, this one included. That is
a platform-side change, not a local fault, and while it lasts no CO2 value can
be looked up anywhere.

What made it worse than a pause: the service reported "could not reach ENTSO-E"
and "ENTSO-E has no data for that date" the same way, as a bare `None`. The
backfill counted the outage as a failed lookup, so every charge burned its retry
budget within a day or two and was then skipped for good. The whole period would
have stayed without CO2 even after the platform came back — silently.

The two cases are now told apart. A transport or import failure marks the
service as unreachable; the backfill sees that, stops the run without counting
an attempt, and picks up again at the next sync. An answered-but-empty lookup
still counts, so the retry ceiling keeps doing its job for a date the platform
genuinely does not have.

Nothing needs to be clicked when the platform returns: the next vehicle sync
kicks the backfill and the missing days fill themselves in.

Three new tests in `tests/test_co2_backfill.py` cover the outage, the honest
empty answer and the marking itself.

## v3.0.114 (2026-09-08)

### CO2 stayed empty after a charge until the app was restarted

A freshly detected charge is deliberately stored without CO2 when ENTSO-E has
not published the grid mix for that hour yet — that is the honest answer, and
the backfill thread is supposed to fill the real number in later. It never got
the chance: the backfill only ever started at boot, from the settings button,
or when a charge type change cleared a value. A charge that arrived after the
last restart therefore kept its empty CO2 for as long as the app kept running.

Three changes close that gap.

- **Every vehicle sync now kicks the backfill.** It is a no-op when nothing is
  missing, terminates on its own, and is rate limited to one run per 30 minutes
  so a burst of manual refreshes cannot spin it up repeatedly. With the default
  four-hour sync interval a charge gets a fresh attempt several times a day,
  which is exactly the timescale on which ENTSO-E catches up.
- **A charge from today no longer costs a retry.** The retry cap exists to stop
  polling a date the grid operator will never have. Missing data for the day
  that is still running is not that case — it is the normal state of affairs.
  Counting it would have spent the whole budget within hours now that the
  backfill runs far more often, and the charge would have been written off
  before the data ever appeared. From the next day on, attempts count as before.
- **Charges the cap had already written off get their budget back, once.** A
  one-off boot step resets the attempt counter on grid charges that are still
  without CO2, so entries frozen by the old behaviour are picked up by the
  self-heal that runs on the same boot. PV charges and charges that already have
  a value are left untouched.

Nothing about how the number itself is derived has changed: the window query,
the start-hour fallback and the daily average are as before, and a value is
still never invented from a neighbouring charge.

Four new tests in `tests/test_co2_backfill.py` cover the rate limit, the
today-costs-no-attempt rule, the one-off reset and the sync kick.

## v3.0.113 (2026-08-29)

### DC charges no longer inherit the AC charging loss

`kwh_loaded` is stored gross — the energy drawn from the wall — while the SoC
delta gives the net energy that actually reached the battery; the difference is
the recorded loss. AC and PV charges pass through the onboard charger and carry
that conversion loss, DC charges do not: they feed the pack directly. The
primary detector already made that distinction in `_gross_for()`, but three
other paths did not, so a DC charge could end up carrying a fictitious ~12 %
onboard-charger loss for the rest of its life.

- **Merging a SoC rise into an existing DC charge recomputed it as AC.** The
  merge branch of the SoC-rise fallback divided the net energy by the AC
  efficiency regardless of the target row's `charge_type`, silently inflating
  every DC charge it extended. It now mirrors `_gross_for()`.
- **Changing a charge's type left the old loss in place.** Both the bulk
  type-change endpoint and the single-charge edit form wrote the new
  `charge_type` but kept the `loss_kwh` that had been derived for the previous
  one — so an auto-detected AC charge re-typed to DC kept its ~12 % loss
  forever. The loss is now cleared on a type change and re-derived by
  `calculate_fields()`. A metered `kwh_loaded` is never recomputed, and in the
  edit form a loss value the user typed in themselves always wins.

## v3.0.112 (2026-08-20)

### Two more "database is locked" traps, plus a trip-backfill race

v3.0.111 put the database into WAL mode and took the geocode backfill off the
write-lock path. A follow-up audit turned up the same anti-pattern in one more
place and a related concurrency bug in the trip backfill.

- **Saving a charge held a write transaction open across the ENTSO-E lookup.**
  The charge-save handler mutated the `Charge` row, then — while that row was
  still dirty in the session — read the ENTSO-E API key. That read autoflushed
  the pending `INSERT`/`UPDATE`, opening a write transaction that then stayed
  open for the entire ENTSO-E CO₂ query (a multi-second network round-trip),
  serialising every other writer behind it and risking a `database is locked`
  for concurrent background threads. Very common on auto-detected charges, whose
  `co2_g_per_kwh` starts NULL. The row is now committed **before** the network
  lookup, and the CO₂ value is written in a second commit afterward — the row is
  never dirty while the network call is in flight.

- **Concurrent trip backfills could collide on the per-vehicle UNIQUE key.**
  The Kia/Hyundai and Skoda trip backfills check "does this trip exist?" and
  then insert, without an atomic guard. The same `(vehicle_id, day)` backfill is
  reachable from two threads at once (a motion-triggered post-move reconcile
  overlapping the nightly one, or a watchdog-spawned second sync loop), so both
  could pass the check and both insert the same trip — the second commit then
  raising `IntegrityError` on `UNIQUE(vehicle_id, start_time)`. Both threads walk
  identical data, so the loser now rolls its batch back cleanly and returns
  instead of crashing; nothing is lost.

- **A failed vehicle no longer takes down the rest of the fleet.** The daily
  reconcile and the main sync loop both iterate the fleet inside one shared
  session. A per-vehicle failure that left a half-applied write in the session
  would make the *next* vehicle's first query raise `PendingRollbackError`. Both
  loops now roll the session back after a per-vehicle error, so each car starts
  clean.

## v3.0.111 (2026-08-20)

### "database is locked" no longer takes the whole dashboard down

A dashboard load could fail on *every* endpoint at once, each with the same
traceback:

> `sqlalchemy.exc.OperationalError: (sqlite3.OperationalError) database is locked`
> `[SQL: SELECT app_config."key", app_config.value FROM app_config WHERE app_config."key" = ?]`
> `[parameters: ('auth_enabled',)]`

`/api/weather/correlation`, `/api/highlights`, `/api/range` and
`/api/update/last-rollback` all died within 30 ms of each other. The failing
query is not from any of those handlers — it is the `auth_enabled` lookup in the
`_auth_guard` before-request hook, which every single endpoint runs. One locked
database therefore means one dead page, not one dead widget.

Two separate defects combined to produce it.

- **The database was never in WAL mode.** SQLite's default journal mode is
  `delete` (a rollback journal), where a write transaction that outgrows the
  page cache escalates to an exclusive lock on the *entire file* — every
  concurrent reader is blocked and then fails outright once the busy timeout
  expires. This app has four writer threads (request handlers, the vehicle sync
  loop, the nightly maintenance loop, the geocode maintenance loop) sharing one
  file on a Pi's SD card, so contention is normal operation, not an edge case.
  The database now runs in **WAL mode**, where readers see the last committed
  snapshot and are never blocked by a writer at all. The busy timeout also goes
  from pysqlite's 5 s default to **30 s**, which covers the remaining
  writer-versus-writer contention. Both are applied per connection in
  `models.database.init_sqlite_pragmas()`, before the boot-time migrations run —
  those are themselves a long series of writes and must not lock out the request
  threads that start serving moments later. If WAL is unavailable (a few exotic
  mounts don't provide the required shared memory) the app logs it and carries
  on with the longer timeout, so the fallback is "slower", not "broken".

- **The geocode backfill held a write transaction open across the network.**
  `geocode_missing_events()` assigned `evt.address` inside its loop and committed
  once at the end. That left a dirty row in the session while the *next*
  `reverse()` call ran — and `reverse()` starts with a cache lookup, which
  autoflushes the pending UPDATE and thereby opens a write transaction. That
  transaction then stayed open through the geocoder's 1.1 s rate-limit sleep and
  its 8 s HTTP timeout. Per event. The trips page dispatches this with
  `limit=200`, so a single page load could hold the write lock for the better
  part of half an hour. It now snapshots the pending rows to plain tuples and
  commits after each individual event, so the session is clean whenever the
  network call happens.

Because the export path assumed WAL before WAL existed, the surrounding file
handling has been brought in line:

- `PRAGMA wal_checkpoint(TRUNCATE)` in `/api/backup/export` was a silent no-op
  until now. It does something as of this release, which is what it was written
  for: the downloaded `.db` contains the newest commits rather than everything
  up to the last checkpoint.
- The pre-import and pre-factory-reset safety copies now checkpoint first, so
  the one file a user might have to fall back on is complete.
- Replacing or deleting the database file now also removes the stale `-wal` /
  `-shm` sidecars, which describe a database that no longer exists.
- The Google-Sheets import's pre-replace backup checkpoints via a plain
  `sqlite3` connection before copying.

**Deliberately not changed:** `synchronous=NORMAL` (the usual companion to WAL)
would speed writes up on SD storage but trades away durability of the last
commits on a power cut — WAL alone already fixes the locking, and charge records
are worth the fsync. `foreign_keys=ON` stays off too: constraints have never been
enforced on this database, so switching enforcement on now would change
delete/insert behaviour on historic rows. Neither belongs in a locking fix.

New `tests/test_db_locking.py` covers both defects, including a control case
that asserts the pre-fix conditions really do lock a reader out — so the test
cannot start passing for the wrong reason.

## v3.0.110 (2026-08-18)

### "Ungültiger Token" gone from a working Kia/Hyundai password login

With the connection finally up and the background sync reporting **Sync OK**,
the dashboard still refused a manual live refresh with:

> `Ungültiger Token. Bitte unter Einstellungen → Token holen.`

A green "Sync OK" chip next to an "invalid token" banner on the same card — the
two could not both be true, and they weren't.

Root cause: the `/api/vehicle/status` endpoint carried a leftover credential
format guard from the token-only era. For Kia/Hyundai it insisted the stored
credential match `^[A-Z0-9]{48}$` — the shape of the old 48-char refresh token.
Since the headless CCI password sign-in landed (SDK ≥4.26.3 on the Python 3.12
container image), the stored credential is normally a **plain account
password**, which never matches that pattern. So every manual/live status call
was rejected up front, even though the background sync — which goes straight
through the connector and never saw that guard — authenticated and pulled data
just fine.

- **Format guessing removed.** The endpoint no longer tries to tell a password
  from a token by its shape. It only checks that *some* credential is stored and
  then lets the connector authenticate. The connector already auto-detects
  password-vs-token and raises real, actionable errors
  (`_check_sdk_supports_credential`, auth-rejection handling), so any genuine
  credential problem still surfaces — with an accurate message, not a guess.
- **Honest empty-credential message.** When nothing is stored, the endpoint now
  returns a clear "no credentials stored — save your password or token" hint
  (`err.kia_hyundai_no_credential`) instead of the misleading token wording.
  Added in all six languages.

## v3.0.109 (2026-08-18)

### Daily trip reconcile no longer crashes on a UNIQUE-constraint clash

Now that a Kia/Hyundai connection is finally established, the background sync
started pulling the server-side trip list — and the daily trip reconcile began
failing with:

> `Daily trip reconcile failed: … (sqlite3.IntegrityError) UNIQUE constraint
> failed: vehicle_trips.start_time`

Root cause: `vehicle_trips` carried a **global** `UNIQUE(start_time)`, but the
trip-ingest code has always assumed uniqueness is **per vehicle** — it scopes
its "does this trip already exist?" check by `vehicle_id`. When a trip's
`start_time` collided with a row stored under a different `vehicle_id` (e.g. a
legacy `vehicle_id = NULL` row from before the multi-vehicle migration), the
existence check missed it, the INSERT hit the global constraint, and the whole
reconcile transaction rolled back.

- **Schema fixed to match intent.** The bare `UNIQUE(start_time)` is replaced by
  a composite `UNIQUE(vehicle_id, start_time)`. Two cars in a fleet can now
  legitimately start a trip in the same wall-clock second without one clobbering
  the other.
- **Migration for existing installs.** SQLite stores a column-level `UNIQUE` as
  an internal auto-index that `DROP INDEX` cannot remove, so the migration
  rebuilds `vehicle_trips` with the composite constraint and copies every row
  across. The new constraint is strictly looser than the old one, so the copy
  can never fail on existing data. It is guarded by an `AppConfig` flag and only
  runs when the old bare-`start_time` unique is actually detected; a failed
  rebuild is not marked done, so it retries on the next boot.

### Dashboard always shows the car, even before the first charge

Kia/Hyundai charges are auto-detected, so a freshly-connected car reports live
data (SoC, odometer, sync health) long before any charge session exists. The
dashboard, however, hid its **entire** body — the vehicle live-status card
included — behind a single `{% if not stats %}` gate that is only satisfied once
at least one charge has been recorded. A connected car with zero charges
therefore showed only the "no data / add first charge" empty state.

- The vehicle live-status card and the vehicle-history charts now render
  regardless of whether any charge exists yet — they have always been driven by
  live sync data, not charge data.
- The charge-statistics section (KPI cards, cost charts, AC/DC and yearly
  tables) keeps its empty state, but that empty state now replaces only the
  stats block, not the car. The "Erste Ladung" / Einstellungen shortcuts stay.

## v3.0.108 (2026-08-18)

### Container image moves to Python 3.12 — a way out of the Kia/Hyundai dead end

v3.0.105–107 established that the direct Kia/Hyundai password sign-in needs
`hyundai-kia-connect-api` ≥ 4.26.3, and that every SDK release from 4.23.1 onward
declares `Requires-Python >=3.12`. A native install on Raspberry Pi OS bookworm
(Python 3.11) therefore can never install that SDK, and the app's runtime guard
correctly routes those users to the manual browser token flow.

The container image is the escape hatch: it bundles its own interpreter, so it
does not have to inherit the host's Python 3.11.

- **Base image bumped from `python:3.11-slim` to `python:3.12-slim`.** Inside the
  container the runtime guard (`_python_supports_cci`, driven by
  `sys.version_info`) now reports 3.12, so the guard lifts automatically and the
  direct password sign-in becomes installable from the Fahrzeug-API page —
  without any code change to the guard itself.
- **No behaviour change for native installs.** Boxes running the app directly on
  the host Python are unaffected; the honest 3.11 guard and manual token flow
  from v3.0.107 stay exactly as they were.
- Verified that all pinned dependencies (pandas 2.2.3, matplotlib, Flask,
  SQLAlchemy, cryptography, …) ship cp312 manylinux aarch64 wheels, so the image
  still builds on ARM/Raspberry Pi without source compilation.

## v3.0.107 (2026-08-18)

### Kia/Hyundai on Python 3.11: stop pointing at an impossible SDK update

The v3.0.105/106 "update Kia/Hyundai package" button assumed the connector could
always be upgraded to the version with the direct password sign-in
(`hyundai-kia-connect-api` ≥ 4.26.3). On a Python 3.11 box that is false: every
release from 4.23.1 onward declares `Requires-Python >=3.12`, so the newest
*installable* SDK is 4.23.0 — which predates the password sign-in entirely.
Raspberry Pi OS bookworm ships Python 3.11, so on those boxes the update button
just produced a wall of `Ignored the following versions...` / `No matching
distribution found`. The credentials were never the problem; the box's Python is
simply too old for that login path.

- **Honest guard message.** When the stored credential is a password, the SDK is
  too old, *and* Python is < 3.12, the sync error now says the update cannot fix
  it on this Python and points to the manual browser token login instead of an
  impossible package upgrade.
- **No doomed pip run.** The install endpoint refuses the Kia/Hyundai upgrade up
  front on Python < 3.12 with an actionable message, rather than letting pip fail
  with an unreadable version wall.
- **Settings page adapts.** On Python < 3.12 the "update package" button is
  replaced by a note explaining the login must use the manual browser token flow
  (store the token instead of the password). On Python ≥ 3.12 the update button
  is unchanged.
- New translation keys in all six languages.

## v3.0.106 (2026-08-18)

### Kia/Hyundai package update: show the real failure and make the upgrade actually succeed

The update button added in v3.0.105 could fail with a useless message. When the
pip run failed, the app surfaced only the *last* stderr line — which is almost
always pip's cosmetic `[notice] To update, run: pip install --upgrade pip`
banner, not the actual error. Users saw that notice in red and had no idea why
the update did not go through. On top of that, the update path reinstalled
`selenium` + `webdriver-manager` alongside the connector, dragging a large,
conflict-prone dependency tree through the resolver and a slow download through
the 120 s timeout — the most likely reason the upgrade never completed on a Pi
over a phone tether.

- **Honest error output.** A new helper extracts the meaningful failure line(s)
  from the pip output — dropping `[notice]` and bare-warning lines and
  preferring lines that actually name the problem (dependency conflict, no
  matching distribution, network failure, …). The real cause is now shown
  instead of the "upgrade pip" banner.
- **Lean upgrade path.** The "update Kia/Hyundai package" button now upgrades
  only `hyundai-kia-connect-api` (`--upgrade --upgrade-strategy only-if-needed`,
  version ≥ 4.26.5) and no longer re-pulls the browser-fallback dependencies —
  that fallback is WAF-blocked and unused, so there is nothing to reinstall.
  This keeps the resolver narrow and the download small.
- **Longer timeout.** The pip run may now take up to 4 minutes (was 2), enough
  headroom for a fresh dependency build on a Pi over a slow link.
- **Faithful button state.** A failed install now restores the button's original
  appearance instead of always reverting to the blue "install" style, and the
  error text is rendered as plain text (no HTML injection from raw pip output).

## v3.0.105 (2026-08-18)

### Kia/Hyundai: offer the update button when the connector is installed but too old

The previous releases correctly diagnosed the real root cause — an
installed hyundai-kia-connect-api older than 4.26.3 cannot do the headless
password sign-in and the manufacturer's WAF blocks the legacy browser flow —
and the sync error now tells the user to update the package under
"Fahrzeug-API". But following that instruction led to a dead end: the package
install buttons on the settings page only appear for brands whose connector is
*missing*. When an old Kia/Hyundai connector is already installed, its brand
counts as present, so no button was ever shown. The error pointed at a button
that did not exist.

- **Update-required banner.** The settings page now checks the installed
  hyundai-kia-connect-api version. When the connector is present but older than
  4.26.3, it shows a dedicated warning with an "Update Kia/Hyundai package"
  button — separate from the "missing packages" list. Clicking it reinstalls
  the connector pinned to a version that supports the headless sign-in and
  restarts the service, exactly like a fresh install. After the restart the
  stored account password works and the sync succeeds.

This closes the loop opened in v3.0.102–104: the diagnosis was right, but the
one action it asked for was unreachable. Now it is one click.

## v3.0.104 (2026-08-18)

### Kia/Hyundai sign-in: trim invisible whitespace + name the real causes

A field report of "the credentials are definitely correct but sign-in keeps
failing" prompted a full re-trace of the EU headless sign-in path. Two concrete
culprits came out of it — both fixed here.

- **Whitespace in the stored credentials.** The account e-mail was already
  trimmed on save, but the password was not. A single leading/trailing space
  (mobile autofill and copy-paste love to add one) makes the manufacturer's
  identity provider reject the sign-in — and the rejection is byte-for-byte
  identical to a genuinely wrong password, so it's invisible to the user. The
  password is now trimmed both on save and at sign-in time, so already-stored
  credentials are fixed without re-entering anything.

- **Honest, actionable failure message.** Verified live against the Kia EU and
  Hyundai EU identity providers: they return the *exact same* "back to the login
  page, no error detail" response for every credential-level rejection — wrong
  password, unknown account, an account that only signs in via *Sign in with
  Apple/Google* (which has no usable password), or an account not yet migrated to
  the current app. The library's terse "check username and password" can't tell
  these apart. The app now replaces it with a step-by-step German checklist that
  calls out each of these causes — including the social-login trap, which looks
  exactly like a wrong password but never is. Consent-required and one-time-code
  (OTP) rejections now get their own tailored guidance too.

This is a diagnosis-and-messaging release: it does not change *what* counts as a
valid credential, only how cleanly the app handles and explains a rejection.

## v3.0.103 (2026-08-18)

### Clearer Kia/Hyundai sign-in failures — and no more self-inflicted lockouts

The headless password sign-in from v3.0.102 works, but when it failed it only
showed the library's raw message ("Authentication failed — returned to login
page. Check username and password."). That message hides two very different
problems behind the same wording, so this release separates them:

- **Outdated sign-in library.** The headless password sign-in needs
  hyundai-kia-connect-api 4.26.3 or newer. If an older version is installed and
  you enter an account password, the old library silently falls back to the
  blocked browser flow and the provider bounces back with the same misleading
  "check username and password" — even when the password is perfectly correct.
  The app now detects the old library up front and tells you to update it in
  **Settings → Vehicle API** instead of letting you chase a password that was
  never wrong.

- **No more retry-on-rejection.** When the provider *rejects* the credentials,
  the app used to immediately retry the sign-in a second time. Every extra
  attempt pushes the account closer to a real captcha or a short temporary
  lockout — the exact "browser closes with a brief message" symptom. A genuine
  rejection now fails fast with no retry; only transient network/token blips are
  retried.

If your password sign-in still fails after updating, the credentials really are
being rejected by the provider — double-check the account e-mail and password in
the manufacturer's own app, and make sure the account isn't in a cooldown from
earlier repeated attempts.

## v3.0.102 (2026-08-18)

### Sign in to a Kia/Hyundai car with just your password again

The browser sign-in for Kia/Hyundai has been dead for a while, and the app was
mislabelling why. When you signed in and solved the reCAPTCHA, the browser would
close after a second with a scary "the provider temporarily blocked you — wait
1–2 hours" message. That message was wrong: the provider's login server now
**permanently** rejects the browser authorize step whenever it carries the app's
service client_id — it redirects to an "abusing request and blocked" page for
**everyone, from any IP, before any login even happens** (verified with a
cookie-less request). Waiting never helped, because it was never a rate limit.

The connected-car library solved this upstream (issue #1273) with a **headless
sign-in**: it logs in directly with your account e-mail and password
(RSA-encrypted, using the OneApp client the provider does allow), with no browser
and no reCAPTCHA. The setup now uses that path:

- The Kia/Hyundai connect step now asks for your **account password** (your
  normal Kia Connect / Bluelink password), not a browser-fetched token. Click
  **"Sign in & connect"** and the app logs in on the server in one step.
- A **48-character legacy refresh token still works** — existing installs keep
  running untouched; the library auto-detects which one you stored.
- The old browser (noVNC) sign-in is kept as a **fallback**, tucked away for the
  rare case where an account needs a one-time consent click in a browser.
- When the browser fallback does hit the block page, the message now tells the
  truth — it's a permanent server-side block of the browser method, so use the
  direct password sign-in instead of waiting.
- Re-entering a corrected password now actually takes effect (a stale cached
  login session is dropped when the stored credential changes).

The guided-setup status messages for this step are now translated in all six
languages instead of always showing German.

## v3.0.101 (2026-08-17)

### Clearer message when the provider temporarily blocks sign-in

Kia/Hyundai's login can reject a sign-in as an "abusing request" after several
attempts from the same connection in a short time. Instead of a raw technical
error, the setup now recognises that page and explains what happened and what
to do — wait a bit and try once more, or use the manual paste option (which
runs the login in your own browser).

## v3.0.100 (2026-08-16)

### Signing in a Kia/Hyundai car is finally simple

The guided sign-in used to squeeze the login browser into a small embedded
frame inside the setup dialog — which on many setups showed nothing at all,
leaving you stuck on "please sign in" with no browser in sight. It now opens
the login browser as a full, real page in a **new tab**, with a large,
always-visible **"Open login window"** button as a guaranteed fallback if the
tab is blocked. Sign in there; the app keeps waiting and moves on by itself the
moment the connection succeeds.

### Connecting a car you already added is no longer a dead end

Two gaps made an *added-but-not-signed-in* car impossible to finish. The setup
wizard only appeared on a completely empty install, so once a car existed —
even one that was never connected — it never came back to help. And the
sign-in control on the Settings page started the login but never actually
opened a browser. Now the wizard reappears whenever no car is **connected**
yet and jumps straight to the sign-in step for the car that is waiting, and the
Settings sign-in opens the very same login window. Either path gets you signed
in.

### Cancelling the sign-in now closes the browser reliably

Cancelling the guided sign-in (or closing the dialog) left the login browser
running until its five-minute wait timed out — and a quick retry could stack a
second one on top. Cancel now force-closes the login browser right away. Under
the hood the sign-in page loads with an "eager" strategy plus a load timeout so
it no longer parks itself waiting for the page's trackers/reCAPTCHA to settle,
and cancel closes the browser at the process level rather than relying on the
busy automation session to notice.

### Fix: the Report page crashed before your first charge

Opening **Report** on a brand-new install — one that had recorded GPS trips
but no completed charge yet — returned an *Internal Server Error*. The page's
"is there any data to show?" check used an invalid query for the trips table,
which raised as soon as it ran (it only ran when no charges existed yet). The
check is now a plain, guarded count, so the Report page loads from the very
first day regardless of whether charges or only trips are present.

## v3.0.94 (2026-08-15)

### LUKS is now optional — new installs run unencrypted, existing ones keep it

Full-disk encryption of the data volume is no longer a requirement. A fresh
install keeps its SQLite database under the plain `data/` directory and never
sees anything LUKS-related; an install that already sits on an encrypted
`/dev/mapper/evdata` mapping keeps every LUKS feature exactly as before.

The app decides this from a single signal — whether the `evdata` device
mapper node actually exists (`setup_service.luks_in_use()`). Nothing is
configured or toggled by hand.

What changes on an unencrypted install:

* **First-run wizard** skips the "change the LUKS passphrase" step entirely.
  The welcome screen no longer lists it, the progress bar drops its pill, the
  device footer is hidden, and the wizard goes straight to creating the web
  login. Completion no longer waits on a passphrase change that can't happen.
* **Settings** hides the "LUKS passphrase" and "LUKS auto-unlock" cards and
  their sidebar entries.

Encrypted installs are unaffected: the passphrase step, the auto-unlock
controls, and the change-passphrase card all show up as they always have.

## v3.0.93 (2026-08-14)

### Fix: the CO2 self-heal now actually runs after an update

The previous release taught the backfill to heal charges that were left without
CO2, but nothing triggered it on a normal update. The backfill only started
from a one-time historical cleanup (which runs once and never again), a CSV
import, or the manual button in settings — so simply deploying the new version
left the missing days untouched.

The backfill is now kicked automatically on every boot. It is a cheap no-op
when nothing is missing, respects the bounded attempt counter so a genuinely
unavailable date is not re-polled forever, and will not spawn a duplicate
worker if the historical cleanup started one in the same tick — the running
flag is now claimed synchronously before the thread is spawned.

## v3.0.92 (2026-08-14)

### Fix: days with no CO2 on charges now self-heal from the charge time

Some charges were showing no CO2 intensity at all. The cause was the ENTSO-E
backfill's "mark as attempted" behaviour: after a single failed lookup it wrote
`co2_g_per_kwh = 0` onto the charge. That was wrong twice over:

* A grid charge is never actually 0 g/kWh — even a near-100% renewable hour
  carries some fossil generation — so the value was physically impossible and
  quietly under-counted the total CO2 in reports and stats.
* A charge created before ENTSO-E had published its data (the grid figures
  arrive with a delay of a day or two) got frozen at that fake 0 and was
  **never re-fetched**, so the whole day stayed without a real value.

The backfill now treats a charge as "missing CO2" when its value is `NULL`
**or** `0`, so previously-poisoned rows heal themselves on the next run. Instead
of poisoning, a failed lookup increments a new `co2_attempts` counter and the
charge is retried on later runs until the data appears, up to a bounded number
of attempts so a genuinely unavailable date is eventually left alone.

Every lookup keys off the charge's own date and charging time, with an
escalating fallback so a missing bucket for the exact hour still yields a
sensible value from the same day's grid mix: time-weighted charging window →
the charging start-hour snapshot → the daily average.

## v3.0.91 (2026-08-08)

### Add: eight more EV battery OBD decode profiles

The OBD reader previously knew three battery maps (Kia/Hyundai, XPENG and the
generic SoH-only fallback). It now ships documented community maps for a wide
range of other electric cars, each transcribed from an open reference
implementation and carrying its source in a code comment:

* **Jaguar I-Pace** — BECM on 7E4/7EC, UDS service 22 (source: OpenVehicles/OVMS).
  Full SoC, SoH, pack voltage/current, min/max cell voltage and pack temps.
* **MG / SAIC** — ZS EV and MG5 on 781/789, plus a separate **MG4/MULAN** map
  on 7E5/7ED (sources: community Torque PID lists, OBDb, the MGEVs project).
* **BYD** — Atto 3 and Dolphin on 7E7/7EF (sources: OVMS, WiCAN, community PID
  list). Note: these use little-endian scalars, now supported by the decoder.
* **Nissan Leaf / e-NV200** — LBC on 79B/7BB using KWP service 21 group reads;
  full 96-cell voltage array and pack thermistors (source: OVMS, CanZE-style
  decoders). SoC/health scalars use the 2018+ layout.
* **Renault Zoe** — both the Ph1 (79B/7BB, service 21) and ZE50/Ph2 (29-bit
  extended addressing, service 22) battery controllers (source: CanZE).
* **VW MEB platform** — ID.3/4/5, Škoda Enyaq, Cupra Born, Audi Q4 e-tron on
  29-bit addressing, service 22 (sources: the VW-MEB UDS PID lists, evDash).

To support these the decode engine gained: little-endian field byte order, the
`(raw − k) × scale` encoding convention, multi-byte and per-cell-offset cell
arrays, KWP service 0x21 group reads, and 29-bit extended CAN addressing. The
ECU discovery scan now also probes the new 11-bit BMS addresses (MG, BYD, Leaf,
Jaguar) and recommends the matching profile. Every brand still maps to its best
default profile automatically, and any alternative stays selectable in the UI.

As with the existing maps, these byte offsets are community-sourced and not
bench-verified on the developer's own car, so every raw frame is stored and can
be re-decoded if a value looks wrong. Tesla is intentionally not included: it
exposes no standard UDS battery PIDs — its pack data is only reachable by
passively sniffing the raw vehicle CAN bus with a model-specific harness, which
a browser-driven ELM327 cannot do.

## v3.0.90 (2026-08-08)

### Change: reconcile the certificate SoH from both independent signals

The battery certificate previously headlined the coulomb-counted SoH from the
charge history on its own. That figure is optimistically biased and noisy —
charging-loss modelling and ±1 % SoC quantisation push it up, and on a real
read its per-session spread was wide (e.g. 49–70 kWh), so the median could land
at a falsely perfect **100 %**.

* **Cap the measured SoH at 100 %.** A *measured* usable capacity above nominal
  is a measurement artefact, not a battery healthier than new, so the coulomb
  count can no longer read above 100 %.
* **Reconcile two independent signals.** When both a solid coulomb-count and a
  direct OBD BMS-register read exist, the headline SoH is now the **mean** of
  the two — the independent charge-history measurement and the car's own
  considered estimate. Averaging cancels part of the coulomb bias and is more
  defensible than trusting either alone. The cloud-API BMS value is
  deliberately excluded from the mean (it is baseline-scaled and can read
  >100 %, which is unphysical); it is still printed separately for reference.
* Both source values remain listed on the certificate, so the reconciliation
  is fully transparent. When only one signal is available the behaviour is
  unchanged.

## v3.0.89 (2026-08-08)

### Add: live OBD dashboard — every sensor, graphically

The OBD page now has a **live view** that reads the whole battery PID set on a
loop and renders every sensor the car reports as its own gauge tile — value,
a coloured meter bar and a rolling sparkline of the recent history — grouped
into Battery, Power, Cells, Temperature and More. It shows SoC (BMS + display),
SoH, pack voltage/current, instantaneous **power (kW, derived from V × A)**,
cell average/min/max/spread/count, pack temperatures and the 12 V battery, plus
the live per-cell voltage chart updating in real time — a continuous
diagnostic-tool-style readout, in the browser over the same USB/BLE adapter.

* **Connect once, poll in a loop.** The read sequence was refactored into
  shared `initProfile` + `pollFrames` helpers so the one-shot read and the live
  loop share the exact same init and framing (ISO-TP length byte under
  `ATCAF0`, stray-frame skipping) — a fix in one benefits both.
* **Decode without persisting.** A new `POST /api/vehicles/<id>/obd/live`
  endpoint decodes each poll and returns the sensor values but stores nothing,
  so a long live session doesn't fill the database. A **"save snapshot"** button
  replays the last captured frames through the normal ingest path to store the
  current state as a measurement that feeds the certificate.
* Adjustable refresh (as-fast-as-possible / 1 s / 2 s / 5 s), a live status
  pill, poll counter and per-cycle timing. New strings added in all six
  languages.

## v3.0.88 (2026-08-08)

### Fix: correct Kia/Hyundai battery decode + per-cell certificate chart

A live read from a real Kia Niro EV (awake, ready-to-drive) exposed two decode
bugs that made the result "look decoded but wrong" — SoH 3481.9 %, a 5.100 V
cell, most pack values missing:

* **Stray frame clobbered the main PID.** The `220101` reply arrived with a
  queued DTC single-frame (`7EC 03 59 02 …`) printed *ahead* of the real
  `62 01 01 …` answer. ISO-TP reassembly took that first single-frame as the
  whole message and threw the rest away, so SoC, pack voltage/current, pack
  temperatures, the 12 V reading and the cumulative counters all came back
  empty ("much more data should be read"). Reassembly now takes the request
  PID and skips any frame whose service echo isn't the one it asked for, so the
  real answer is reassembled regardless of what the adapter queued in front.

* **Every Kia/Hyundai field was one byte off.** The real reply carries an extra
  status byte after `62 01 01`, so the community offset table sat one byte too
  low across the board. Corrected and cross-checked field by field against the
  capture: SoC 66 %, pack 376.0 V, 12 V 14.8 V, cells 3.82–3.84 V, temps
  28–29 °C, SoH 94.7 %, display SoC 68 %. The cell block now reads
  max/max-no/min/min-no exactly, and cell voltages start at the byte that holds
  the real 3.82 V run instead of the trailing `0xFF` that decoded as a bogus
  5.10 V cell. A regression test pins the whole capture.

### Add: per-cell voltage chart

The battery certificate now renders one bar per cell with its voltage and its
deviation from the pack mean (in mV and %), colour-coded so a weak or runaway
cell stands out — the "each individual cell" view. The OBD page shows the same
strip inline right after a read, and the certificate preview now refreshes with
the freshly read cells instead of the stale page-load state. New strings added
in all six languages.

## v3.0.87 (2026-08-08)

### Change: no battery certificate without an actual state-of-health

A battery-*health* certificate is only meaningful if it can state a real SoH.
Until now the certificate was issued even when no SoH could be determined at
all — it simply printed an "n/a" grade. For a car whose cloud API never reports
a BMS SoH (a Škoda, for instance), that produced a certificate with no health figure,
which is worse than none.

The certificate is now refused outright when **none** of the three SoH sources
yields a value:

* the car reports no BMS SoH over the cloud API, **and**
* no OBD/ELM327 reading is on file, **and**
* there aren't enough wide-window charge sessions to coulomb-count a measured
  SoH from the charge history.

Charge and drive data alone remain fully sufficient the moment they produce a
measured SoH — that path is unchanged and still issues a certificate without any
dongle. Only the genuinely empty case is blocked. When it is, the OBD page and
the export button both explain that the vehicle reports no SoH via the API and
the charge history isn't enough to measure one, and point the owner to reading
the battery with an OBD dongle (or logging more near-full charges).

`compute_battery_health` now exposes a `can_certify` flag; the inline preview,
the export route and `generate_certificate` all gate on it. Messages updated in
all six languages.

## v3.0.86 (2026-08-08)

### Fix: battery reads returned "NO DATA" on a fully awake, drive-ready car

The real cause of the persistent `NO DATA` — seen even with the ignition on and
the car ready to drive — was in how requests were framed, not the profile or the
car being asleep. Every read profile initialises the ELM327 with `ATCAF0` (CAN
auto-formatting off) so the app can reassemble multi-frame replies itself. But
with auto-formatting off the ELM327 also stops adding the ISO-TP PCI length byte
to what it *sends*. A request such as `220101` then went on the wire as
`22 01 01 …`, whose leading nibble reads as a "consecutive frame" marker rather
than a valid single-frame request — so the battery control unit silently dropped
every query and answered nothing.

The reader now prepends the length byte itself whenever auto-formatting is off,
turning `220101` into `03220101` (and `0100` into `020100`, etc.). This applies
to both the normal read and the ECU scan probes, which were malformed the same
way. Replies are still keyed by the logical PID, so decoding is unchanged. A
correctly matched profile on an awake car now gets real frames back instead of
`NO DATA`.

## v3.0.85 (2026-08-08)

### Fix: "NO DATA" now points at the most common cause first (car asleep)

When every battery query comes back `NO DATA`, the reader used to send the user
straight to the ECU scan, implying the profile addressed the wrong ECU. For a
correctly matched profile that is rarely the reason: a parked car puts its
battery control unit to sleep, and an asleep BMS answers nothing on any address.
The all-`NO DATA` hint now leads with that — switch the ignition on (accessory
position) so the BMS wakes, then read again — and only falls back to "run the
ECU scan to find the right address" if waking the car does not help. Text
updated in all six languages. No behaviour change beyond the guidance copy.

## v3.0.84 (2026-08-08)

### Fix: XPENG battery read returned only "NO DATA" + new ECU scan

The OBD reader connected to the dongle fine and the ELM327 answered every AT
command, but each battery query came back `NO DATA`. The cause was the profile:
XPENG was falling back to the Kia/Hyundai map, which addresses the BMS at header
`7E4` with PIDs `2201xx`. XPENG does not answer there — its BMS lives on header
`704` (response `784`) and uses UDS data identifiers of the form `2211xx`. Every
request therefore hit an address no control unit replies on.

- **New XPENG decode profile** (`services/vehicle/obd_decode.py`) — request
  header `704`, UDS service 22 identifiers `221101/03/05/06/07/08/09` and
  `22110A` for pack voltage/current, cell min/max voltage, min/max temperature,
  SoC and SoH. The init sequence pins ISO-TP flow control to the `704` header
  (`ATFCSH`/`ATFCSM1`) and filters replies to `784` (`ATCRA`), so multi-frame
  identifiers come back reliably instead of silently timing out. XPENG vehicles
  now auto-select this profile. The byte offsets follow the only public XPENG
  reverse-engineering (G6) and are labelled experimental/unverified — as with
  every profile, the raw frames are stored so a capture can be re-decoded once
  cross-checked against a reference read.
- **ECU scan** — a new "No data? ECU scan" button diagnoses a car that answers
  nothing. It auto-detects the CAN protocol, enumerates which control units are
  alive on the bus (functional `0100`), then probes the known EV battery
  addresses and reports which one responds — telling apart "704 answered, use
  the XPENG profile" from "the OBD port is gateway-locked, battery data isn't
  reachable." When a normal read comes back all-`NO DATA`, the reader now points
  straight at the scan instead of saving an empty reading. If the scan finds a
  match it offers a one-click "apply recommended profile & read".
- **Decode engine** — field specs gained an `offset` term (`raw * scale +
  offset`) for encodings like the XPENG pack current (`raw * 0.5 - 1600`).
- Full translations for the new strings across all six languages; new unit tests
  for the XPENG layout, the `offset` term and the scan classifier/interpreter.

## v3.0.83 (2026-08-08)

### Fix: Bluetooth-LE dongles that connect but report "0 services"

Some BLE adapters — notably the Vgate iCar / vLinker family that enumerates as
"IOS-Vlink" — paired successfully but then stalled with "Connected, but no
readable OBD service found" and the blue LED still blinking. The cause was in
`templates/obd.html`: Web Bluetooth only ever exposes services that are declared
up front in `optionalServices`, and `getPrimaryServices()` returns just that
allow-listed subset — never every service on the chip. Adapters whose service
UUID was missing from the list therefore connected but showed zero services.

- **Broader service allow-list** (`templates/obd.html`) — added the Vgate
  iCar / vLinker virtual-serial UUID (`e7810a71…`), the iCar Pro 2S service
  (`000018f0…`) and a couple more common clone UUIDs. Fixed a malformed entry
  (`18f0e400…`) that could never match.
- **Self-healing re-grant** — a dongle remembered from an earlier session keeps
  the service allow-list it was first granted with, so a previously-paired
  adapter could stay serviceless even after the list was widened. When that
  happens the chooser now re-opens once automatically so a fresh grant picks up
  the current UUID list; after that it connects straight through.
- Corrected the misleading in-code comment that claimed the fallback
  enumerated every service.

## v3.0.82 (2026-08-08)

### Live pairing feedback so connecting is never a silent box

Connecting a dongle used to jump straight from "Connecting…" to either a result
or "Failed", with nothing in between — no sign the pairing was running, which
device was chosen, or how far it got. The OBD page now narrates every phase.

- **Connection-state pill** (`templates/obd.html`) — a coloured badge above the
  progress bar always shows the current phase (Ready → Connecting → Pairing →
  Connected → Reading → Done, or Failed), with a spinner while work is in
  flight and a green check when it succeeds.
- **Which device** — the name of the adapter actually being talked to is shown
  next to the badge (the Bluetooth device name, or the USB vendor:product id),
  so it's obvious the right dongle was picked.
- **Step-by-step Bluetooth trace** — pairing now reports each stage as it
  happens: connecting to the adapter, searching for OBD services, how many
  services were found, and confirmation once a readable data channel is open.
  A patience hint reminds the user that first-time pairing can take a few
  seconds while the blue LED is still blinking.
- **Full 6-language parity** — 15 new strings added to all of de/en/es/fr/it/nl
  (1285 keys each).

## v3.0.81 (2026-08-08)

### Reliable Bluetooth dongle discovery + auto-reconnect

A blinking-blue BLE dongle that "isn't found" traces back to two gaps in the
in-browser reader: it probed only four hard-coded service UUIDs and gave up if
none matched, and it re-showed the device chooser on every visit. Both are now
fixed so the same adapter connects on the next try without fuss.

- **Wider BLE service discovery** (`templates/obd.html`) — the known-UUID list
  grew (fff0/ffe0/ffb0/ffc0/ffd0/ffe5 plus the Nordic UART service), and when
  none of the named services is present the reader now enumerates *every*
  primary service the device exposes and picks the first one with a writable
  characteristic, subscribing to its notify/indicate channels. This makes
  practically any Bluetooth-LE ELM327 usable regardless of its UUID.
- **Connect retry** — cheap clones routinely reject the first GATT connect
  while the LED is still blinking; the reader now retries the connection a few
  times with backoff before failing.
- **Remembered adapter, no more picker** — once an adapter is granted, USB
  `getPorts()` / Bluetooth `getDevices()` hand it straight back, so the next
  read connects directly without the chooser dialog. A "choose a different
  device" link forces the picker again when needed.
- **Actionable failure hint** — if a device connects but exposes no readable
  OBD service, the message now explains the blinking-blue (not-connected)
  case and that classic-Bluetooth dongles can't be reached from a browser.
- **i18n** — four new `obd.*` keys across all six languages (full parity,
  1270 keys each).

## v3.0.80 (2026-08-08)

### OBD adapter picker with a remembered preferred dongle

The OBD page listed effectively a single generic adapter. It now offers a
curated dropdown of adapters known to work for in-browser battery reads, and
the chosen one is remembered and pre-selected on every future visit.

- **Dongle catalog** (`services/vehicle/obd_decode.py`) — a data-driven list of
  ~13 adapters: OBDLink SX/EX/CX, Vgate vLinker FD+/MC+ and iCar Pro BLE,
  Veepeak OBDCheck BLE/BLE+, plus generic ELM327 USB/BLE entries. Each entry
  carries its transport (`usb` / `ble`), the recommended USB baud rate, and a
  `recommended` quality flag. Classic-Bluetooth (e.g. OBDLink MX+) and WiFi
  adapters are listed but flagged `supported: false`, because a browser can
  only reach Web Serial (USB) and Web Bluetooth (BLE) — never classic BR/EDR
  or WiFi.
- **Preferred-adapter selection** (`templates/obd.html`, `app.py`) — picking an
  adapter presets the USB baud rate, steers the user to the correct connect
  button (USB vs Bluetooth), greys out USB-only fields for BLE adapters, and
  shows a clear warning for adapters a browser can't reach. The choice is
  persisted server-side (`AppConfig` key `obd_preferred_dongle`, new
  `POST /api/obd/dongle`) so it is always pre-selected afterwards.
- **i18n** — nine new `obd.dongle*` keys translated across all six languages
  (full parity, 1266 keys each).

## v3.0.79 (2026-08-08)

### English changelog + README refresh for the new features

Documentation pass, no behaviour change.

- **`CHANGELOG.md`** — the recent entries (v3.0.74–v3.0.78) were still in German;
  translated to English so the whole changelog is one language. The last
  third-party trademark references were removed as well (`grep -i` now finds
  none anywhere in the repo), and the personal-name attributions ("… asked/
  wanted …") were dropped from the entries — the changelog describes *what*
  changed, not who requested it. The install hostname stays where it
  appears in production incident notes, since it is a technical identifier.
- **`README.md`** — documented the features shipped since the last README update:
  the **self-generated battery-health certificate** (coulomb-count method, A–F
  grade + benchmark, net-referenced SoH), the **in-browser OBD/ELM327 readout**
  (Web Serial / Web Bluetooth, per-family PID table), the **certificate inline
  on the OBD page** with export button, and the new **first registration** +
  **net/gross capacity** vehicle settings. The i18n note now reflects **full
  6-language parity** (1257 keys each) instead of the old "~800 strings, de/en
  only" wording.

## v3.0.78 (2026-08-08)

### View the battery certificate right on the OBD page (+ export button)

The battery certificate can now be seen behind the OBD menu item, the way the
PDF looks, with an export button. Below the OBD readout area there is now an
**embedded live preview of the certificate** — the **real PDF** is shown inline
(not a rebuilt HTML copy), so it looks **exactly the way it prints/exports**,
with no risk of the preview and the PDF drifting apart. The most recent
measurement read via OBD/ELM327 is pulled in automatically.

- **New inline delivery of the certificate route** (`app.py`,
  `/vehicles/<id>/certificate.pdf`): the query parameter **`?inline=1`** serves
  the PDF with `Content-Disposition: inline` for embedding; without the
  parameter it stays a download (`attachment`) — the export button uses exactly
  that.
- **OBD page** (`templates/obd.html`): new "Battery certificate" section with a
  **grade badge** (grade + SoH in the grade colour), the embedded PDF
  (`<object>` with `<iframe>` and text fallback), **"Open in new tab"** and
  **"Export as PDF"**. If there is no data basis yet, a hint appears instead of
  the preview.
- **`obd_page` route** (`app.py`): computes the (cheap) health metrics via
  `compute_battery_health` and shows the preview only when there are charges,
  syncs or an OBD reading (`cert_available`).
- **i18n**: 6 new keys (`obd.cert_title`, `obd.cert_subtitle`,
  `obd.cert_export`, `obd.cert_newtab`, `obd.cert_none`,
  `obd.cert_pdf_fallback`) in **all 6 languages** (parity of 1257 keys per file).

## v3.0.77 (2026-08-08)

### Remove a third-party trademark name from the certificate (trademark protection)

A third-party trademark name must not appear in the app for trademark-protection
reasons. The foreign brand name was removed **completely** from the app — not
just from the visible PDF text, but also from all inline fallbacks, comments,
docstrings and the changelog. The methodology itself (coulomb counting,
SoH = usable / nominal) is unchanged; only the wording is now generic.

- **Visible certificate text (`cert.basis_line`, `cert.limits`)** reworded in
  **all 6 languages**: "premium full-discharge lab test" → "professional battery
  test via full discharge"; the branded example in "(e.g. …, TÜV)" was dropped
  down to "(e.g. TÜV)".
- **`services/battery_cert_service.py`** — docstring, grade comment and the
  three German inline `default=` texts (`cert.basis_line`, `cert.limits`,
  `cert.limits_with_obd`) neutralised.
- **`app.py`** — docstring of the certificate route de-branded.
- **`CHANGELOG.md`** — the v3.0.73 entry and the v3.0.75 terminology note
  de-branded.

## v3.0.76 (2026-08-07)

### All 6 languages at full parity (standing order "translate everything")

Translate everything, always — standing order. Until now only **de/en** were
kept at full parity; **fr/es/it/nl** ran as "best-effort" with a historical
backlog of **293 keys** each, bridged by the German fallback of `t()`. That is
no longer a valid policy: **all 6 languages are fully translated and kept at
parity**.

**What was done:**
- **293 missing keys** in **fr, es, it, nl** fully translated
  (dash/edit/err/flash/input/maint/msg/raw/report/set/trips) — covering, among
  others, the complete **report**, the **CSV import wizard** (preview, modes,
  warnings), the **trip/stop editor**, the **charging-operator management**,
  **vehicle raw data** and the location pickers.
- Two orphaned wizard keys (`wiz.step_1_of_2`, `wiz.step_2_of_2`) from an
  earlier 2-step wizard removed (long gone in de/en, no longer referenced
  anywhere).
- **Result:** de, en, fr, es, it, nl now sit at **1251 keys each** — identical
  key sets, **zero** missing keys across all languages.

**Side finding + fix (placeholder bug):** the parity check surfaced three
pre-existing placeholder divergences in fr/es/it/nl:
- `flash.vehicle_test_ok` wrongly contained `{info}` even though the caller
  (`app.py:2595`) only passes `name=` → `str.format()` raised `KeyError`, and
  the string was shown unformatted with a visible `{info}`. **Fixed.**
- `flash.vehicle_sync_no_data` (missing `{name}`) and `flash.vehicle_sync_ok`
  (missing `{summary}`) silently lost their values → placeholders restored.

**Policy update (in force from now on):** new/changed user-facing strings are
added in **all 6 languages**, not just de/en. Inline `default=` stays a
last-resort stopgap, not a substitute for real keys.

## v3.0.75 (2026-08-07)

### i18n follow-up for the certificate + OBD

The question was whether the last changes (v3.0.73 battery certificate, v3.0.74
OBD/ELM327 + net/gross) had accounted for **i18n**. Answer: only partly — the
follow-up is now complete.

**What was missing:**
- The entire **OBD page** (`obd.html`) had all its text only as German
  `default=` inline fallbacks — there were **no** `obd.*` keys in a single
  language file. English (and all other) users saw German.
- In the OBD page's JavaScript the **result-tile labels** ("cell spread",
  "cells", "temperature", "12V battery" …) plus two status/log strings were
  **hard-wired in German**, bypassing `t()` entirely.
- **7 keys** (`nav.obd`, `set.fleet_field_battery_gross`, …) were in `de.json`
  but missing from `en.json`.

**What is done now:**
- All hard JS labels of the OBD page run through a `t()`-fed `T.res`/`T.fields`
  object (new keys `obd.res_*`, `obd.profile_load_failed`, `obd.log_error`).
- **35 `obd.*` keys** (page + result labels) added to `de.json` **and**
  `en.json`; the 7 missing `set.*`/`nav.obd` keys backfilled in `en.json`
  → **de and en back at full parity** (1251 keys each).
- All **101 keys of the recent changes** (`cert.*`, `flash.cert_*`, `obd.*`,
  new `set.fleet_*`) propagated with clean translations to **es, fr, it, nl** —
  including correctly preserved placeholders (`{n}`, `{name}`, `{e:.1f}` …) and
  technical terms (SoH, BMS, kWh, CO₂, TÜV).

**Note:** es/fr/it/nl have a **pre-existing** backlog of ~291 keys (not from
these changes); the German fallback of `t()` still covers those. The backend
additions (XPENG connector, brand names) need no i18n.

## v3.0.74 (2026-08-07)

### First registration + net/gross capacity, and OBD/ELM327 readout in the browser

Three related additions around the battery certificate: (1) one must be able to
enter the **age / first registration**, (2) a Kia has **64 kWh net / 67.3 kWh
gross** — does that need to be accounted for in the test/processing?, and (3) an
**ELM327 OBD dongle** (CarScanner) already reads everything from cell voltage to
temperature — that should be possible directly in the EV Tracker app in the
browser.

**Net vs. gross (the answer):** SoH is *always* referenced to the **usable net
capacity** (64 kWh), never to gross. Both the coulomb counting and the BMS value
measure the usable window — referencing them to 67.3 kWh gross would
systematically produce a too-low SoH. `battery_kwh` therefore stays the net
number (basis for kWh, cost, CO₂, loss, SoH); gross is only carried
informationally and printed on the certificate (buyers expect both numbers).

- **`models/database.py`**
  - `Vehicle.first_registered_at` (first registration) — the *calendar clock*
    the battery actually ages on. Drives age + degradation benchmark on the
    certificate. `acquired_at` stays the start of ownership.
  - `Vehicle.battery_kwh_gross` — optional gross capacity (buffer info).
  - **`ObdReading`** — new table: a cell snapshot straight from the BMS
    (SoH register, cell voltages min/max/avg + spread in mV, pack
    voltage/current, temperatures, 12V battery, full cell/temp arrays and the
    raw frames for later re-decoding).
- **`services/vehicle/obd_decode.py`** — new, pure decoder: ISO-TP reassembly of
  the ELM327 frames + a **data-driven PID table** per vehicle family
  (`kia_hyundai_ext` for Kona/e-Niro/Soul on header 7E4, plus a generic
  `generic_ev` fallback over standard PID 015B). Offsets follow the community
  map (EVNotify/SoulEV/CarScanner) and live in *one* clearly commented place;
  the raw frames are stored in case an offset needs to be corrected for a model.
- **`templates/obd.html` + `/obd` page** — the browser as transport: connect an
  ELM327 via **Web Serial (USB)** or **Web Bluetooth (BLE)**, initialise, query
  PIDs, post raw text to the server. Live progress, raw-data log, result cards
  (SoH, cell spread with a traffic light, temperatures, pack, 12V). "As easy as
  possible": plug in → button → values. (Chrome/Edge desktop + Android; iOS
  cannot do Web Serial/BLE.)
- **`app.py`** — `GET /api/obd/profile/<id>` (profile/init/PID list),
  `POST /api/vehicles/<id>/obd/ingest` (decodes + stores, returns the values),
  `/obd` page. The migration adds the two Vehicle columns; `obd_readings` is
  created by `create_all()`.
- **`services/battery_cert_service.py`** — the certificate now uses the first
  registration for the **battery age** (fallback: start of ownership), shows
  **net/gross** separately, and pulls in the **latest OBD reading**: a new "cell
  data (OBD)" section with cell spread/temperatures (exactly what the
  charge-data-only certificate explicitly *could not* do before), and the BMS
  SoH via OBD counts as its own, prioritised SoH source. The limitations text
  adapts depending on whether cell data is present.
- **`templates/settings.html`** — form fields for first registration + gross
  battery (with net/gross hints), an OBD button per vehicle row, and the
  open-ev-data lookup also fills in gross when available.
- **`services/vehicle/build_ev_specs.py` / `ev_specs_service.py`** — the spec
  extract now carries `gross_kwh` (when ≠ net).
- **Tests** — `tests/test_obd_decode.py` (ISO-TP reassembly, signed/unsigned
  extraction, Kia profile round-trip, generic fallback, partial data);
  `tests/test_battery_cert.py` extended with first-registration age, net/gross
  and OBD-fed certificates.

## v3.0.73 (2026-08-07)

### Battery-health certificate (self-generated)

When selling or archiving a vehicle, the goal was a self-created battery
certificate — like an independent professional battery test — that can be
handed to a buyer, runnable at any time. A professional full-discharge test
measures usable capacity by integrating the energy delivered over a full
100→10 % discharge and dividing by the pack's nominal capacity
(`SoH = usable_now / nominal`); a quick/flash test just reads the BMS' own
SoH. We already log *thousands* of
charge sessions, so we reconstruct the same measurement without a lab
discharge: every charge with a wide-enough SoC window is a partial
capacity sample, and the median over many sessions cancels the noise.

- **`services/battery_cert_service.py`** — new service.
  - `_measured_capacity()`: coulomb/energy counting per charge —
    `net_kWh / (SoC_window/100)` extrapolated to a full pack, where
    `net = kWh_loaded − loss_kWh`. Only counts windows ≥ 25 % SoC (small
    windows amplify the ±1 % SoC quantisation into huge capacity error),
    rejects per-session capacities outside 40–115 % of nominal, and takes
    the **median** so outliers don't move the number. Splits early-vs-
    recent thirds for a degradation trend.
  - `compute_battery_health()`: assembles the certified SoH (measured
    when ≥ 3 samples, else the baseline-scaled BMS SoH), an A–F grade,
    the age/mileage benchmark vs the ~2.3 %/yr fleet mean, warranty-floor
    headroom (70 %), charging-stress factors (DC share, equivalent full
    cycles, deepest logged discharge, avg window) and the data basis.
    Degrades gracefully — sparse cars still get a certificate that marks
    SoH "not determinable".
  - `generate_certificate()`: renders a signed-style FPDF certificate
    (grade badge, both SoH signals, benchmark, usage, SoH-trend chart,
    methodology + honest limitations note — cell-level voltages/balancing
    are explicitly out of scope as they need direct BMS/OBD cell access).
- **`app.py`** — `GET /vehicles/<id>/certificate.pdf` streams the PDF for
  any vehicle (active *or* archived), available on demand at any time.
- **`templates/settings.html`** — a certificate (badge) button on every
  row of the Fahrzeuge table.
- **`translations/de.json`, `en.json`** — full `cert.*` string set (other
  languages fall back to German).
- **`tests/test_battery_cert.py`** — seeds an in-memory fleet and verifies
  the coulomb-count math, the narrow-window/outlier filters, the grade,
  PDF rendering and the sparse-data fallback.

## v3.0.72 (2026-08-07)

### Add XPENG vehicle brand via the Enode aggregator API

XPENG ships no public brand SDK (its open platform is geo-restricted and
account-gated), so — like the community Home Assistant integrations and
Homey's XPENG Car Manager — this connects through the Enode aggregator's
documented OAuth2 + REST API.
- services/vehicle/connector_xpeng.py: new XpengConnector. OAuth2
  client_credentials against Enode (HTTP Basic with the app keys) yields a
  Bearer token, cached module-side until ~60 s before expiry, then
  GET /vehicles enriched with chargeState/odometer/location/information.

## v3.0.71 (2026-08-06)

### Report: Zusatzkosten tile sub-line no longer shows cryptic "S €… / B €…"

The secondary "Zusatzkosten" KPI tile broke its total (`€1,99`) down by component in the sub-line, but prefixed each component with a bare, unexplained single letter — `S €1,99` for the start fee, `B €…` for the blocking fee. With only a start fee present that read as "S €1,99" directly under "€1,99", which looks like nonsense rather than a breakdown.

- **`templates/report.html`** — the sub-line now uses the already-loaded, translated labels `T.start_fee` ("Startgebühr") and `T.block_fee` ("Strafgebühr") instead of the hard-coded `S` / `B` letters, matching the labels used on the Zusatzkosten chart legend. No new strings, no backend change.

## v3.0.70 (2026-08-04)

### Open Charge Map: auto-suggest the operator from the charge location

Evaluated the `juherr/awesome-ev-charging` list for anything usable here (full writeup in `docs/awesome-ev-charging-evaluation.md`). Conclusion: it's an infrastructure/protocol list (OCPP, OCPI, ISO 15118, Eichrecht, wallbox firmware, CPO/EMSP backends) — ~90 % irrelevant to a vehicle-side consumption tracker. The one clean, on-pattern win is **Open Charge Map**, a free open registry of ~600k charging stations with operator + coordinates. It slots directly onto features we already have: the charge form captures the car's GPS, reverse-geocodes it via Nominatim, and auto-fills price from the operator directory. OCM lets us derive *which CPO* that coordinate belongs to and pre-fill the operator field.

- **`services/openchargemap_service.py`** — mirrors `geocode_service.py`: process-wide rate limiter, permanent DB cache (`OcmCache`, auto-created by `create_all()` — no migration), every failure path degrades to `None` so the charge form never hangs on a third-party API. Nearest-station selection recomputes distance locally via haversine rather than trusting OCM's unit-dependent `Distance` field. Placeholder operators ("(Unknown Operator)" etc.) are treated as no-operator. Pure logic is offline unit-tested in `tests/test_openchargemap.py` (15 checks).
- **`GET /api/locations/operator?lat=&lon=`** — read-only, analogous to `/api/locations/reverse`. Returns `{operator: null}` on no-key / unreachable / nothing-close, so it's always safe to call.
- **Charge form** (`input.html`) — after the car-GPS or phone-GPS button sets coordinates, it asks the endpoint and, **only if the operator field is still empty and the station is within 150 m**, pre-selects the operator (which then triggers the existing price auto-fill). A manual pick always wins. Fully additive, `try/catch`-guarded — if the suggestion path throws, the GPS/geocode flow is untouched.
- **Settings** — optional Open Charge Map API key (`AppConfig['ocm_api_key']`), sitting next to the ENTSO-E token. OCM now gates its API behind a free key; without one the feature simply does nothing (no regression). New i18n strings added to all six locales.

### Deployment: Dockerfile

Added a `Dockerfile` (+ `.dockerignore`) that runs the app on its canonical internal port 7654 in HTTP mode (`python app.py`; `APP_HOST`/`APP_PORT` overridable), with `data/` declared as a volume so charge history survives container replacement. TLS is expected to be terminated by the deployment's reverse proxy.

## v3.0.69 (2026-07-30)

### SoC-rise fallback detector no longer walks over is_charging=True rows

Follow-up bug uncovered a day after v3.0.68 shipped. Observed on the Kia install 2026-07-30 06:00: the overnight wake-up sync arrived at the same SoC as the previous day's charge-end (both 87 %). The `_detect_auto_charge_from_soc_rise` fallback — meant for Skoda/VAG where cached polls rarely include an `is_charging=True` frame — walked back through the *entire* is_charging=True run of yesterday's charge to the valley at the actual charge-start (37 %), matched yesterday's `needs_review=True` Charge on SoC-range overlap, and rewrote the merge target's `charge_end_hour` (14 → 6) and `created_at` (yesterday-14:03 → this-morning-06:00) via the merge path. The Charge displayed in the UI as a 20-hour session from "10:00 to 06:00".

**Root cause**: the walk-back loop only checked `recent[1].is_charging` (the immediate previous sync) before entering — it didn't check for is_charging=True rows deeper in the traversal. A day-boundary sync at the same SoC as the previous day's charge-end lands with `recent[1]` being yesterday's non-charging tail, but the walk continues past the entire charging run underneath.

**Fix**: bail from the SoC-rise detector if *any* is_charging=True row is encountered while walking back to the valley. The primary `_detect_auto_charge` owns those windows (it fires on the 1→0 transition when the charge ended); running the fallback over the same session either produces a duplicate row or, worse, mutates the primary's Charge via the un-reviewed merge path.

Skoda's normal case is unaffected: when the cloud never publishes an is_charging=True frame during a charging session, the walk-back sees only False rows and the detector runs as before.

**Retroactive**: the wrecked Charge id=505 on the Kia install (charge_end_hour, created_at) was restored manually before the version bump — SoC bounds and kwh_loaded were untouched by the mutation, only the timestamps.

## v3.0.68 (2026-07-29)

### Charge auto-detect: guard against stale-cached pre-charge SoC echo

Observed on one installation on 2026-07-29: the car was driven ~236 km (SoC dropped from 97 % → 37 %), parked, plugged in, and charged for 3.5 h back to 87 %. But the BlueLink/UVO cloud kept echoing the pre-drive SoC of 97 % on every cached poll for the full 15 h between the drive-end and the next force-refresh. When motion was finally detected and a force-refresh landed, the odometer jumped +236 km and is_charging flipped to True in the same tick — with SoC correctly reporting 37 %. The next non-charging sample after the session ended showed SoC 87 %, giving a real +50 % / ~32 kWh charge that the auto-detect nonetheless silently dropped.

Root cause: `_detect_auto_charge` walks back from the charge-end sync to find the last `is_charging=False` row and uses its SoC as the "before charging" starting point. That row (10:22:33 in this incident) still carried the stale 97 % cache echo. The detector then computed `soc_to - soc_from = 87 - 97 = -10 %`, which is well below the +3 % minimum-gain threshold, and returned silently without a log line — leaving the whole 32 kWh charge unrecorded and no forensic trail.

Analogous shape to v3.0.32 (BlueLink echoing the charge-START SoC on the first `is_charging=0` sample after a charge ended). Same defense pattern applied to the pre-charge side:

- **Stale-echo guard** at the pre-charge sample: if `pre_charge_row.soc_percent` is **higher** than the first `is_charging=True` sample's SoC, treat it as a stale cache echo and use the first-charging sample as the starting SoC instead. That's within ~1 % of the real start value (one poll-interval into the session at most), which is well inside the noise floor of a charge estimate. Emits an INFO log line when it triggers so the correction is visible in the journal.
- **Silent-return breadcrumbs**: the two "SoC bounds missing" and "gain below threshold" early returns in `_detect_auto_charge` now log an INFO line with the values that caused the skip. Previously the detector could refuse to create a charge with no observable trace — this session's diagnosis required pulling raw sync rows out of the DB to reconstruct why. Future misfires show up directly in `journalctl -u ev-tracker.service | grep 'Auto-charge skipped'`.

Retroactive: the missing 2026-07-29 charge on that installation was inserted manually before the version bump (id=505, 38.15 kWh AC, SoC 37→87, 111 g/kWh CO2, `needs_review=True`).

## v3.0.67 (2026-07-06)

### Kia/Hyundai bg-loop hang recovery: bounded SDK-call timeouts + heartbeat watchdog

Observed on one installation on 2026-07-06: the bg-loop ticked normally through the 06:00 morning wake-up window (smart→force + three follow-up cached ticks), then went silent from 06:30:46 until 15:51:27 — nine and a half hours of no syncs while the systemd process reported "active (running)" the whole time. Same symptom shape as the MySkoda hang v3.0.59 addressed, this time on the Kia/Hyundai path: the underlying `hyundai_kia_connect_api` has no socket-level timeout, so a stalled cloud response wedges the calling thread on a socket read forever. v3.0.5's watchdog only covered the `force_refresh_vehicle_state` path; the cached-mode calls that fire every 10 min during the smart window (`check_and_refresh_token`, `update_all_vehicles_with_cached_state`, `update_vehicle_with_cached_state`) had no protection.

Two-layer fix:

1. **SDK-call deadlines** in `connector_hyundai_kia.py`. A module-level `_sdk_call_executor` (ThreadPoolExecutor, 4 workers) runs every BlueLink/UVO call with a 60 s hard wall-clock deadline via `_call_with_deadline(fn, *args, label=…)`. On timeout the future is abandoned (rogue thread leaks — same pattern the force-refresh executor already uses; can't interrupt a Python thread), and a `TimeoutError` propagates up to the sync loop's outer try/except which sets `_last_bg_loop_outcome = 'error'` and continues on the next tick. Applied at three previously-unbounded call sites: token refresh (including the retry-after-clear path), initial vehicle list fetch, and per-tick cached-state fetch.

2. **Heartbeat watchdog** in `sync_service.py`. New `_sync_watchdog_loop` thread started alongside `_sync_loop` in `start_sync`. Every 60 s it checks `_last_bg_loop_tick` age; if the heartbeat is more than 20 min stale while `_sync_running` is True, it respawns `_sync_thread` on a fresh stack, resets `_last_bg_loop_tick`, and increments `_watchdog_respawn_count` (exposed via `get_bg_loop_health` for observability). The old thread is abandoned. 20 min covers the smart-mode 10 min interval plus one 60 s SDK-call timeout plus generous margin. Belt-and-braces for hangs in code paths we haven't wrapped (DB lock, parking-hook edge cases, etc.).

Threads are now named (`sync-loop`, `sync-nightly`, `sync-watchdog`, plus `sync-loop-respawn-N` after a watchdog trip) so `ps H` / `top -H` reads clearly.

A Skoda installation already had this coverage via v3.0.59's MySkoda `ClientTimeout` + `asyncio.wait_for`; the new watchdog benefits it too as a generic safety net.

## v3.0.66 (2026-06-14)

### PV settings: ask for actual kWh produced per year, not per-kWp math

The old PV settings asked for "Jahresertrag (kWh/kWp)" — yield *per kWp installed*. To enter sensible data the user had to either look up their region average (≈950 in DE) or do mental arithmetic on the inverter app's annual total divided by their installed kWp. Predictable result: the field gets misused, the formula misfires. Both production hosts had this exact failure mode — one had the regional average copied in without checking, the other had the system's total annual production typed into the per-kWp field.

The new flow asks for the two numbers the user actually knows from their inverter app or utility meter:

- **Installierte Anlagengröße (kWp)** — peak capacity from the module datasheet
- **Tatsächlicher Jahresertrag (kWh)** — total annual energy production

Formula: `g/kWh = prod_co2 (kg/kWp) × kwp × 1000 / (annual_yield × lifetime)` — derives correctly without the user touching arithmetic. Live preview underneath the form updates as you type.

Backwards compatibility: `_get_pv_co2` falls back to the legacy per-kWp shape when the new fields are empty, so installs that haven't visited Settings since the upgrade keep producing values. The new "Jahresertrag (kWh)" input pre-fills from whichever legacy value the install has on hand:

- Both `pv_kwp` and `pv_yield_per_kwp` set → `kwp × per_kwp` (correct cross-multiplication).
- Only `pv_yield_per_kwp` set → use that value directly (the common case: users typed their full annual into the per-kWp field).
- Neither → empty.

Save handler clears the legacy `pv_yield_per_kwp` key so the new Path A always wins going forward. The existing PV-charge cascade still re-runs on save, so every PV row immediately reflects the new value.

## v3.0.65 (2026-06-13)

### PV CO2 unit bug + full-history grid CO2 re-backfill + history-modal end-hour field

Three follow-ups to v3.0.64:

1. **PV CO2 was always 0 g/kWh on default settings.** `_get_pv_co2` computed `prod_co2 / (yield × lifetime)` and `int(round(...))`. With defaults 1000 kg / 950 kWh/y / 25 y that's `0.042` → rounds to `0`. A hardcoded `return 42` only fired on the `ValueError` path, so the bug only surfaced for users running the formula. Missing the kg→g conversion: the correct formula is `prod_co2 × 1000 / (yield × lifetime)`, which yields 42 g/kWh with the legacy defaults and ~23 g/kWh with the modern (700/1000/30) defaults. Net effect on the two affected hosts: every PV charge had been silently storing 0 kg CO2 saved.

2. **The boot cleanup needs to cover the full charge history, not just the last 7 days.** v3.0.64 only nulled `needs_review=True` charges from the last 7 days — but the 441 g/kWh ghost can ride on any reviewed entry from any date. v3.0.65 broadens the scrub to *every* non-PV charge and kicks the backfill thread immediately so ENTSO-E re-queries history end-to-end under the new window logic. Bounded by ENTSO-E's 2 s per-request rate limit, so a few-hundred-charge install takes several minutes to finish — runs as a daemon, doesn't block anything.

3. **History-page inline edit modal now has the end-hour selector** too (`templates/_history_section.html`). v3.0.64 only added it to `input.html` + `edit.html`. The history modal's JS hydrate also reads `charge_end_hour` from `/api/charges/<id>`.

## v3.0.64 (2026-06-13)

### CO2 intensity: time-weighted across the full charging window + no more ghost values

The 441 g/kWh that wouldn't go away was not an ENTSO-E reading — it was the **previous** charge's CO2 value, copied forward by a v3.0.15 fallback whenever ENTSO-E hadn't published the current hour yet. Combined with charge_hour = single start hour (so a charge running 12:00–18:00 was attributed to the 12:00 grid mix even though most of the energy actually flowed during the 14:00–17:00 solar peak), the displayed CO2 had two independent ways to drift far from reality.

Fix (three things):

1. **`get_co2_intensity_window(start_dt, end_dt)`** in `services/entsoe_service.py`. For each 15 min / 1 h ENTSO-E generation bucket that overlaps [start, end], we compute the per-fuel weighted intensity and the seconds the charge actually overlapped that bucket; the final number is the bucket-time-weighted average. A charge that runs across the solar peak now gets a number that reflects the high-PV middle of the window, not just the start hour.

2. **`charge_end_hour` column on `Charge`**. Auto-detect populates it from the end-of-charge sync. Manual `/input` and `/edit` forms expose an optional end-hour dropdown next to the existing start-hour dropdown. When both are set, the server averages across the window; when only start is set we fall back to the single-hour query as before (legacy compatibility).

3. **Drop the "previous charge's CO2" fallback**. Auto-detect and `/input` no longer copy forward an old CO2 value when ENTSO-E is silent — they leave `co2_g_per_kwh = NULL` and the existing background backfill thread retries later when ENTSO-E has the data. This kills the ghosting.

PV CO2 defaults updated. The legacy 1000 kg/kWp production + 950 kWh/y yield + 25 y lifetime → 42 g/kWh was based on early-2010s European LCAs. New defaults reflect post-2020 silicon: 700 kg/kWp + 1000 kWh/y/kWp + 30 y → ~23 g/kWh. Users with explicit settings keep their values (they can recompute by re-saving the PV section in Settings).

One-time boot cleanup: charges from the last 7 days with `needs_review=True` (the auto-detected ones most likely to carry a ghosted CO2) get their `co2_g_per_kwh` cleared so the backfill thread refreshes them under the new window logic. Every PV charge gets its CO2 recomputed from current settings so the new defaults (or any user override) cascade through history.

## v3.0.63 (2026-06-12)

### Bg-loop heartbeat: refresh during inner sleep so the overnight close doesn't fake a dead loop

The dashboard's sync badge reads `_last_bg_loop_tick` and goes yellow at 30 min stale, red at 60 min. The bg-loop set that tick at the top of every iteration — but each iteration runs `_compute_sleep_secs` and sleeps the returned duration in 10 s slices. During the smart-window overnight close (default 22:00 → 06:00 next day = 8 h) the loop enters the sleep slice loop at 22:00 and doesn't re-tick until 06:00, so the dashboard sees the tick going stale and starts alarming red around 23:00 every night.

The inner 10 s sleep loop now refreshes `_last_bg_loop_tick` every minute. The thread proves it's alive without burning any extra API quota — the sleep cadence and wake-up logic are unchanged. Net effect: the dashboard stays green through the overnight close, and a *real* hang (loop thread actually wedged inside `time.sleep` or stuck before the inner loop runs at all) still surfaces as stale within the existing 30/60 min thresholds.

## v3.0.62 (2026-06-12)

### Trip edit modal: pin dialog to visualViewport on iOS portrait

v3.0.61's `modal-dialog-scrollable modal-fullscreen-md-down` was a partial fix — the save button stayed reachable in landscape but slid behind Safari's address bar in portrait. Bootstrap's `modal-fullscreen-md-down` sets the dialog to `height: 100%`, which on iOS Safari resolves against the *layout* viewport (always full screen including Safari's chrome). In portrait the address bar is much taller, so the dialog ended up taller than the visible area and the footer sat behind it.

Fix: when the modal opens, JS reads `window.visualViewport.height` — the actual visible-pixel height excluding browser chrome — and pins the `.modal-dialog`'s `height`/`maxHeight` to that value on phone-sized viewports (`window.innerWidth < 768`). A `visualViewport` `resize` listener re-applies whenever Safari's address bar slides in/out (and `orientationchange` retriggers it 200 ms after rotation). Desktop modals are untouched.

Combined with the still-present `modal-dialog-scrollable`, the body scrolls and the footer is now always anchored to the actual visible bottom of the modal in both orientations.

## v3.0.61 (2026-06-12)

### Manual trip-log edits for SDK-only trips + iOS save button reachability

Two reports from the Skoda host:

1. Tapping a trip endpoint opens the editor, the user fills in label / address / coordinates, hits **Speichern** — page reloads, nothing was saved.
2. On iPhone, the Speichern button itself is partly hidden behind Safari's bottom address bar, even though the modal footer had a sticky position + safe-area padding.

**(1) is a silent-skip bug in the save handler.** Most rows on the Skoda host are SDK-only fallback trips (MySkoda historical backfill) with no backing `ParkingEvent` for either endpoint. The template was rendering `data-from-id="None"` (Python's `None` → string `"None"`), the click handler parsed that to `NaN` and passed `null` for both ids, and the save loop's `if (id == null) continue;` skipped both sides — but the success status was still set and the page reloaded, so the user thought it had saved.

Fix:
- Trip rows now carry `data-sdk-trip-id` when the trip is SDK-only.
- When the user saves a trip whose `from_id` and/or `to_id` are null, the editor first POSTs to a new endpoint `/api/trips/sdk_create_pes` that materialises single-instant `ParkingEvent`s anchored on the SDK trip's `start_time` / computed `end_time`. The standard per-side save then runs against real ids.
- The save loop now tracks whether any side was actually saved and surfaces a `no_endpoint` error instead of fake-success if neither side has an id and there's no SDK trip to back it.
- Empty `tr.from.id` / `tr.to.id` now render as `""` instead of `"None"` (Jinja `|default('', true)` semantics via `or ''`).

**(2) is a Bootstrap modal mode mismatch.** The modal used the default mode where the *page* scrolls and the footer was sticky-positioned. iOS Safari's address bar floats over the page, not the modal frame — so a page-sticky footer slides under it. Switched to `modal-dialog-scrollable modal-fullscreen-md-down`: the modal body scrolls inside a fixed-height dialog and the footer is anchored to the dialog frame, which lives above Safari's overlay. Combined with the existing `env(safe-area-inset-bottom)` padding the button is now always reachable.

## v3.0.60 (2026-06-12)

### Quiet the MySkoda VEHICLE_IN_MOTION log spam

While the driver is on the road, the Skoda v3 API returns a privacy-shaped `{"errors":["VEHICLE_IN_MOTION"]}` payload from `/v3/maps/positions/.../parking`. The myskoda lib doesn't model that case as a clean None — instead `mashumaro` fails to deserialize and the lib's `myskoda.rest_api` logger paints an ERROR + traceback on every poll (the bg-loop hits the endpoint every 10 min during the active window). Our wrapper then added its own WARNING on top. Net result on the morning commute: a long red wall in the /logs feed for the user's normal driving.

Two filters:

- A `logging.Filter` on `myskoda.rest_api` that drops records containing `VEHICLE_IN_MOTION` or `Field "parking_position"` — those are the API's normal "no parking data right now" responses, not faults.
- The wrapper's own `get_parking_position` / `get_positions` exception path now logs at DEBUG (not WARNING) when the exception text matches the VEHICLE_IN_MOTION shape, and at WARNING otherwise so real errors still surface.

Functional behaviour unchanged: VehicleSync just gets `GPS=no` for that tick, the next sync after the car parks fills it in.

## v3.0.59 (2026-06-11)

### MySkoda client: bounded timeouts so a stalled call can't wedge the bg-loop

Symptom on the Skoda host: bg-loop ticked once at service start, then went silent for 70+ minutes. Dashboard badge went red ("bg_loop_silent_for_69min"). User-triggered `src=dashboard` syncs still worked; only the background loop was stuck.

Root cause: `aiohttp.ClientSession()` was constructed with no timeout (the lib defaults to "wait forever"), and `asyncio.run(coro)` had no outer deadline. The first MySkoda call after each service restart hits a cold refresh-token cache and does the full OAuth handshake; when one of those round-trips stalled (network blip, server-side hang), the bg-loop's `_maybe_post_move_reconcile` call sat forever waiting and never returned to the loop's sleep-then-tick rhythm.

Two layers of timeout now:

- `aiohttp.ClientTimeout(total=60, sock_connect=20)` on the session — every individual HTTP request bounded.
- `asyncio.wait_for(..., timeout=90)` wrapping the whole connect-then-call-then-disconnect sequence — guards against deadlocks deeper than the HTTP layer (firebase-messaging import side-effects, anything that might still wedge under `mqtt_enabled=False`).

A hang now surfaces as a `TimeoutError`, the wrapper logs a `WARNING`, and the bg-loop continues its normal 10-min cadence instead of getting stuck forever.

## v3.0.58 (2026-06-11)

### SDK-fallback destination: cap PE-after lookup to 12 h

On a fresh Skoda install whose ParkingEvent timeline only has its first PE (the one that opened when the user finally enabled bg-sync), every historical MySkoda trip ending before that PE was rendered as "Nach Zuhause" — because `_find_pe_after` returned the first PE in the timeline regardless of how many days separated the trip's end from the PE's `arrived_at`.

`_find_pe_after` now requires the candidate PE to open within `max_gap_hours` of the trip's end (default 12 h). 12 h covers the worst case where a trip ends late in the evening, the smart-window goes to sleep at 22:00, and the next morning's first sync (~06:10) opens the destination PE — without bleeding into "next-ever PE wins" for trips weeks earlier.

Polled (PE-pair) trips are unaffected; this only changes the SDK-only fallback path used when no PE pair brackets the drive window.

## v3.0.57 (2026-06-11)

### Self-heal: auto-enable background sync when credentials exist but the toggle was never set

The Škoda installation had `vehicle_sync_enabled=false` from day one — the setup wizard never sets the flag, and the user has to find the "Auto-Sync" checkbox in Settings → Fahrzeuge to opt in. Symptom: no `src=bg-loop` entries in the logs, no GPS in any VehicleSync, 0 ParkingEvents, and every Fahrtenbuch row stuck on "Ort unbekannt" even though MySkoda was returning data fine.

Fix in `start_sync()`: distinguish "key unset" from "user said false". When at least one fleet vehicle has API credentials and `AppConfig.vehicle_sync_enabled` is `None` (key absent), auto-flip to `'true'` once and start the loop. An explicit `'false'` from the user still wins — only the unset case gets healed.

Manually applied to that installation during diagnosis (flag set, service restarted) — first bg-loop sync caught GPS, PE#1 created at home (label='home'). This release ships the same self-heal to every install so the next provision doesn't repeat the symptom.

## v3.0.56 (2026-06-10)

### Skoda: subscription-tier endpoint probing + import path fix

Live shake-out of v3.0.55 on the reference Enyaq 60 install surfaced two issues:

- **`OffsetType` import path was wrong** — the enum lives in `myskoda.rest_api`, not `myskoda.models.trip_statistics`. Caused every aggregate-stats fetch attempt to ImportError; the wrapper swallowed it as a generic warning, so the regen/consumption columns silently stayed None even on cars where the endpoint would actually work.
- **Probe-and-cache for endpoints that aren't on the user's subscription tier.** The reference Enyaq 60 returns 403 on `get_trip_statistics` (the day-aggregate endpoint that feeds regen + consumption) and 500 on `get_charging_history` / `get_all_charging_sessions`. Working endpoints: `get_single_trip_statistics` (per-trip detail), `get_parking_position`, `get_positions` (live — deliberately unused), `get_driving_score`. Two new AppConfig pairs — `skoda_aggregate_supported_<vid>` / `skoda_charging_history_supported_<vid>` plus a `_last_probe_<vid>` date — gate the unsupported endpoints to one weekly re-probe instead of one failed HTTP request per post-move backfill. If the user upgrades their subscription, the weekly probe picks it up automatically.

Net effect for the Enyaq 60: trip detail (km, drive time, avg speed) and parking position keep flowing into the Fahrtenbuch on every drive; regen falls back to the configured km × `recuperation_kwh_per_km` until the aggregate endpoint becomes available; charging-history backfill returns `{error: 'unsupported_cached'}` until a weekly re-probe confirms a status change.

## v3.0.55 (2026-06-10)

### Skoda: auto-backfill after every drive + daily reconcile + regen/consumption + charging history

Following v3.0.53/54, the Skoda integration now matches the Kia/Hyundai pattern as closely as the MySkoda API allows. **All API calls go through MySkoda's cloud cache — the car is never woken up.**

- **Auto-backfill after every drive.** `_trip_info_vehicles()` now also picks up `api_brand='skoda'` rows. The existing `request_post_move_reconcile()` hook (fired by the parking pipeline when a PE transition is detected) dispatches to either `trip_log_fetch.backfill` (Kia/Hyundai) or `skoda_trip_fetch.fetch_skoda_trips` (Skoda). One day of trips is pulled within a couple of minutes of every drive, no extra polling needed.
- **Daily reconcile.** The 03:00-ish nightly tick that walks Kia/Hyundai through `gap_days_since_last_reconcile` now also walks Skoda through a 14-day window, gated by a separate 20 h cooldown (`AppConfig skoda_last_daily_reconcile_<vid>`) so it can't loop. PE-pair `departed_at` realign is skipped for Skoda — MySkoda's `end_time` is only HH:MM, not ms-precise.
- **Recuperation + consumption from the daily aggregate.** MySkoda doesn't expose per-trip regen or kWh consumed, but the day-level `StatisticsEntry` carries `average_recuperation` and `average_electric_consumption`. New `VehicleTrip.regen_kwh_per_100km` / `consumption_kwh_per_100km` columns (with a SQLite ALTER migration) carry the day's averages on every trip row; `trips_service.get_trips()` prefers them over the static km × recuperation_kwh_per_km fallback when present. The Fahrtenbuch regen column for Skoda now reflects the car's own measurement.
- **Charging-history backfill.** New `POST /api/charges/skoda_backfill {days: N}` calls `get_charging_history` and inserts any session we don't already have as a `Charge` row (date + charge_hour from `start_at`, kwh_loaded from `charged_in_kwh`, charge_type from `current_type`, `needs_review=True`, `notes='[MySkoda-Historie]'`). Dedup window ±2 h on charge_hour against existing rows for the same vehicle on the same date — the auto-detection's canonical Charge always wins. Default 180 days, capped at 365. **No price comes from MySkoda — backfilled rows stay flagged for review.**

12 V hygiene: nothing here pings `get_positions` (the live-driving endpoint that would wake the car). Position data still comes only from `get_parking_position` (passive cloud cache, refreshed by the car on its own schedule).

The `data/myskoda/<email>.refresh_token` cache means each backfill is a single HTTP round-trip after the first OAuth handshake — measured at ~600 ms wall-clock for the 1-day post-move pull.

## v3.0.54 (2026-06-10)

### Skoda trip backfill: fix end_time parsing + auto-discover VIN

Two follow-ups to v3.0.53 found during the first live run on the Enyaq install:

- **end_time is `HH:MM`, not a full ISO timestamp.** The previous version tried to `datetime.fromisoformat(end_time)` and silently dropped every trip (81 trips returned, 0 written). The day comes from the enclosing `DailyTrip.date`; the new helper combines them. First live backfill landed all 81 trips across 39 days (1931 km, 73 h driving) into VehicleTrip.
- **VIN auto-discovery + persistence.** `Vehicle.api_vin` was empty on the Skoda row (the user never entered it; `carconnectivity` discovers it implicitly via `garage.list_vehicles`). The backfill now calls `MySkoda.list_vehicle_vins()` when no VIN is configured, takes the first hit, persists it back onto the Vehicle row, and uses it for the rest of the run. Saves a round-trip on every subsequent fetch.

## v3.0.53 (2026-06-10)

### Skoda: surface position + trip statistics via the dedicated MySkoda v3 API

`carconnectivity-connector-skoda` exposes SoC / odo / charging state but doesn't map the v3 endpoints for position, parking, or trip statistics. v3.0.53 adds a thin sync wrapper around the standalone `myskoda` Python lib (the one the Home Assistant integration uses) and grafts it onto the existing SkodaConnector for two concrete surfaces:

- **Parking position** (`get_parking_position`) — `SkodaConnector.get_status()` now fills `location_lat` / `location_lon` from the last known parking spot. The existing VehicleSync → ParkingEvent → Trips-pair pipeline picks it up automatically and starts producing a Fahrtenbuch with actual addresses (Nominatim geocode plus the formatted address MySkoda itself provides). No car wake-up — parking position is served from the cloud cache.
- **Trip statistics** (`get_single_trip_statistics`) — new endpoint `POST /api/trips/skoda_backfill {days: N}` pulls the per-trip detail (mileage, drive time, avg speed) for the last N days into `VehicleTrip` with `source='myskoda'`. The trips_service overlay already consumes VehicleTrip rows, so they show up in the Fahrtenbuch with the cloud-check icon and surface the SDK-style stats even on days where no ParkingEvent pair was captured. Default 90 days, capped at 365.

Feature matrix update: `skoda.location` → `partial` (the parking spot is cached and reliable; live driving GPS needs the car awake).

The refresh token from `MySkoda.connect()` is cached in `data/myskoda/<email>.refresh_token` (mode 0600) so subsequent calls skip the full OAuth dance. Import is lazy and the import failure is logged but tolerated — non-Skoda hosts don't need the lib installed. The Skoda host (Enyaq install) does: `pip install myskoda aiohttp`.

Charging-history (`get_charging_history`) is wired up in the client wrapper but not yet routed to a UI endpoint — next step.

## v3.0.52 (2026-06-10)

### Charge input: Start/Stop removed — auto-detection owns live sessions

The "+ Neue Ladung" modal no longer offers Start/Stop buttons, a live timer, the active-session badge, the localStorage `ev_charge_session` round-trip, or the intermediate-save / saved_id flow. Auto-detection (`_detect_auto_charge` for is_charging 1→0 transitions, the v3.0.47/v3.0.49 SoC-rise fallback for brands like Skoda) now reliably catches active sessions and writes the canonical Charge row itself, so the manual UI's job is reduced to **retroactive manual entry** — adding a charge after the fact with all fields (date, start hour, SoC range, kWh, €/kWh, charge type, operator, location, fees, notes, CO2). The Cancel button and the server-side 90 s double-submit fold both stay; ~590 lines of session-restore / timer / auto-poll / retry-loop JS plus the `?saved_id=X&active=1` server path are gone.

### Fahrtenbuch: live-patch "Adresse wird ermittelt…" without a reload

When the page rendered before the background geocoder had caught up, address cells showed "Adresse wird ermittelt…" until the user navigated away and back. A new lightweight `POST /api/trips/parking_addresses` returns currently-resolved addresses for a given set of parking-event IDs; the trips page polls every 2 s (max ~60 s) and patches each cell in place as Nominatim results land. The page-load background geocode is also bumped from `limit=50` to `limit=200` so it covers the full visible window in one shot.

### Skoda: yes, the v3 API exposes location + trips + charging history

Spot-research (no code change). The MySkoda v3 API exposes `get_positions` (live GPS), `get_parking_position` (last known parking spot + formatted address), `get_single_trip_statistics` (per-trip detail), `get_trip_statistics` (week/month aggregate), `get_charging_history`, `get_all_charging_sessions`, `get_charging_statistics`, and `get_driving_score`. The dedicated `myskoda` Python lib wraps all of them and is used by the Home Assistant integration. Our connector goes through `carconnectivity-connector-skoda` instead, whose README explicitly says "Not all items that are presented in the data from the server are already implemented" — i.e. the data does arrive, just unmapped. Surfacing it locally would mean adding a parallel `myskoda` adapter for the Skoda brand. Privacy precondition: the in-app "Share my position" setting must be enabled.

## v3.0.51 (2026-06-08)

### Charge edit views: operator pick now auto-fills the price

Follow-up to v3.0.50. That release fixed the operator → price auto-fill on the new-charge form, but the same logic was duplicated in two other places:

- `edit.html` (full-page edit of a saved charge) — same `lastAutoFilled` guard as input.html, but the field is always pre-filled with the existing charge's price, so the guard always bailed and the price never updated when the operator was changed.
- `_history_section.html` inline-edit modal (opened by clicking a row in the history list) — had **no** price auto-fill at all on operator change.

Both edit paths now mirror the input form: user-driven operator changes force-overwrite the price; passive paths still keep what's there.

## v3.0.50 (2026-06-08)

### Charge input: operator pick now always overwrites the price field

v3.0.46 added a "don't clobber a user-typed price" guard so the auto-fill wouldn't wipe a value the user had already entered. The guard was too broad: it also blocked the auto-fill when the user *consciously* switched the operator dropdown — if the price field already had any value (from `pre_charge.eur_per_kwh`, the auto-location service, or a restored form-cache entry), the new operator's configured price never landed.

User-driven operator changes (dropdown `change`, custom-field `blur`) now force-overwrite the price field. Passive paths (initial render, no explicit user action) still respect the guard so a value the user actively typed in a prior session is preserved.

## v3.0.49 (2026-06-08)

### Auto-charge detection: SoC-rise detector ran amok during multi-step rises

A 24→68 % home charge on one car and an 11→100 % charge on another both produced the canonical full-session Charge row PLUS a chain of 10 %-step "shard" rows (40→50, 50→60, 60→70 …). Two compounding bugs:

1. `_detect_auto_charge_from_soc_rise` (v3.0.47) compared each new sync to the *immediately preceding* one. A continuous charge session that sampled every 40 min produced one candidate per sync, each abutting the previous (`30→40`, `40→50` …). The dedup check `c.soc_to <= soc_from` lets abutting candidates slip through — there's no overlap, so a new row gets created on every step.
2. The same detector also fired *during* an active charge (with `is_charging=1` on the syncs), competing with the primary `_detect_auto_charge` handler that owns the `1→0` session-end transition. The primary handler's merge logic then absorbed one shard but `break`-ed out of the loop, leaving the rest as orphans.

Fixes:

- SoC-rise detector now anchors on the **SoC valley** — walks back through recent syncs to find where the current rise actually started, instead of using just the last sync. A continuous session therefore produces ONE candidate (`valley → current peak`) that grows in place on every poll.
- SoC-rise detector now **skips entirely** when `end_sync.is_charging` or the immediately previous sync's `is_charging` is true. Primary detector owns those windows.
- SoC-rise detector now **extends** an existing un-reviewed auto Charge on overlap instead of bailing — symmetric with the primary detector's merge behavior, so the row grows with each poll rather than ping-ponging.
- Primary detector now **absorbs every overlapping un-reviewed shard** at session end (oldest row wins, others get deleted), so residue from the buggy code path gets cleaned up automatically on the next real charge.

Garbage rows from the bug remain in already-shipped databases; remove them manually (`needs_review=1` rows from 2026-06-08 with the SoC-rise notes string).

## v3.0.48 (2026-06-02)

### SoC-rise auto-charge — date anchor + cross-day dedup fix

Follow-up to v3.0.47. The detector dated its inferred Charge on `end_sync.timestamp.date()`, which for the common overnight-charge case is the morning-after day. Users usually log the charge under the day it started, so the dedup query against an already-logged same-day charge missed and the detector would have created a duplicate.

- Anchor `Charge.date` on `prev.timestamp.date()` (the "before-charge" sample).
- Dedup query now spans both `prev` and `end` dates so a charge logged on either side of midnight pre-empts the inference.

## v3.0.47 (2026-06-02)

### Auto-charge detection: SoC-rise fallback for non-charging-aware brands

Skoda / VW Group cars (and any other brand whose cloud only updates state on key events, not continuously) usually have their actual charge window entirely outside the polling cadence — by the time the next cached sync arrives, MySkoda already reports `is_charging=false` again. The v3.0.18 detector relies on observing a `is_charging=1→0` transition, so on these brands an everyday home top-up was silently missed.

Added a fallback path that watches consecutive syncs for a SoC jump:

- Min gain: 8 % (configurable, kept well above the BMS recalibration noise floor of ±2-3 % on a parked car).
- Max gap: 36 h between samples — beyond that two syncs can't reliably bracket a single charge.
- Tolerates driving between samples: subtracts an estimated drive consumption (18 kWh/100 km, fits Niro EV / Enyaq within ±2 %) from the apparent SoC delta before applying the threshold, so a 9 % net rise across a 46 km drive (~13 % consumed = 22 % charged) still counts.
- De-duplicates against any same-day Charge whose SoC range overlaps — so the existing `is_charging`-transition detector and a manually logged Charge both pre-empt this fallback.
- Reconstructs the SoC bounds by assuming all driving happened before the charge (worst case for "where was the user when they charged?"); user can correct on review.

Inserts `needs_review=true` rows with the notes field calling out the inference path so the user knows what to verify.

### VAG (Skoda / VW / Seat / Cupra) tokenstore — out of `/tmp`, properly persisted

Two related fixes to stop the connector running a full OAuth dance on every poll:

1. Moved the tokenstore from `/tmp/ev_tracker_cc_{brand}_tokens.json` to `data/cc_tokens/{brand}_tokens.json`. systemd's `PrivateTmp=yes` wipes `/tmp` on every service restart so the file never survived a deploy, and CarConnectivity then re-ran the identity-server consent flow on every fetch.
2. Added an explicit `cc.persist()` call after `fetch_all()`. CarConnectivity loads the tokenstore on `startup()` but only writes it via `persist()` — and our connector instance lives for exactly one sync, so without the explicit call the file was never actually written even when the path was stable. The "Could not use tokenstore from file …" warning that was logged on every poll is now expected only on first run (and on tokenstore rotation).

## v3.0.46 (2026-06-02)

### Charge input: operator price now auto-fills on initial render

If the charge form opens with an operator already pre-selected — because the user has an in-progress saved charge or because the auto-location service matched a known operator — the price field stayed empty even when a `€/kWh` was configured for that operator in settings. Reason: the auto-fill JS only listened to the `change` event on the operator `<select>`, and no `change` fires on initial page render.

The IIFE that owns the operator dropdown now runs one auto-fill pass on load if the dropdown already has a selected value (or the free-text input is non-empty). The existing "don't clobber a user-typed value" guard still applies, so a manually-entered price won't be overwritten.

## v3.0.45 (2026-06-01)

### Trip split: km / SoC for manual stops — user input + time interpolation fallback

The v3.0.44 manual-split worked structurally (the new PE was inserted and trip endpoints extended), but the km and SoC came out wrong: the server only used the *nearest* VehicleSync regardless of how distant it was in time. For a stop placed at 06:50 on a day where polling didn't run until 15:35, "nearest" was hours away and the odometer reading belonged to a completely different driving phase. Result: one trip showed `NULL → 84986 km` (rendering as blank) and the other showed `84986 → 84986 = 0 km`, even though ~39 km were actually driven.

Two changes:

1. **User overrides** (optional). The manual panel now also has two extra inputs: *km am Stopp* and *SoC am Stopp*. When filled, the server uses those values directly (applied to both arrival and departure).
2. **Time-fraction interpolation** when neither a user value nor a sync within 10 min of the chosen timestamp is available. The new PE's odometer and SoC are linearly interpolated between the parent PEs based on where the stop's timestamp sits in the (possibly extended) trip window — so total trip km / SoC drop are preserved, just split proportionally.

The two resulting trips now always render with a non-blank km column.

E2E-tested:
- explicit `odometer_arrived: 85025` + `soc_arrived: 70` → values used as-is
- no user values + no nearby syncs, stop at 50 % time fraction → interpolated to 85020 km / 70 % (= exactly 50 % between 85000/85040 and 80/60)

## v3.0.44 (2026-06-01)

### Trip split: manual mode for zero-duration legacy trips

The v3.0.40 trip-too-short rejection was a dead-end — the user still wanted to log stops on those legacy trips, just with custom times. Added a manual mode:

- When `GET /api/trips/.../split_data` returns `422 trip_too_short`, the modal no longer locks. The map stays visible, a yellow alert explains the situation, and a small panel appears with two `datetime-local` inputs (arrival + departure at the stop). A tap on the map sets the stop's location; the inputs default to the broken endpoint time and the user edits them to whatever the real arrival was.
- Save POSTs the stop with `{force: true}`. The server skips the strict in-window check and **auto-extends the parent PEs' timestamps** (sliding `from.departed_at` backward and/or `to.arrived_at` forward with a 60 s cushion) so the new PE has somewhere to live without breaking the `prev.departed_at < curr.arrived_at` invariant the trip renderer relies on. Adjacent trips are untouched.

End-to-end tested with a synthetic zero-duration trip: server returned 422 on `split_data`, then accepted a force-mode POST and correctly extended the to-PE while leaving the from-PE alone (since the new stop sat strictly after it).

## v3.0.43 (2026-06-01)

### /input resume banner: removed

After v3.0.35 / 38 / 39 / 40 / 41 / 42 the banner kept resurfacing in stuck states. Removed the feature entirely:

- The `<div id="resumeChargeBanner">` element is gone from the template.
- The `syncResumeBanner` IIFE is replaced with a minimal `purgeStaleChargeKey` IIFE that just nukes the localStorage entry when the server reports no recent charging activity (or when its `startTime` is older than 6 h).
- Discard endpoint and `dismissed_charge_session_ids` AppConfig stay in the codebase for now (no harm) but are no longer driven.

The intermediate-save flow still works — Zwischenspeichern still redirects with `saved_id`, the form still pre-fills from `pre_charge`, localStorage still restores in-progress field values. The user just doesn't get a top-of-page reminder anymore. To finalise a half-saved charge, click its row in the history table; the existing edit modal opens with everything pre-filled. This trades one UI affordance for not having a phantom banner the user couldn't get rid of.

### Trip split: trip-too-short screen no longer shows misleading hint

The "tap a candidate or anywhere on the map" empty-stops hint kept rendering below the trip-too-short alert even though there was nothing tappable. Suppressed when the trip is rejected as too short.

## v3.0.42 (2026-06-01)

### /input banner: localStorage path also auto-cleaned

v3.0.41 fixed the URL-driven path (server-side auto-dismiss for orphan/stale `saved_id`), but a third path was still live: `localStorage.ev_charge_session` carrying a fresh `startTime` from an old Start tap that was never finished. The 6 h TTL would have purged it eventually, but the user was rightly losing patience.

The route now also reports `no_recent_activity` (no `Charge` row created in the last 2 h and no `VehicleSync` with `is_charging=True` in the last 2 h). When that flag is true, the client purges `CHARGE_KEY` on render — no tap, no confirm, just gone. Combined with v3.0.41's server-side decision, every path to a stuck banner is now closed at the source:

- URL has params → server auto-dismisses orphans / >6 h-stale ids
- URL clean + localStorage fresh + no real charging → client auto-purges localStorage
- Explicit Verwerfen → still does its thing

### Trip split: visually disabled Save button

Bootstrap's `disabled` attribute on `btn-warning` only drops opacity to 0.65, which barely reads as "off" on a phone screen — users were tapping a button that looked active. When the trip is too short to split, the Save button now also gets `btn-secondary` (grey) until the modal is reopened with a usable trip.

## v3.0.41 (2026-06-01)

### /input banner: idiot-proof server-side auto-dismiss

The user's iPhone Safari was still serving cached HTML from an earlier version on every visit, so the v3.0.40 Discard button (which calls the server endpoint) was never running — and the `dismissed_charge_session_ids` list stayed empty no matter how often the user tapped Verwerfen. The banner was driven purely by stuck URL params that the server kept honouring.

The route now actively decides whether the banner should be allowed *at all*, not just whether to honour a dismissal:

- **Orphan** (`saved_id` points to a charge that doesn't exist) → suppress + auto-add to dismissed list.
- **Stale** (charge exists but `created_at` is more than 6 h ago) → same. A genuine in-progress session would have been finalised long before then; anything older is leftover from an abandoned Zwischenspeichern.
- **Explicitly dismissed** → suppress as before.
- **Otherwise** → render the banner.

Self-heals: the dismissal is persisted on the server during the render itself, so subsequent visits stay clean even from older clients that don't even know about the dismiss endpoint.

### Trip split: cleaner zero-duration error UI

The 422 *trip_too_short* path used to render the same explanation twice — once as a yellow alert in the candidate-list panel and again as orange status text below — while still showing an empty grey map area. Tightened to one alert in the candidate panel, the map div is hidden, Save stays disabled, status line is cleared.

## v3.0.40 (2026-06-01)

### /input resume banner: dismiss is now genuinely permanent

Three prior attempts (v3.0.35 / v3.0.38 / v3.0.39) all relied on client-side state to suppress the banner — and all three failed in the field because iOS Safari kept serving a stale HTML page where the fix wasn't loaded yet. Discard would clear localStorage, but on the next visit Safari served the cached HTML, the URL still carried `?saved_id=X&active=1`, and the banner came right back.

Two changes finally pin this down:

1. **Server-side persistent dismissal**: a new `POST /api/charges/dismiss_session` endpoint appends the dismissed `saved_id` to `AppConfig.dismissed_charge_session_ids` (capped at 200). The `/input` route consults this list and forces `active_session = False` for any id present — so even when the URL params survive in browser history, the server refuses to ever render the banner for that id again.
2. **No HTTP caching of dynamic HTML**: an `@app.after_request` hook now sets `Cache-Control: no-store, must-revalidate` on every `text/html` response. Static CSS / JS / images are untouched; only the dynamic pages stop being cached. This is what finally lets the fix actually reach the user's browser.

The Discard button now: calls the server endpoint, then mirrors the dismissal into `localStorage` for the offline-fast-path, then strips the URL params, then hides the banner — in that order, so a hand-off between any two layers still leaves the dismissal recorded.

### Trip split: zero-duration legacy trips refuse to open

One installation has five ParkingEvent pairs with `departed_at == arrived_at` (a quirk of how the state machine flushed flush-on-stop on a single sync long before v3.0.32). The splitter modal used to open on these, show an empty map, and silently fail with a confusing warning on every map tap because there's literally no time interval to insert a stop into. The endpoint now returns `422 trip_too_short` upfront with the actual endpoint timestamps; the modal renders a clear "fix the endpoint timestamps first" message and locks the Save button so the user knows what's required.

## v3.0.39 (2026-06-01)

### /input resume banner: Discard now actually sticks

The v3.0.38 attempt at persistent Discard via `dismissed_ids` had a fatal ordering bug: the `ingestSavedId` IIFE strips `saved_id` and `active` from the URL via `history.replaceState` *before* the `syncResumeBanner` IIFE reads them. By the time the Discard handler ran, `url.searchParams.get('saved_id')` was always `null`, so the dismissed list never actually received the id — and the next render with the same URL (browser-history / cached navigation) brought the banner right back.

Fix: the server now also renders the active `saved_id` into a `data-saved-id` attribute on the banner element. The Discard handler reads from that attribute first, with URL and `localStorage.chargeId` as fallbacks. The dismissed list gets populated reliably, and subsequent renders for the same id are suppressed client-side.

### Trip split: clearer manual hint

The empty-candidates message told the user to "tap a grey sync point" — but on short trips with no intermediate polling there are no sync points to tap. Reworded to "tap any point on the map" in all six languages, matching what the click handler actually accepts (any lat/lon, timestamp inferred from the geographically nearest sync or trip midpoint).

## v3.0.38 (2026-06-01)

### Trip split: fix UTC-shift bug on manual map taps

A user tap on empty map (no candidate, no sync circle) generated a midpoint timestamp via `new Date(...).toISOString()`, which converts to UTC and appends "Z". The server then stripped the "Z" and treated the UTC value as naive local time, shifting the timestamp by the user's timezone offset (2 h in CET summer) — pushing it outside the trip's window and triggering `split_outside_window`. Replaced the conversion with a naive-ISO formatter that uses local components directly, so the server reads back the same wall-clock value it originally serialised.

Added a client-side `isInsideWindow` guard too: any stop whose timestamp would fail the server check is rejected up front with a clean message instead of a generic "Fehler".

### /input resume banner: dismiss is now permanent per saved_id

The resume banner was reported reappearing even after clicking Verwerfen. Root cause: server-side `active_session` is driven purely by URL params (`?saved_id=X&active=1`), and a stuck bookmark / browser-history entry kept reloading those params. The old `window.location.replace` reload also occasionally came back from iOS Safari's cache with the params re-attached.

Reworked Verwerfen:

- Stores the dismissed `saved_id` in `localStorage.ev_charge_dismissed_ids` (capped at 50).
- Hides the banner immediately, no reload — fixes the iOS cache issue.
- Strips URL params via `history.replaceState`.
- Future page loads where the URL carries the same `saved_id` suppress the banner client-side, even when the server still wants to show it.

## v3.0.37 (2026-06-01)

### Trip split: multi-pin + click-anywhere on map

Two real-world reports against the v3.0.36 splitter:

1. **`invalid_trip_window` rejection**: a handful of legacy ParkingEvent pairs have `prev.departed_at == next.arrived_at` (zero-duration "pass-through" trips the state machine flushed onto a single sync). The v3.0.36 validation used `>=` and rejected them; relaxed to `>` so equal timestamps go through.
2. **Trips without auto-detected stops were unsplittable**: the only clickable affordances were sync circles and candidate pins. Trips with sparse syncs or no qualifying stationary clusters had nothing to tap.

Reworked the modal into a multi-pin picker:

- **Tap anywhere on the map** to drop a new stop. The timestamp is inferred from the geographically nearest sync; lat/lon come from the click.
- Tap a sync circle or candidate pin → also adds a stop (same data shape).
- **All chosen stops appear in a list** below the map with their times and a remove button. The map shows them as green pins; tap a pin again to remove.
- One Save click POSTs all stops in chronological order — server inserts N new ParkingEvents in a single transaction, so the user can log a whole Home → Bakery → Doctor → Home loop in one go.

The single-stop POST shape (`{at_arrived, …}`) is still accepted for backwards-compat; the UI now always sends `{stops: […]}`.

## v3.0.36 (2026-06-01)

### Trip log: split clustered trips into two

When two short drives happen back-to-back with only a brief stop in between, the parking-event state machine sometimes never opens a new event for the middle stop — the GPS hadn't moved enough or the stationary window was below the 100 m threshold. The result is a single "trip" in the Fahrtenbuch that's really two: e.g. *Home → Hardware store → Home* shows up as one *Home → Home* loop.

New **Split** action (scissors icon at the right edge of every trip row, only visible for ParkingEvent-pair trips) opens a mobile-friendly modal with:

- A map showing the full trip route (blue line) plus every intermediate VehicleSync point (small grey circles you can tap).
- **Auto-detected candidate stops** as numbered orange pins + a list below — any cluster of consecutive syncs that stayed within ~150 m of each other for ≥ 5 min becomes a candidate, with the cluster's classified label (Home / Work / Favorit / Sonstiges) and duration already shown.
- Manual fallback: tap any sync point on the route to set the split exactly there.

Saving inserts a fresh ParkingEvent at the chosen point with arrival + departure timestamps, odometer and SoC pulled from the nearest sync, and the label auto-classified against the user's configured home / work / favorites. The trip list re-derives from PE pairs on reload, so one entry becomes two without any other state to migrate.

Backed by two new endpoints:

- `GET /api/trips/<from>/<to>/split_data` — returns the route's syncs + detected candidates.
- `POST /api/trips/<from>/<to>/split` — performs the insertion, validates the timestamp falls strictly inside the trip window.

## v3.0.35 (2026-06-01)

### /input: no more auto-opening on landing + zombie session escape hatch

Some users reported "tote Ladungen" — opening the Charge tab on the phone and being dropped straight into the new-charge modal even though they had never started one. Root cause: the v3.0.25 auto-open used a stale `localStorage` flag from an abandoned earlier session (`startTime` set, never Stopped or Saved). Every subsequent visit then re-opened the modal indefinitely.

Reworked the landing behaviour:

- **No auto-open.** Tapping the Charge nav entry always lands on the history list. The modal opens only when the user taps the "+" button, a history row, or the resume banner.
- **Resume banner.** When the server reports an active session (saved via *Zwischenspeichern*) or `localStorage` holds a fresh session, a yellow alert appears above the history with one tap to resume.
- **Verwerfen / Discard.** The banner ships with an explicit "X / Verwerfen" button that nukes the stored session after a confirmation. No more workaround-by-restarting.
- **Stale TTL = 6 h.** Anything older than 6 h in `localStorage` is treated as a leftover and purged on page load — long enough for any realistic overnight AC charge, short enough that an abandoned tab on the phone doesn't haunt the user the next day.

### Trip edit: pick from known favorites instead of free-text

The Startpunkt / Zielpunkt → *Art* → *Favorit* picker previously showed only an empty text input — the user had no way to see which favorites they already had configured, so the field invited typos that broke the location classifier. Replaced with a dropdown of all configured favorites (`AppConfig.favorite_locations`) plus a "+ Neuer Favorit" entry that re-reveals the text input for first-time names. Adding the same favourite to a second event now keeps it linked via the canonical name.

## v3.0.34 (2026-05-30)

### Edit modals: stop iOS Safari from zooming on input focus

Tapping into any field inside the charge / trip / maintenance edit modals on iPhone made Safari zoom hard into the input, leaving the cursor offset and the modal partly off-screen. The cause is a long-standing iOS behaviour: whenever a focused `<input>` has a computed font-size below 16 px, Safari treats it as "too small to type into" and auto-zooms. Bootstrap's `form-control-sm` (which all three modals use to keep the form compact on mobile) renders at 0.875 rem ≈ 14 px — exactly in the zoom-trigger range.

Added a mobile CSS rule (`@media (max-width: 768px)`) that lifts every text/number/select input back to 16 px. Pinch-zoom still works for the rest of the page; only the auto-zoom on focus is gone.

## v3.0.33 (2026-05-30)

### Edit/new charge: allow 4-decimal price per kWh

The price-per-kWh input on all three forms (new charge, in-page edit modal on /input and /history, full-page /edit) had `step="0.01"`, which forced the browser to reject any value that didn't round to two decimals. Auto-detected and reconstructed entries store the operator price as-configured (e.g. `0.3287 €/kWh`), so the user couldn't save them without manually rounding first — for the reconstructed v3.0.32 entry the form simply refused with *"ungültiger Wert"*. Relaxed `step` to `0.0001` so any tariff with up to four decimal places submits cleanly while the spinner still works.

A retrospective sweep of the last 14 days of vehicle-sync data turned up one further missed charge on 2026-05-22 at work (50→90 %, ~31.4 kWh AC). The sync log was clean, so this predates the v3.0.32 cloud-echo fix and was likely missed by an earlier detector version. Reconstructed as `needs_review`.

## v3.0.32 (2026-05-30)

### Auto-detect: defend against the cloud's SoC-echo at charge end

Real report: a 50→82 % home charge finished, but the auto-detection produced no entry. The BlueLink/UVO cloud occasionally echoes the charge-*start* SoC on the very first `is_charging=0` response after a charge ends — so the 1→0 transition arrived with `soc=50` instead of `82`. The detector computed `soc_to − soc_from = −3`, the gain was below the 3 % threshold, and it silently bailed. Eight minutes later the cloud sent the real `soc=82` reading, but `is_charging` was already 0 at that point so no new transition fired and the whole charge was missed.

`soc_to` is now floored at the highest SoC observed during the charging run. A glitchy echo can no longer sink the end-SoC below what the car physically reached, so the detection captures the full window even when the cloud lies on the very last sample.

The missed 2026-05-30 charge (50→82 %, ~24.3 kWh, home) was reconstructed manually as `needs_review` so the user can confirm and edit if needed.

## v3.0.31 (2026-05-29)

### Nav-menu label: "Charge" instead of "New Charge"

The top-nav `nav.input` entry kept the old "Neue Ladung" / "New Charge" label in all six languages — out of sync with the page heading + "+" button which were already renamed to just "Ladung" in v3.0.24/27. Renamed across DE, EN, ES, FR, IT, NL so the menu matches the page.

## v3.0.30 (2026-05-29)

### Maintenance: same row-click modal pattern as trips and charges (phase 2)

The maintenance page is rewritten to match what trips and charges already look like:

- Heading **Wartung** on the left, **"+ Neue Wartung"** green button on the right.
- Below: the existing due-items alert (unchanged), then the entry list — full width, no separate left-column form, no trailing trash column.
- **Clicking a row** opens an in-place modal pre-filled with that entry. The same modal also handles the **"+"** path; the only difference is whether the red Delete button at the bottom-left is visible.
- The form posts to `/maintenance` (create) or `/maintenance/edit/<id>` (update). Delete uses the existing `/maintenance/delete/<id>` route via a confirm + synthesized form, same as on the charge list.

The auto-fill heuristic that picked next-due km / date from the chosen type still works — its `#itemTypeSel` listener moved into the modal but the id is preserved. Modal sizing follows the v3.0.26/28 conventions: `modal-fullscreen-md-down` so it's full-screen up to 768 px, form is `d-flex flex-column flex-grow-1 overflow-hidden` so Save / Delete stay pinned to the bottom on mobile.

The backend endpoints (`GET /api/maintenance/<id>` and `POST /maintenance/edit/<id>`) shipped inert with v3.0.26; v3.0.30 wires the UI to them.

## v3.0.29 (2026-05-29)

### Charge list shows full data on mobile too

Loss and CO₂ used to be `d-none d-lg-table-cell` — hidden below ~992 px — so phones and small tablets saw a charge row stripped of half its useful figures. Both columns are now `d-md-table-cell` (visible from 768 px up). Below 768 px, where dedicated columns still don't fit, a compact muted summary line appears under the date / operator: e.g. `84.499 km · 50→90% · 12.0% Verluste · 13.3 kg CO₂`. Same data, one readable line, no horizontal scroll required.

## v3.0.28 (2026-05-29)

### Edit modal: Save reachable + no horizontal slide on mobile

**Save / Cancel slid off the bottom on small screens.** The edit modal wrapped `modal-body` + `modal-footer` in a `<form>`. The form was a plain block element between `modal-content`'s flex children, so the body wasn't constrained to the available height — its content grew past the viewport and pushed the footer (with Save and Delete) below the visible area. The form is now `d-flex flex-column flex-grow-1 overflow-hidden` so it takes over the flex column role: body grows + scrolls inside it, footer stays pinned at the bottom.

**Modal could slide horizontally on small screens.** `overflow-x: hidden` on the modal-body of both the charge-edit and the new-charge dialogs prevents a stray-wide element (Lat/Lon input group, Bootstrap row gutter) from creating a horizontal scroll axis.

## v3.0.27 (2026-05-29)

### Hotfix: /input was 500-ing after v3.0.26, button label corrected

The v3.0.26 comment in `_history_section.html` quoted `{% block content %}` literally inside a JS comment. Jinja2 happily parsed that as a real block-open tag, then ran out of template before finding the matching `{% endblock %}` and threw a `TemplateSyntaxError` — every GET on `/input` returned HTTP 500. The comment now describes the same situation without the literal tags.

The "+ Neue Ladung" button (and modal title) is renamed to just **"Ladung"** to match the page heading — that was the original v3.0.24 rename intent, accidentally re-introduced as "Neue Ladung" via a new key in v3.0.25.

## v3.0.26 (2026-05-29)

### Hotfix: charge row click + smaller charge modal

**Row click did nothing.** The history-list `<script>` lives inside `{% block content %}`, which is rendered *before* `base.html` loads `bootstrap.bundle.js`. The `typeof bootstrap === 'undefined'` guard at the top of the row-click setup therefore always tripped on first execution, no listener got attached, and clicking a charge row was a no-op (regression introduced in v3.0.24). Setup is now wrapped in a `DOMContentLoaded` hook so it runs after Bootstrap is in scope.

**Charge modal too big on small screens.** The new-charge modal carried `modal-lg modal-fullscreen-sm-down`, which left tablets and split-screen phones between 576 px and 768 px viewing an 800 px modal that overflowed. Both the new-charge and the edit modals now use `modal-fullscreen-md-down` (full-screen up to 768 px, default 500 px above) — fixes the cramped tablet view without affecting desktop.

## v3.0.25 (2026-05-29)

### New-charge form moves into a "+" modal (phase 1b)

The `/input` page is now just the charge list with a "+ Neue Ladung" button above it. Clicking the button opens the full new-charge dialog — vehicle picker, AC/DC/PV, Start/Stop/Live-Timer, all fields, Save — in a Bootstrap modal. The page itself stays calm and list-focused; the charging UI only appears when you're actually entering one.

To keep this low-risk, the modal wraps the existing form contents *in place*: every input keeps its original `id` so the ~700 lines of session/timer/polling/restoreSession/auto-stop/auto-persist/CO₂-fetch/operator-autofill JS that has accumulated over v3.0.15–v3.0.22 attaches to the same DOM nodes without changes. Only the outer card wrapper changed.

An auto-open hook makes sure the modal pops up whenever there's an in-progress charge — server-rendered `active_session=True` from the intermediate-save round-trip, or a `startTime` in `localStorage`. The "Ladung läuft" badge sits in the modal header so you see it as soon as the modal opens.

Same interaction pattern as the trips log and the v3.0.24 row-click editor — that's the consistency goal.

## v3.0.24 (2026-05-29)

### Charges: row-click → in-place edit modal (phase 1a)

The charge history list now follows the same interaction pattern as the trips log: clicking a row opens an in-place modal with all the fields editable + a red Delete button at the bottom-left. The dedicated pencil/trash column on each row is gone. After save or delete the user lands back on the page they came from (Referer-aware redirect) instead of being bounced to /history.

- New endpoint `/api/charges/<id>` returns a Charge as JSON for the modal to populate from.
- The modal is included in `_history_section.html` so both `/input` and `/history` get it.
- The `/input` page heading is renamed from "Neue Ladung erfassen" → "Ladung" (matches the trips/Fahrtenbuch tone). All six languages.
- Filled in the previously-missing `input.operator*` keys in es / fr / it / nl (they were quietly falling back to German).

The new-charge form (Start/Stop/Live-Timer) above the list stays in place for this phase. Phase 1b will move that into a "+" modal in v3.0.25.

## v3.0.23 (2026-05-28)

### Trip-edit map: both endpoints are always visible

The trip-edit map's initial `fitBounds` ran before the Bootstrap modal had finished its slide-in animation, so Leaflet measured a 0×0 / mid-animation viewport and the resulting zoom was off — one of the two markers often landed outside the visible area. The map's `shown.bs.modal` handler already calls `invalidateSize` to correct the dimensions, but it did not re-apply the fit. It does now: the last fit is replayed after the dimensions are correct, with generous padding (60 px) and a moderate `maxZoom: 13` so both blue and red markers always fit comfortably with surrounding context.

## v3.0.22 (2026-05-28)

### Auto-stop a manually-started charge actually works again

A charge started via the Start button is supposed to auto-stop when the car finishes charging. The old implementation polled `/api/vehicle/status` every 10 minutes, which both burned API quota and lagged the user by up to 10 min plus the cloud cache lag — long enough that the feature looked broken in practice.

The auto-poll now hits a new lightweight DB-only endpoint `/api/vehicle/last_sync` (no cloud call, no quota cost) on a **60-second cadence**. The background sync loop already updates the DB on a 10-min cached read, so the same `is_charging` 1→0 flip is now picked up by the form within ~60 s of the bg loop seeing it. An immediate first tick on session start also catches charges that ended *before* the user opened the page.

### Hard cap on a single charge's kWh

A charge entry can no longer exceed `battery_kwh × 1.3` — i.e. capacity plus the worst-case AC charge losses plus a small margin. The form's `max=` attribute reflects this so the browser blocks an over-typed value, and a server-side check rejects on save with a clear flash message. Catches typos (e.g. 333 kWh on a 64 kWh car) that would otherwise wreck stats and the self-calibrating efficiency baseline.

## v3.0.21 (2026-05-28)

### New-charge form: location, operator + price pre-filled from GPS

Starting a fresh charge entry now mirrors what the auto-detection (v3.0.18/19) does on charge-end: the latest vehicle sync's GPS is classified against home/work/favorites, and the form arrives with **location name + operator + per-kWh price** already filled in when the car is parked at a known spot. Lat/Lon are always pre-filled when GPS is available (useful at public chargers too), and the operator is only auto-selected when it has a configured price in Settings — otherwise the dropdown filter would hide it. Everything is editable, and an in-progress session's localStorage restore only writes into empty fields, so the pre-fill never overrides what you typed.

## v3.0.20 (2026-05-28)

### Trip-edit dialog — mobile-focused cleanup

Each endpoint card in the trip editor now shows only the timestamps/odometer/SoC that actually belong to it: **Abgefahren** + departure odometer/SoC on the start card, **Angekommen** + arrival odometer/SoC on the destination card. The other half — the previous parking's arrival on the start side, and the next trip's departure on the destination side — was confusing context for a single trip's editor and is gone from the UI (the underlying values are preserved unchanged on save).

The duplicate "Auf Karte wählen" chip in each card header is removed; the two clearly-labelled "Startpunkt/Zielpunkt auf Karte wählen" buttons below the map remain. The map now caps zoom at 14 when fitting both endpoints, so two close-by markers no longer snap into street-level tree pixels.

## v3.0.19 (2026-05-25)

### Auto-detect: one charge per session, realistic loss

Two fixes to the v3.0.18 auto-detection:

**Triple entries for a single charge.** A single physical charge often reports several `is_charging` 1→0 blips — the cloud briefly says "not charging" mid-session while the SoC keeps climbing. Each blip fired the detector with a fresh, *non-overlapping* SoC slice (e.g. 63→78, 78→92, 92→99), and the old overlap-only de-dup never caught them, so one charge became three rows. The detector now folds a new slice into a recent un-reviewed auto charge when their SoC ranges are contiguous (within 5 %) and they're within 90 min of each other — extending the existing row instead of adding another. Reviewed/manually-logged charges are still never touched.

**Implausibly low loss.** When slices were merged (or an auto entry was edited), `loss_kwh` could keep a stale per-fragment value, leaving a charge showing ~6 % loss against a far larger gross. Merging now resets the loss and re-derives it over the full span. The self-calibrating efficiency baseline also no longer learns from un-reviewed auto entries (whose loss is itself an estimate), so it can't drift.

## v3.0.18 (2026-05-23)

### Auto-detect forgotten charges (red "review" entries)

If the car charges somewhere but you forget to start a session in the app, the charge is now detected automatically and added to the history — flagged red ("Prüfen") so you edit/confirm it before it counts as final.

Detection runs on the `is_charging` 1→0 transition (charge just ended): it walks back over the charging run, takes SoC-before-charge → SoC-at-end, and only fires when the gain is ≥ 3 %. Using the `is_charging` flag as the trigger inherently filters out the stationary SoC re-calibration the cars occasionally do (that never sets `is_charging`); the 3 % floor is a second guard.

The reconstructed entry derives: charge type (DC if observed power > 25 kW, else AC), gross kWh (incl. loss via the per-vehicle efficiency for AC), location + operator/price from the start GPS (home/work/favorite), and a CO₂ fallback. It's de-duplicated against any charge already overlapping that day's SoC window, so a manually-logged or auto-persisted charge is never doubled. Editing + saving the entry clears the red flag.

## v3.0.17 (2026-05-23)

### Auto-persist on Stop — charges can no longer be lost

The biggest data-loss trap in the charge flow: **Start and Stop are client-only**. A charge was never written to the database until the user *also* pressed the green Save button. Users reasonably assumed Stop = saved and lost whole charges (field report: an 82→94 % home charge with Start+Stop pressed but no row in the DB — confirmed by zero `/input` POSTs in the logs).

Now clicking Stop (or an automatic stop at the SoC limit) immediately submits an intermediate save, so the charge lands in the DB the moment it ends. The form is restored after the redirect so the user can still refine operator/price/notes and Save again — that folds into the same row (charge_id round-trip + the v3.0.15 90 s server-side dedup). One-shot guard (`_autoPersisted`) prevents a resubmit loop.

The lost charge from the field report was reconstructed from the vehicle sync history (SoC 82→94, 15:38–16:57, home, 9.13 kWh gross / 1.45 kWh loss).

## v3.0.16 (2026-05-19)

### Live charge counter now counts GROSS (loss included) for AC/PV

The running counter in the new-charge form recorded the loss-free theoretical energy and projected SoC as if 100 % of the wall energy reached the pack — so `kwh_loaded` collapsed the loss to 0 and the live SoC over-stated.

Using the v3.0.15 self-calibrated per-vehicle charge efficiency (`CHARGE_EFF`), for AC/PV:
- **`kwh_loaded` is now GROSS** (meter/wall energy). The SoC-delta paths (`calcKwh`, `doStop`) compute `net ÷ efficiency`; the live AC timer already used time × charger power (gross) and now labels the implied loss %.
- **SoC projection uses the NET fraction** (`gross × efficiency`) so the evolving SoC target during a charge no longer over-states.
- The kWh hint shows the applied loss %, e.g. `(~12.3 kWh @ 11 kW · −15% Verlust)`.

DC is intentionally excluded (current swings too much for a fixed-efficiency estimate). A manually typed meter reading still wins over the estimate. New `input.loss_label` key in all six languages.

## v3.0.15 (2026-05-19)

### Charge flow hardening — loss, double-submit, 12 V stop, CO₂, operator list

A batch of fixes after field reports that the new-charge flow misbehaved (loss not calculated, duplicate rows from triple-tapping Stop, missing CO₂, unusable provider dropdown).

**Charge-loss auto-calc (real root cause).** `calculate_fields` now treats a stored `loss_kwh = 0.0` as "unset" and re-derives it (a real charge never has exactly zero loss — 0.0 only ever came from the auto-calc collapsing when `kwh_loaded` was filled with the *theoretical* SoC-delta and then freezing via the intermediate-save round-trip). When the gross−net difference collapses, loss is recovered from a **self-calibrating per-vehicle charge efficiency**: the median net÷gross of that vehicle's recent real AC/PV charges (2–40 % band), clamped 70–97 %, default 0.88 until there's enough history.

**Double-submit guard.** The Stop+Save buttons had no debounce, so a 3× tap inserted 2–3 near-identical rows. Now: the Save button disables on first submit with a spinner (re-enables after 8 s as a safety net), and the server folds any second submit without a `charge_id` into a row created in the last 90 s with the same vehicle/date/SoC window — so even racing requests can't duplicate.

**12 V lockout no longer "kills" the Stop button.** With the v3.0.12 lockout, `POST /api/vehicle/status?force=1` returns 423 when 12 V < 70 %. The input page didn't handle that, so the Stop button appeared dead (the user's "had to tap 3×"). Now it surfaces a confirm ("12 V low — fetch anyway?") and on decline falls back to the last cached SoC so the charge can still be stopped and saved manually.

**CO₂ never empty.** ENTSO-E often has no intensity for the current hour yet during an active charge — that's why CO₂ was "sometimes missing". When the lookup yields nothing, the charge now inherits the CO₂ value of the vehicle's most recent non-PV charge (flagged as estimated) instead of being left blank.

**Operator dropdown.** Favorites ("Zuhause"/"Arbeit") are pinned to the top; third-party operators without a configured €/kWh price are hidden (you can't pick a provider whose price isn't maintained — it would silently log a €0 charge). The location generics and the currently-selected operator on an edit are always kept.

## v3.0.14 (2026-05-10)

### Fix: charge-loss auto-calc no longer silently zeroed

`calcKwh()` on the input form filled `kwh_loaded` with the theoretical loss-free energy `(socTo − socFrom)/100 × battery_kwh` and overwrote it on **every** SoC change — with no `dataset.manual` guard, unlike the time-based estimator right next to it. So if the user typed the real charger kWh and then nudged a SoC field, their value was clobbered with the theoretical one, and `loss = real − theoretical` collapsed to exactly 0. Auto-loss now survives a manual kWh entry: `calcKwh()` bails out when `kwh_loaded` was hand-edited.

### Settings → operator list readable on mobile, no more horizontal scrollbar

The operator/CPO editor was a 4-column table wrapped in `table-responsive`. The `€/kWh` / `€/Mon.` input-group suffixes ate so much width that the price fields were unreadable on a phone, and `overflow-x:auto` produced the intermittent horizontal scrollbar. Replaced with a wrapping grid: operator name on its own line, price and monthly fee side-by-side at half width each, units moved into the field labels. No fixed widths, no `table-responsive`, so it reflows down to ~320 px without a scrollbar. Add/remove-custom-row JS updated for the new DOM (div list instead of `<tbody>`).

## v3.0.13 (2026-05-10)

### 12 V chart — visualise the 70 % lockout threshold

The 12 V history plot on the dashboard now draws a dashed red line at 70 % so the user can see at a glance how close (or far) the battery is to the force-refresh-lockout threshold introduced in v3.0.12. The legend below the chart names the threshold so it can't be mistaken for some other reference. Same line shows up in the fullscreen / clone view of the chart.

Implemented as a flat dataset spanning the chart's time range (no chartjs-annotation plugin dependency) — the threshold pattern is now generic on every `CHART_DEFS` entry, so adding similar lines to other plots is a one-field change.

## v3.0.12 (2026-05-10)

### 12 V battery lockout — block automatic force-refresh below 70 %

Each force-refresh wakes the AVN over cellular and pulls non-trivial current from the 12 V auxiliary battery. The main pack only top-charges the 12 V intermittently while parked, so a stretch of repeated force-refreshes (witnessed in v3.0.10 — 17 wakes in 2 h 47 min on a stationary car) can flat-batter it. v3.0.11 fixed the underlying loop trigger; v3.0.12 adds a hard floor in case any other code path produces too many force-refreshes.

**Backend lock**: when the latest sync's `battery_12v_percent` is below 70 %, the bg-sync loop demotes any `force=True` decision (smart→force OR queued triggered-force) to a cached sync and logs the suppression. `last_12v_lockout_at` is stamped in AppConfig for visibility. The threshold is a const for now (`LOW_12V_THRESHOLD_PERCENT = 70` in `services/vehicle/sync_service.py`).

**API gating**: `/api/vehicle/status?force=1` and `/api/trips/sync_now` now return `423 Locked` with `{error: 'low_12v', battery_12v: N, threshold: 70}` when 12 V is below threshold and the caller hasn't passed `confirm_low_12v=1`. Any other code that wants to wake the car has to surface the warning to the user explicitly.

**Dashboard UX**: a yellow banner appears at the top of the dashboard when the lockout is active (12 V %, hint that automatic force-refreshes are paused). The "Live" button still works, but on click it now catches the 423 response, opens a confirmation modal explaining the trade-off, and only re-fires the force-refresh with `confirm_low_12v=1` after the user clicks through. The sync-health chip escalates to yellow with a `low_12v_lockout_Npct` reason so it's visible from any page where the chip renders.

8 new translation keys (`dash.low_12v_*` and `common.cancel`) in all six language files.

## v3.0.11 (2026-05-07)

### Stop the stationary-car force_refresh loop (12 V battery saver)

Severe bug: an overnight-parked car had its AVN woken **17 times in 2 h 47 min** the morning after the smart window opened — every 10 min, on the dot.

Root cause: the smart→force decision uses the timestamp of the most recent GPS-bearing `VehicleSync` row to compute staleness. A force_refresh on a stationary car returns *identical* values (same SoC, same odo, same GPS coords), so `_save_vehicle_sync.differs_from(last)` skips the insert and no new row is written. The "last GPS row" timestamp therefore never advances, every subsequent 10-min tick re-evaluates as "stale", and the loop fires the force_refresh again. AVN wake-up = 12 V drain — overnight this can flat-batter a car.

Fix: a per-vehicle `last_gps_poll_ok_at` AppConfig anchor is now stamped whenever a force_refresh returns a status with GPS, regardless of whether the resulting row is deduped. The staleness check anchors on `MAX(row timestamp, AppConfig timestamp)` so the loop breaks after the first successful force_refresh of the morning.

## v3.0.10 (2026-05-06)

### synthesize_day — distinct marker so cleanup queries don't hit polled-unknown PEs

`synthesize_day` previously stamped `lat=0.0, lon=0.0, label='unknown'` on its synthetic rows. The parking hook's `_open_unknown` placeholder (created when an odo-advance closes the previous PE but no fresh GPS is available to anchor the new location) uses the same sentinel coordinates and label. A cleanup query against `lat=0,0 AND label='unknown'` would silently delete real polled-unknown PEs along with the synth ones.

Synthetic PEs are now tagged `favorite_name='_synth'` in addition to the lat/lon sentinel. The marker is masked out in `_event_to_dict` so it never leaks into the trips API or the template. Cleanup queries can now safely target `favorite_name='_synth'` to drop only the synthetic rows.

## v3.0.9 (2026-05-06)

### synthesize_day — anchor selection scoped per target_date

The v3.0.6 anchor logic used `events[-1]` (the chronologically latest PE) regardless of which day was being reconciled. That works for the wedged-mid-day case (where the latest PE is on the target_date) but silently no-ops for lock-gap backfills: when reconciling a day the VM was LUKS-locked, the latest PE is days in the future, so the cursor-time skip drops every orphan and nothing gets synthesised.

Reworked: prefer the latest PE that already exists ON `target_date`, fall back to the latest PE strictly BEFORE `target_date`, and only then bail out. With this fix, running `synthesize_day` for an old offline-day correctly chains off the last pre-lock PE.

## v3.0.8 (2026-05-06)

### Fahrtenbuch — gap-aware regen / SoC estimation, consistent home/work labels

The v3.0.7 regen fix only kicked in when the trip's PE rows still had `label='unknown'`. Polling re-classifies synthetic PEs as soon as new GPS lands at one of their coordinates — within minutes of a sync resuming, all the synth labels become `home`/`work`/`other`/`favorite`, the predicate stops matching, and the broken cum-delta path takes over again. Each trip in the wedged window then gets the same multi-hour regen attributed to it (~4.23 kWh in the test data).

Replaced the label check with a **sync-gap check**. Pull the snapped sync-row timestamp at each trip endpoint; if either gap exceeds 30 min, the cum-delta is treated as unreliable and the trip falls back to km × recuperation rate. Same gap logic now drives **SoC estimation** — when the start-of-trip sync is more than 30 min before the actual departure, we estimate `soc_used` from `km × consumption_kwh_per_km / battery_kwh × 100`. Consumption rate comes from the most recent SDK 30-day rolling average for the active vehicle, or 0.18 kWh/km as global fallback.

Trips show an asterisk indicator when either value is estimated, with localised tooltips in all six languages.

### Fahrtenbuch — translate home/work labels at render time

Old PEs carry the historical `home_label` / `work_label` strings from when the user first set them up ("Home" / "Work" / "Zu Hause" / "Arbeit"), which produced a mix of languages on a single page when the user later switched UI language or was looking at data from multiple installs. Drop the stored name for `label='home'` and `label='work'` so the template's translation fallback (`t('trips.home')` / `t('trips.work')`) always wins. `label='favorite'` keeps its user-defined name.

## v3.0.7 (2026-05-06)

### Fahrtenbuch — use km × rate for synthetic-PE trips, not the cumulative delta

When a Fahrtenbuch trip touches a synthetic PE (label='unknown' from `synthesize_day`), the cum-regen delta lookup snaps to the last pre-hang sync and the first post-hang sync, so the entire afternoon's recuperation gets attributed to whichever single synthetic trip happens to span that window. The other synthetic trips end up with the same delta or zero.

For trip pairs where either endpoint is synthetic, skip the cum-delta path entirely and use km × the configured per-vehicle recuperation rate. That's the canonical regen value when there's no nearby sync to measure against — same fallback the existing logic already applies when measurement comes back as zero, just enforced earlier so the wrong delta never gets stored.

## v3.0.6 (2026-05-06)

### synthesize_day — fix odometer ordering when chaining off a closed PE

The v3.0.5 chain anchor used "the latest PE whose arrived_at ≤ first orphan trip" — which on a real install picked yesterday's home stop as the base, ignored the morning commute (already paired), and produced an odometer regression: synth PE#94 odom=83681 vs real PE#92 odom=83700.

Reworked: walk forward from the **latest** PE (real or synthetic) and skip any orphan trip older than that PE's arrival. Trips chronologically before the latest known PE are dropped — without GPS we can't tell where the car was when the trip started, and inserting them out of order corrupts the chain. They still show up as SDK-only rows in `vehicle_trips` for stats, just not in the Fahrtenbuch.

## v3.0.5 (2026-05-06)

### Background sync watchdog + Fahrtenbuch gap-fill from SDK trips

A wedged BlueLink/UVO `force_refresh` call on a Kia install left the background sync thread silently hung for two days — no crash, no log, just no more polling. With polling stopped, ParkingEvent transitions are no longer detected and the Fahrtenbuch shows only whatever pairs were closed before the hang.

**Watchdog around `force_refresh_vehicle_state`** — the SDK call now runs in a long-lived `ThreadPoolExecutor` with a 120 s timeout. On timeout we log a warning, fall back to cached state, and the bg-sync loop continues on the next tick. The runaway worker thread leaks (the SDK has no cancellation hook) but the loop is no longer wedged.

**Dashboard sync-health badge** — small chip next to the live/cached buttons that polls `/api/sync/health` every minute. Green when the bg-loop ticked recently and no recent timeouts, yellow on overdue ticks or a recent timeout, red when the loop has been silent for >60 min. Tooltip carries the full payload (last tick age, last force-refresh outcome, 24 h timeout count) so the user can see at a glance what the watchdog is doing.

**Fahrtenbuch gap-fill from SDK trips** — when the SDK has trips that no PE pair can claim (because polling missed the transitions), `synthesize_day` now chains synthetic PE rows with `label='unknown'`. No GPS, but the times and distances are minute-accurate, so the missing drives at least show up in the Fahrtenbuch. Phantoms (0 km / sub-2-min ignition cycles) are filtered out. Hooked into the daily reconcile so it runs automatically each night and on every gap-aware backfill.

## v3.0.4 (2026-05-01)

### Settings → LUKS-Passphrase ändern

The setup wizard could already change the LUKS passphrase (during the initial "set your real passphrase" step), but post-setup there was no way to rotate it from inside the app — users had to SSH in and run `cryptsetup` by hand.

New Settings card with old / new / confirm fields. Reuses the existing `services.setup_service.change_luks_passphrase` helper (which is already wired up to the `/sbin/cryptsetup luksChangeKey` sudoers entry).

**Auto-unlock-aware:** if auto-unlock was on when the passphrase change happens, the stored keyfile gets refreshed with the new passphrase right after `cryptsetup` succeeds. Without this the next reboot would fail to auto-unlock with the stale stored key, locking the user out until they manually unlock.

If the keyfile refresh fails (rare — would mean the brand-new passphrase doesn't validate against the LUKS header, which shouldn't happen) the response carries a warning so the user knows the change went through but auto-unlock is now stale.

## v3.0.3 (2026-05-01)

### LUKS Auto-Unlock — opt out of the passphrase prompt

For VMs running in trusted environments (home network behind a router, on-prem hosting), the LUKS unlock prompt after every reboot is more friction than security — anyone with disk access in those scenarios is the operator anyway. v3.0.3 adds an opt-in feature to skip the prompt:

**Settings → Auto-Unlock beim Boot** card with a toggle. When enabled the user enters their current LUKS passphrase once, the wrapper verifies it via `cryptsetup --test-passphrase`, then writes it to `/etc/ev-tracker/luks-keyfile` (mode 0400, root-only). On the next boot `ev-unlock-web.service` reads that file and unlocks the volume without showing the web UI at all — `ev-tracker.service` starts immediately, the app is ready in ~10 s instead of waiting for someone to enter the passphrase.

**Setup wizard step 1** now also has a checkbox for the same thing — first-time installers can pick "no passphrase prompt after reboots" right when they set their LUKS passphrase.

**The trade-off is shown explicitly** in the UI: anyone with disk access can now read the passphrase, and the LUKS layer effectively no longer protects data at rest. Suitable for VMs where stolen-disk is not in the threat model.

**Implementation:**
- New root-owned wrapper `/usr/local/bin/ev-luks-autounlock` with sub-commands `enable | disable | status | try-unlock`. Sudoers grants `ev-tracker` NOPASSWD on each.
- `/usr/local/bin/ev-unlock-web` patched to call `try-unlock` at boot before serving the web UI; on success it skips the UI entirely.
- New API: `GET /api/luks/auto-unlock/status`, `POST /api/luks/auto-unlock/enable` (body `{passphrase}`), `POST /api/luks/auto-unlock/disable`.
- 17 new translation keys across all 6 languages.

System-side scripts (`ev-luks-autounlock`, the patched `ev-unlock-web`) and the sudoers drop-in must be installed once per host with root — they're not part of the standard tar-pipe deploy. The fresh VM image bundled in v3.0.3+ ships with them included.

## v3.0.2 (2026-05-01)

### Trip-info reconcile — gap-aware backfill on startup

Pre-fix the nightly + startup catch-up always walked back exactly 3 days. After a long offline gap (e.g. an EV-tracker VM that was LUKS-locked for a week, common with the LUKS-encrypted-volume install), trips from days 4-N were silently dropped even though the Kia/Hyundai SDK still has them server-side for ~30-90 days.

Now `gap_days_since_last_reconcile(vehicle_id)` reads `last_reconcile_at_<vid>` and returns the actual gap, capped at 30 days (the SDK retention floor). The daily reconcile loop uses that instead of the hard-coded 3:

- 1 day gap → 3 days (default minimum)
- 5 day gap → 5 days
- 25 day gap → 25 days
- 90 day gap → 30 days (cap)
- fresh install → 3 days (no timestamp yet, default)

API quota is fine: `day_trip_info` costs 1 call per day, even a 30-day walk only burns 30 of the daily 200/vehicle quota.

## v3.0.1 (2026-05-01)

### Tailscale post-boot kick (3× netcheck in first 90 s)

After a VM reboot tailscaled often comes up before the LAN/DHCP is fully stable, ends up cached on a stale path (DERP-only or no UPnP), and only re-evaluates 30 minutes later on its own. `create_app()` now spawns a daemon thread that runs `tailscale netcheck` at 15 s, 45 s and 90 s after service start to force fresh path discovery. Errors are swallowed so non-Tailscale deploys (Synology/bare-Pi installs without `tailscale`) ignore this silently.

For LUKS-encrypted-volume installs there's now also a separate root-owned systemd unit `tailscale-kick.service` (installed manually, see commit notes) that runs the same kick *before* LUKS unlock, so the unlock page itself stays reachable even after a 3 a.m. unattended-upgrade reboot.

## v3.0.0 (2026-04-29)

Major release: multi-vehicle / fleet support. The app moves from "one car, one set of stats" to "any number of cars, each with its own history, sync schedule, and per-vehicle settings". Single-vehicle installs are auto-migrated and keep working unchanged — the migration seeds a single `Vehicle` row from your existing AppConfig and stamps every existing charge / sync / parking event / trip / maintenance record with that vehicle's id.

> **Backup recommended before update.** The migration is idempotent and well-tested but the schema change is substantial (new `vehicles` table + `vehicle_id` foreign key on five existing tables). If anything goes wrong you'll want a known-good DB to roll back to.

### Multi-vehicle / fleet (Phase 1)

- New `vehicles` table with per-vehicle hardware (battery_kwh, SoH baseline, battery production CO₂, max-AC kW, fossil-CO₂/km, recuperation kWh/km), API credentials (brand/user/pw/pin/region/VIN/auto_sync), color, icon, and lifecycle metadata (acquired_at / retired_at / archived / notes).
- `vehicle_id` foreign key added to `charges`, `vehicle_syncs`, `parking_events`, `vehicle_trips`, and `maintenance_log`. Every existing row is auto-stamped with the migration-seeded primary vehicle so single-car installs see no change in their data.
- **Navbar fleet picker** with a "Whole fleet" view + per-vehicle filter. Every dashboard / history / trips / maintenance / report page respects the picker; switching vehicles is one tap from any page.
- **Fleet CRUD section in Settings** — add, edit, archive, restore, delete vehicles. Per-vehicle test-connection + sync-now buttons. Archived vehicles still contribute to fleet-wide aggregates so a sold car's lifetime kWh / km / cost stays visible.
- **Setup wizard step 3** — first-install flow now lets you register multiple vehicles in one shot before the app opens.
- **Per-charge vehicle dropdown** on the new-charge form, with the per-vehicle battery + max-AC values feeding the SoC / time / kWh estimators in real time.
- Vehicle column appears in history / trips / maintenance / report tables when the picker is on "whole fleet"; hidden when a single vehicle is selected (no redundant column).

### Multi-vehicle / fleet (Phase 2)

- **Per-vehicle simultaneous sync** — each vehicle has its own daily API quota counter (200/day for Kia/Hyundai), its own smart-window state machine, its own force-refresh queue, and its own daily SDK trip-info reconcile.
- All stats helpers (SoH baseline, recuperation rate, regen totals, fossil CO₂ comparison) became vehicle-aware: pass `vehicle_id` for one car, omit for fleet-wide totals.
- Token-fetch (Kia/Hyundai OAuth refresh-token helper) operates on the picker-active vehicle and writes to that vehicle's `api_password`.
- Per-vehicle THG-Quote (German EV emissions certificate payouts) — quotas are bound to one vehicle, the dashboard / yearly chart / report all filter by the picker, and the year-end reminder warns only when a non-archived vehicle is missing the previous year's payout.

### Connector install flow — clean restart instead of broken reload

After `pip install`-ing a new vehicle brand (VW Group, Tesla, Renault, MG, Polestar, Smart, Porsche, …), the API endpoint used to call `importlib.reload(services.vehicle.registry)` to make the freshly-installed connector visible. That wiped the brand registry to an empty dict and could not repopulate it (the connector modules were already imported, so their module-level `register(...)` calls didn't fire on a no-op `__import__`). Result: every subsequent vehicle sync raised "Unknown vehicle brand: kia" until the service was restarted out-of-band.

Now: a successful install schedules a 1-second-delayed systemd restart in a daemon thread (same pattern as DB-backup-import) and returns `restarting: true`. The settings install button polls `/api/health` until the worker is back, then reloads — no more reload-races-restart connection error.

This applied to **every** brand, not just VW. The fix is registry-wide.

### PV (photovoltaic) charges — settings cascade onto existing rows (was v2.28.64)

User report: setting the PV-Strompreis to €0,00 in Settings still left the report showing €0,30/kWh on every PV charge.

Two reasons, both fixed:
- Saving the PV settings did not cascade onto existing PV rows. Each `Charge` stores `eur_per_kwh` snapshot-style at insert time, so changing the global PV price later left every previously-saved PV charge at its original price. The `save_pv` action now updates `eur_per_kwh` + `co2_g_per_kwh` on every existing PV charge and recalculates `total_cost`.
- `_get_pv_co2()` returned the legacy 42 g/kWh fallback when the user explicitly zeroed yield or lifetime. The check now treats explicit zero as "user wants 0" and returns 0; the 42 fallback only fires on truly unparseable input.

### Report Preis-Plot — show PV charges as €0,00 dots, color-coded (was v2.28.65)

The price chart used to filter out zero-priced charges entirely, which left only the rare paid AC/DC dots in the plot. For users with mostly-PV data this looked like the chart was claiming they paid that price across the board.

Now: every charge with a non-NULL `eur_per_kwh` is plotted, split into one dataset per charge type (AC / DC / PV) using the existing TYPE_COLORS palette. PV charges sit on the x-axis at €0,00 and the legend makes the breakdown explicit.

### Mobile UX

- Vehicle CRUD form's API row was `col-md-1` for PIN / region / VIN — ~80 px wide on tablets, unusable. Re-flowed to `col-12 / col-sm-6 / col-md-3-or-4` so fields breathe at every breakpoint.
- Setup wizard step 3 (vehicle registration) uses `col-12 / col-6` grid throughout — already mobile-friendly.

### i18n — backfilled all v3.0 keys across six languages

87 v3.0 strings (fleet section, navbar picker, setup wizard step 3, sync section, vehicle install restart message, per-vehicle THG label, …) were missing in `es / fr / it / nl`. Without these the strings fell through to German per the i18n fallback chain, so Spanish / French / Italian / Dutch users were seeing German UI text. All localised properly.

## v2.28.65 (2026-04-29)

### Report Preis-Plot — show PV charges as €0,00 dots, color-code by charge type

Follow-up hotfix to v2.28.64. After PV charges were correctly cascaded to €0,00 in the database, the report's "Preis pro kWh" plot still looked like the user was paying €0,30 across the board — because the chart was filtering out zero-priced rows entirely. With mostly-PV data, only the rare paid AC/DC dots remained visible.

Fix: include zero-priced rows, split into one dataset per type with a legend.

## v2.28.64 (2026-04-29)

### Report tab — every plot is clickable to open fullscreen, like the dashboard tiles

User report: the dashboard's "click any chart to fullscreen" UX is much nicer for inspecting data; the report tab should work the same way.

Implemented the same pattern from `templates/dashboard.html` (`makeExpandableChart` / `openDashFullscreen`). Each plot card on `/report` is now clickable / keyboard-accessible: pressing Enter / Space or clicking anywhere on the card opens a Bootstrap fullscreen modal that re-renders the chart at full window size with the same data + options.

Implementation details:

- New JS helpers `makeChart(canvasId, cfg)` and `openReportFullscreen(canvasId)` mirroring the dashboard's helpers. Configs are deep-cloned before stashing so Chart.js can mutate the modal copy without affecting the inline tile.
- Every chart-creation site (`makeBar`, doughnut, line, scatter, dual-axis, stacked) now flows through `makeChart` and gets the click-handler + expand-icon wiring automatically.
- Card-headers gain a `bi-arrows-fullscreen` icon on the right side, and the card itself becomes `tabIndex=0` for keyboard navigation. Click is suppressed on form-element children so embedded controls (range picker etc.) keep their normal behaviour.
- Click + keyboard listeners are wired once per card (guarded by `card.dataset.reportFsWired`) so range changes don't pile on extra handlers.
- New shared modal `#reportFullscreenModal` at the bottom of the page; on close, its chart is destroyed cleanly.

## v2.28.62 (2026-04-27)

### Report tab — secondary KPI cards same height; empty plots hidden entirely

User report: the "Zusatzkosten €0,00" card was a different height to its row-mates, and the v2.28.60 "Keine Daten" badge wasn't what was wanted — empty plots should disappear from the page entirely until data shows up.

Two fixes:

- Secondary KPI row (Verlust / Rekuperation / Zusatzkosten / Ø Preis) gains `h-100` on each card plus `d-flex flex-column justify-content-center` on the card-body, so all four cards stretch to the row's tallest sibling regardless of how much sub-text each carries. The Zusatzkosten card with no breakdown text no longer sits short.
- Empty plot cards now have their entire `col-lg-6` wrapper toggled with `d-none` instead of carrying a centred "Keine Daten" badge. Switched `setEmpty()` to walk up to the grid column and hide it; `destroyAll()` re-shows everything before the next render so range changes re-evaluate. The badge CSS is gone with the behaviour.

## v2.28.61 (2026-04-27)

### Report tab — uniform plot card sizes + 16th plot to balance the grid

User report after v2.28.60: the Zusatzkosten plot was visibly narrower / shorter than the Rekuperation plot, and other cards weren't all the same size either.

Two causes:

1. `.plot-card .card-body` had `min-height: 260px` rather than a fixed height. Cards with bottom legends (Zusatzkosten stacked bar, day-of-week dual-axis) grew taller than cards without legends; cards alone on a row didn't stretch against a row-mate. Switched to `height: 320px` (fixed) plus `canvas {width:100% !important; height:100% !important; max-height: none !important}` so every plot card is the exact same size regardless of content.
2. After v2.28.60 added 3 new plots, the total was 15 — odd count meant the last `col-lg-6` row had Rekuperation alone next to an empty column. Added a 16th plot — Aktivität pro Bucket (Anzahl Ladungen als Bar links, Anzahl Fahrten als Linie rechts, dual axis) — uses the existing `series.charges_count` / `series.trips_count` data, no backend change. Now 8 rows of 2 cards each.

New translation key `report.plot_activity` in all six languages.

## v2.28.60 (2026-04-27)

### Report tab rework: empty plots get a "no data" badge, plus three new statistics

User report: several plots on `/report` rendered as completely blank cards. The Preisentwicklung chart was particularly egregious — it used `type: 'time'` on the X-axis but the Chart.js date adapter (`chartjs-adapter-date-fns`) wasn't loaded, so it errored out silently and never drew anything. Other plots (Effizienz, Operatoren, Standorte, Lade-Typen) skipped rendering entirely on empty datasets, also leaving silent blank cards.

Fixes:

- **Empty-state badge** centred over every plot whose dataset is empty (`<i class="bi bi-bar-chart">` + "Keine Daten in diesem Zeitraum"). Renders for buckets that exist but have zero values *and* for plots whose data list is empty. Cleared on every render so range changes re-evaluate per plot.
- **Preisentwicklung** switched from `type: 'time'` to a category x-axis with the date strings already coming from the backend — no adapter dependency, renders reliably on every range. Tooltip carries date + price to 4 decimals.
- **Top-Standorte plot** sourced from `Charge.location_name` within the report range (was previously parking destinations, which the user couldn't influence directly). Tooltip now shows kWh and count. Falls back to parking destinations when no charge has a location_name.

New plots and KPIs (more statistics):

- **Verlust pro Bucket** — `Charge.loss_kwh` summed per bucket. Empty-state when no losses recorded.
- **Zusatzkosten pro Bucket** — stacked bar, Startgebühr (orange) + Strafgebühr (red), driven by the v2.28.59 columns. Stacked so total is the height; tooltips show breakdown.
- **Rekuperation pro Bucket** — sum of trip-log `regen_kwh` per bucket (measured + km × static-rate fallback). Stays consistent with Fahrtenbuch and dashboard's "Rekuperation nach Zeitraum".
- **Secondary KPI row** with four compact cards: Verlust (kWh + Ø %), Rekuperation (+ kWh/100km), Zusatzkosten (€ + breakdown), Ø Preis (+ Anzahl Ladungen).
- **Cheapest-charge highlight card** added next to the existing biggest-charge / longest-trip / cost-saved cards. The four highlight cards now share a 4-up grid on desktop, 2-up on mobile.

Backend `build_report()` extensions: `series.loss_kwh`, `series.extras_start`, `series.extras_block`, `series.regen_kwh` (per bucket); `summary.total_loss_kwh` / `avg_loss_pct` / `total_extras_eur` / `total_start_fee_eur` / `total_blocking_fee_eur` / `total_regen_kwh`.

New translation keys (12) added to all six languages.

## v2.28.59 (2026-04-27)

### Zusatzkosten on the input form: Startgebühr + Strafgebühr

User report: providers with start fees, blocking penalties, or contract base fees couldn't be tracked alongside the per-kWh price. Cost/100km and total-spend KPIs were systematically too low.

Charges gain two new fields:

- `start_fee_eur` — Vorgangskosten or share of a monthly base fee
- `blocking_fee_eur` — penalty for overstaying / blocking the bay

Both fold into `Charge.calculate_fields()` so `total_cost` becomes `eur_per_kwh × kwh_loaded + start_fee + blocking_fee` (with a graceful path for charges that have only fees and no kWh-based cost). All downstream KPIs (`avg_eur_per_kwh`, `cost_per_100km`, monthly aggregates, PDF report totals) automatically reflect the extras since they sum `total_cost`.

UI:

- /input form has a collapsed "Zusatzkosten" section under €/kWh + kWh, expanded automatically when the saved charge already carries fees so the user sees them without an extra click.
- Live calc-price label shows the breakdown: `€42.50 (38.50 + 4.00 Zusatzk.)` when extras are non-zero.
- Both fields are part of the `formCache` localStorage round-trip from v2.28.56 — intermediate-save preserves them like any other field.
- /edit form has the same pair of inputs in the same row as Verlust + CO₂.
- /settings → Anbieter table gains a new "Grundgebühr / Monat" column per operator (stored in `operator_monthly_fees` JSON config). The monthly fee isn't auto-attributed to charges yet — it's surfaced as a configuration value the user can manually distribute via `start_fee_eur` on the relevant charge. Auto-attribution can come later once usage patterns are clearer.

Schema migration `ALTER TABLE charges ADD COLUMN start_fee_eur REAL` + `blocking_fee_eur REAL` runs on first boot. Translations in all six languages.

## v2.28.58 (2026-04-27)

### Dashboard "Rekuperation nach Zeitraum" panel — sourced from the trip log

User report after v2.28.57: dashboard's "Gemessene Rekuperation" panel still showed today's value way under what was actually driven. Cause — the bucket totals (`today` / `this_week` / etc.) were `cum_now - cum_at(bucket_start)` over the SDK-side `regen_cumulative_kwh` series, which is delta-walked from Kia's rolling 3-month `total_regenerated_kwh` field. That field doesn't update on every drive — it lags by hours and sometimes by entire trips. So the panel sat at 0 for half the day even though the user drove 18 km in the morning, and only caught up once the cloud's rolling value advanced.

**Fix**: bucket totals now sum the trip log's `regen_kwh` values for trips ending in each bucket. The trip log already runs the measured-or-`km × static rate`-fallback logic per trip, so the dashboard is automatically aligned with what the user sees in the Fahrtenbuch — and it doesn't depend on Kia's lagging rolling-window number being current. Lifetime stays anchored on the SDK cumulative (most stable long-horizon read). Same `regen_stats` payload, so `/report` PDF renders consistently too.

The panel was renamed `Gemessene Rekuperation` → `Rekuperation nach Zeitraum` (drop "Gemessene") because the value now combines measured + km × rate fallback. PDF report section and dashboard card header updated in all six languages.

The vehicle-history chart `vhRegen` (cumulative regen-since-tracking-started) keeps showing the SDK monotonic series — that's still the right surface for the long-term trend; only the bucket totals needed the trip-log fix.

`get_regen_stats()` no longer returns `None` purely because the brand has no SDK regen reporting (Skoda/VW Group): if there are completed trips, the panel renders the trip-summed estimates. `first_sync` may be `None` in that case; the dashboard guards against rendering it.

## v2.28.57 (2026-04-27)

### Trip log — regen fallback now also kicks in on flat-zero measurements

User report after v2.28.56 deploy: a morning commute (2026-04-27 06:48, km=18) still showed Recup 0.0 instead of the new estimate. The v2.28.56 fallback only triggered when the measured value was `None`; trips where `cum_arr - cum_dep` collapsed to exactly 0 (e.g. the departure-side sync snapped to the first sync AFTER drive start, so the delta vanished) bypassed it.

**Fix**: condition is now `regen is None OR regen == 0` (combined with `km > 0`). Any real drive with km ≥ 1 recuperates non-zero — a measured zero is broken-measurement-shaped, so we'd rather show the estimate. Same change in the SDK-only path.

### History tab removed from nav

Now that `/input` shows the full history table below the new-charge form, the standalone History tab is redundant. Nav link removed; the input link's `active` state extends to `endpoint == 'history'` so deep links to `/history` still highlight the right tab. The `/history` route itself stays for bookmarks.

## v2.28.56 (2026-04-27)

Four user-reported items from a single morning's friction:

### Trip log — recuperation falls back to configured rate when measurement is missing

User report: a trip on the Kia install rendered with empty Recup column even though it had a real km value. Same risk on the Hyundai install. Cause — the trip-row regen calculation depends on the difference between cumulative-regen sync rows at the trip's start and end timestamps. If smart-mode polling missed either window (overnight idle, manual mode, brand without regen reporting), the lookup returns None and the cell renders blank.

**Fix**: when the SDK-derived regen is unavailable, fall back to `km × Settings/Vehicle/Recuperation/recuperation_kwh_per_km` (default 0.086, user-editable). Marked with a small asterisk icon in the table so estimated values are visually distinguishable from measured ones — title attribute spells out the source. SDK-only trips (Skoda/VW Group, no regen telemetry) now also get the estimate instead of always-empty cells. Backfill is implicit: the change is in the read path, so every historical trip gets the fallback on the next render.

### Input — auto-fill "loaded %" while a charge is running

The kWh field already auto-evolves during an AC session (`elapsed_hours × max_ac_kw`). The "SoC bis" field didn't, so the user saw the kWh estimate climb while the SoC field stayed on the start value. Now SoC-to mirrors the same time-based estimate (`soc_from + kWh_estimate / battery_kwh × 100`, capped at 100 %), and the 10-min auto-poll pins it to the polled vehicle SoC for an accurate live value. Manual edits stick (dataset.manual flag like kWh).

### Input — intermediate save no longer drops field values

User report: filling all fields, clicking Speichern during an active session, and the next render came back with eur_per_kwh empty. Other fields could be affected too. Repro path is unclear — server stores the value but the round-trip occasionally lost it (browser autofill, validation reject, redirect race).

**Fix**: belt-and-suspenders cache. Every editable form field is mirrored to `localStorage.ev_charge_session.formCache` on every input event during the session. On page load, after pre_charge fills, any field that's still empty gets restored from the cache. Programmatic value changes (PV-radio price/CO2 prefill, operator price autofill, GPS button, timer) also hit the cache. Form gains `autocomplete="off"` to keep iOS Safari out of the way.

### History moves under New Charge

`/input` now renders the full history table (filters, bulk-action bar, paginated rows) below the new-charge form, Fahrtenbuch-style. `/history` keeps working as a standalone page — both routes share a `_history_section.html` partial. Removed the redundant "letzte Ladung" snippet from the input page since the table covers it.

## v2.28.55 (2026-04-25)

### Input — recover from "phantom charge" lockout

User report on the Skoda install: a charge session was stuck in the stopped-but-unsaved state. Both Start and Stop rendered greyed out and there was no obvious way out — only the small Cancel button at the right of Save would have wiped it.

Cause is the input page's session state machine: once `doStop()` runs (manual stop or auto-poll detecting `is_charging=false` with rising SoC), `localStorage.ev_charge_session.stopped` is set. On the next render `restoreSession()` disables both buttons. The user can still click Save (commit) or Cancel (discard), but on small viewports those weren't visible without scrolling, so the page looked frozen.

**Fix**: in the stopped state, leave Stop greyed but re-enable Start as a "discard & restart" recovery path. Clicking it prompts `Beendete Ladung verwerfen und neue starten?`, then wipes the session in localStorage, clears the form fields the previous session populated (SoC, odometer, kWh), resets the hidden charge_id so the next save creates a fresh row, and falls through to the normal start-with-retry flow. New translation key `input.discard_stopped_confirm` in all six languages.

The auto-stop heuristic (`is_charging=false` AND current SoC > start SoC) is unchanged for now — if the brief disconnects on the Skoda's CarConnectivity feed turn out to over-trigger it, we'll tighten that separately. The recovery path means a false trigger is no longer a hard lockout.

## v2.28.54 (2026-04-24)

### Fahrtenbuch — PE ``soc_arrived`` / ``soc_departed`` now match trip-row consumption

User report: in the Fahrtenbuch, trip consumption delta was correct but the per-PE start/end SoC shown in the edit modal was wrong — e.g. a 5 % drive rendered as "67 → 67 %" in the modal because ``soc_arrived`` kept the first post-drive sync's cached pre-drive SoC.

Root cause — the Kia/Hyundai cloud usually returns the new odometer + new GPS on the first post-drive sync but keeps echoing the pre-drive SoC for a few seconds to a few minutes, then sends a second "partial" sync (``gps_ts = None``) with the real post-drive SoC. The existing trust gate correctly rejects that partial sync for GPS/location purposes (to avoid coord echoes at origin), but the same gate silently blocked the SoC update too — so ``soc_arrived`` stayed on the echo. The trip row used ``_soc_min_in`` to bypass the echo on the fly; the stored field didn't.

Three fixes:

1. **New ``recompute_pe_soc(evt)`` helper** that derives ``soc_arrived`` / ``soc_departed`` from ``VehicleSync`` using the same logic the trip row already uses (``_soc_min_in`` over the first 30 min after arrival; ``_soc_before`` for departure). Called at every PE close (odo-advance, odo-jump split, distance-threshold move) so newly-closed PEs have correct values immediately.

2. **Arrival-echo correction at sync time.** Within the first 30 min of a PE's lifetime, any sync whose odometer matches the PE's (proof the car is parked there, not mid-drive) may pull ``soc_arrived`` DOWN regardless of ``gps_ts`` freshness. Catches the "second partial-fresh sync with real post-drive SoC" without weakening the GPS/location freshness gate.

3. **New repair endpoint** ``POST /api/trips/repair_soc``. One-shot maintenance that walks every PE and realigns stored SoC with ``VehicleSync``-derived values. Safe to run repeatedly; only writes on actual differences.

## v2.28.53 (2026-04-24)

### Hyundai Fahrtenbuch — stamp the newly opened PE, not the closing one

Observed on the Hyundai install: a short Home → nearby → favorite → other → Work chain rendered with every destination label shifted one PE upstream — nearby became favorite, favorite became other, other became Unknown, and all downstream arrivals were equally off by one. Hyundai had delivered one extra SDK trip (the 4-minute Home → nearby hop) but the GPS-side state machine was assigning each PE the *next* PE's coord.

Root cause: ``_stamp_closed_pe`` was built around Hyundai's 1-step-behind cache pattern — at odo-advance, write the freshly-arrived GPS onto the *closing* PE as its retroactive identity. That's correct when the fresh coord is an origin echo (cloud still returning the previous location for a few minutes after a move). When the cloud actually delivers the new destination coord promptly — which Hyundai does more often than we assumed — the same logic silently mis-assigns every label down the chain.

**Fix**: stamp the newly-opened PE with the fresh-GPS, not the just-closed one. The echo check stays, but its role flips: if the fresh coord matches the closing PE's coord (when labelled) or its most recent labelled predecessor (when Unknown), the stamp is skipped and the new PE opens Unknown — destination will be stamped later via the upgrade path once Hyundai catches up. No-match cases skip the upgrade-path wait and open a labelled PE directly.

Trade-off: the "close PE retroactively identifies its own location" pathway is gone, so when Hyundai stays stuck in echo mode for an entire short hop (origin coord both at arrival AND at the next departure), the PE stays Unknown instead of being guessed from the following odo-advance. Accepted because the previous behaviour silently shifted whole evenings of driving to the wrong destinations.

Existing wrongly-labelled PEs on the affected install were corrected in place via direct SQL — no replay, so manual edits on older PEs are preserved.

## v2.28.52 (2026-04-24)

### Report — donut chart labels in-place, trip-edit buttons wrap on narrow screens

**Report page**: the AC/DC/PV charge-type doughnut now writes each segment's label (AC/DC/PV) directly onto the arc with a contrasting outline, and the kWh total appears underneath the label when the arc is large enough (≥42 px arc length and ≥34 px thickness). Narrow segments show just the label; very thin segments fall back to the legend alone. Custom Chart.js plugin — no extra dependency.

**Trip-edit modal**: the new above-map pick buttons were getting clipped on narrow phone widths (≤340 px) because they stayed side-by-side. Switched to `flex-wrap` with a `160 px` minimum basis so they stack vertically on small viewports instead of being cut off, and added `white-space: normal` so long translations wrap inside the button rather than overflowing.

## v2.28.51 (2026-04-24)

### Fahrtenbuch edit modal — mobile-friendly layout

Three fixes for the trip-edit modal on small screens:

**1. Save button is now sticky** at the bottom of the modal, with an iOS safe-area inset so the button stays clickable even when the browser's own bottom chrome (address bar, gesture hint) overlays the page. Previously it was at the very end of a long-scrolling body and disappeared under the browser bar on short displays.

**2. Pick-on-map buttons are now prominent and full-label** instead of a tiny bullseye icon hidden in the card header. Each card's header shows a proper "Auf Karte wählen" button with sufficient tap-target height (≥38px). The card-header button stays as a secondary option.

**3. A dedicated pick-side button pair now sits directly above the map itself**, so when the user scrolls down to the map they can tap "Startpunkt auf Karte wählen" or "Zielpunkt auf Karte wählen" without scrolling all the way back up to the card header. Both button pairs (card headers + above-map) are visually synchronized — clicking either arms the map for that side and highlights the active state on both.

New translation keys in all six language files: ``trips.edit_pick_from_here``, ``trips.edit_pick_to_here``.

## v2.28.50 (2026-04-24)

### Intermediate save + start retry on vehicle communication failure

Two input-page robustness fixes observed in the field:

**1. Save no longer cancels an active charge session.** Previously, clicking Speichern while a charge was running cleared the session timer and the next page load started fresh — so mid-charge annotations (operator, location, price) required choosing between "save now and lose the timer" or "remember to come back and save later". Now a save performed during an active session is an *intermediate save*: the charge row is written (or updated, if saved once before in the same session), the session timer keeps running, the redirected page pre-fills every field from the saved row, and the Speichern button relabels to "Zwischenspeichern" with a "Ladung läuft" badge in the card header. The session only ends when the user clicks Stop. Backend tracks this via an optional ``charge_id`` form field — subsequent saves within the same session update the same row instead of creating duplicates.

**2. Start button now retries when the car is temporarily unreachable.** Both Kia and Hyundai cloud APIs regularly return transient errors immediately after the car has reported new state (the cloud is busy ingesting the update and locks the status endpoint for a few seconds to a few minutes). Clicking Laden during that window used to hard-fail with an alert. Now the click timestamp is stored as the charge start time up-front and a retry loop polls ``/api/vehicle/status?force=1`` every 30 s for up to 20 minutes. The button shows "Warte auf Fahrzeug… (Nm)". On eventual success the form fields are filled as normal and an alert confirms "Kommunikation wiederhergestellt — Ladung rückwirkend ab HH:MM gestartet" so the user knows the timer is anchored at the click moment, not the successful-fetch moment. After 20 min the loop gives up with a retry-manually message.

New translation keys in all six language files: ``input.save_intermediate``, ``input.active_session``, ``input.waiting_for_car``, ``input.started_retroactively``, ``input.retry_failed``, ``flash.charge_intermediate_saved``.

## v2.28.49 (2026-04-22)

### Hyundai Fahrtenbuch — teleport guards on the PE-upgrade path

Observed on 22.04: the morning 9 km commute rendered as ``Home → Home`` — a physically impossible teleport. Root cause: when the new PE opened Unknown at the odo-advance, a subsequent fresh-GPS sync echoed the origin coord (Home), and ``_upgrade_unknown`` naively stamped it without checking whether the car could plausibly have gotten there.

Two new guards on the upgrade path — both apply only when the open PE is Unknown:

1. **Teleport guard** — if the fresh-GPS coord matches the most recent labelled PE within ``SAME_PLACE_M`` AND the odometer advanced between them, the car cannot have returned to the spot it just left. Coord is a cache echo; reject the upgrade, stay Unknown.

2. **Same-odometer flip guard** — if an EARLIER fresh-GPS sync in this Unknown PE's own lifetime reported a different coord at the same odometer reading, two disagreeing fresh fixes without any movement mean at least one is an echo. Refuse to pick either one; stay Unknown.

Also tightened the 1-step-behind ``_stamp_closed_pe`` rule at the odo-advance: dropped the ``drive_km < 2`` discriminator that let longer same-coord stamps through as "legitimate round trips". The car can't teleport regardless of drive length — Unknown is better than a wrong guess.

Consequence: when Hyundai Bluelink fails to ever deliver a fresh-GPS for a drive's true destination, the destination renders as Unknown instead of whatever coord the cloud happens to echo. Two consecutive Unknowns for a day's commute are accepted as the cost of honesty.

## v2.28.48 (2026-04-22)

### Hyundai 1-step-behind: drive-distance discriminator instead of in-lifetime fresh check

v2.28.47's in-lifetime fresh-GPS check had a subtle bug: the sync that TRIGGERS the odo-advance of the following PE falls inside the newly-opened PE's window after SDK reconcile snaps ``arrived_at`` backwards (trip end) — so the opening sync's own fresh-GPS counted as in-lifetime confirmation, and the repeat-echo guard never actually fired. The result: PE#20 still got stamped as B on the Hyundai install.

Replaced the in-lifetime check with a much simpler discriminator: the odometer distance of the drive that triggered this odo-advance. A same-coord stamp candidate is skipped only when the preceding drive was shorter than 2 km (Hyundai's cache occasionally returns the previous coord a second time on in-area hops of a few hundred meters to a kilometre; legitimate same-coord round trips — overnight parking at Home with a real out-and-back during the day — are always longer). Picked from the Hyundai install's observed data: trip#137 at 1 km was the artefact, trip#138 at 9 km was the real round trip, so 2 km splits them cleanly.

Also removed the now-unused ``_has_in_lifetime_fresh_at`` helper.

## v2.28.47 (2026-04-22)

### Hyundai 1-step-behind: repeat-echo guard on retroactive stamping

v2.28.46's stamp rule always wrote the odo-advance sync's fresh-GPS coord onto the just-closed Unknown PE. That worked when Hyundai Bluelink served a different coord than last time, but when Hyundai returned the SAME coord twice in a row — a second-level echo where the cache still holds the previous location after the car has moved to yet another spot — the rule stamped PE#20 as B when it was actually Einkaufen, producing a nonsense ``B → B`` trip.

The stamp call now checks the previous labelled PE's coord. If the incoming fresh-GPS matches within ``SAME_PLACE_M`` and no in-lifetime fresh-GPS during THIS PE's life confirmed that coord, the stamp is skipped and the PE stays Unknown. Legit same-coord PEs (e.g. morning stay at Home after overnight stay at Home) are preserved because the in-lifetime fresh-GPS check confirms the car genuinely was at that spot, not just Hyundai re-serving the old cache.

Two new helpers in ``trips_service``: ``_previous_labelled_pe`` (finds the most recent non-Unknown PE before a given PE) and ``_has_in_lifetime_fresh_at`` (checks whether any ``VehicleSync`` row inside the PE's lifetime had a fresh-GPS fix at the candidate coord).

## v2.28.46 (2026-04-22)

### Hyundai 1-step-behind rule: stamp closed PE retroactively at odo-advance

Each Hyundai Bluelink sync's fresh-GPS represents the car's LAST KNOWN location — i.e. where the car was DURING the now-ending PE, not where it arrived after the current drive. Every previous PE-labelling strategy we tried was one step off: opening the new PE with the fresh-GPS coord labelled the drive's destination as the drive's origin. User's Fahrtenbuch read like ``Home → Work → B → B → Unknown → Home`` instead of the actually-driven ``Home → Unknown → B → Einkaufen → Home``.

The odo-advance block now treats the arriving fresh-GPS as the *retroactive* identity of the just-closing Unknown PE: ``_stamp_closed_pe`` writes the fresh coord/label/favorite onto the closed PE. The new PE always opens as Unknown — its real destination will be stamped at the NEXT odo-advance (when the next sync's fresh-GPS becomes THIS PE's retroactive identity) or in-place via ``_upgrade_unknown`` if the car sits parked with subsequent fresh-GPS syncs. Applies only to Hyundai.

The v2.28.44 echo-distance heuristic (< 80 m → Unknown) is subsumed by this: under the new rule the new PE is always Unknown regardless of coord match, so the echo check is redundant and removed.

## v2.28.45 (2026-04-22)

### Hyundai silence degradation: skip when odometer is stable

v2.28.43's silence degradation masked the origin label of a trip when the origin PE had no fresh-GPS contact for > 60 min before departure. This over-triggered when the car sat parked at a labelled spot for hours — odometer was demonstrably constant during the PE lifetime (car didn't move) but the label still got replaced with Unknown at render time. Today's example on the Hyundai install: 17:41 Home → Work rendered as "unknown → Work" because PE#22 (Home) had its last fresh GPS fix at 08:30 while the actual departure was at 17:41, 9 h of silence — but ``odometer_arrived == odometer_departed == 50792`` proved the car never moved.

The silence degradation now checks odometer stability first: if ``odometer_arrived == odometer_departed`` on the origin PE, the car provably didn't leave, so the label stays. Otherwise (e.g. the car moved but we never got a fresh coord for the new spot), the Unknown mask still applies.

## v2.28.44 (2026-04-22)

### Hyundai: detect departure-echo fresh GPS at odo-advance

Hyundai Bluelink has a subtle pattern observed across every install's history: when the car leaves a spot, the server keeps echoing the just-departed coord with a fabricated-fresh ``gps_ts`` for a while. The odometer already reflects the completed drive, so our state machine saw ``odo-advance + fresh-GPS at spot-X`` and opened a new PE at spot-X — but the car had actually LEFT spot-X and was somewhere else. The "arrival" we were reading was in reality the past departure from that spot.

The odo-advance branch now compares the purportedly-fresh GPS coord against the just-closed PE's coord. If the distance is within ``SAME_PLACE_M`` (80 m), the fresh fix is treated as a departure echo and the successor PE opens as Unknown instead. The existing ``_upgrade_unknown`` path then handles the real arrival: when a later fresh-GPS sync lands with a *different* coord (the actual destination), it stamps coords + label in place on the Unknown PE. Kia is unaffected (Hyundai-only brand gate).

In Fahrtenbuch: a 17:41 Home → Home (9 km) rendering on the Hyundai install today — the classic same-spot-echo artefact after a Home → Work drive whose arrival GPS hadn't caught up yet — now resolves to Home → Work as soon as sync #72 delivers the real Work coord. Overnight same-spot echoes (``B → B`` 1 km, the shopping-round-trip artefact from yesterday) similarly resolve to ``B → Unknown``, honestly reflecting that we don't actually know the shopping destination.

## v2.28.43 (2026-04-22)

### Hyundai Fahrtenbuch: trip origin degrades to Unknown after long GPS silence

When a Hyundai PE was open for hours without a fresh-GPS confirmation — the ``last_seen_at`` stayed frozen at the last legitimate fix while every subsequent Bluelink read echoed the cached coord with a stale ``gps_ts`` — the trip origin still rendered with the stored label (e.g. "B → Home" after a 12 h overnight parking spell). The label reflected what the car was at *last confirmed GPS contact*, not necessarily where it was at drive start. Per the user's rule "without a fresh GPS lock, render origin as Unknown".

``get_trips`` now measures the silence window ``departed_at − last_seen_at`` and, for ``brand == 'hyundai'`` only, masks the origin's label / name / coords to Unknown when the silence exceeds 60 min. Timestamps and the km/SoC/regen figures are unchanged — only the rendered origin label degrades. Kia is not affected: UVO updates its GPS on every cached read, so ``last_seen_at`` stays current and the silence window is always small.

## v2.28.42 (2026-04-22)

### Fix: VAG ``is_charging`` was permanently stuck at True (substring bug)

``connector_vag.py`` decided whether the car was charging with ``'CHARGING' in str(ch.state.value).upper()``. The carconnectivity ``ch.state.value`` is an ``EnumAttribute``-wrapped enum member, not a plain string; ``str(ChargingState.OFF)`` renders as ``'ChargingState.OFF'``, and ``'CHARGING'`` is a substring of ``'CHARGINGSTATE'``. Every Skoda/VW/SEAT/Cupra/Audi sync whose ``charging`` object existed at all was stored with ``is_charging = 1`` regardless of actual state — the dashboard on the Skoda install showed "lädt" while the car sat parked with ``charging.state = 'off'`` and ``charging.power = 0.0 kW``.

The check now reads the enum's underlying string via ``state.value.value`` and compares exactly to ``'charging'``. When the state field is missing or unknown the code falls back to ``charge_power > 0.1`` — power flowing is ground truth. Applied to every existing VAG sync on deploy so the dashboard reflects reality without waiting for the next poll.

## v2.28.41 (2026-04-22)

### History: per-page selector (50/100/200/All)

The ``/history`` filter row gained a per-page dropdown with fixed choices 50, 100, 200 and All. Changing it auto-submits the form so the new page size takes effect immediately. ``all`` is handled server-side by sizing the paginator to ``max(total, 1)``, so the standard ``has_prev``/``has_next``/``iter_pages`` machinery keeps working without a special code path. The selection flows through the same ``history_url`` macro as the other filters, so it rides along with every pagination link and stays in effect while the user moves between pages.

## v2.28.40 (2026-04-22)

### History: filter-preserving pagination + multi-select bulk type change

Pagination links on ``/history`` now carry the current filter through a single ``history_url`` Jinja macro that URL-encodes values and skips empty ones, instead of the old inline ``?page=N&type={{charge_type}}&year={{year}}`` concat (which on some edge cases left filter params in a shape the dropdown re-render logic didn't recognise). One source of truth for pagination URLs means every link — prev, next, numbered pages — stays on the same filter.

Every row now has a checkbox plus a header "select all", and a bulk-action bar appears above the table once at least one row is selected: pick a target charge type (AC / DC / PV) and hit Apply to change every selected row in one call. Typical case: reclassify a batch of miscategorized AC rows to PV.

New endpoint ``POST /api/charges/bulk_type`` accepts ``{ids: [...], charge_type: "PV"}``. CO2 adjusts at the PV boundary: switching to PV overwrites ``co2_g_per_kwh`` with the configured PV intensity from the Anlagen-Settings (``_get_pv_co2``); switching away from PV clears ``co2_g_per_kwh`` so the ENTSO-E backfill loop refills it with the correct grid value for the charge's date/hour. AC↔DC transitions leave CO2 unchanged (both already use grid intensity). The backfill starts automatically when any row was cleared.

## v2.28.39 (2026-04-22)

### Dashboard: hide tiles the brand connector doesn't populate

Skoda (and the rest of the VAG connector family — VW/SEAT/Cupra/Audi) only exposes SoC, odometer, charging state, charge power and estimated range. Every other dashboard tile — 12 V battery, climate, AC/DC charge limits, charge-ETA, SoH, regenerated kWh, doors, tires, 30-day consumption, portable charger, location — was previously rendered with a permanent ``—`` placeholder for these brands because the template had no brand-awareness.

The dashboard's vehicle-live-status card now consults ``services.vehicle.feature_matrix.get_features(brand)`` and wraps each optional tile in ``{% if vehicle_features.get('key') != 'no' %}``, so tiles for fields the connector doesn't populate are not rendered at all. The three fixed ``.row``s became a single wrapping row — hidden tiles no longer leave empty row remnants. Mandatory tiles (SoC, range, odometer, status, registration date) are always shown. The feature matrix gained three new keys (``charge_limits``, ``charge_eta``, ``portable_charge``) so the Bluelink/UVO-specific tiles can be gated precisely; ``get_features`` now merges with a defaults dict so brands whose entry predates a new key report the new feature as unsupported by default. JS renderer uses safe ``setText`` / ``setHtml`` wrappers that no-op when the tile was gated out, so the same render code works for every brand.

## v2.28.38 (2026-04-22)

### iOS Safari CSV picker: overlay the input on the button, drop ``d-none``

v2.28.37 moved the file input inside a ``<label>`` button and hid the input with Bootstrap's ``d-none`` (``display: none !important``). iOS Safari has a long-standing quirk: a ``<input type="file">`` that is ``display: none`` doesn't open the native picker even when its associated label is tapped — the tap highlights the button (field turns gray) and then nothing happens. The reliable fix is to keep the input in the layout but transparent. The input now sits inside the label as a ``position-absolute``, ``opacity:0`` overlay filling the whole button, so the tap lands directly on the file input itself.

## v2.28.37 (2026-04-22)

### CSV import on mobile + hide export buttons on empty DB

Two fixes to the Settings → Database card and related export entry points.

**Mobile CSV picker didn't open.** The ``<input type="file" class="form-control form-control-sm">`` inside a form didn't reliably launch the native file picker on iOS Safari (the small-sized Bootstrap control renders the tap target inconsistently) and ``accept=".csv"`` alone is too restrictive — iOS filters by MIME type and grays out the Files picker when only an extension is specified. The input is now visually wrapped in a ``<label class="btn btn-outline-secondary">`` button, with the actual ``<input type="file">`` hidden via ``d-none``. The whole button becomes the tap target, which iOS handles consistently. The ``accept`` attribute was broadened to ``.csv,text/csv,text/plain,application/csv,application/vnd.ms-excel``. A tiny JS listener reflects the chosen filename in the label.

**Export on empty DB.** Both the Settings "CSV Export" button and History's "CSV Export" link returned a valid but near-empty CSV (just the header row); the Report's "PDF Export" redirected to ``/report`` with a flash error when there was nothing to export. On a freshly-installed instance this looked like a broken button. The three export buttons are now gated server-side by the relevant data check — ``total_charges > 0`` for Settings, ``charges.total > 0`` for History, ``has_any_data`` for Report — so the entry point disappears while there is nothing to export.

Added ``set.db_import_choose_file`` translation key to all six language files (de/en/es/fr/it/nl).

## v2.28.36 (2026-04-21)

### Hyundai: odometer-advance + Unknown PE placeholder

Hyundai Bluelink's cloud keeps serving a cached origin-GPS fix with an hours-old ``gps_ts`` long after the car has driven somewhere. The odometer update lands first, GPS catches up later. The PE state machine's top-level stale-GPS gate was bailing on exactly this sync, and the same-place odo-jump split (v2.28.33) was never reached because its own ``gps_fresh`` precondition excluded that path. Result: the morning round trip's ``departed_at`` on the origin PE was never set from the sync stream — Fahrtenbuch relied on the nightly SDK reconcile and nothing during the day.

The state machine now promotes odometer-advance to a top-level check that runs before the stale-GPS gate. When an open PE's ``last_odo + 1 km`` is met, the PE closes at its ``last_seen_at`` and a successor PE opens: at the sync's real coords if the sync has fresh GPS, otherwise as an "Unknown" placeholder PE (sentinel lat/lon ``0.0``, label ``'unknown'``). Should a fresh GPS fix arrive while the Unknown PE is still open, the coords and label are stamped onto the existing PE in-place (``_upgrade_unknown``) — no new PE is created, ``arrived_at`` stays at the odo-advance moment. Same-odo syncs on an Unknown PE still extend ``last_seen_at`` / ``soc_departed`` so the next drive's departure time reflects the actual leave moment, not when the PE opened. Gated to ``brand == 'hyundai'`` — Kia pushes fresh GPS with every update and never hits this data shape.

Why not just anchor the successor PE at the stale-GPS cache-echo coords? Because the echo often still points at the origin while the car is actually somewhere else, producing phantom ``Home → Home`` round trips when the real trip was ``Home → Unknown → Work``. The Unknown label is an honest "we don't know yet" that SDK reconcile can time-snap without lying about location.

``_is_fresh_gps`` is strict: a missing ``location_last_updated_at`` is treated as not-fresh. Secondary Hyundai cache-echo syncs (the same cached coord re-served a minute after a stale-gps-ts primary) come back with no ts at all, so trusting them would re-introduce the echo-upgrade bug.

UI: the ``/trips`` map marker feed and ``/api/trips/export.gpx`` now drop ``label == 'unknown'`` entries (no ``0, 0`` pin in the Atlantic). Nominatim reverse geocode queue also skips them. Fahrtenbuch text row already rendered ``trips.unknown_location`` via the existing template branch; the translation key was present in de/en and has been added to es/fr/it/nl.

## v2.28.34 (2026-04-21)

### Endpoint inference walks the full PE timeline, not the since-filtered slice

`get_trips(since=…)` filters its `events` list to PEs that arrived within the since window. The v2.28.30 endpoint inference walked that same filtered list, which meant a PE that opened BEFORE the window but still covered an SDK trip's timestamp was invisible — rendering the trip as `unknown → other` instead of the correct `home → other`. The inference now loads the full PE timeline from the DB when `since` is set, using the filtered `events` otherwise.

## v2.28.33 (2026-04-21)

### Three tightenings of the PE state machine around `last_seen_at`

**(A) Regen lookup no longer reads `last_seen_at`.** The departure-side regen lookup in `get_trips` used `prev.departed_at or prev.last_seen_at`. The surrounding pair-iteration loop already skips pairs where `prev.departed_at is None`, so the fallback branch was never actually reached — dead code. Removed to make it explicit that Fahrtenbuch arithmetic never touches `last_seen_at`.

**(B) State-machine close path uses `sync.timestamp`, not `last_seen_at`.** Previously a detected move closed the current PE with `departed_at = last_seen_at or sync.timestamp`. Under the Hyundai cache-echo pattern (same-place updates from a sync whose GPS timestamp had been advanced past the real leave-moment), `last_seen_at` could poison the departure time. Kia/Hyundai trip reconcile immediately snaps this to `sdk.start_time` anyway; for brands without tripinfo, the first-at-new-location sync timestamp is a safer single-source anchor (slightly overestimates drive time rather than silently using possibly-corrupted data).

**(C) Odometer-jump PE split.** When a fresh-GPS sync lands on the same spot as the open PE but `odometer_km` has advanced ≥ 1 km since the last at-spot reading, the car took an invisible round trip (left and returned before any move could be observed — e.g. the Hyundai install 19.04. PE#10 where `odometer_arrived=50648` / `odometer_departed=50663` collapsed a 15-km round trip into a single "Home" entry). The state machine now closes the current PE at its prior `last_seen_at` / `arrived_at` and opens a fresh one at the same coord. The gap between the two PEs becomes a visible slot that the SDK trip reconciler can bind a matching trip to, and the Fahrtenbuch endpoint inference (v2.28.30) surfaces it as a `Home → Home` loop with correct km. Queues a post-move reconcile immediately.

## v2.28.32 (2026-04-21)

### Retroactive GPS backfill from delayed-fix syncs

Hyundai Bluelink (and occasionally Kia UVO) ships cached GPS fixes whose `location_last_updated_at` is minutes or hours BEFORE the sync's own timestamp — the cloud's last good position, replayed on the next poll after a sleep window. Earlier syncs during that sleep window often have `location_lat = NULL` because the cloud didn't have fresh GPS at the time.

`_save_vehicle_sync` now retroactively stamps the incoming fix onto any earlier VehicleSync row within ± 5 min of the fix's `location_last_updated_at` whose own `location_lat` is NULL. Tight window prevents attributing a stationary fix to in-flight drive moments. Fahrtenbuch's endpoint-inference (v2.28.30) then surfaces the filled-in position automatically.

## v2.28.31 (2026-04-21)

### Remove /trips page auto-force-refresh (stop draining 12 V on every visit)

The `/trips` route used to kick off a background `get_status(force=True)` whenever the last GPS sync was > 2 h old. With the user opening Fahrtenbuch repeatedly from the phone during the day, each visit that passed the 5-min debounce turned into a car wakeup and a 12 V aux battery hit — five wakeups on the Kia install today alone (log source `trips-auto`). Fahrtenbuch is a history view; fresh GPS isn't needed to render it.

The background sync loop (smart mode) already wakes the car at most once per `smart_force_max_hours` window (default 6 h) and on explicit state transitions (motion detected). The manual "Jetzt synchronisieren" button is unchanged for on-demand pulls.

## v2.28.30 (2026-04-21)

### SDK-only trips infer endpoints from surrounding PE context

When an SDK trip has no matching PE pair (typical Hyundai Bluelink morning: GPS unavailable across the commute), the Fahrtenbuch used to render both endpoints as `unknown → unknown`. We now walk the PE timeline around `sdk.start_time` / `sdk.end_time`:

- The PE whose `[arrived_at, departed_at or now]` window contains the trip start → origin.
- The PE whose window contains the trip end, or the first PE opened after it → destination.

If both resolve to the same PE (round trip that left and returned before any new PE was opened), origin = destination = that PE's label — e.g. `Home → Home` instead of `unknown → unknown`. Later arriving GPS data (car reaches a new location, opening a new PE) automatically surfaces as the destination of earlier unattached SDK trips without any migration or re-reconcile. Falls back to the old `unknown` rendering only when no PE covers the trip's time window at all.

Trip row gains an `inferred_endpoints` flag the UI can use to distinguish PE-anchored rows from inferred ones.

## v2.28.29 (2026-04-21)

### Charging gate now also covers CLI / SSH deploys

v2.28.28 gated the HTTP endpoint `/api/update/install` against mid-charge rollout. Dev-side SSH/CLI calls that invoke `apply_update()` directly (bypassing the endpoint) still went through. `apply_update(zip_url, new_version, force=False)` now performs the same check itself by reading the latest `vehicle_sync.is_charging` row from SQLite directly — no Flask app context required. Caller passes `force=True` to bypass (emergency path). The HTTP endpoint keeps its own gate + UI override and passes `force=True` down because it's already authorised by that point.

### `/live-logs` highlights direct-to-vehicle fetches

Kia UVO / Hyundai Bluelink force-refresh (`force_refresh_vehicle_state`) **wakes the telematics unit** and drains the 12 V aux battery. Cached polls don't touch the car. The connector now emits a WARNING-level log line every time a force refresh runs — the `/live-logs` page styles WARNING prominently so it's immediately obvious which syncs cost battery energy.

## v2.28.28 (2026-04-21)

### Update install refuses while the vehicle is charging

Applying an update restarts the Flask app (and the background sync loop) for a few seconds. If that happens mid-charge, the automatic charge-end detection can miss the transition. `/api/update/install` now checks the latest `VehicleSync.is_charging` and responds `409 vehicle_charging` when active. The settings-page updater button surfaces the message and exposes a "Trotzdem installieren" button that re-submits with `?force=1` to bypass the gate.

## v2.28.27 (2026-04-21)

### PE same-place updates: trust only freshly-timestamped GPS

Observed on the Kia install (Kia): the first sync after the overnight smart-window re-opens sometimes carries `gps_ts=None` with the **origin's GPS** (home coords) while the car has already started the morning commute. Because the coords match the open Home PE, the same-place path happily overwrote `soc_departed` with the mid-drive SoC reading (50 % → 45 %, where 50 % was the true pre-drive value and 45 % the in-progress drive value). The Fahrtenbuch then showed the trip as "left Home at 45 %", which is just the Work-arrival SoC bleeding backward.

The odometer is unchanged across these echo syncs (origin's cached odo), so they can't be distinguished by coord alone — but the missing `gps_ts` is the tell. v2.28.27 gates the same-place update on `location_last_updated_at` being present AND within the 30-min staleness window. If not: the function returns the open PE unchanged, skipping the `soc_departed` / `odometer_departed` / `last_seen_at` writes. Missing-ts syncs are still written to the VehicleSync table (so regen / SoC lookups can find them), just not allowed to rewrite PE state.

## v2.28.26 (2026-04-21)

### PE state machine: reject GPS moves when odometer hasn't advanced (Hyundai cache-echo fix)

Observed on the Hyundai install (Hyundai Bluelink): cloud occasionally serves a stale GPS reading with a deceptively fresh timestamp (4 min old, below the 30-min staleness gate) that points at an earlier location (e.g. the morning's Work coord after the car has long since been Home). The PE state machine would interpret this as a real move — closing the current Home PE and opening a phantom Work PE — even though the car never physically moved. Once reconcile ran, the phantom PE paired with the next morning's genuine Home sync to render as a bizarre multi-hour `work → home` "trip".

Ground truth is the odometer. Every legitimate move must advance it. `update_parking_from_sync` now requires `sync.odometer_km` to differ from the open PE's last-known odometer (`odometer_departed or odometer_arrived`) by ≥ 1 km before accepting the GPS-based move; otherwise it ignores the sync and keeps the current PE intact. No impact on Kia — its cache echoes haven't shown this pattern; the guard is just a belt-and-suspenders check.

## v2.28.25 (2026-04-21)

### Widen reconcile arrival-tolerance from 20 min to 4 h (fixes Hyundai 14-hour phantom trips)

When Hyundai Bluelink stops returning GPS for a sleeping car, our PE state machine correctly ignores those syncs — but the car then gets detected at B only on the next GPS-bearing poll, which can be many hours after the physical arrival. Result: a PE pair whose `arrived_at` was 2 h+ later than the SDK-reported trip end. The old 20-min reconcile tolerance couldn't match that, so the trip double-rendered as:

- A polled PE pair with grossly wrong timestamps (e.g. `17:03 yesterday → 10:39 today`, 14 h for 9 km).
- A duplicate SDK-only row with correct times but no location.

Tolerance is now 240 min. The physical conflict check (`sdk.start_time ∈ (prev.arrived_at, curr.arrived_at]`) plus the km-matching guard keep cross-pairing from happening; the greedy allocator scores by closest time-delta so the right SDK trip still wins when multiple fall in the window.

## v2.28.24 (2026-04-21)

### Skoda (and all VAG brands): fix `'Drives' object is not subscriptable`

`carconnectivity >= 0.11` changed `vehicle.drives` from a subscriptable list to a `Drives` container object whose payload lives in `.drives: Dict[str, GenericDrive]`. Our connector still did `vehicle.drives[0]`, which raised `'Drives' object is not subscriptable` and turned every Skoda/VW/Seat/Cupra/Audi status call into a settings-page error banner.

`connector_vag.get_status()` now pulls `vehicle.drives.drives`, prefers the drive whose `type.value` ends in `ELECTRIC` (matters for hybrids), and falls back to the first drive otherwise.

### Silence CarConnectivity MQTT push-channel noise

The Skoda/VW/Seat/Cupra/Audi MQTT connectors log `Could not connect (Not authorized)` at ERROR level every ~2 s when the MQTT broker rejects the push token. We poll via HTTPS and don't rely on MQTT push, so the failure doesn't affect data — but the spam flooded the `/live-logs` page. All four brand-MQTT loggers are now pinned to CRITICAL in `app.py`.

## v2.28.23 (2026-04-21)

### Two Fahrtenbuch-correctness fixes (Kia + Hyundai)

**1) Regen correctly anchors on SDK-reconciled departure.**
The v2.28.22 fix handled the arrival side but regen still read zero whenever the first post-drive sync hit `prev.last_seen_at` with fresh cumulative counters and stale GPS — both brands ship those transitional syncs where position says "still at home" but odo/regen already reflect the finished drive. Departure lookup now prefers `prev.departed_at` (which the reconciler snaps to the real SDK drive-start) and always uses `strict=True`, so the regen reading is always a sync strictly BEFORE the drive — never the ambiguous transitional one.

**2) Trip reconcile no longer waits for 03:00.**
New `request_post_move_reconcile()` flag in sync_service. The PE state machine sets it the moment a new parking event is opened (car arrived somewhere new). The sync loop picks the flag up within ~10 s, runs a one-shot `backfill(days=1)` (which internally reconciles the day), and clears it. Before this patch the just-ended trip would show its pre-reconcile state — often a 19-second "trip" at 07:05:19 → 07:05:38 if the force-refresh burst pulled departure and arrival in the same window — until the 03:00 nightly task realigned it. Now departed_at/arrived_at snap to the SDK timestamps minutes after the drive, not hours.

## v2.28.22 (2026-04-21)

### Fix: regen values collapsed to 0 after v2.28.20 arrived_at snap

v2.28.20 moved `curr.arrived_at` EARLIER (to the SDK-derived physical arrival moment, typically 3–7 min before the first at-destination sync). `trips_service._cum_regen_at(lookup, arrived_at)` still used `bisect_right - 1`, which now landed on the last PRE-drive sync — the car was still at origin, so `cum_regen` at that point equaled `cum_regen` at departure, and the diff was zero. Every reconciled trip's regen dropped to `0.00 kWh` overnight.

Fix: new helper `_cum_regen_at_or_after(lookup, ts)` picks the first sync at-or-after `arrived_at` (i.e. the first at-destination regen reading). Departure side unchanged — `prev.last_seen_at` is still a real poll timestamp, not touched by reconcile. Affects Kia UVO and Hyundai Bluelink trips (anywhere reconcile runs).

## v2.28.21 (2026-04-20)

### Log daily reconcile: include arr_applied counter

v2.28.20 added arrival-timestamp correction but the daily-loop log line still only reported the `departed_at` counter. Now emits `dep=N arr=M conflicts=K` so the new counter is visible in journal logs.

## v2.28.20 (2026-04-20)

### Reconcile arrival timestamps from SDK trip data (Kia + Hyundai)

Until now, `ParkingEvent.arrived_at` was the timestamp of the first at-destination poll — up to ~10 minutes after the car actually stopped (sync cadence in smart mode). Only `departed_at` was being snapped to the SDK start-time; the PE arrival kept the poll-lag error, so Fahrtenbuch drive durations looked a few minutes too long.

SDK `day_trip_info` has minute-accurate `start_time + drive_minutes + idle_minutes` per trip, which gives the real end-of-drive timestamp. `services/trip_reconcile.py` now additionally sets:

```
curr.arrived_at = sdk.start_time + drive + idle
```

Guarded by `new_arr < old_arr`: first-parked-sync is by definition at-or-after the physical arrival, so we only ever shift EARLIER — never later (that would be spurious clock noise). Same logic and tolerance window (`±20 min`) as the existing `departed_at` correction; runs for both Kia UVO and Hyundai Bluelink since both brands ship the endpoint.

Summary dict gains `arr_applied` / `total_arr_applied`; log line now reports both counters (`N departed_at + M arrived_at corrected`).

## v2.28.19 (2026-04-20)

### Fahrtenbuch table: drop redundant edit-button column (iPhone 17 Air fits without scrollbar again)

User report with screenshot: on iPhone 17 Air (~400 px viewport) the Fahrtenbuch table overflowed the screen — the right-most edit-button column got cut off and `table-responsive` showed a horizontal scrollbar.

Fix: removed the edit-button column entirely. The button was redundant — Von/Nach cells already had `role="button"` plus an identical `openTripEditor(fid, tid)` binding, i.e. they triggered the exact same modal. 6 columns instead of 7 → table fits without horizontal scroll.

## v2.28.18 (2026-04-20)

### Background maintenance for long-form geocode cache entries

v2.28.17 introduced the short-address format, but the bulk post-deploy migration (44 PE on the Kia install, 16 on the Hyundai install) triggered a Nominatim 429 rate-limit block — three hosts in parallel bursts hammered past the 1 req/s policy. Individual hosts retrying afterwards inherited the same block for hours.

v2.28.18 shifts the migration into a background thread so it can never spike:

- New thread `geocode-maintenance` starts inside `create_app()` alongside the vehicle-sync thread.
- **Idle**: no legacy entries (`raw_json IS NULL`) in the cache → 10 min sleep, next probe.
- **Pending**: rebuild *one* row, 2 s sleep, next row. Fixed-slow — Nominatim can't be overloaded.
- **Nominatim error** (e.g. the initial 429 block): 60 s backoff, retry. Self-heals when the block lifts.
- After each successful rebuild, cascades the new short address onto every `ParkingEvent.address` whose rounded coords match — no manual `geocode_missing_events` pass needed.

The remaining ~10 legacy entries per host trickle through in 20–30 min without further user action. Future-proof: any transient Nominatim failure (timeout → `raw_json IS NULL` stays) gets retried on the next wake-up.

## v2.28.17 (2026-04-20)

### Short, readable addresses in Fahrtenbuch (POI / street / postcode / city)

Until now the geocoding cache stored Nominatim's verbose `display_name` (`"1, Street, Suburb, City, State, Postcode, Country"`). On /trips that column ate most of the width and the at-a-glance "where was that?" failed.

### Short format

`services/geocode_service._format_short()` parses Nominatim's structured `address` object and builds:

- **POI** (shop / amenity / leisure / tourism): `"Lidl, 12345 City"`, `"IKEA, 12345 City"`, `"Kirche St. Anna, 12345 City"`
- **Street**: `"Hauptstraße 42, 12345 City"`
- **Fallback**: `"12345 City"` when nothing more specific is known.

The full Nominatim response now persists in a new `geocode_cache.raw_json` column — the short format can be re-derived any time from the raw data without another API call (rate-limited to 1 req/s anyway).

### Favorites / home / work preserved

The short format only replaces `ParkingEvent.address`. The `label` field (`home` / `work` / `favorite` / `other`) and `favorite_name` are untouched — the UI still renders favorites with their user-assigned name; the address only falls back in for `label == 'other'`.

### Migration

`rebuild_legacy_entries()` re-fetches every cache row without `raw_json` once via Nominatim (rate-limited). Then `PE.address` gets cleared and `geocode_missing_events()` runs — that copies the now-short addresses out of the freshly filled cache into the PE rows, without another API call. One-shot after deploy across all three hosts.

## v2.28.16 (2026-04-20)

### Hide phantom trips from the driving log

v2.28.15 made phantom trips visually identifiable (0 km + no SDK stats). User's follow-up: "phantom fahrten gleich entfernen, die braucht keiner." Done.

`get_trips` now drops any PE pair that has **both** `km ∈ {0, None}` **and** no matching SDK trip. A real drive always either moves the odometer or produces a `/tripinfo` record (usually both) — anything satisfying neither is GPS-jitter noise: the car briefly appearing at a distant spot for a handful of seconds, then going back where it actually was. The underlying `ParkingEvent` rows stay in the database (useful for diagnostics and for any future reconcile heuristics that want to fix rather than hide); only the `/trips` rendering filters them out.

Also: `pe_covered_dates` now gets filled *after* the phantom filter, so days where the only PE pair was a phantom cleanly fall through to the SDK-only fallback path — rare, but keeps the driving log honest on "polling missed everything, only SDK trips exist" days.

Read-only — no DB migration, no replay.

## v2.28.15 (2026-04-20)

### SDK-stats dedup + reconcile conflict-check refactor

Two related bugs surfaced on the Hyundai install: a phantom Home→Work PE pair (GPS-jitter "trip" of 0 km right after a real Work→Home drive) was inheriting the *real* drive's SDK stats (drive_minutes / idle_minutes / avg_speed / max_speed all identical to the line above). Looked like a duplicate entry.

### Bug 1 — `_find_sdk_stats` had no dedup, 60-min tolerance

```text
PE1 Work→Home  depart 16:23  → SDK trip X (drive 29, idle 11, max 83)
PE2 Home→Work  depart 16:53  → SDK trip X (same!)
```

Both pairs' `departed_at` were within the old 60-min tolerance of the same SDK trip's start, and `_find_sdk_stats` took the closest for *each* pair independently. Two PE pairs, one SDK trip, stats duplicated on both.

**Fix**: tightened tolerance to ±20 min (consistent with `trip_reconcile`), and `_find_sdk_stats` now accepts an `exclude_ids` set. `get_trips` maintains a `used_sdk_ids` set as it iterates, so each SDK trip binds to at most one PE pair. After v2.28.12 reconcile, real pairs have `prev.departed_at == sdk.start_time` exactly — delta 0, so they always outscore any phantom competitor. Phantoms now render with no stats attached, making them easy to spot.

### Bug 2 — reconcile greedy-allocator burned SDK on conflicted matches

While investigating, found a latent issue in `trip_reconcile.reconcile_day`: the greedy allocator marked `(pair, sdk)` as "used" before checking adjacency conflicts. If the best-delta candidate conflicted (e.g. the phantom pair won the score sort because its `curr.arrived_at ≈ sdk.end_time` was tighter, but applying `new_dep = sdk.start_time` violated `new_dep >= prev.arrived_at`), the SDK got marked used but never applied — and the valid alternative pair couldn't claim it on its next iteration.

**Fix**: moved the conflict check *inside* the greedy allocator, before `used_sdk.add(si)`. Rejected candidates now leave the SDK / pair slots open for the next-best match.

### Rollout

- `services/trips_service.py` — tolerance tightened, `exclude_ids` plumbed through, `used_sdk_ids` in `get_trips`.
- `services/trip_reconcile.py` — conflict check relocated; apply loop simplified (no longer re-checks).
- Both changes read-only in data terms; rerun `reconcile_range(days=30)` on hosts so existing PE pairs that were previously blocked by the greedy-allocator bug get their `departed_at` corrected.

## v2.28.14 (2026-04-20)

### Fahrtenbuch trip-end SoC — ignore cache-echo on arrival

v2.28.13 fixed the start-SoC side. Debugging the remaining "0 % consumption" trips on the Kia install (Kia) surfaced a mirror-image bug at the *other* end. Example: PE#28→#29 on 2026-04-16, 30 km drive, start SoC 51 %. The first at-destination sync (15:39:22) reported SoC = **51 %** — identical to the pre-drive value. The next sync (15:48, 9 min later) reported SoC = **43 %**. That's the real trip end. 51 − 43 = 8 % consumption (≈ 2.7 %/10 km, plausible for an e-GMP 64 kWh battery).

### Cache-echo at arrival

Both Kia UVO and Hyundai Bluelink sometimes upload fresh GPS / odometer but lag on SoC: the first sync at the destination carries the SoC value the ECU held *before* the drive, the true post-drive SoC lands a few minutes later. Taking `curr.soc_arrived` at face value on those trips produces `start_soc == end_soc` → `soc_used = 0`.

### Fix

Trip-end SoC now reads `min(soc) in [curr.arrived_at, curr.arrived_at + 30 min]` via a new helper `_soc_min_in()`. If any sync in that window has a lower SoC than the arrival echo, it's the real value. Safe under destination charging: charging only raises SoC, so the minimum window stays below the eventual at-destination SoC — but *is* the real trip-end. Fallback to `curr.soc_arrived` if the window is empty (edge case only).

Combined with v2.28.13 (start-SoC from VehicleSync), the driving log now reports realistic consumption on both brands regardless of cache-echo quirks at either end of the trip. Read-only — no DB migration, no PE replay.

## v2.28.13 (2026-04-20)

### Fahrtenbuch SoC — read from VehicleSync, not from PE.soc_departed

Follow-up to v2.28.11/v2.28.12: one more blind spot became visible once the timestamps were correct. The `soc_used` column in the driving log was showing 0 % for trips that obviously consumed energy. Example: park at home Fri 34 %, PV-charge to 100 % over the weekend, drive out Sun with 100 %, arrive 85 %. Expected: 15 % used. Shown: 0 %.

Root cause: `PE.soc_departed` only advances when `update_parking_from_sync` decides the sync is an at-spot sync. Since v2.28.11 the staleness filter discards cached-echo Hyundai syncs before they reach that branch — and Kia behaves similarly because deep-sleep responses return `location = null`. Net effect on both brands: no at-spot sync advances `soc_departed`, so it stays frozen at `soc_arrived` for the entire parking spell. Meanwhile the SoC on those same filtered syncs is perfectly fresh (the ECU reports SoC correctly even when it doesn't re-broadcast GPS), and every one of those SoC readings lives in the `VehicleSync` table regardless of whether the PE hook used it.

### Fix

`get_trips` now uses `_soc_before(prev.departed_at)` as the *primary* source for trip start SoC, with `prev.soc_departed` and `prev.soc_arrived` as fallbacks only when no earlier sync exists at all. `_soc_before` reads directly from `VehicleSync` and picks up every SoC update, including ones from syncs that the PE hook correctly ignored on GPS grounds.

After v2.28.12, `prev.departed_at ≈ sdk.start_time` (the ECU's own record of when the drive began), so "last SoC strictly before departed_at" is a clean anchor: any charging session that ended before the drive gets reflected, any ongoing session up to the moment of departure gets reflected, and nothing from the drive itself leaks in.

### Effect

- Both brands (same read-path) — PV-charge scenarios now show correct consumption.
- Drives with no mid-park charging are unchanged (VehicleSync's last SoC before departure equals the arrival SoC in that case).
- Read-only fix — no DB migration, no PE replay; just redeploy and restart.

## v2.28.12 (2026-04-20)

### Correct `departed_at` on **both** Kia and Hyundai — "car sleeps at origin" fix

Even after v2.28.11 killed the GPS cache-echo artefacts, one structural problem remained on *both* brands: the PE `departed_at` column is set to `last_seen_at` — the last sync that confirmed the car was still at the origin. When the car sleeps at the origin through the entire smart-window (user parks at home 18.04 12:42, drives away 20.04 06:30), there are zero intermediate at-spot syncs, so `last_seen_at = arrived_at` and closing the PE records `departed_at = 18.04 12:42` — a full 42 h before the actual departure. Both brands exhibit this: Kia returns `location = null` during deep-sleep, Hyundai returns a stale cache echo (which v2.28.11 now filters out) — in *both* cases there are no real at-spot syncs to advance `last_seen_at`.

The live-polling side has no way to observe an actual drive-off moment: by the time the car pings fresh GPS, it has already been moving for a while. But the SDK's `/tripinfo` endpoint reports the exact minute the car's ECU started the trip. We already pull it nightly (v2.28.10). v2.28.12 rewires `trip_reconcile` to use it.

### What changed

**Anchor flipped: match by arrival, not departure.** Before v2.28.12 the reconcile matched an SDK trip to a PE pair by comparing `sdk.start_time` with `prev.departed_at` (±20 min). Since `prev.departed_at` can be days off, matches were getting lost exactly when they were most needed. Now the anchor is `sdk.start_time + drive + idle ≈ curr.arrived_at` (±20 min) — `arrived_at` is the reliable end of a PE pair (set by the first live at-destination sync, typically within ~10 min of actual arrival).

**Write semantics: correct `departed_at` only, never touch `arrived_at`.** The PE arrival came from a real sync; it's the best signal we have. v2.28.11 was overwriting *both* ends with SDK-derived values, which could subtly shift a correct arrival timestamp in either direction. v2.28.12 rewrites only `prev.departed_at = sdk.start_time`.

**Brand gate: Kia + Hyundai both qualify.** Previously guarded by `_is_hyundai()`. Both brands expose `update_day_trip_info`; both exhibit the "sleep at origin → stale departed_at" failure mode. The gate is now `_brand_supports_trip_info()` and admits both.

**Pair selection widened.** Old code only considered PE pairs whose `prev.departed_at.date() == target_date`. With stale departed_at values that excluded the exact pairs that needed the most correction. Now: pair qualifies if either end (`prev.departed_at` OR `curr.arrived_at`) falls on the target date.

### Rollout

- `services/trip_reconcile.py` — new matching logic, new brand gate, reduced write scope
- `services/vehicle/trip_log_fetch.py` — inline reconcile after each fetch runs for both brands (no more Hyundai-only `_is_hyundai` check)
- `services/vehicle/sync_service.py` — renamed `_maybe_daily_hyundai_reconcile → _maybe_daily_trip_reconcile`, comments updated

All three production hosts: wipe + replay ParkingEvents under v2.28.11's staleness filter, then `reconcile_range(days=30)` with the new anchor. Both the Kia install and the Hyundai installs benefit — same code path, same correction.

## v2.28.11 (2026-04-20)

### GPS staleness filter for ParkingEvent — fixes phantom transitions on Hyundai

Two cars feeding into the same parking-event state machine were producing wildly different trip logs: Kia was clean, Hyundai e-GMP full of phantom stops and 0-km trips. Forensics on the raw responses revealed the root cause is **not** in our processing of the data but in what each brand actually sends:

- **Kia UVO** returns `vehicleLocation.coord = null` when the car is deep-sleeping (35 % of syncs over a 3-day window had no lat/lon).
- **Hyundai Bluelink** *always* returns a lat/lon — but when the car is asleep, it's the cached last-known position, sometimes hours old (observed: 40 min, 229 min, 344 min, 404 min GPS ages on otherwise-healthy syncs).

The existing PE guard `if sync.location_lat is None: return None` was meant to catch the "no GPS" case. It did its job on Kia (which honestly signals "no fix"), but on Hyundai it never triggered because Hyundai lied about having a fresh fix. PE accepted every cached echo as if it were live and built a fantasy timeline out of them.

### The fix

**New column** `vehicle_syncs.location_last_updated_at` (DateTime, nullable). Captures the ECU-side GPS timestamp — i.e. when the car last actually reported a position, as opposed to when we polled. Populated by a new parser `_extract_location_last_updated(status, raw_json)` that prefers the SDK's `Vehicle.location_last_updated_at` attribute (already datetime-typed) and falls back to `data.vehicleLocation.time` (`YYYYMMDDHHMMSS` string) in the raw payload.

**New staleness gate** in `services.trips_service.update_parking_from_sync()` — added right after the existing `location_lat is None` guard:

```python
if sync.location_last_updated_at is not None:
    age_min = (sync.timestamp - sync.location_last_updated_at).total_seconds() / 60.0
    if age_min > STALE_GPS_MAX_MIN:   # 30.0 by default
        return None
```

30 min is generous — smart-mode polls run every 10 min so legitimate fresh data is typically 0–20 min old. Anything older has a very high prior of being a cache echo. Legacy rows with `location_last_updated_at = NULL` fall through to the old behaviour (trust the GPS), which keeps things working during the backfill transition.

**Migration** follows the existing `_new_sync_cols` idiom in `app.py`. Column addition is idempotent on every boot.

**Dedup unchanged:** `VehicleSync.TRACKED_FIELDS` is deliberately *not* extended with the new column. Staleness should never drive "a new sync row must be persisted" — only actual movement of the tracked fields (lat, lon, soc, odo, etc.) should.

### Effect on the two brands

| | Kia | Hyundai |
|---|---|---|
| Syncs where column would help | ~1–2 per week | ~4 per day |
| Expected impact on PE | near-zero | dramatic reduction in phantom events |

Post-deploy: one-time backfill populates `location_last_updated_at` from existing `raw_json` rows, and a PE replay (wipe + `backfill_parking_events`) on Hyundai-heavy installs rebuilds the trip log under the new filter. Kia hosts get the column filled but are expected to produce the same PE set as before.

## v2.28.10 (2026-04-20)

### Nightly reconcile fires at 03:00 local instead of "first sync tick"

v2.28.9 hung the daily Hyundai PE↔SDK reconcile off the main sync loop: it ran on the first sync tick of a new calendar day, which in smart mode means 06:00 at the earliest (whenever the active window opens), later on cached/force modes. That's "sometime in the morning," not a deterministic time.

Moved to a dedicated thread (`_nightly_maintenance_loop`) that wakes at **03:00 local** regardless of sync mode or smart-window settings:
- Hyundai has yesterday's `/tripinfo` fully populated by then (the car uploads trip records within minutes of engine-off).
- The car is almost certainly parked / asleep, so the passive SDK pull doesn't collide with live polling.
- Well before smart-window start → main sync cadence is undisturbed.

Startup catch-up: if the service comes up past 03:00 on a day where the reconcile hasn't run yet, it fires once immediately instead of waiting until 03:00 the next morning.

Brand gate (`_is_hyundai()`) is still checked inside `_maybe_daily_hyundai_reconcile`, so Kia installs just no-op each wake-up. The thread itself runs everywhere — there's no point gating the wake, because the cost of a wake + no-op is effectively free (one AppConfig read per day).

### Confirming both sources in the DB

Side-note for anyone reading this via the settings UI: this repo *always* stores both the polling-based view (`ParkingEvent` table — GPS, time, SoC, odometer, labels) and the Hyundai server view (`VehicleTrip` table — `/tripinfo` rows with minute-accurate start / drive / idle / distance). Neither replaces the other. The reconcile just aligns the PE timestamps to SDK where a clean 1:1 match is found — it does not merge, split, or delete PE rows.

## v2.28.9 (2026-04-20)

### Daily PE ↔ SDK trip reconcile (Hyundai only)

On Hyundai e-GMP installs, ParkingEvent timestamps (`departed_at` = last at-spot sync, `arrived_at` = first sync at new spot) run several minutes to several hours off real drive start / end — the polling cadence is coarse and smart-mode syncs can be 10 min apart. Meanwhile the Hyundai server's `/tripinfo` endpoint returns minute-accurate start / drive-time / idle-time / distance per trip (we already store this in `VehicleTrip`).

New module **`services/trip_reconcile.py`** greedy-matches PE pairs to SDK trips — strict tolerances (±20 min on start_time, km delta within 25% or ≤3 km absolute), each SDK trip binds to at most one PE pair, and matches that would cross adjacent-event boundaries are skipped. When a clean 1:1 match lands, we overwrite `prev.departed_at = sdk.start_time` and `curr.arrived_at = sdk.start + drive + idle`.

**What this does NOT do:** merge PE pairs that split across a single SDK trip (GPS-jitter artefacts), split PE pairs that merged several short SDK trips (below-threshold stops), or backfill missed trips. Those represent different views of the same journey and can't be reconciled without data loss.

**Brand gate:** runs only when `vehicle_api_brand == 'hyundai'`. Kia (the Kia install reference install, 400 V platform) is untouched — the `_is_hyundai()` check short-circuits every entry point. Tested both branches locally.

### Trigger points

1. **Inline after SDK fetch** (`trip_log_fetch.fetch_day_trip_info`): whenever a day's SDK trips are pulled fresh, the same day's PE pairs are reconciled immediately. Wrapped so a reconcile failure never blocks the fetch result.

2. **Daily from the sync loop** (`sync_service._maybe_daily_hyundai_reconcile`): once per calendar day, after a normal sync tick, backfill the last 3 days of SDK trips and reconcile. `last_reconcile_at` in `AppConfig` prevents same-day re-runs. The gate `should_run_daily()` is Hyundai-only.

### What a typical run looks like on the Hyundai install

Runs recorded (2026-04-20): 17 PE pairs on the last 5 days, 2 applied (PE#3→#4 arrived_at 12:48 → 10:45, PE#5→#6 overnight arrival 06:01 → 00:16), 1 skipped conflict, 14 unmatched. The unmatched cases are legitimate structural mismatches — PE merging multiple short SDK trips or PE splitting via GPS jitter — not cases we should be touching.

Daily API budget impact: +3 calls/day (three days of `backfill`) on Hyundai hosts. Kia hosts: zero extra calls.

## v2.28.8 (2026-04-20)

### Dashboard SoH: kill the bogus consumption-based fallback that always showed ~125 % on e-GMP

Root cause of the "SoH still shows 125 % after the v2.27.0 baseline fix" that survived even v2.28.7's localStorage cache bust:

The dashboard JS has had, for a long time, a fallback path when `/api/vehicle/status` returns `battery_soh = null`:

```js
const soh = (consumedKwh / 1000 / battKwh * 100).toFixed(1);
```

This is *not* SoH — it's "lifetime energy drawn / nominal pack capacity × 100", i.e. how many nominal-full-batteries-worth the car has consumed over its life. For an Ioniq 5 with ~904 kWh lifetime consumption and a 72.6 kWh pack, that's `904.6 / 72.6 ≈ 12.46`, scaled to a percent somehow lands at ~125 %. Total coincidence that it looks like a plausible SoH; it has nothing to do with battery health.

It fires whenever the connector returns `battery_soh_percent = None`, which on Kia/Hyundai is the common case — the API only includes SoH on force-refresh responses, not on cached ones. So every non-force dashboard poll silently rewrote the SoH card with this fake number.

### Fix

1. **Backend** (`/api/vehicle/status` in `app.py`): when the connector's fresh `s.battery_soh_percent` is `None`, fall back to the most recent `VehicleSync` row that carries a non-null SoH. This means cached polls still surface the last-known SoH (via `scale_soh()`) instead of sending `null` downstream.

2. **Frontend** (`templates/dashboard.html`): remove the consumption-based fallback branch entirely. If the backend can't provide a SoH even from DB history, we show `—` instead of inventing one.

Force-refresh behaviour is unchanged: when the API does return a fresh SoH, that's what surfaces.

## v2.28.7 (2026-04-20)

### Dashboard: version-key the vehicle localStorage cache

Companion to v2.28.5's update-banner cache fix. The dashboard's live-vehicle card caches the full `/api/vehicle/status` response in `localStorage['ev_vehicle_data']` so page loads render instantly from the previous fetch. Key was fixed (no version suffix), so any semantic change to the payload survived across versions: after v2.27.0 introduced display-time SoH baseline scaling, users on the Hyundai install kept seeing the pre-scaling raw 125 % because the old cached value was rendered on page load and — depending on polling state — never got replaced.

Keying the cache on `Config.APP_VERSION` (same approach as `ev_update_check_cache_v2_…` in v2.28.5) means every deployed version sees its own slot. An applied update auto-orphans the prior slot. One-shot cleanup on load removes the legacy unkeyed entry and any previous-version slots so `localStorage` doesn't grow one entry per release.

After deploying, **a single browser reload** is enough — the new version's JS starts writing to the new key immediately, the old key gets removed on first visit.

## v2.28.6 (2026-04-20)

### Settings → Gefahrenzone: "Komplett zurücksetzen" Button

Until now, repurposing an install (getting it back to a freshly-provisioned state — no password, no DB, no credentials, no settings) meant shell access: `rm data/ev_tracker.db && systemctl restart ev-tracker.service`, or a full reinstall. Convenient for admins, not for the actual user. New UI path:

**Settings → Gefahrenzone → "Komplett zurücksetzen …"** opens a modal that asks for the current web-UI password (if auth is enabled) and a typed `RESET` confirmation, then wipes:

- `data/ev_tracker.db` entirely (all tables, including `AppConfig`, so password + API credentials go with it)
- `data/notify.json` if it exists

Before wiping, the server writes a timestamped copy to `data/backups/ev_tracker-pre-factory-reset-YYYYMMDD-HHMMSS.db` — not surfaced in the UI, just sitting on disk as an "oh shit" rescue. After the wipe, the backend disposes the SQLAlchemy engine, schedules a systemd restart (same mechanism as backup-import), and `os._exit(0)`s as a belt-and-suspenders so a supervisor still brings us back if the sudo-restart fails.

On the restart, the app comes up with an empty DB, `is_auth_enabled()` returns False (the flag was in `AppConfig`), and the user lands on `/` with an unlocked dashboard — exactly the state of a fresh install right after the first visit, before any password has been set.

**This does not touch LUKS, the venv, or the repo** — it's purely an app-data wipe. Anything outside `data/` (updates/, logs/, /srv/ev-data's mountpoint setup) is untouched. If you need to reset the *LUKS volume* because you've forgotten the passphrase, that remains a shell-only operation (documented in `deploy/README.md`).

Twenty new translation keys (`set.danger_*`) in all six languages.

### Safety gates

Three gates prevent accidental / drive-by resets:

1. **Login required** when auth is on (standard auth guard already handles this)
2. **Typed confirmation**: the request body must contain `confirmation: "RESET"` verbatim — no variations, no checkboxes. Any JSON submission that skips this gets a 400 `confirmation_mismatch` before any file is touched.
3. **Password re-verification**: if auth is enabled, the current password is re-checked server-side via `verify_credentials()`. Wrong password → 401 `wrong_password`, no wipe happens.

Installs without auth (opt-out configurations) skip the password step but still require the typed confirmation.

## v2.28.5 (2026-04-20)

### Dashboard update-banner: bust cache after an applied update

The dashboard's update-check banner (`templates/dashboard.html`) caches the `/api/update/check` response in `sessionStorage` for 30 minutes to avoid spamming GitHub. The cache key was just `ev_update_check_cache_v1` — version-agnostic — so after a successful update, the stale cache entry (with `update_available: true`) kept showing the banner until either the TTL expired or the user closed the tab. A plain page reload does NOT clear `sessionStorage`, so reloading didn't help the confused user.

Keying the cache on `{{ config.APP_VERSION }}` makes every version see its own cache slot: the moment the app restarts on a new version, the old key is orphaned and a fresh fetch happens on the first dashboard load.

## v2.28.4 (2026-04-20)

### Trip log: decouple `departed_at` from next `arrived_at` + motion-triggered force-refresh

v2.28.3 fixed *what* `soc_departed` / `odometer_departed` contained, but their **timestamp** — `prev.departed_at` — was still `sync.timestamp` of the *first sync at the new location*. Because that's the same sync that opens the next ParkingEvent, `prev.departed_at == curr.arrived_at` in every case: the trip-edit modal showed identical timestamps on both sides, and the "time the car spent driving" was structurally 0 min.

**Fix:** when closing the event on move detection, set `departed_at = last_seen_at` (the last sync while still at the old spot), not the post-drive sync timestamp. Now `prev.departed_at < curr.arrived_at`, and the gap reflects the actual blind window between "last known at origin" and "first known at destination" — i.e. drive time plus any poll-interval slack.

### Trip-list SoC/km calc simplified

`get_trips()` now uses `prev.soc_departed` and `prev.odometer_departed` directly as the origin values (post v2.28.3 they hold the last at-spot readings). `_soc_before()` drops to fallback status for legacy events that still hold pre-v2.28.3 capture data. Kilometrage similarly prefers `prev.odometer_departed` over `prev.odometer_arrived`.

### Motion-triggered force-refresh

The original user concern — "the system should get a fresh SoC before I drive" — can't literally be met: we can't predict departure. But we *can* make the **arrival** side fresh. When `update_parking_from_sync()` detects a move (GPS jump ≥ 100 m), it now calls `sync_service.request_force_refresh('motion_detected')`, which queues a force-refresh on the next sync-loop tick. The sleep loop breaks out within ~10 s so the follow-up wake happens quickly. This ensures `curr.arrived_at` / `soc_arrived` / `odometer_arrived` reflect a fresh reading even if the sync that detected motion was cached.

### Data-gap hint in the trip-edit modal

Between the Startpunkt / Zielpunkt cards there's now an info banner showing the drive window: "Fahrt: ca. 34 min — Abfahrt 11:56 → Ankunft 12:30. Während dieser Zeit keine Sync-Daten (Fahrt-Intervall)." Makes the polling-interval uncertainty explicit so the user knows how fresh the endpoint data is. Two new i18n keys (`trips.edit_gap_short`, `trips.edit_gap_hint`) in all six languages.

### Migration

Existing ParkingEvents still have `departed_at = post-drive sync timestamp`. Run **Fahrtenbuch → "Aus Historie nachbauen"** (with wipe) once after updating to rebuild the event chain with the new logic. New events captured from this release onward are already correct.

## v2.28.3 (2026-04-20)

### Trip edit modal: fix SoC/km on `departed` side + clearer labels

Two closely related issues in the trip-edit modal:

1. **`soc_departed` / `odometer_departed` captured the wrong sync.** `_maybe_update_parking_event` in `services/trips_service.py` only wrote these fields at the moment the car was detected at a new location — meaning the values came from the *first sync at the destination*, not the last sync while still at the origin. The trip's SoC drop and drive-km delta ended up attributed to the *origin parking event* instead of the trip. Example from the field: Elbepark showed arrival 81 % → departure 67 % (14 % "lost while parked"), while the subsequent drive to home showed 67 % → 67 % (zero SoC used for a 20 km trip).

   Fix: update `soc_departed` / `odometer_departed` on every same-place sync so they continuously hold the last-known at-spot values. On move detection, don't overwrite — the fields already contain the correct pre-departure state. `_open_event` also initialises `*_departed = *_arrived` so single-sync events still have meaningful data.

   The displayed trip consumption in the table was already correct (uses `_soc_before()` via `VehicleSync`), so only the edit modal and the raw `ParkingEvent` values needed the fix. Existing events can be repaired with the **"Aus Historie nachbauen"** button (wipe + replay).

2. **Labels "Angekommen / Abgefahren" were ambiguous.** On the Startpunkt card, "Angekommen" means the previous trip's end, and "Abgefahren" is this trip's start — on the Zielpunkt card it's the opposite. Same label pair in both places, with the trip-relevant one flipping sides. Users had to infer from context which field mattered.

   Added a coloured subheader on each card ("Fahrtbeginn — Abfahrt von diesem Ort" / "Fahrtende — Ankunft an diesem Ort") and a small `(Fahrtbeginn)` / `(Fahrtende)` suffix in the trip's primary colour on the trip-relevant field labels. The non-trip-relevant column stays neutral. Four new translation keys (`trips.edit_trip_start`, `trips.edit_trip_end`, plus `_hint` variants) in all six languages.

## v2.28.2 (2026-04-19)

### Installer auto-picks a free port; `APP_PORT` env var overrides

Running the installer on a machine that already had something on port 7654 failed with `Address already in use` right after the file swap, because the systemd unit hardcoded the port and the installer had no fallback. Now:

- `Config.APP_PORT` reads from the `APP_PORT` env var, falling back to `7654` (same for `APP_HOST`).
- `deploy/install.sh` checks whether 7654 is free before writing the systemd unit. If it's taken, it walks 7655 → 7700 and picks the first open port. The chosen port is injected into the unit via `Environment=APP_PORT=<n>`.
- `EV_APP_PORT=<n>` env override lets you pin a specific port for the installer (skip auto-discovery).
- The Tailscale-serve step and the "fertig" banner at the end both use the actual chosen port, not a hardcoded 7654.

`deploy/ev-tracker.service` was updated to include an `Environment=APP_PORT=7654` line as the default; the installer overwrites it with whatever port it picked.

## v2.28.1 (2026-04-19)

### Installer: show pip progress instead of silent hang

v2.28.0 passed `--quiet` to `pip install` in `deploy/install.sh`, which suppresses the download/build output entirely. On slow networks or ARM hardware where pandas/matplotlib/numpy take several minutes, the installer looked hung between `Baue Python-venv & installiere requirements.txt …` and the next line. Dropped `--quiet`, added `--progress-bar on`, and preceded the step with a "kann 2–5 min dauern" log line so expectations are set. Also split pip-upgrade and requirements install into two log blocks for clarity.

## v2.28.0 (2026-04-19)

### One-shot installer for new hosts

Bringing up a new install used to mean manually stepping through: apt-get the right packages, create the `ev-tracker` user, clone the repo, build a venv, drop the systemd unit in place, write the sudoers file, enable and start the service. That's about 20 lines of shell and two or three things that are easy to get subtly wrong.

Now it's one command. On any fresh Debian/Ubuntu host:

```bash
curl -fsSL https://raw.githubusercontent.com/robeertm/ev-charge-tracker/main/deploy/install.sh | sudo bash
```

The installer lives at `deploy/install.sh` and ships alongside three configuration artefacts (`deploy/ev-tracker.service`, `deploy/sudoers.ev-tracker`, `deploy/ev-unlock`) plus a README with env-var overrides, non-interactive usage, and LUKS setup notes. It's idempotent — rerunning it on an existing install pulls latest code and re-runs pip without touching the database.

Tailscale install + `tailscale serve --https=443` is offered as an optional step at the end. Skip with `EV_WITH_TAILSCALE=0` or accept the interactive prompt.

**What the installer does NOT do:** LUKS volume setup (the installer detects `/srv/ev-data` as an existing mount point and leaves the filesystem alone, but it won't create the encrypted volume for you), Debian base install, fail2ban rule tuning. Those are pre-install steps documented in `deploy/README.md` for the full-paranoia setup the reference installs use.

## v2.27.1 (2026-04-19)

### Translate `set.soh_baseline` / `set.soh_baseline_hint` into ES/FR/IT/NL

v2.27.0 only added the two new SoH-baseline strings to the DE and EN files. The i18n fallback chain in `services/i18n.py:t()` goes `current_lang → de → key`, so any install running in Spanish/French/Italian/Dutch ended up rendering the German hint text verbatim on the Settings page — the exact "hardcoded German leaking through" regression v2.25.3 was supposed to prevent. Added native translations for the remaining four languages; key counts now DE/EN = 897, ES/FR/IT/NL = 605.

## v2.27.0 (2026-04-19)

### Battery SoH baseline — realistic percentage for Hyundai/Kia e-GMP

On the Hyundai install (Ioniq 5 AWD LR, 800 V e-GMP platform) the dashboard has been showing SoH values around 125 % for the past months. Not a bug in our code — the Hyundai/Kia BMS on e-GMP vehicles reports `ev_battery_soh_percentage` against an internal warranty-floor reference (≈ 80 % of gross capacity), so a fresh battery reads ~125 % and degrades toward 100 % as it ages out of warranty. The vehicle_raw detail page already annotated this ("kia_soh_over_100" note), but the user-facing number was still the raw reading. Older 400 V platforms (Kia Niro EV) report against nominal capacity and show correct 100 %-ish values, so the quirk is specifically e-GMP.

Added a user-configurable `battery_soh_baseline` setting (default 100; 125 for e-GMP). Scaling happens at display time (`scale_soh(raw) = raw / baseline * 100`) in `services/stats_service` — no DB migration, existing historical values in `vehicle_syncs.battery_soh_percent` stay raw and get rescaled on every render. Changing the baseline retroactively re-scales the whole history graph, so switching from 100 → 125 on an e-GMP install immediately makes the dashboard read ~100 % and the history curve shows the real degradation slope.

Wired at:
- `/api/vehicle/status` (`battery_soh` in the dashboard JSON)
- `services.stats_service.get_vehicle_history` (`series.soh[]` and `summary.last.soh`)
- `/vehicle/raw/<id>` (normalized panel now shows scaled + raw + baseline side-by-side)

New Settings field in Vehicle section with a hint explaining the 100 vs 125 choice. Two new DE/EN translation keys (`set.soh_baseline`, `set.soh_baseline_hint`) — both keyspaces at 897 now.

The Hyundai install is pre-configured to `battery_soh_baseline=125` as part of this deploy.

## v2.26.0 (2026-04-18)

### Trip log: ParkingEvent-primary again, SDK demoted to manual backfill

v2.24 had made the Kia/Hyundai `update_day_trip_info` SDK endpoint the *primary* source for the trip list, with ParkingEvent pairs doing GPS enrichment underneath. In steady state this worked, but whenever polling was sparser than the SDK's trip count — either because smart-sync was narrowed, or simply because short back-to-back trips clustered faster than the poll interval — the unmatched SDK rows fell through to "Ort unbekannt" instead of a real address. The user reported this as a regression: the pre-v2.24 ParkingEvent-pair view had shown fewer (merged) trips but *every* trip had a location.

Back to ParkingEvent pairs as the source of truth. `services/trips_service.get_trips()` now iterates `parking_events` pairwise exactly like it did in v2.23, and only falls back to SDK `vehicle_trips` rows on dates where zero ParkingEvent pairs exist (i.e. historical days from before polling was on). Where a polled trip's `departed_at` lines up within 60 min of an SDK row's `start_time`, the SDK row's stats (drive/idle minutes, avg/max speed) ride along as extra detail on the polled trip — best of both worlds.

**SoC calculation bug fix.** While rewriting `get_trips` I noticed the pre-existing SoC delta was wrong: it used `prev.soc_arrived` (SoC when the car arrived at the *start* location, possibly captured pre-charge) minus `curr.soc_arrived` (SoC at trip end). If the user charged between arriving at and leaving the start location, the "used" SoC included the charge and got clamped to 0 by the `max(..., 0)`. Changed to `prev.soc_departed` (SoC captured by the sync that first noticed the car leaving), falling back to `prev.soc_arrived` only when no departure sync fired. Values now match what the Bluelink/UVO app reports.

**Auto-fetch disabled.** `maybe_auto_fetch()` was called from `services/vehicle/sync_service._save_vehicle_sync` after every successful poll (rate-limited to 1×/h), silently pulling SDK trip-info. Since the SDK rows now only show as a fallback, there's no reason to keep burning API calls on auto-fetches for days that already have polling coverage. Removed the hook from the sync loop; the "Vom Fahrzeug-Server laden" button in Settings → Trips still works for manual backfilling of historical days. Corresponding helpers `fetch_recent` / `maybe_auto_fetch` and the `TODAY_REFRESH_AFTER_MIN` constant were deleted from `services/vehicle/trip_log_fetch.py`.

**Dead code removal.** `_assign_events_to_trips` (the 2-pointer merge introduced in v2.24.3), `_sdk_trip_to_dict`, `_load_sync_gps`, `_nearest_sync`, `_sync_point_to_dict`, and the `_SYNC_ENRICH_TOLERANCE_MIN` / `PARKING_MATCH_TOLERANCE_MIN` constants all supported the SDK-as-primary flow that no longer runs. Stripped them out. `_event_to_dict` simplified — no more need to handle `evt is None`.

**Template.** `templates/trips.html` used to show the cloud-check icon only on `source == 'sdk'` rows; now it shows whenever `drive_min` is present, i.e. on polled trips with SDK stats attached *and* on SDK-only historical rows. The tooltip also picks up `avg_speed_kmh` / `max_speed_kmh`.

**User-observed effect.** On the Kia install today the log shows 2 PE-pair trips (home → shopping → home) instead of the 1 consolidated SDK round-trip — matches what polling actually captured. On the Hyundai install where polling is sparser (smart-mode never got turned on explicitly), some days will now show fewer PE-pair trips than SDK had on record; user can enable smart-mode for denser polling, or manually backfill historical days if needed.

## v2.25.3 (2026-04-17)

### i18n audit: translate everything the user actually sees

The user flagged that charge operators show up in German regardless of the configured language. Audited the whole project and fixed every user-visible hardcoded German string.

**Charge operators.** `DEFAULT_OPERATORS` in `app.py` mixed real brand names (IONITY, EnBW, Aral pulse, Tesla Supercharger, etc. — culture-neutral, stay as-is) with three generic labels ("Zuhause / privat", "Arbeit", "Sonstiges") that were only sensible for German. Split the list into `_DEFAULT_OPERATOR_BRANDS` (hardcoded) plus `_DEFAULT_OPERATOR_GENERICS` (translation-keyed via `set.op_home_private` / `set.op_work` / `set.op_other`). New `get_default_operators()` function resolves the generics at call time so the dropdown always matches the current UI language.

**API error / success responses.** Thirteen `jsonify({'error': 'German string'})` and five `{'message': 'German string'}` strings in `app.py` covered the auth / password / database-import / update / MQTT / trip-backfill flows. All now route through new `err.*` and `msg.*` translation-key namespaces (13 error keys, 5 message keys, German + English).

**Maintenance reasons.** `services/maintenance_service.py` emitted "X d überfällig" / "in X d fällig" / "X km überfällig" / "in X km fällig" strings directly. Moved to four `maint.overdue_days|overdue_km|due_in_days|due_in_km` keys with `{days}` / `{km}` placeholders.

**Dashboard regen window.** "(3 Mon.)" suffix next to the regeneration counter was hardcoded. Now `dash.regen_window_short` — "(3 Mon.)" in German, "(3 mo)" in English.

**Token-fetch step instructions.** The three-step instructions in Settings → Vehicle API for the manual refresh-token flow were pure hardcoded German; their JavaScript status messages ("URL leer", "Tausche Code gegen Token...", "Token gespeichert...", "Fehler") same story. All translated now via six new `set.api_token_step{1,2,3}_{title,body}` keys plus four `set.api_token_paste_{url_empty,exchanging,saved,error_generic}` keys wired through the existing T JS object.

**Verification.** Ran a parity check after: DE 895 ↔ EN 895 keys, zero orphans either side. All four primary pages (/, /settings, /trips, /report) render 200 in both languages.

What's still German on purpose: real brand names in DEFAULT_OPERATORS (IONITY, Tesla etc.), "Stadtwerke" (German near-brand for municipal utilities with no snappy English equivalent), German comments in the source. The legacy PDF report generator (`services/report_service.py`) and the token-fetch Selenium helper (`services/vehicle/token_fetch.py`) still contain hardcoded German — both run in rare one-off flows (PDF download, initial setup) rather than the daily UI, so they're deferred.

## v2.25.2 (2026-04-17)

### Report: localise week / "all time" / month-name labels

The v2.25.0 report page leaked three hardcoded German strings through its JSON payload: the week-preset label (`KW 16/2026`), the all-time label (`Gesamtzeitraum`), and the per-bucket weekly chart label (`KW16`). On top of that, `strftime('%B %Y')` for the month-preset label depended on the server's LC_TIME locale, which isn't what the app language is actually set to.

Moved all four into a `_LABELS` pack keyed by language inside `services/report_range.py` with explicit month-name arrays for DE and EN, so "April 2026" renders as "April 2026" (both languages — coincidentally identical) while "KW 16/2026" becomes "Week 16/2026" in English and "Gesamtzeitraum" becomes "All time". `resolve_range()` and `build_report()` now accept a `lang` kwarg; the `/api/report` route pulls it from `AppConfig['app_language']` and passes it through.

No other v2.23–v2.25 changes had hardcoded user-visible German — verified by grepping the touched files for umlauts and German word tokens.

## v2.25.1 (2026-04-17)

### Warn users that narrowing the smart-sync window degrades trip location data

The smart-sync window controls when the background polling loop actually runs (default 06:00–22:00 every 10 min). Tightening it — starting later, ending earlier, or polling less often — has a subtle downstream effect on the v2.24+ trip log: the **SDK trip list itself stays accurate** because it's fetched from the Kia/Hyundai server's cache independently of our polling, but the **From/To address labels** come from `parking_events` / `vehicle_syncs`, which are only populated while the poll loop is active. Trips happening outside the active window therefore get "Ort unbekannt" / "Unknown location" instead of a real address.

Added an inline warning banner in Settings → Vehicle API that appears the moment any of the three smart-window selects deviates from the 06:00 / 22:00 / 10-min default. The banner explicitly calls out that trips will still be **detected** (SDK-sourced, polling-independent) but that their **location labels** will often be blank, and offers a one-click "Restore default" button that snaps all three selects back to the recommended values (the user still has to hit Save to persist the change).

The check fires on every `change` event on any of the three selects, and re-evaluates when the user toggles between cached / smart / force modes — so switching back to `smart` immediately re-runs the validation.

## v2.25.0 (2026-04-17)

### Report: new interactive page with period picker and twelve colourful plots

The old `/report` endpoint used to hand out a PDF immediately, which meant two pain points: no way to pick a time range, and no way to see the numbers without a round-trip through a 10-page document. Rebuilt as a proper interactive view.

**Period picker** at the top: Today, Week (current ISO week), Month, Quarter (current calendar quarter), Half-year (H1 / H2), Year, and "All" (earliest recorded charge/trip through today). Plus a custom-range picker with two date inputs when none of those fit. The bucket size for the X-axis adapts automatically — ≤14 days renders daily bars, ≤95 days weekly (KW-NN), longer spans monthly — so a year chart doesn't become 365 illegible bars and a week chart doesn't collapse to a single one.

**Four headline KPIs:** total kWh, total cost (with €/100 km avg), distance driven (with avg consumption in kWh/100 km), and CO₂ saved vs. an equivalent-distance ICE using the user's configured `fossil_co2_per_km`.

**Three highlight cards** underneath: Euros saved vs. ICE (computed against `ice_cost_per_100km`, default €11.55 — configurable in future), biggest single charge in the window (date, kWh, type, cost), and longest single trip (date, km, minutes, max speed when the SDK reports it).

**Twelve plots**, laid out in a responsive 2-column grid:

1. kWh per bucket — blue bar
2. Cost per bucket — red bar
3. km per bucket — green bar
4. CO₂ per bucket — orange bar
5. AC / DC / PV split — doughnut, with kWh + count in the tooltip
6. Consumption over time (kWh/100 km per bucket) — purple filled line
7. Hour-of-day charging pattern — cyan bar (0 – 23)
8. Day-of-week pattern — dual-axis bar (kWh) + line (trips), Mon – Sun
9. Trip-length distribution — green bar (<5 / 5–20 / 20–50 / 50–100 / 100+ km buckets)
10. Electricity price per charge over time — red scatter, €/kWh on Y
11. Top charging operators — horizontal bar by kWh, tooltip shows cost and count
12. Most-visited locations — horizontal bar by parking-event count (home/work/favourite/address)

All plots are rendered client-side via Chart.js 4.4.6 (already a page dependency); the `/api/report?preset=…` endpoint returns a single JSON payload with every series pre-aggregated and pre-rounded so the frontend just has to paint.

**PDF export is preserved** as a "PDF" button on the page — still the original generator at `/report/export.pdf`, so nothing that worked before is gone. The button sits next to the range label so users can download a printable copy of whatever window they have open.

The navbar icon flips from the misleading `bi-file-earmark-pdf` to `bi-bar-chart-line` and the link finally gets a label ("Bericht" / "Report") instead of just "Report". New translation keys: about 45 of them, all under the `report.*` namespace in both `de.json` and `en.json`.

## v2.24.3 (2026-04-17)

### Trip log: sequential 2-pointer matcher fixes adjacent-trip cross-matches

v2.24.2's enrichment looked up the nearest-by-abs-delta parking event for each SDK trip independently, which broke down when two short trips boundaried each other inside the 60-minute matching tolerance. Concrete case from 2026-04-17: the 15:47 trip latched onto the 15:32 `work.departed_at` (polling lag from the previous trip leaving work), pushing the 15:03 trip into the sync fallback and surfacing a visible "home/work" mismatch on consecutive rows.

Replaced the independent per-trip search with an **ordinal two-pointer merge**:

1. Sort SDK trips by start_time.
2. Sort parking events by departed_at (and separately by arrived_at).
3. Walk both lists in lockstep. For each trip, advance the event pointer past events whose timestamp is more than 5 minutes BEFORE the current trip (can't belong to us). If the current event is within the 60-minute forward tolerance, claim it and advance both. If not, leave the trip without a parking match (falls to VehicleSync fallback → 'unknown').

Why this works: our parking-event timestamps always LAG the SDK's authoritative trip boundary (polling notices movement N minutes after it happened). That's an asymmetric relationship, not a symmetric one — a proper matcher has to respect the order. Each parking-event endpoint is consumed at most once per side, so adjacent trips can never fight over the same event.

Verified against the Kia install: consecutive-pair label consistency jumped from 8/13 to 12/13 across the last 14 days. The remaining mismatch on 2026-04-16 is a legitimate data gap (the SDK doesn't report a trip between the "other" arrival at 15:52 and the "home" departure at 16:10 — which would imply a 3rd trip the server didn't record). That's a question for the Bluelink server, not the matcher.

## v2.24.2 (2026-04-17)

### Trip log: honest "unknown location" + VehicleSync fallback for SDK trips

Backfilling 30 days of Bluelink/UVO trips on a host that had the background sync disabled (the Hyundai install before v2.23.2) exposed a gap in the SDK-trip enrichment path: the only location data we store outside the SDK is `parking_events`, and that table was almost empty for the backfill window, so most historical SDK trips couldn't be matched. The UI then fell through to the "Adresse wird ermittelt" branch and sat there forever — not because geocoding was broken, but because there were no coordinates to geocode in the first place.

Two fixes:

**VehicleSync as the second-chance source.** When a SDK trip's start/end doesn't line up with any `parking_events` row (±30 min), we now look for a `vehicle_syncs` row with GPS within ±2 hours. For the "from" endpoint we prefer a sync at or before the trip start; for "to" we prefer one at or after the trip end. That avoids using a mid-trip sync (smart-mode polling at 10-min cadence inside a drive) as a trip endpoint. When we find one, we reverse-geocode via the existing Nominatim-backed address cache — essentially free after the first call per coordinate.

**Explicit "unknown" label.** When neither a parking event nor a nearby sync exists, the endpoint stub now carries `label='unknown'` instead of the generic `'other'` the old code used. The template renders it as `bi-geo-alt-slash` + "Ort unbekannt" / "Unknown location" so users see an honest "we have no GPS for this trip" instead of a perpetual "resolving address". This shows up on the Hyundai install's March-era backfill where the car was driven but no polling data was captured.

The SoC/regen columns continue to work whenever both endpoints match a parking event, which is the common recent case. Nothing changes for users on hosts with a fully populated parking-event history.

## v2.24.1 (2026-04-17)

### Hotfix: 30-day SDK backfill crashed on the first clean day

The `backfill()` helper checked `r.get('skipped_reason', '').startswith(...)` to detect API-quota stops — but the normal-case code path explicitly sets `skipped_reason` to `None`, so `dict.get(key, '')` happily returned `None` (the present-but-None case), and the `.startswith` call blew up on the first successful day. The 30-day button therefore never got past the first fetch.

One-line fix: `reason = r.get('skipped_reason') or ''` before the `startswith` check, so both "key absent" and "key is None" resolve to an empty string.

## v2.24.0 (2026-04-17)

### Driving log: pull trips directly from the Kia/Hyundai server

Until now the driving log was derived from our own GPS polling: every time the car changed location between two syncs, we closed the previous parking event and opened a new one. That works as long as polling is frequent enough to catch every stop. On a Hyundai install where the background sync was disabled, a week's worth of trips collapsed into four parking events, one of which claimed the car had driven 51 km while sitting at home. This release fixes that at the source.

**What changed.** The `hyundai_kia_connect_api` SDK we already depend on exposes `update_day_trip_info(vehicle_id, yyyymmdd)`, which hits the same `/spa/vehicles/<id>/tripinfo` endpoint the Bluelink and UVO mobile apps use when you open the driving log. The car uploads a trip record at the end of every drive as part of its normal telemetry — that upload is independent of anything we do — and the manufacturer's server caches the list. Pulling it costs one API call per day requested (counted against the existing 200/vehicle daily budget) and **does not wake the car**: no cellular modem activation, no 12V battery drain. It's the same data the Bluelink app shows, just pulled from the server instead of the car.

Each trip comes back with a start time (HH:MM:SS), drive and idle minutes, distance in km, and average/max speed — no GPS coordinates, since those live behind a separate endpoint we don't need. We store the trips in a new `vehicle_trips` table and match each one up with the nearest `parking_events` row (±30 minutes tolerance) to fill in the "from" and "to" location labels our UI already shows.

**When it runs.** The background sync loop now calls `maybe_auto_fetch` after every successful vehicle sync, which refreshes today and yesterday at most once per hour — two API calls per day in the steady state. A manual "Vom Fahrzeug-Server laden" / "Load from vehicle server" button in the trips toolbar pulls the last 30 days on demand, useful for first-time setup or after a gap; it stops early if the daily quota is about to run out so it can't lock the user out of the normal polling path.

**How the fallback works.** The existing polling-derived view still runs on any day the SDK didn't return data (or the brand doesn't support the endpoint — currently only Kia and Hyundai do). That keeps historical dates intact and means users on other brands see no regression. Days that have at least one SDK-sourced trip suppress the polled trips for the same day, so there are no duplicates.

**UI.** SDK-sourced trips get a small cloud-check icon next to the timestamp with a tooltip explaining the source. The trip edit button is suppressed for SDK trips whose end couldn't be matched to a parking event (the underlying parking-event edit flow doesn't apply). Everything else — the map, km/SoC/regen totals, CSV/GPX export — works unchanged.

**Why this solves the Hyundai-merges-trips complaint.** Kia and Hyundai use the same SDK, so the same code path serves both. The merged-trip appearance on the Hyundai install was caused by polling being disabled there combined with our polling-only trip derivation. With the SDK pull, the trip log becomes server-authoritative and matches what the Bluelink app shows, regardless of how often we poll for GPS.

## v2.23.2 (2026-04-17)

### Dashboard: all remaining charts are now click-to-enlarge

The vehicle-history tiles already supported a click-to-fullscreen flow in previous versions, but the six "stats" charts on the same page did not — clicking them did nothing. Those are now all expandable too:

- Weather correlation (kWh vs temperature per month)
- Monthly cost
- Cumulative cost
- Monthly kWh
- Monthly CO2
- Cumulative CO2 savings vs battery-production break-even

Implementation is a single helper `makeExpandableChart(canvasId, cfg, title)` that wraps every `new Chart(...)` call. It keeps a deep-cloned copy of the config (preserving callback functions via `typeof` sniffing, since `structuredClone` won't copy them), adds a fullscreen icon to the card header, wires a click + Enter/Space handler on the whole card, and lazily opens a shared Bootstrap fullscreen modal that spins up a fresh Chart.js instance from the cloned config. The main chart stays live underneath; the modal chart is destroyed on close.

One subtlety worth noting: the weather chart is built inside a `fetch().then()` callback, so by the time the callback runs the scripts block at the bottom of the page has already defined the helper — safe to reference by bare name. The five stats charts live in the same scripts block and see the helper directly.

A separate `#dashFullscreenModal` sits outside the `{% if vehicle_history %}` guard so it's available even on installs where the car-history row isn't rendered (no Kia/Hyundai API configured, insufficient samples, etc).

## v2.23.1 (2026-04-17)

### Settings sidebar: scroll-spy fixes

Two scroll-spy regressions reported immediately after v2.23.0 rolled out:

- **Clicking "HTTPS Security" jumped to "Notifications"** on Tailscale hosts, because the SSL card is `{% if not hide_ssl_card %}`-gated and isn't rendered at all — but the SSL entry in the sidebar nav was still there. Clicking the orphan link fell through to the next visible card. Fix: on page init, walk the nav links and hide every entry whose target id isn't in the DOM (or has zero height).
- **Clicking "System Updates" highlighted "Backup"** in the sidebar. The IntersectionObserver picked whichever card had the highest intersection ratio inside a narrow viewport band, which for short cards meant the *next* short card would beat the one just clicked. Fix: replaced IntersectionObserver with a deterministic "last card whose top has crossed the sticky-nav line" computation on scroll, and added a 700 ms spy-suppression window after a click so smooth-scroll can't be overruled mid-flight.

Also: the alternating tint stripe is now computed on the filtered (visible) card list rather than the raw list, so hiding the SSL card doesn't break the two-tone pattern below it. And the manual scroll now subtracts the live navbar + mobile-tab-bar height, so target cards land cleanly under the sticky header on both breakpoints instead of relying on CSS `scroll-margin-top` alone.

## v2.23.0 (2026-04-17)

### Settings page: sidebar navigation, scroll restore, alternating section tint

The settings page had grown to fifteen cards stacked in a single long column. Finding a specific section meant scrolling, and saving inside a section always bounced the user back to the top of the page. Both are fixed.

**Navigation.** On screens ≥ 992 px a sticky left-hand sidebar lists all fifteen sections (Language, Vehicle, THG, Locations, PV, API, ENTSOE, Operators, Database, SSL, Auth, Notifications, System Updates, Backup, About). Clicking an entry jumps to the section; as the user scrolls, the active entry highlights via IntersectionObserver. Below 992 px the sidebar collapses into a horizontally-scrolling tab bar pinned under the top navbar — no dropdown, no hamburger, just a swipeable strip.

**Scroll restore on save.** Every form inside a settings card now includes the section id on submit, either as a hash appended to the form action (for POSTs that render the page directly) or as a hidden `return_section` field (for the two handlers that redirect — `save_language` and the vehicle-API refresh flow). After the round trip, the browser lands back on the section the user was editing, not at the page top. Section ids are validated server-side against a simple `sec-<alphanum>` whitelist to keep the redirect URL safe.

**Alternating tint.** Every second card gets a subtle background tint (`--bs-tertiary-bg` in light mode, a hair-thin white overlay in dark mode), making the boundaries between sections obvious at a glance.

**Anchor-link compatibility.** Legacy anchors `#updaterCard` (dashboard's update banner) and `#thg` (the THG reminder banner) have been updated to the new scheme (`#sec-app` and `#sec-thg`). External bookmarks to the old names will no longer scroll to the card but will still land on the settings page — the fallback is graceful.

Reference layout borrowed from the Shelly Energy Analyzer project's settings page, adapted to Bootstrap 5 / Jinja instead of the JS-rendered schema used there.

**Deployment note.** This rolls out to the primary install only for initial testing. The other installs stay on v2.22.2 until feedback comes back; GitHub release and tag are held until the bundle grows.

## v2.22.2 (2026-04-17)

### Hotfix: Favorites invisible + add-button dead on Tailscale hosts

Users on Tailscale peers (all three installs, accessed via the internal VPN) reported existing favorites not rendering in Settings → Locations, and the "add favorite" flow doing nothing. Two separate-sounding symptoms, one root cause.

**Root cause:** The HTTPS/SSL controls card is intentionally hidden when the request comes from a Tailscale peer (the VPN already provides transport encryption, so the self-signed-cert UI is just clutter there). The SSL-setup JavaScript lives in an IIFE that is historically nested **inside** the Locations IIFE. When the SSL card is absent, every `document.getElementById('btnSslSave')` etc. returns null, and the first `addEventListener` call throws a TypeError. Because the SSL IIFE is nested, the throw escapes into the outer Locations IIFE and aborts it mid-flight — before `loadFavs()` is called and before the add-favorite click handler is wired up.

That's why existing favorites stay invisible (`loadFavs()` never runs, so the `<ul>` stays empty) and why clicking the add button does nothing (the listener was never attached).

**Fix:** Early-return guard at the top of the SSL IIFE:

```js
if (!document.getElementById('btnSslSave')) return;
```

One line. The SSL IIFE now exits cleanly when its card isn't present, the outer Locations IIFE continues, `loadFavs()` runs, the add-favorite handler is registered.

Hit all three production hosts in the same rollout. Verified by fetching the rendered `/settings` page on each and confirming the user-configured favorites now show up in the list markup.

---

## v2.22.1 (2026-04-17)

### Mobile fix: operator picker as a real dropdown

A user reported that the operator picker did not work on mobile — "it's not a dropdown there". The cause was the `<input list="operatorsList">` with an HTML `<datalist>`: on iOS Safari it did not render a dropdown at all, and on Android the behaviour was inconsistent.

**Fix:** On the charge form (`/input`) and the edit form (`/edit/<id>`), replaced it with a native `<select>` that uses the native picker on every mobile browser. The last option is labelled "Custom operator (free input)…" — if selected, a text field appears below for free input. A hidden input `name="operator"` is kept in sync by JS so the backend POST stays unchanged.

When editing a charge with a custom operator (not in the list), "Custom operator" is preselected and the text field is prefilled with the existing value.

Price autofill still hangs off the resolved operator value.

---

## v2.22.0 (2026-04-17)

### Trip log: all fields editable + map picker + favorites editing

Follow-up on v2.21.0 following user feedback: "all fields should be editable, start/stop time, km, SoC, regen. from/to selectable via the map. location favorites can't be edited".

**1. Trip editor rebuilt: two columns, all fields**

The old modal only edited the label/favorite name/address of a single stop. The new one edits the entire trip — both the start AND the destination stop in two columns side by side. Per side, editable:

- Label (Home/Work/Favorite/Other) + favorite name
- Address
- Arrival time + departure time (datetime-local)
- Odometer on arrival + on departure
- SoC % on arrival + on departure
- Coordinates (lat/lon) — type directly or pick via map

Derived values (trip km, SoC consumption, recuperation) are **not** edited separately — they are automatically recalculated from the saved odometer/SoC/time values. A hint text below the map explains this.

**2. Map picker in the modal**

A Leaflet map is now shown below the two columns. Both markers (blue = start, red = destination) are draggable. Each side also has a "Pick on map" button — clicking it puts the map into selection mode and the next map click sets the coordinates of that side. The modal calls `invalidateSize()` on `shown.bs.modal` so Leaflet does not render tiles at 0x0.

**3. Favorites editable in settings**

The list previously only had delete. Now there are three action buttons per favorite:

- **Rename** (pencil): opens an inline input with check/cancel, Enter = save, ESC = cancel. Clicking the name also opens the same edit mode.
- **New position** (pin): the map enters selection mode, the next click sets the new coordinates of this favorite.
- **Delete** (trash): unchanged.

### New endpoints / API changes

- `POST /api/parking_event/<id>` now additionally accepts `lat`, `lon`, `arrived_at`, `departed_at`, `odometer_arrived`, `odometer_departed`, `soc_arrived`, `soc_departed`. An empty string for `departed_at` clears the column (for "currently parked" entries). `arrived_at` is mandatory.
- `PUT /api/locations/favorites` — new endpoint: `{index, name?, lat?, lon?}` patches a single favorite. Missing keys are left alone (partial update).

### Server protection

The 7-day check (409 when `confirm_old` is missing) is unchanged — still applies to all POST modifications.

### No migration

No schema change. No breaking change for old clients — the existing POST fields (label/favorite_name/address) still work the same.

---

## v2.21.0 (2026-04-17)

### Four UX improvements following user feedback

**1. Log charge: cancel button + "My location" now comes from the car**

Previously the form had no way to discard entered values — you had to navigate back and ignore browser warnings. Now: an explicit Cancel button next to "Save" which optionally prompts (only if something has actually been entered) and also clears the local timer session.

The "My location" button previously pulled `navigator.geolocation` from the smartphone — which requires HTTPS and usually failed silently, and did not reflect the charging location anyway (phone is at home on the table, the charge happened at IONITY on the A4). Now the button fetches the **last GPS position reported by the car** from `vehicle_syncs` via a new endpoint `/api/vehicle/last_gps`. Works without HTTPS. The smartphone GPS is preserved as a secondary button, but the default is now the vehicle.

**2. Operators in settings: proper table instead of a textarea + price autofill**

Instead of "Custom operators as free text" there is now one row per operator (built-in + custom) with name and price per kWh. Prices are stored as JSON in `operator_prices`. In the log-charge form, the matching price automatically fills the `eur_per_kwh` field when the operator is selected — but only if the user has not yet touched the field themselves (prevents unwanted overwrite). Same logic in the edit form.

**3. Trip log: edit stops after the fact with a 7-day guard**

Each stop cell (from/to) is now clickable and opens a modal for editing the label (Home/Work/Favorite/Other), favorite name and address. Coordinates and timestamps stay immutable — they come from the car and changes would invalidate the derived km/SoC statistics.

Entries older than 7 days require an explicit confirmation checkbox ("Entry is older than 7 days — really change?"). The check also runs server-side in `/api/parking_event/<id>` — a hand-crafted modal call without confirmation gets a 409 back. Warns with the day count and a hint about retroactive effects on the statistics.

**4. Settings → Locations: clearer operation**

The Save buttons only had a disk icon without text — easy to overlook, which explains the "missing" save button in the user's report. Now: explicit "Save" on Home and Work buttons, separate "Pick on map" button, favorites button with hint text below (Name → Button → Map), and a numbered 3-step instruction at the top of the card.

### New/changed endpoints

- `GET /api/vehicle/last_gps` — last known GPS position from the car
- `GET/POST /api/parking_event/<id>` — view/edit a stop (with 7-day guard)
- Settings POST `action=save_operators` now accepts parallel arrays `op_name[]`/`op_price[]`/`op_builtin[]` instead of one textarea blob

### Data model

No schema change. New config keys are created lazily: `operator_prices` (JSON dict).

---

## v2.20.4 (2026-04-17)

### Hotfix: Dashboard crash for charges without a cost value

A production user reported "Internal Server Error" when opening the dashboard, could no longer get into the app.

**Cause:** In [services/stats_service.py:268](services/stats_service.py#L268) the monthly statistics computation for `cost_per_kwh` only checked whether `r.kwh > 0`, not whether `r.cost` is NULL. As soon as a charge with `kwh_loaded` but no `total_cost` is in the DB (typical for PV charges or a price not yet entered), the division blows up:

```
TypeError: unsupported operand type(s) for /: 'NoneType' and 'float'
```

The dashboard handler aggregates monthly statistics on render → every request → 500.

**Fix:** Check extended to `if r.cost and r.kwh and r.kwh > 0` — when the cost value is missing, `cost_per_kwh: 0` is returned, analogous to the existing `round(r.cost or 0, 2)` one line above.

No DB migration needed. No breaking change. A single line.

Affected: all users with at least one charge where `total_cost` is NULL and `kwh_loaded > 0`.

---

## v2.20.3 (2026-04-16)

### Vehicle history: real frames per plot, fullscreen works, map also appears in cached sync

Three follow-up bugs from v2.20.1/.2 addressed after the user reported "all plots need their own frame, location also not showing yet and zoom doesn't work".

#### 1. Click → fullscreen actually works now

Cause (deeper than the ID collision in v2.20.2): `bootstrap.bundle.min.js` is loaded in [templates/base.html:106](templates/base.html) **after** `{% block content %}`. But my inline script in the vehicle-history card ran **during** content parsing and called `new bootstrap.Modal(modalEl)` immediately — at that point `bootstrap` was not yet defined. ReferenceError → rest of the IIFE aborted → no click handler, no map.

Fix: The modal is now created **lazily** on the first click via a `getModal()` helper. By then `bootstrap` is long since available. The `hidden.bs.modal` listener is attached once at the same opportunity.

#### 2. Each plot now has its own frame

The 7 charts used to be bare `<div>`s with a label + canvas in a shared `.row`. No visual separation. Now a Jinja loop over a `vh_plots` tuple list wraps each plot in its own `<div class="card h-100 vh-chart-tile shadow-sm">` with:
- **Card header** (white, narrow) with title + fullscreen icon on the right
- **Card body** with the chart canvas
- `shadow-sm` and `h-100` so heights are uniform in the row
- Whole card is the click target (`role="button"`, `tabindex="0"`, `cursor:pointer`)

The location map gets the same card styling + the geo icon in the header.

#### 3. Map also appears in Kia/Hyundai "Cached" mode

The map card was previously gated on `vehicle_history.summary.last.lat` — i.e.: only if the **very last sync** delivered GPS. Under Kia/Hyundai Cached mode the API usually does not deliver GPS, so the map was permanently missing.

Now: a new server helper in the [app.py](app.py) `dashboard` route scans the `series.lat/lon` arrays backwards and takes the **last known** GPS point. The result ends up as a `vehicle_history_last_gps` dict in the template with `{lat, lon, stale, at}`. `stale=True` when the point was not the most recent sync row → the UI then shows "last known position" behind the location label.

The Leaflet asset include in the `<head>` is now also gated on this new variable instead of `summary.last.lat`, so the assets are loaded for Cached-mode users.

#### Side note: Jinja template trap

A comment in the JS contained the literal `{% block content %}` as an explanation, which Jinja mistakenly interpreted as a block open → `TemplateSyntaxError`. Reworded the text so the parser leaves it alone. Classic "didn't see that coming" trap with template engines.

#### Verification

- `py_compile` clean on app.py
- Dashboard renders with status 200, 63k chars
- Exactly 7 `card h-100 vh-chart-tile` frames in the HTML
- `function getModal()` in the bundle, **no** eager `new bootstrap.Modal` anymore
- Scenario A (latest sync has GPS): map renders normally, no "stale" badge
- Scenario B (only earlier sync has GPS, latest does not): map renders with last-known coordinates, "last known position" label in the header
- Scenario C (no GPS at all): map block simply gone, rest of page renders without crashing

## v2.20.2 (2026-04-16)

### Hotfix: Vehicle history — ID collision broke several plots simultaneously

In v2.20.1 I named the new period dropdown `<select id="vhRange">` — but the **range chart canvas** carries the same ID `<canvas id="vhRange">`. With two identical IDs, `document.getElementById('vhRange')` returns the **first** element in the DOM: the select (in the card header, comes before the canvas). Chart.js then calls `getContext('2d')` on a select element → TypeError → the rest of the IIFE does not run:

- Range chart is not drawn (that's the chart with the broken ID)
- All charts after Range are also not drawn (IIFE aborted)
- Location map is not drawn (initialized after the chart loop)
- Click-to-fullscreen handlers are never registered (done at the very end of the IIFE) → "Enlarge doesn't work"
- Dropdown change handler is also missing

That explains the three symptoms at once: "enlarge doesn't work · range is missing · location is missing · all plots somehow hang together".

**Fix:** Renamed the select to `vhRangeSel`. Pulled the JS reference to the dropdown location along. Canvas still keeps `id="vhRange"` as expected in `CHART_DEFS`, so the render loop stays unchanged.

Automatic verification in the dashboard HTML:
- `id="vhRange"` now appears exactly once (canvas)
- `id="vhRangeSel"` appears exactly once (select)
- JS contains `getElementById('vhRangeSel')`, no longer `getElementById('vhRange')` on the dropdown path
- All 7 chart IDs are in CHART_DEFS
- Modal + 7 clickable tiles in the DOM

## v2.20.1 (2026-04-16)

### Vehicle history: click → fullscreen + period selection

Two requested usability improvements to the vehicle history card on the dashboard:

**1. Each plot is clickable → opens a fullscreen modal.**
All 7 mini charts (SoC, range, odometer, 12V, SoH, recuperation, consumption) now have a fullscreen icon hint in the top right corner and are click- (and Enter/Space-) active. A click opens a Bootstrap `modal-fullscreen` with a larger version of the same chart: thicker line, more axis ticks (12 instead of 5), grid visible, data points as small circles, tooltips with Intersect-off mode for easy hovering. ESC / click outside closes.

**2. Period dropdown in the card header row.**
New choices: **24h · 7 days · 30 days · 90 days · 1 year · All**. On change, `/api/vehicle/history?days=N&persist=1` is called via AJAX, the charts are destroyed and redrawn with the new data — loading overlay with spinner during the request. The choice is persisted in `AppConfig` under `dash_history_days`, the next page load shows the same range directly.

**Default range is now 30 days** (previously "all"). For accounts with many months of data, 30 days is more readable; anyone who wants more clicks "1 year" or "All" in the card — that then sticks for future visits too.

**Technical:**
- [app.py](app.py) new route `/api/vehicle/history?days=N[&persist=1]` with clamp on 0..10 years, calls the existing `get_vehicle_history(days=...)` — no change to the stats service needed.
- Dashboard template refactored: chart configs now live in a `CHART_DEFS` list with `id`, `field`, `color`, `fmt`, `label`. The `renderAll(series)` function destroys old chart instances (`charts[id].destroy()`) and rebuilds them, so range switches are clean and have no memory leaks.
- Fullscreen modal reuses `buildChartConfig` with a `{fullscreen: true}` flag, which enables larger font sizes, grid and points. A second chart instance is drawn on `#vhFullscreenCanvas`; on modal close it is destroyed again. Chart.js needs a visible container to measure, so `setTimeout(..., 120)` after `modal.show()`.
- 8 new i18n keys in de + en (`dash.vh_range_title`, `dash.vh_range_{1d,7d,30d,90d,365d,all}`, `dash.vh_click_fullscreen`).

**Verified:**
- py_compile clean
- Dashboard renders with dropdown + modal + 7 clickable tiles
- `/api/vehicle/history?days={1,7,30,90,365,0}` delivers the correct shape for all values (`days`, `series`, `summary`), `series` has 11 expected fields
- Unknown `days=abc` clamped to 30
- `persist=1` updates `AppConfig['dash_history_days']`
- Server render selects the saved option correctly
- No data / empty range: API returns `series=null`, JS guarded with `if (data && data.series)`, no crash

## v2.20.0 (2026-04-16)

### Automatic rollback on broken updates + dashboard update banner

Two user-requested features that belong closely together: the update experience becomes more visible (anyone not checking settings sees the new version) and safer (broken updates don't leave the user in an app that won't start).

#### 1. Automatic rollback

**Problem:** If an update introduces a bug that prevents the app from starting (migration crashes, import error, missing dependency), the user was left with a dead app and no fallback. systemd tries to restart, crashes each time, gives up — the only remedy was SSH + manual git checkout.

**Solution:** A small state-machine guard that runs on every app boot (`services/update_service.py:pre_boot_rollback_check`).

**Flow:**
1. Before every update file-swap, a **backup of the files to be overwritten** is created in `updates/backup_pre_v<OLD>/`, plus an `UPDATE_PENDING.json` marker with old/new version, backup path and attempt counter.
2. On app boot, `pre_boot_rollback_check()` reads the marker. Three cases:
   - **No marker** → normal boot, nothing to do.
   - **Marker present, `attempts < 3`** → bump the counter, start a verification timer that deletes the marker after 60 seconds of successful uptime.
   - **Marker present, `attempts >= 3`** → rollback: swap the backup back, write `LAST_ROLLBACK.json`, `os._exit(0)` — supervisor restarts with the old code.
3. Second line of defense: after the restart, `updater_helper.py` watches port 7654 for 60 seconds for binding. If it doesn't → direct rollback without waiting for the boot counter.

**Why 3 attempts instead of 1?** Transient errors (port briefly occupied, race on sqlite open) should not falsely trigger a rollback. Only when **three** starts in a row fail before the 60s timer fires is the new version truly broken.

**Platform-agnostic:** The mechanism needs nothing but a supervisor that restarts on crash. Works under systemd (`Restart=always`), under macOS Terminal+nohup, under Windows (if anyone uses that).

**Data-safe:** `data/`, `venv/`, `.git/`, `logs/`, `updates/` are never touched by the backup/restore. The user's SQLite DB stays untouched no matter what happens.

**Manually confirmed with an end-to-end simulation:**
- Real Flask app copied into a temp dir
- Backup created, `app.py` replaced with a broken version where `create_app → RuntimeError`
- Three boot attempts each run into the exception, counter goes 1, 2, 3
- Fourth boot triggers rollback: `app.py` restored, marker gone, `LAST_ROLLBACK.json` written
- Afterwards the app boots successfully again. DB file size unchanged the whole time.

**Test suite (18 tests across 4 scenarios, all green before release):**
- `/tmp/test_rollback.py`: 10 tests of the decision logic (no marker, attempts 1→2→3, rollback fires, missing backup, corrupt JSON, read/clear API, backup pruning)
- `/tmp/test_helper_rollback.py`: 5 tests of the duplicated backup/restore paths in the helper + port watch
- `/tmp/test_e2e_rollback.py`: real Flask-app boot simulation with a deliberately broken `create_app`
- API + template smoke test: `/api/update/last-rollback` GET/DELETE, settings banner rendering

#### 2. Dashboard banner for available updates

At the top of the dashboard there are now two banners filled in via JS/AJAX after load:

- **Update banner** (yellow, refresh icon): appears when `/api/update/check` reports a new version. Shows "New version available v2.X.Y". **Click jumps directly to `/settings#updaterCard`** — the app-info card now has the anchor ID and the browser scrolls there automatically.
- **Rollback banner** (blue): only appears once if the app automatically reverted to the old version on the last boot. Explains from/to which version. Dismissible with "X" button — `DELETE /api/update/last-rollback` clears the `LAST_ROLLBACK.json`.

The update-check response is cached in `sessionStorage` for 30 minutes so clicking between pages does not call `/api/update/check` on every page load.

**Settings page** additionally gets:
- Anchor ID `updaterCard` for the deep link from the banner
- Permanent hint under the buttons: "Before every update, a backup is created. If the new version doesn't come up, it automatically reverts to the previous one."
- Info box with details if a `LAST_ROLLBACK.json` exists

#### Technical

- New file [services/update_service.py](services/update_service.py) — single source of truth for the decision logic (`MAX_ATTEMPTS=3`, `VERIFICATION_DELAY_S=60`).
- [updater.py](updater.py) `_inline_swap` (systemd path): before the file swap, `create_pre_update_backup()` + `write_pending_marker()` are called.
- [updater_helper.py](updater_helper.py) (non-systemd path): duplicated stdlib-only implementation of the same backup/restore paths plus port watch after restart. Duplication intentional — the helper must run even if the venv is broken.
- Pre-boot check as the first statement in [app.py:create_app()](app.py) — BEFORE `db.create_all()`, because a broken migration is exactly the kind of thing that should trigger a rollback.
- At most 3 backups are kept in parallel (oldest pruned by mtime).
- 5 new i18n keys (de + en): `dash.update_available_title/hint`, `dash.rollback_title`, `set.app_last_rollback_title`, `set.app_rollback_safety_hint`.

**Important note about the first rollout:** This release v2.20.0 brings the protection mechanism. That means concretely: **the update FROM v2.19.x TO v2.20.0 is not yet protected by rollback** (the old v2.19.x updater does not know about the backup step yet). From v2.20.0 → v2.20.1 onwards the mechanism kicks in automatically on every update.

## v2.19.2 (2026-04-16)

### CSV import preview: see what happens before it happens

Previously the import was a leap into the unknown: upload, choose mode, click — and hope that the columns were recognized correctly and nothing important went wrong. Now there is a preview step.

**Workflow:**
1. User chooses CSV + mode → clicks **Preview** (no longer direct Import)
2. Browser fetches `POST /api/import/preview` via AJAX — the backend analyses the file without importing it and returns structured JSON
3. UI renders:
   - **Info row**: detected delimiter, whether a header was detected, how many rows are already in the DB
   - **Column table**: each CSV column with index, header name, auto-detected mapping (as a dropdown, **changeable**), and a sample value
   - **Missing app fields**: which of our logical fields (e.g. operator, charge location) the CSV does not contain — these remain empty
   - **Summary**: total rows / new / updated / duplicates / empty / errors
   - **Sample rows** (first 20) with an action badge per row (`new`, `update`, `duplicate`, `empty`, `error`)
   - **Error list** with row numbers, if any occurred
4. User can **change the column mapping via dropdown** if auto-detection mapped a column incorrectly. The overrides end up in a hidden `column_override` form field.
5. Satisfied → **Import** button (the previous one) — the POST carries the `column_override` along and applies it during the real import.

**Architecture:**
- Refactor in [import_gsheet.py](import_gsheet.py): shared helpers `_analyze_csv`, `_parse_one_row`, `_classify_row`. Both `preview_csv_data()` (new function, DB-read-only) and `import_csv_data()` (commit path) go through the same code path, so the preview is guaranteed to show the same result the import will later produce.
- New route endpoint `/api/import/preview` (POST multipart form) → JSON with columns, samples, summary, errors.
- `import_csv_data(column_override=...)` now optionally accepts an override dict `{logical_field: col_index}` that patches auto-detection. `null` unmaps a field.
- The POST `action=import_csv` in the settings handler also parses `column_override` as JSON from the form and passes it through.
- Settings template gets JS that AJAX-fetches the preview, renders a complete UI (tables + badges + dropdowns), and on dropdown change writes a correct `column_override` JSON back into the hidden field.
- 49 new i18n keys in de + en (preview labels, action labels, and user-friendly field labels like "Operator" instead of `operator`).

**Verification:**
- Preview unit test with 3-row CSV (2 valid, 1 bad date) → summary correct, samples correct, unmapped CSV columns detected
- Column-override unit test: CSV with "My Special Field" header, auto = None → override to `operator` → correctly parsed as operator
- End-to-end API test: `POST /api/import/preview` returns valid JSON with all fields
- End-to-end import test: upload with `column_override='{"date":0,"operator":1,"kwh_loaded":2}'` through `/settings` → data correctly saved with mapped operator
- Regression: existing import without override keeps working (dedup kicks in, import counts correct)

## v2.19.1 (2026-04-16)

### Fix: Vehicle sync crash "Object of type DailyDrivingStats is not JSON serializable"

The enriched `raw_data` dump from v2.19.0 could not serialize the Kia/Hyundai `daily_stats` field (a list of `DailyDrivingStats` objects from the SDK).

**Root cause**: My introspection check in [connector_hyundai_kia.py:_dump_vehicle](services/vehicle/connector_hyundai_kia.py) tested serializability with `json.dumps(val, default=str)` — but `default=str` silently stringifies **every** unknown object and the check always passed. What got saved was then the original object; only when `json.dumps(raw_data)` was later called without the default argument did it blow up.

**Fix**: The introspection now does a real round-trip `json.loads(json.dumps(val, default=str))` — which produces a truly JSON-safe copy (nested `DailyDrivingStats` → string repr). As a belt, all five call sites of `json.dumps(raw_data)` (in `services/vehicle/sync_service.py` and four places in `app.py`) additionally get `default=str`, so a future regression doesn't crash the sync again.

Regression-tested with a mock vehicle that carries `daily_stats = [DailyDrivingStats(...), …]` plus a nested dict with objects in it → dump now fully JSON-safe, no more exceptions.

## v2.19.0 (2026-04-16)

### Big update: CSV import data safety, raw-data viewer, complete edit page, operator dropdown

Production release — every feature was verified with a Python syntax check, migration test, template smoke test and end-to-end unit tests for the import logic before tagging.

#### 1. CSV import is now safe and tolerant

The old importer [import_gsheet.py](import_gsheet.py) was **position-based** and had only one mode (`replace=True` → `DELETE FROM charges`, then re-insert). That meant: **charges manually added after the fact were simply deleted on re-import**. For a production tool users actively rely on, that's a data loss risk.

New:

- **Columns are detected by header**, not by position. Fuzzy matching (case-insensitive, typos via `SequenceMatcher` ratio ≥ 0.82) against an alias table: `Datum` / `date` / `tag` / `day` all hit the same logic, likewise `EUR/kWh` / `€/kWh` / `preis`, `Uhrzeit` / `zeit` / `hour`, `Anbieter` / `provider` / `cpo` / `betreiber`, etc.
- **Delimiter is autodetected**: semicolon (our own export), comma (Google Sheet), tab, pipe. The character with the highest median column count across the first 5 rows wins.
- **Date format is autodetected**: `YYYY-MM-DD`, `DD.MM.YYYY`, `MM/DD/YYYY` (Google Sheet US), and as fallback `DD/MM/YYYY`.
- **Legacy fallback**: if no header row is found (Google Sheet export starts directly with date rows), the old position-based mapping runs.
- **Four import modes** instead of one boolean:
  - `skip` (default) — rows with the same `(date, charge_hour, kwh_loaded)` as existing entries are skipped. **Manual data is never overwritten.**
  - `update` — no duplicate is created, but if the CSV has fields that are empty in the existing entry (e.g. operator or location), they are filled in. Existing values are left untouched.
  - `append` — everything is inserted, including exact duplicates. For advanced users.
  - `replace` — the old nuclear behaviour. Now shows a red warning box with a mandatory checkbox (`replace_confirm`). Before the delete, **a DB backup is automatically written** to `data/backups/pre_import_YYYYMMDD_HHMMSS.db`; the last 5 backups are retained.
- **Export is lossless again**: the own CSV export (`/api/export/csv`) now contains all fields including time, odometer, operator, location, lat/lon. A round trip (export → re-import in skip mode) leads to 0 new entries and 0 errors — tested with the live DB (474 entries).

#### 2. "Edit entry" finally shows all fields

The old [edit.html](templates/edit.html) was incomplete — neither location nor operator were shown, and the backend POST handler in [app.py:edit_charge](app.py) ignored the fields even if they were set in the input form (data was lost on every edit).

- All location fields (name, lat, lon) are now on the edit page
- **Inline Leaflet map picker** (like in settings): "Map" button unfolds an OSM map, click sets the marker position, marker is draggable, coordinates are written live into the lat/lon fields
- Quick buttons "Home"/"Work" take the coordinates from settings
- Backend saves `location_name`, `location_lat`, `location_lon`, `operator`

#### 3. Operator field (CPO) on every charge

New column `operator` (VARCHAR(64), nullable) on the `charges` table — migration runs automatically on first start after update via `ALTER TABLE`, idempotent.

- Input form and edit page have a `<datalist>` field with 19 built-in operators (IONITY, EnBW mobility+, Aral pulse, Tesla Supercharger, Shell Recharge, Allego, Fastned, Elli (VW), EWE Go, Maingau, Lidl, Kaufland, Aldi Süd, REWE, Mer, Stadtwerke, Home / private, Work, Other). The user can type freely or choose from the list.
- New settings card **"Charging station operators"** with a textarea for custom entries (newline- or comma-separated). Custom entries appear in addition to the built-in list. Stored as JSON under AppConfig key `custom_operators`.
- History table shows operator + location as a small second line under the date (`…` if too long, full text in tooltip).

#### 4. Raw-data viewer for all vehicle brands

New routes `/vehicle/raw` (list of all syncs) and `/vehicle/raw/<id>` (details of one sync row). Reachable via a "View raw data" button in the vehicle API card as soon as a brand is configured.

- Detail page shows **all normalized fields** (as stored in the DB) above and **the complete raw API dump** as pretty-printed JSON with a scroll container + copy-to-clipboard button.
- `raw_data` of the Kia/Hyundai and VAG connectors was expanded from `{'vin': …}` to **full introspection**: all public, JSON-serializable attributes of the Vehicle object end up in the dump (primitive types directly, `datetime` → ISO string, nested objects stringified with a length cap). That's what makes the viewer useful in the first place.
- **SoH banner for Kia/Hyundai**: if `battery_soh_percent > 100` is in a snapshot, a blue info box appears explaining why — the API measures against the factory-released usable capacity, while the battery still has physical reserve. New batteries typically show 110–125 %, the value drops with ageing towards 100 %.

#### 5. Migrations & backwards compatibility

- `charges.operator` is idempotently added via `ALTER TABLE ADD COLUMN operator VARCHAR(64)` on the first start with v2.19.0. Existing rows have `operator = NULL`, which is handled consistently everywhere (history shows nothing, CSV export writes empty, edit page renders as an empty field).
- The old `replace=True` parameter to `import_csv_data()` still works (maps to `mode='replace'`), so existing callers don't break.
- i18n: 62 new keys in `de.json` and `en.json` — both files have identical key sets.

#### Verification

Before commit:

- `python -m py_compile` on all changed Python files — clean
- CSV import unit tests with 6 format variants (semicolon+header, re-import dedup, update mode manual-protection, legacy comma-no-header, ISO-date+tab, replace-with-backup) — all green
- App boot test: migration runs, `charges.operator` exists, all core routes return 200
- Edit POST round-trip: operator + location are persisted
- Raw viewer: handles invalid/null raw_json gracefully
- CSV round-trip: own export (474 rows) → re-import in skip mode → 0 new, 0 errors

## v2.18.3 (2026-04-16)

### Fix: Hyundai Selenium waited for a non-existent button even though the login chain was already through

Screenshots from the user showed the cause of the 5-min timeout: **The browser lands on Hyundai directly on the final URL** `prd.eu-ccapi.hyundai.com:8080/api/v1/user/oauth2/token?code=...&state=ccsp&login_success=y` — that is, with a valid CCSP code in the address bar. But Selenium was waiting for the CSS selector `button.mail_check, button.ctb_button`, which does not exist at all on this JSON response page. Result: 300 seconds of idling despite successfully obtained code.

The research agent verified against the upstream script `hyundai_kia_connect_api/Hyundai Token Solution/hyundai_token.py` ([upstream repository](https://github.com/Hyundai-Kia-Connect/hyundai_kia_connect_api); that folder no longer exists there): the selectors `button.mail_check`/`button.ctb_button` **are not in the upstream code**. Upstream uses a terminal `input("Press ENTER after login is complete...")` gate, no Selenium wait. So the selectors were a homegrown construction that searched on a page the browser had long since left.

Fix: Instead of waiting for a CSS selector, we now wait on the **URL pattern** — either the browser lands directly on the `redirect_final` host (Hyundai: auto-chain via session cookies) or on the `login_redirect` host (Kia: intermediate landing on kia.com, after which step 2 is needed). The logic distinguishes the two cases and jumps directly to code extraction when the chain is already through, or performs the second `driver.get()` otherwise. Kia's `a[class='logout user']` selector stays as an additional trigger for the oneid flow.

Second fix in the same pass: the manual paste-URL validation rejected URLs with `login_success=y` as "step 1" — but `login_success=y` also appears in the final `prd.eu-ccapi` URL. Now the distinction is made only by **host** (`ctbapi.hyundai-europe.com` = step 1, otherwise accepted).

## v2.18.2 (2026-04-16)

### Fix: Step-2 URL with unencoded redirect_uri triggers 400 Bad Request

Clicking the Step-2 link in the manual instructions produced "400 Bad Request — Invalid request". Cause: the `redirect_uri` query parameter contained an unencoded `https://...:8080/api/v1/user/oauth2/token`. If you send the URL through Selenium's `driver.get()`, Chromium normalizes it automatically — but on an `<a href>` click from the UI, the browser sends the URL raw, and Hyundai's OAuth server is strict enough to reject the request.

Fix: `get_manual_step2_url()` now uses `urllib.parse.quote(cfg['redirect_final'], safe='')` for the `redirect_uri` value. The same URL is used in the Selenium path (`_do_fetch`) too — previously this path had a separate builder, which was risky for future changes. Now one builder, one source of truth.

## v2.18.1 (2026-04-16)

### Manual token flow: 3-step instructions with clickable step links

The user pasted the **ctbapi URL** in the manual paste flow (Stage 1, the login result with `?code=...&login_success=y`). The code there is issued for `peuhyundaiidm-ctb` — the token endpoint rightfully says "code is not exist in redis" because it is not known for the API client `6d477c38-...`. But that message doesn't help the user at all.

Two improvements:

**1. ctbapi URL is explicitly intercepted.** `exchange_manual_url()` now checks `'ctbapi.hyundai-europe.com' in url` or `'login_success=y' in url` and returns a clear message: "This is the login URL (stage 1), not the final token URL (stage 2). Next step: open this URL in the same browser...".

**2. UI shows 3-step instructions with clickable links.** When the user expands the "Manual" details, the page loads via `GET /api/vehicle/token/manual/step_urls?brand=...` the two step URLs:
- **Step 1**: login URL → user opens in their own browser, logs in
- **Step 2**: CCSP authorize URL → user opens *in the same browser*. Due to the IdP session cookie from step 1, this URL automatically redirects via 302 to the final URL with `?code=Y` (the correct CCSP code)
- **Step 3**: user copies the final URL from the address bar and pastes it in

Both links are directly clickable (`target="_blank"`), the placeholder in the paste field is dynamically set to `prd.eu-ccapi.hyundai.com:8080/.../token?code=...` (Hyundai) or `.../redirect?code=...` (Kia).

## v2.18.0 (2026-04-16)

### Manual URL paste as fallback for Kia/Hyundai token + better InvalidSessionId message

Two topics:

**1. InvalidSessionIdException handling.** If the user closes the browser window in noVNC during the Selenium flow (or Chromium crashes), Selenium throws `InvalidSessionIdException` with a long stack trace. Previously the raw stack trace ended up in the UI. Now: specific detection of the error plus friendly message "Browser session ended. Please do not close the browser window while the token is being fetched."

**2. Manual paste fallback.** If Selenium crashes, hangs or gets killed by the user for any reason, previously the whole process had to be restarted. New: under the "Fetch token" button there is a collapsible `<details>` element "Manual fallback: paste URL with code". Workflow:
1. User opens Kia/Hyundai login in their own browser (Mac/iPhone, wherever)
2. Logs in, lets the flow run through, lands on the URL with `?code=...` (for Hyundai: `prd.eu-ccapi.hyundai.com:8080/.../oauth2/token?code=...`)
3. Copies the URL from the address bar
4. Pastes it into the new text field in the app, clicks "Fetch token from URL"
5. App extracts the code via regex, POSTs to the token endpoint, saves the refresh token in the password field

Completely independent from the Selenium path, also works when Chromium/noVNC are down, ARM hosts where ChromeDriver has issues, etc. New route `POST /api/vehicle/token/manual`, new function `exchange_manual_url()` in `token_fetch.py`. 3 translation keys per language.

## v2.17.7 (2026-04-16)

### Hyundai token fetch: missing 2nd authorize step (final fix)

After verbatim comparison with two working upstream scripts (`Hyundai%20Token%20Solution/hyundai_token.py` by the library authors and `RustyDust/bluelinktoken.py`) it was clear: the CTB flow has **two authorize steps**, just like Kia. My code never did the second step.

**The actual flow:**
1. User logs in via `login_client_id=peuhyundaiidm-ctb` → browser lands on `ctbapi.hyundai-europe.com/api/auth?code=X`. `button.mail_check` / `button.ctb_button` appears — that's where the browser stops.
2. The script must **programmatically** navigate to a second authorize URL: `idpconnect-eu.hyundai.com/.../authorize?response_type=code&client_id=6d477c38-...&redirect_uri=prd.eu-ccapi.hyundai.com:8080/.../oauth2/token&state=ccsp`. Thanks to the IdP session cookie from step 1, this URL immediately 302-redirects to the final URL with the CCSP code Y.
3. Extract code Y, exchange for token.

In v2.17.2 I mistakenly replaced the CSS selector wait with a URL wait on prd.eu-ccapi — but the browser never navigates there by itself, hence the "permanent hang". Now: CSS wait → driver.get(redirect_url) → 15-second poll on URL match. The entire CTB special case is gone, Kia and Hyundai now run through the same code path.

## v2.17.6 (2026-04-16)

### Fix: Hyundai token fetch — wait for CCSP code, not for ctbapi code

Revert of v2.17.5 plus root cause. The Hyundai CTB flow has **two codes** in the redirect chain:
1. `ctbapi.hyundai-europe.com/api/auth?code=X` — code for `client_id=peuhyundaiidm-ctb` (the login client). This code does NOT belong to the token POST.
2. Then a server redirect to `prd.eu-ccapi.hyundai.com:8080/.../oauth2/token?code=Y` — Y is the CCSP code for `client_id=6d477c38-...` (the API client). This is the code the token endpoint expects.

In v2.17.4 I loosened the URL check to "contains `code=`" — Selenium consequently grabbed code X from ctbapi. My v2.17.5 attempt with `redirect_uri=ctbapi` on the token POST failed because the API client does not have ctbapi registered as a redirect at all (→ "Invalid redirect uri").

Correct fix:
1. Wait condition reverted to **URL contains `prd.eu-ccapi.hyundai.com` AND `code=`**. So Selenium waits for the second redirect and gets the correct CCSP code Y.
2. Token POST again uses **`redirect_uri=redirect_final`** (matching the URL against which the CCSP code was issued). v2.17.5 branching rolled back.
3. Error message on wait timeout now explicitly shows which URL was reached, so in a log case we can immediately see whether it got stuck on a third redirect host.

Kia (oneid, 2-step authorize) unchanged.

## v2.17.5 (2026-04-16)

### Fix: Hyundai token POST uses wrong `redirect_uri`

Hyundai token endpoint returned 400 with `"Mismatched token redirect uri. authorize: https://ctbapi.hyundai-europe.com/api/auth token: https://prd.eu-ccapi.hyundai.com:8080/api/v1/user/oauth2/token"`. OAuth2 requires that the `redirect_uri` parameter on token exchange is **exactly** the same as on the preceding authorize request.

My code blindly used `cfg['redirect_final']` for the POST — that's correct for Kia (whose second authorize step actually runs with `redirect_final` as redirect_uri), but not for Hyundai CTB. Hyundai has only **one** authorize step with `redirect_uri=login_redirect` (`ctbapi.hyundai-europe.com/api/auth`). The browser subsequently lands on `prd.eu-ccapi.hyundai.com:8080/.../oauth2/token?code=...` (that's the CTB display URL), but the code was issued by idpconnect against `ctbapi...`.

Fix: on the token POST, decide per flow — `ctb` → `login_redirect`, `oneid` (Kia) → `redirect_final`. Kia stays byte-for-byte the same.

## v2.17.4 (2026-04-16)

### Hyundai token fetch: URL match more robust + better error messages

Two fixes in one release:

**1. URL match relaxed.** In v2.17.2 the wait required the final URL to start with `https://prd.eu-ccapi.hyundai.com` **and** contain `code=`. In practice the browser sometimes lands on `ctbapi.hyundai-europe.com/api/auth?code=XXX` instead of directly on prd.eu-ccapi depending on the flow variant — my match did not accept that and ran until the 5-minute timeout. Now it suffices: URL contains `code=`, no matter on which host.

**2. Empty error messages resolved.** The user reported a red "message:" display without further text next to the token button — that was either a Selenium `TimeoutException` with an empty message, or a swallowed exception body. All error paths in the token fetch flow now explicitly return `{type}: {message}`, plus context (last URL on timeout, HTTP body on token POST error, etc.). On a completely empty `str(e)` the code falls back to the exception type name. Additionally, the complete traceback is logged on the server (`journalctl -u ev-tracker.service`) so server-side diagnosis is also possible.

Kia path unchanged.

## v2.17.3 (2026-04-16)

### Fix: VAG connector — import path for the CarConnectivity class

In `carconnectivity >= 0.11` the `CarConnectivity` class is no longer in the top-level package but in the submodule `carconnectivity.carconnectivity`. The old import `carconnectivity.CarConnectivity(...)` threw: `module 'carconnectivity' has no attribute 'CarConnectivity'` — which only became visible at all with v2.17.1 (the error-surfacing fix); in v2.17.0 and earlier, the generic "check username and password" flash hid the actual error.

Fix: Import with fallback — first try the new submodule, then the old top-level import. Works on both library versions.

## v2.17.2 (2026-04-16)

### Fix: Hyundai token fetch hangs in Selenium wait

v2.17.0 waited for `button.mail_check` or `button.ctb_button` as the "login detected" condition for Hyundai — selectors from the RustyDust script, but they sit on an intermediate confirmation page that Hyundai apparently **skips** in some flows. The browser lands directly on `prd.eu-ccapi.hyundai.com:8080/api/v1/user/oauth2/token?code=XXX` and shows the JSON body `{"result":"E","data":null,"message":"url is not defined"}` — which is, incidentally, **not an error** but the expected end state (the server strips the `code` query param when rendering). But Selenium kept waiting for buttons that never come, and ran into the timeout after 5 min.

Fix: per-flow logic in `_do_fetch()`. For the CTB flow (Hyundai), don't wait on DOM elements but on the URL change — as soon as `driver.current_url` starts with `prd.eu-ccapi.hyundai.com` and contains `code=`, the login is through. Selenium extracts directly from the URL and skips the separate `driver.get(redirect_url)` step (which Hyundai already performs itself in the CTB flow). The Kia oneid flow stays 1:1 as before: CSS wait on `a.logout.user`, then manual navigation to the CCSP authorize endpoint.

## v2.17.1 (2026-04-16)

### Fix: VAG (VW/Skoda/Seat/Cupra/Audi) shows the real error instead of generic "check password"

VW Group's identity server (`identity.vwgroup.io`) regularly — after password changes, T&C updates or new data protection provisions — requires **renewed acceptance** by the user. The CarConnectivity library throws in that case an exception with the exact URL to accept (`Try visiting: https://identity.vwgroup.io/...`). Previously `VAGConnector.test_connection()` silently discarded this exception with `except Exception: return False` and the app flashed the generic "Connection failed. Check credentials." — whereupon every user naturally thought the username/password was wrong, which then triggered login throttling on testing.

Fix: `test_connection()` no longer catches the exception, lets it propagate to the app route, which outputs it with `flash.error` in the flash message — including the consent URL. `authenticate()` (used for the background sync) stays defensive and now additionally saves `self._last_error` as a hint for log analysis.

**User-side**: if the error comes up again, the flash message now contains the URL the user needs to open in a browser, log in and click the consent. Then the Skoda/VW/Audi/Seat/Cupra connection works again.

## v2.17.0 (2026-04-15)

### Hyundai refresh token: correct OAuth URLs (CTB flow)

The "Fetch token" button now works for Hyundai EU too. Background: in v2.16.0 and earlier, `services/vehicle/token_fetch.py` simply copied the Kia configuration for Hyundai and only swapped the domain — which could never work because Kia and Hyundai EU use **completely different OAuth flows** even though they both belong to the same parent company and build on the same `hyundai_kia_connect_api` library.

**The differences:**

| Field | Kia EU (oneid) | Hyundai EU (CTB) |
|---|---|---|
| Flow | oneid/online-sales on kia.com | CTB (Connected Car Telematics Business) on ctbapi.hyundai-europe.com |
| `login_client_id` | `peukiaidm-online-sales` | `peuhyundaiidm-ctb` |
| `login_redirect` | `www.kia.com/api/bin/oneid/login` | `ctbapi.hyundai-europe.com/api/auth` |
| `state` | Base64-URL + `_default` suffix | Short country code + `_` (e.g. `EN_`) |
| `redirect_final` | `.../oauth2/redirect` | `.../oauth2/token` |
| `client_secret` | Literal string `"secret"` | Real 48-character key `KUy49Xx...` |
| User-Agent | Mobile Android | Desktop Chrome |
| Extra authorize params | none | `connector_client_id`, `captcha=1`, `ui_locales`, `nonce` |

The old config had six out of seven fields wrong — only `client_id` was correct. The token exchange also always failed on the hard-coded `client_secret: 'secret'` because Hyundai's endpoint returns 401 on a wrong secret.

**Fix:**

- `services/vehicle/token_fetch.py` — `BRAND_CONFIG['hyundai']` completely replaced, `BRAND_CONFIG['kia']` explicitly given `client_secret: 'secret'` (previously hard-coded, now consistent). New field `user_agent` per brand (mobile for Kia, desktop for Hyundai, both retain the `_CCS_APP_AOS` suffix that bypasses the "use the app" block). New field `flow` per brand as discriminator. New helper function `_build_login_url(cfg)` builds the login URL per flow — CTB needs `connector_client_id`, `captcha=1`, `ui_locales` etc., which the Kia oneid flow doesn't know at all. The token exchange POST now pulls `cfg.get('client_secret', 'secret')` instead of the hardcoding.
- `services/vehicle/connector_hyundai_kia.py` — docstring updated, both connectors (Kia + Hyundai) again share the refresh token flow, but still have separate `credential_fields()` overrides for clean labels.
- `templates/settings.html` — `updateVehicleFields()` back to `isKiaHyundai` for the token-hint section and the refresh-token label. Hyundai users see the "Fetch token" button again (it was mistakenly hidden in v2.16.2, because at the time I thought Hyundai worked with password login).

**Sources**: two independent working scripts from the hyundai_kia_connect_api community (Hyundai Token Solution subfolder in the upstream repo + RustyDust/bluelink_refresh_token) confirm all values identically. Plus the library source itself (`KiaUvoApiEU.py`) with `CCSP_SERVICE_ID` and `CCS_SERVICE_SECRET` as runtime constants — they are validated on every subsequent API call, so guaranteed to be current.

The Kia flow stays **1:1 unchanged** except for the extraction of `client_secret` into the config — the working path is not touched.

## v2.16.2 (2026-04-15)

### Hyundai: login with password + PIN instead of refresh token

Until now, the app required a refresh token for both Kia and Hyundai (both ran through `CREDENTIAL_FIELDS` with the label "Refresh token"). For **Kia EU** that has been mandatory since 2025 because reCAPTCHA blocks direct password login, but for **Hyundai EU** the classic flow with email + password + 4-digit PIN still works.

Fix: split credential_fields per brand.

- `services/vehicle/connector_hyundai_kia.py` — two separate lists: `KIA_CREDENTIAL_FIELDS` (refresh token, help text refers to the token fetch button) and `HYUNDAI_CREDENTIAL_FIELDS` (normal password field). Both connector classes override `credential_fields()` with their own list.
- `templates/settings.html` — frontend logic in `updateVehicleFields()` splits `isKiaHyundai` into `isKia` and `isHyundai`. Token-hint section and "Refresh token" label now only for Kia (and Tesla) — Hyundai shows a normal "Password" field, no "Fetch token" button.
- Kia flow stays **exactly** as it is (untouched, works).

If Hyundai EU enables reCAPTCHA at some point too, this will surface with an auth attempt error and we'll have to push Hyundai into the token flow. For now user + password is enough.

## v2.16.1 (2026-04-15)

### Fix: /api/system/updates/status crashes on permission-denied on UU log

`/var/log/unattended-upgrades/unattended-upgrades.log` is by default `root:adm` with mode 640 — the ev-tracker user cannot read it. In v2.16.0 my code caught `PermissionError` only on `open()`, but not on the preceding `.is_file()` on the Path object (which also blows up on a 640 directory). Result: 500 on the status route, the card stayed at "Status is being loaded…".

Fix: `.is_file()` removed entirely, instead direct `open()` with a broad `except (FileNotFoundError, PermissionError, OSError)`. If the log is unreadable, the card just shows "never" as the last run — that's not an error, because the `pending_count` from the dry-run delivers the current info anyway.

## v2.16.0 (2026-04-15)

### System updates (Debian security-only) in the settings menu

New settings card "System updates (security)" between notifications and backup. Debian security updates can now be manually checked, installed from the browser, and a required reboot can be triggered — with minimal attack surface.

**Design decision: strict security-only.** No full apt access from the web UI. Reason: whoever cracks the web login would otherwise effectively get root on the OS (apt can install arbitrary packages + run post-install scripts as root). Instead, on the VM the Debian standard tool `unattended-upgrades` is set up, which pulls exclusively from `${distro_id}:${distro_codename}-security`. The sudoers rule allows the ev-tracker user exactly **one** command: `/usr/bin/unattended-upgrade -v`. An attacker with web login can at best trigger a security patch run — not install any package of their choice.

**New features:**

- Card shows: number of available security patches, date of last automatic run, "reboot required" warning banner when `/var/run/reboot-required` is present
- "Install security updates now" button starts `unattended-upgrade -v` in a background thread. The UI polls the status every 2.5 s and shows the log live.
- "Restart now" button only appears when a reboot is needed, with double confirmation (user has to re-enter the LUKS passphrase after boot)
- Unattended-upgrades continues to run normally on its own via Debian's `apt-daily.timer` and `apt-daily-upgrade.timer` — the UI is only the manual override plus status display

**Technical:**

- `services/system_update_service.py` — encapsulates reading the UU log (`/var/log/unattended-upgrades/unattended-upgrades.log`), counting pending updates (via `unattended-upgrade --dry-run -v`), the background thread runner for apply, and the reboot scheduler. State lives in a thread-safe module dict, no DB entry needed.
- `app.py` — new routes: `GET /api/system/updates/status`, `POST /api/system/updates/apply`, `POST /api/system/reboot`. All three behind the auth guard.
- `templates/settings.html` — new card plus a separate `<script>` block (following the same pattern as the notify card in v2.15.2, so a JS error higher up doesn't kill the sysupd handlers)
- **19 new translation keys** (`set.sysupd_*`) in all 6 languages

**Setup on the VMs (paste block as root):**

- `apt install -y unattended-upgrades` if missing
- Enable `/etc/apt/apt.conf.d/20auto-upgrades` (`APT::Periodic::Update-Package-Lists "1"; APT::Periodic::Unattended-Upgrade "1";`)
- Check `/etc/apt/apt.conf.d/50unattended-upgrades`: `${distro_id}:${distro_codename}-security` must be active, other origins must stay commented
- Add sudoers lines: `/usr/bin/unattended-upgrade -v`, `/usr/bin/unattended-upgrade --dry-run *`, `/sbin/shutdown -r now`

## v2.15.2 (2026-04-15)

### Fix: Notify card handlers no longer ran at all

v2.15.1 removed the `<form>` and switched the save button to `type="button"`. That prevented the reload, but now **nothing** happened on click — the button did not respond. Safari console confirmed: button element exists, but the click handler was not attached. That means: the IIFE did not run through to the `addEventListener`.

Cause likely: in the large `<script>` block of `settings.html`, Leaflet, location map and various forms run higher up. An error somewhere earlier blocked the parse of the notify IIFE in Safari. Backup form happened to still be OK (maybe a different code path), notify not.

Fix: the notify handler was pulled completely out of the large script and now runs in **its own `<script>` block at the end of the page**. No IIFE pyramiding, no Promise-based `.then()` instead of `async/await` (in case Safari has an edge case there), explicit `credentials: 'same-origin'` in the fetch calls, plus console.log at strategic points (`[notify] init start`, `[notify] handlers attached`, `[notify] save click`) so at the next problem, one immediately sees in the console what's happening.

## v2.15.1 (2026-04-15)

### Fix: Notifications card did not save

In v2.15.0 the notifications card was built as a real `<form>` element with a `<button type="submit">`. For reasons not yet understood, the JS submit handler did not fire in Safari (probably an ordering problem with a preceding IIFE in the same `<script>` block which in certain cases aborts further parsing). Effect: on click on "Save", the browser did a native form submit (GET without body), the page reloaded, the fields were empty again — even though the backend code and routes worked fine (verified directly via fetch from the DevTools console: POST and GET return `{ok:true, ...}`).

Fix is pragmatic rather than surgical: `<form>` → `<div>`, `<button type="submit">` → `<button type="button">` with a direct click handler. No more form-submit event = no possible reload, no matter what else happens in the script. Functionally identical, just without the hidden reload trap.

## v2.15.0 (2026-04-15)

### Push notification on VM restart (ntfy.sh)

The VMs on the NAS come back up automatically after a reboot (power outage, NAS update, manual restart), but the LUKS volume is sealed afterwards — the user has to manually open the unlock page in the browser and enter the passphrase. Problem: without a back channel, the user only notices that when he next opens the app. This version builds a lightweight push channel via **ntfy.sh**:

- New settings card **"Notifications"** (between access protection and backup). Checkbox to enable, field for the ntfy topic name, optional custom ntfy server, save and test button. The topic name is freely chosen; it is the only "secret" of the push channel — the UI explicitly notes to choose a hard-to-guess name.
- The user installs the free **ntfy app** (iOS/Android), subscribes to the same topic name there — done. No account, no server, no fees.
- **Config lives outside the LUKS volume** at `/var/lib/ev-tracker/notify.json`. That's important because the unlock helper (`ev-unlock-web`) runs exactly when LUKS is sealed — it could not read any config from the app DB. The folder is owned by `ev-tracker:ev-tracker` with mode 0750, so neither sudo nor root is needed. Trade-off: the topic name is in plaintext outside the encryption. Whoever has root on the VM can read it — but whoever has root has already won anyway, so that's acceptable.
- Technical: `services/notify_service.py` encapsulates reading/writing the JSON file (with fallback to `data/notify.json` for local development) and the actual HTTP POST via `urllib.request` — no curl, no additional dependency. New routes `GET/POST /api/settings/notify` (load/save config) and `POST /api/settings/notify/test` (test message).
- **15 new translation keys** per language in all 6 languages (`set.notify_*`).

**Setup on the VMs (paste block as root):**

Since the actual push has to fire from the boot path (before LUKS is unlocked, so outside the app updates), a small new systemd unit `ev-notify-boot.service` plus the helper script `/usr/local/bin/ev-notify-boot` comes with it. The unit runs as a oneshot before `ev-unlock-web.service`, but only if LUKS is still sealed (`ConditionPathExists=!/srv/ev-data/app/venv/bin/python`). It reads `/var/lib/ev-tracker/notify.json`, and if `enabled:true` and a topic is set, sends a single POST to `<server>/<topic>` with hostname + time in the message. If the POST fails → exit 0, so a down ntfy server can never block the boot.

## v2.14.0 (2026-04-15)

### Wizard step 2 becomes "create web login" + backup/restore feature

**Wizard rework**

The setup wizard on freshly provisioned VMs now has a different second step. Previously it wanted to change the `ev-tracker` unix SSH password, which cut exactly the admin SSH connection and made maintenance unnecessarily harder. Instead:

- **Step 1** stays: change the LUKS passphrase. User must perform this.
- **Step 2 NEW**: the user creates a **web UI user + web UI password**. The option to change the shell password is removed entirely — the shell user is left untouched, so the admin can still get onto the VM via SSH with the ev-provision temp password for maintenance. The web login is from now on the only way into the dashboard.

Technical details:

- `templates/setup.html` — step 2 completely reworked: input fields for username + password + confirm, submit now calls `POST /api/setup/create_web_login`. Progress pills and the step-welcome list name the new step. The wizard header now also shows the app version as a badge.
- `services/setup_service.py` — `change_user_password()` and the sudoers dependency on `chpasswd` are gone. Wizard state key is now `weblogin_done` instead of `password_done`. The module docstring is updated and explicitly states that the wizard **does not** touch the unix login.
- `app.py` — new endpoint `POST /api/setup/create_web_login` replaces `POST /api/setup/change_password`. It calls `auth_service.set_credentials()` (which automatically arms the guard), logs the user in directly, and cleans up the setup marker on completed wizard state combination. `app_version` is now also passed through to the wizard template.

Settings → access protection stays unchanged and allows the user at any time to change, add or deactivate his web user/password.

**Database backup & restore**

New feature for VM migrations, backups and recovery after errors:

- New settings card "Backup & restore" (placed between access protection and app info).
- **Export**: `GET /api/backup/export` flushes the SQLite WAL via `PRAGMA wal_checkpoint(TRUNCATE)` and sends the complete `data/ev_tracker.db` as a download with timestamp in the filename (`ev-tracker-backup-YYYYMMDD-HHMMSS.db`). Contains absolutely everything: charges, trip log, maintenance log, AppConfig (incl. vehicle API credentials, home/work coordinates, ENTSO-E key, THG quotas, access-protection hash, session secret), geocode and weather cache, VehicleSync history. A single file.
- **Import**: `POST /api/backup/import` as multipart upload. Validates the file as a real SQLite DB and checks that the required tables `charges`, `app_config`, `vehicle_syncs` are inside. Before overwriting, creates a safety copy of the current DB in `data/backups/ev_tracker-pre-import-<ts>.db`, then closes the SQLAlchemy engine (important on POSIX, otherwise the old inode keeps the DB alive) and copies the new DB over. Then background thread with 500ms delay → `sudo systemctl restart ev-tracker.service`. The browser reloads automatically after 4.5 seconds.
- **Warning in the UI** is deliberately drastic: the import overwrites access-protection credentials and vehicle API keys. After an import, the web login from the backup applies, not the previous one.

New in `config.py`: `DATA_DIR` is now exported so `app.py` can resolve the DB path cleanly for the export/import routes.

**Translations**

25 new keys in all 6 languages (de/en/fr/es/it/nl): `wiz.welcome_step1_luks`, `wiz.welcome_step2_weblogin`, `wiz.weblogin_title`, `wiz.weblogin_desc`, `wiz.weblogin_username`, `wiz.weblogin_password`, `wiz.weblogin_password_hint`, `wiz.weblogin_password_confirm`, `wiz.weblogin_info`, `wiz.weblogin_submit`, `wiz.status_creating`, `wiz.err_user_empty`, and 13 `set.backup_*` keys.

**Upgrade on running VMs**

The old tags v2.11.x / v2.12.0 / v2.13.0 were deleted and `main` was reset to the v2.9.0 commit. Running VMs that previously had one of these versions can no longer get to the current main via `git pull` (history has been rewritten). Instead `git fetch origin && git reset --hard origin/main` — see the upgrade paste block in the release notes.

## v2.9.0 (2026-04-14)

### Translations for all v2.7.x/v2.8.x features + HTTPS autohide + README

- **60 new translation keys** in all 6 languages (de/en/fr/es/it/nl) — covers the setup wizard (`wiz.*`), the login page (`login.*`) and the access-protection block in the settings (`set.auth_*`). With that, all new features from v2.7.0–v2.8.1 are fully localized.
- **Setup wizard (`templates/setup.html`)** now uses `t()` instead of hardcoded German — title, welcome, both wizard steps, done screen, error messages and button texts.
- **Login page (`templates/login.html`)** is fully translated including footer text.
- **Access-protection block in settings** translated including error messages and disable-confirm dialog.
- **HTTPS autohide**: If the request comes from the Tailscale CGNAT range (`100.64.0.0/10`), `/settings` hides the entire HTTPS card. Tailscale already encrypts the transport — a self-signed certificate on top is just noise. Direct LAN or localhost access still sees the card as before.
- **README updated** with sections on web UI login, first-run setup wizard, VM deployment flow and the systemd awareness of the in-app updater. String count updated to ~540 per locale.

## v2.8.1 (2026-04-14)

- **Dashboard: average line in the SoH plot** — The SoH chart in the vehicle history gets a horizontal grey dashed line with the mean of all displayed measurement points. Makes drift/trends visible at a glance. The mean is shown in the legend below the chart as `Ø xx.x%`. Only active when ≥3 data points are present. Other charts stay unchanged.

## v2.8.0 (2026-04-14)

### Optional: Web UI login as a gatekeeper page

Tailscale protects network access — but whoever knows the share link and is in the tailnet lands in the dashboard without further hurdles. This release brings a built-in password gatekeeper page as defense-in-depth:

- **Optional**: off by default. Whoever wants it enables it in Settings → "Access protection". Existing installs are unchanged after update, nobody is locked out of their own app.
- **Integrated**: part of the app, not shoved in front of the app. Updates from the GitHub repo roll through normally and don't break auth.
- **Session cookies**: Flask sessions with a per-install generated 32-byte secret persisted in AppConfig (see `services/auth_service.py:get_or_create_session_secret`). 30-day lifetime.
- **Password hashing**: Werkzeug `generate_password_hash` / `check_password_hash` (bcrypt-compatible). Plaintext never lands on disk.
- **Simple UX**: simple username+password login, no email, no account management. Single flow for the one-person case.

New endpoints: `/login`, `/logout`, `/api/auth/enable`, `/api/auth/disable`, `/api/auth/change_password`. Guard runs as a `before_request` hook in parallel with the setup-wizard guard — setup has priority, so a freshly provisioned user can first get through the wizard without already being auth-configured.

The prerequisite for real security is still that the VM is only reachable via Tailscale (UFW only on `tailscale0`). The app login is the second layer after the VPN.

## v2.7.4 (2026-04-14)

- **Setup wizard: LUKS device detection without root privileges** — `get_luks_device()` previously called `cryptsetup status evdata`, but that has to open `/dev/mapper/evdata`, which on Debian belongs to `root:disk 660`. The app user `ev-tracker` is not in the `disk` group, so the call failed with Permission denied. Consequence: the wizard footer showed "LUKS device: (unknown)" and — much more seriously — the actual passphrase change aborted with "LUKS device not found". Now the path is resolved via **sysfs**: `/dev/mapper/evdata` → `dm-N` → `/sys/block/dm-N/slaves/` → parent block device. Sysfs is world-readable, so this needs neither sudo nor group membership.

## v2.7.3 (2026-04-14)

- **Setup wizard: make the browser redirect reliable** — The `before_request` hook checked the `Accept` header to distinguish browser accesses from API calls. That was too fragile: depending on browser/Accept header, the user landed on the JSON response `{"error":"setup_pending",...}` instead of the wizard. Now it's simple: all GET requests are redirected to `/setup` during setup, only non-GET (POST/PUT/DELETE) still get the JSON 503 response for API clients.

## v2.7.2 (2026-04-14)

- **Setup wizard explicitly restricted to Linux** — `is_setup_pending()` now hard-returns `False` on macOS and Windows, without even checking the marker path. In practice that was already the case (the path `/srv/ev-data/.setup_pending` doesn't exist on non-Linux hosts anyway), but now it's also clearly documented in the code that the wizard is VM-specific. Additionally protects against the edge case where somebody accidentally creates a file under the path and thereby triggers the wizard even though the necessary `sudo cryptsetup`/`chpasswd` commands don't exist.

## v2.7.1 (2026-04-14)

- **Setup wizard: second step for the SSH login password** — The first-run wizard now takes, alongside the LUKS passphrase, a new login password for the `ev-tracker` user. Under the hood calls `sudo chpasswd` (needs an additional NOPASSWD sudoers entry for `/usr/sbin/chpasswd`). Wizard progress is tracked in `/srv/ev-data/.setup_state.json` so a mid-wizard reload puts the user seamlessly at the next open step instead of asking for LUKS again. Only when both steps are done is the marker deleted and the dashboard released. With that, the admin can forget both temp credentials after provisioning — the user is fully self-sufficient.

## v2.7.0 (2026-04-14)

### First-run setup wizard for VM deployments

Previously the end user of a freshly provisioned VM had to SSH in and manually run `sudo cryptsetup luksChangeKey /dev/sdb` to replace the temporary LUKS passphrase. That was a big hurdle for non-technical users. Now a setup wizard automatically appears on first browser access:

1. The provisioning pipeline (`ev-provision`) creates a marker `/srv/ev-data/.setup_pending` at the end.
2. A `before_request` hook redirects all non-setup requests to `/setup` as long as the marker exists.
3. The wizard (a single-page HTML wizard UI in `templates/setup.html`) prompts for the temp and the new passphrase, calls `sudo cryptsetup luksChangeKey` on the device from the running `cryptsetup status evdata`, and removes the marker on success.
4. After a successful change, the user has "arrived" — from that moment on nobody but the user knows the passphrase, not even the admin.

The wizard is German-only in its text (setup is a one-time flow and the target audience is German users), the rest of the app stays translated as before. Non-VM hosts (e.g. developer laptops) are unaffected because the marker never exists.

**Requirement for live operation**: `ev-provision` has to create the marker at the end and set the sudoers rule for `cryptsetup luksChangeKey`. Both are documented in the admin guide; for existing VMs, retrofit once.

## v2.6.0 (2026-04-14)

### Fix the in-app updater under systemd

On Linux installations with `ev-tracker` as a systemd service, the update button via the app UI effectively did nothing: click → brief "Update is being installed" display → after refresh still the old version. Root cause: the updater spawns a detached `updater_helper.py` process that is supposed to do the file swap after the Flask process exits. Under systemd, the helper lands in the **same cgroup** as the service — and when systemd kills the service for restart, the helper is dragged along **before it has swapped the files**. Result: service restarts, nothing has changed.

Fix: systemd is now detected (via `INVOCATION_ID` or `/run/systemd/system`), and in that case the file swap runs **inline in the Flask process** before it exits. Python bytecode is already in RAM, so overwriting the `.py` files on disk is safe. `pip install -r requirements.txt` runs synchronously, then `os._exit(0)` — and `Restart=always` in the systemd unit ensures the service comes back up with the new code.

For standalone installations (macOS, Windows, or Linux without systemd), the existing helper path stays unchanged.

## v2.5.9 (2026-04-13)

- **Kia/Hyundai token fetch: Selenium flow made fit for headless Linux environments** — On VMs without a DBus session (e.g. server installs with Xvfb+noVNC for the login flow), the Selenium-based token fetch stumbled several times: (1) Chromium crashed with "DevToolsActivePort file doesn't exist" due to missing `--no-sandbox` / `--disable-dev-shm-usage` flags, (2) `webdriver-manager` pulled an outdated ChromeDriver version (max 114) that didn't fit modern Chromium 147, (3) Debian's Chromium lives under `/usr/bin/chromium` instead of `/usr/bin/chrome`, which Selenium didn't find automatically.
- Fix: `webdriver-manager` completely removed in favour of the built-in **Selenium Manager** (from Selenium 4.11), which pulls the matching ChromeDriver automatically. Chromium binary path is now automatically detected from `/usr/bin/chromium|chromium-browser|google-chrome`. Sandbox and shared-memory flags are always set. Requirement bumped where needed to `selenium>=4.11`.

## v2.5.8 (2026-04-12)

- **Trip log: regen column was always empty** — On every movement detection, `prev.departed_at` and `curr.arrived_at` are the same sync timestamp (the moment movement was detected), so the cumulative regen delta was always 0. The departure now anchors on `prev.last_seen_at` (last confirmed sync at the old spot before departure), the arrival stays `curr.arrived_at` — so the delta calculation spans two different syncs.

## v2.5.7 (2026-04-11)

- **Charge and regen cycles as whole numbers** — `charge_cycles` and `recup_cycles` in `get_summary_stats` now round to whole cycles instead of one decimal place. Fractional cycles make no intuitive sense; a whole cycle is the unit.

## v2.5.6 (2026-04-11)

### Hybrid recuperation: keep the km × 0.086 estimate, layer measured on top

v2.5.4/5 replaced the full lifetime recuperation with the tiny measured cumulative (6.92 kWh for the first 92 km of tracking), which threw away years of historical km where the old `km × 0.086` estimate was the best number available.

This release uses a hybrid:

- **km before the first vehicle sync** → `first_sync_odometer × static_rate` (default 0.086 kWh/km, still configurable in Settings)
- **km from that point on** → real measured `regen_cumulative_kwh` from the vehicle API

Result on a real Kia Niro dataset: `82217 × 0.086 + 6.92 = 7077.6 kWh` — matches the pre-v2.5.4 lifetime total, and from here on grows only via measured values as the car drives.

- The Recuperation KPI card now shows `7.071 + 6.9 (kumuliert)` to make the split obvious.
- The measured rate (0.075 kWh/km from the last 90d) is still shown with the broadcast icon — that's the *current driving efficiency*, separate from the historical baseline.
- The "Gemessene Rekuperation" card remains unchanged: it only shows real per-period measurements and never touches the historical km × 0.086 portion.

## v2.5.5 (2026-04-11)

### Regen scale hotfix: raw is Wh, not hundredths of kWh

v2.5.4 divided the raw Kia/Hyundai `total_power_regenerated` by 100, which still left values 10× too high. The actual unit is **Wh** (watt-hours) for a rolling 3-month window — the correct divisor is **1000**. On a real Kia Niro EV dataset the v2.5.4 values showed a regen rate of 0.75 kWh/km (physically impossible); after this fix the rate settles at ~0.075 kWh/km (matches the car's spec).

- **`_build_vehicle_sync`** now divides by 1000.0 instead of 100.0.
- **New migration `regen_scale_fix_v2`** applies a second `/10` pass on `total_regenerated_kwh` — so pre-v2.5.4 rows (already `/10`'d by v1) land on `/100` total, and v2.5.4 rows land on `/10`. Both converge on the correct `raw/1000` kWh scale.
- **`regen_cumulative_kwh` is wiped and recomputed** after the v2 migration so the monotonic series matches the corrected inputs.
- Live vehicle widget and dashboard "Gemessene Rekuperation" card now show realistic numbers.

## v2.5.4 (2026-04-11)

### Rekuperation: korrekt interpretiert, kumuliert, pro Fahrt

The Kia/Hyundai API returns `total_power_regenerated` as **hundredths of kWh for a rolling 3-month window** — not lifetime, not tenths. Every stat that touched that value was previously off by a factor of 10 and mistook the rolling window for a cumulative total. This release fixes the interpretation and builds real per-period / per-trip statistics on top of it.

#### Data fix
- **Divisor corrected** in `_build_vehicle_sync` ([app.py](app.py)): raw value is divided by **100** (not 10). A raw reading of `21534` now stores the correct `215.34 kWh` instead of `2153.4 kWh`.
- **One-time migration** on startup divides every existing `vehicle_syncs.total_regenerated_kwh` by 10 to retroactively fix rows written under the old scale. Gated by `regen_scale_fix_v1` in AppConfig so it only runs once.
- **New column `regen_cumulative_kwh`** on `vehicle_syncs` — monotonically increasing "measured regen since first sync". Built from delta-walking the raw series: positive deltas add up, rollovers (new raw < previous raw, meaning a month fell off the 3-month window) contribute 0. Backfilled for existing rows automatically on first boot after upgrade.

#### Dynamic recuperation rate
- **`kWh/km` recuperation rate is now measured from the last 90 days of vehicle syncs** (cumulative regen delta / odometer delta) instead of the hardcoded `0.086`. Falls back to the configured static value when there's no vehicle data. Settings page shows a green "automatisch" badge + the measured rate when in use.
- `get_summary_stats` now prefers the real measured lifetime cumulative over the extrapolated `total_km * recup_rate` estimate whenever vehicle history is available.

#### New `get_regen_stats()`
- Returns measured recuperation aggregated by: **today, this week, this month, last 30d, last 90d, this year, lifetime**, plus `km_equivalent` (lifetime regen converted to km at the car's actual consumption).
- Uses `bisect` lookups against a single sorted pull of the cumulative series — O(log n) per query.

#### Per-trip recuperation
- Each trip in `get_trips()` gets a `regen_kwh` field via cumulative-at-timestamp lookups at `departed_at` and `arrived_at`.
- Trip summary (`get_trip_summary`) adds `total_regen_kwh` and `regen_per_km` across the visible window.
- New **Rekup** column in the `/trips` table and in the PDF Fahrtenbuch table (80 most recent trips).

#### Dashboard
- New **"Gemessene Rekuperation"** card directly under the KPI grid: 6 period cards + km-equivalent, only shown when vehicle sync data exists.
- **Recuperation KPI card** now shows the measured `kWh/km` rate instead of the configured one, plus a `bi-broadcast` icon when the rate is being pulled live from the car.
- **Vehicle-history Regen chart** switched from the rolling 3-month raw value (which fluctuates month-to-month) to the monotonic cumulative, so the line actually grows instead of wiggling.
- **Live vehicle widget** label updated to `Rekuperiert (3 Mon.)` and the double `/10` bug fixed — the widget now shows the correct kWh value.

#### PDF report
- New page **"Gemessene Rekuperation"** with an 8-cell KPI table (today / week / month / 30d / 90d / year / lifetime / km-equivalent) + the auto-detected rate.
- Fahrtenbuch table gets a **Rekup** column (column widths adjusted).
- Vehicle-history "Rekuperation gesamt" chart title updated to "Rekuperation (gemessen, kumuliert)".
- `regen_delta` summary line on the vehicle-history page is now labelled "Rekup. kumuliert".

#### Translations
- 13 new keys × 6 languages for the regen period cards, the settings badge, and the trips column.

## v2.5.3 (2026-04-10)

### Cross-platform polish

- **Windows: startup banner & emoji log lines** — `app.py` reconfigures stdout/stderr to UTF-8 with `errors='replace'` at import time, so `python app.py` in a legacy cmd code page no longer raises `UnicodeEncodeError` on the "⚡ EV Charge Tracker" banner. `start.bat` already set `chcp 65001` for its own window, but manual launches from an unconfigured shell now survive too.
- **Linux: IP discovery in `start.sh`** — now tries `ip -4 -o addr show scope global` first (modern distros), then `hostname -I` (glibc), then `ifconfig` (BSD / macOS / older). Each branch is tolerant of missing binaries. Previously Alpine/BusyBox machines saw an empty "Smartphone-URL" line for no good reason.
- **Updater: restore exec bit after update** — GitHub source zips strip the POSIX exec bit, so after an in-app update `./start.sh` was no longer directly executable on Linux/macOS. [`updater_helper.py`](updater_helper.py) now `chmod +x`'s `start.sh` and `start.command` right after the file swap on non-Windows platforms.
- **`datetime.utcnow()` → timezone-aware** — `services/ssl_service.py` replaces the deprecated call with `datetime.now(timezone.utc)` for cert generation. `get_cert_info()` also handles both `not_valid_before`/`after` (cryptography <42) and `not_valid_before_utc`/`after_utc` (>=42) so it works across versions without a DeprecationWarning.

## v2.5.2 (2026-04-10)

### Unified vehicle sync log line
- **Every vehicle sync now logs the same structured one-liner** regardless of which code path triggered it:
  ```
  Vehicle sync [smart->force, src=bg-loop]: SoC=73%, odo=14283km, GPS=yes, charging=False, api=34/200
  ```
- **mode** reflects the actual API mode that was used:
  - `cached` / `force` for the straight modes
  - `smart->cached` (smart mode ran cached because GPS fresh or car charging)
  - `smart->force` (smart mode escalated to force because GPS stale and not charging)
- **src** reflects the caller, so you can tell which trigger caused the call:
  - `bg-loop` — background sync service (the 10-min smart cadence)
  - `trips-auto` — auto-fresh on `/trips` page load (background thread)
  - `manual` — "Jetzt synchronisieren" button on the trips page
  - `settings` — "Sync (Cached)" / "Sync (Live)" buttons in Settings
  - `dashboard` — the cached/live refresh on the dashboard widget
- **GPS=yes/no** — whether the response carried a location (important for the Fahrtenbuch; Kia cached mode usually returns `no`).
- **api=N/200** — current daily API counter right after the call, so you can see budget burn in real time in the `/logs` feed.
- New helper `log_sync_result()` in [services/vehicle/sync_service.py](services/vehicle/sync_service.py) is the single source of truth — all five call sites now route through it.

## v2.5.1 (2026-04-10)

### Live log viewer
- **New `/logs` page** with its own nav entry. Shows whatever the app's Python loggers emit: vehicle sync activity, parking hook decisions, Nominatim reverse lookups, updater events, ENTSO-E calls, errors — everything that used to only be visible in the terminal.
- **In-memory ring buffer** (last 2000 records) via a custom `RingBufferHandler` attached to the root logger on startup. Thread-safe, zero disk I/O, zero config. New file: [services/log_service.py](services/log_service.py).
- **Live polling** every 2 s via `/api/logs?after=<last_id>` — only new records cross the wire, so the tab stays cheap even when it's sitting open all day. Delta-based, not a full re-fetch.
- **HTTP access logging is opt-in**, toggle in the toolbar. Off by default (keeps the feed clean); flip it on and every `GET /api/...` line from werkzeug shows up too. The preference is persisted in AppConfig (`log_show_requests`) so it survives restarts.
- **Toolbar controls**: auto-refresh on/off, auto-scroll on/off, level filter (DEBUG+ / INFO+ / WARNING+ / ERROR+), free-text filter (matches logger name + message), clear, download as `.log` file.
- **Color-coded by level** — DEBUG grey, WARNING amber, ERROR red, CRITICAL bold red — in both light and dark mode. Monospace font, timestamp with milliseconds.
- `POST /api/logs/clear` and `POST /api/logs/requests` round out the API.

### Translations
- 11 new keys × 6 languages.

## v2.5.0 (2026-04-10)

### Fahrtenbuch: honest numbers, smarter sync, real addresses

#### Dropped misleading trip duration / avg-speed
- **Trip duration, "Fahrzeit" KPI and "Ø km/h" column removed.** With any realistic polling cadence the "arrived_at" of the next parking event is off by up to the sample interval, so any duration/speed number was a fiction. What we report now is what we actually know: **km from the odometer** and **SoC used**.
- PDF "Fahrtenbuch" table drops min / km-h columns and widens From / To columns instead.
- Highlights page drops "Schnellste Fahrt"; "Längste Fahrt" shows km only.
- CSV export drops the dauer/km-h columns.

#### Smart-sync active window
- **New `smart_active_start_hour` / `smart_active_end_hour` / `smart_active_interval_min`** AppConfig keys (defaults 6 / 22 / 10). Fully configurable from Settings → Vehicle API (the new row appears when `Smart` mode is selected).
- Smart mode now runs **every 10 min between 06:00 and 22:00 by default** and **does not sync at all at night** — better granularity for catching real movement without burning the 190/200 daily Kia quota and without waking the car's 12V battery while you sleep.
- With the default 10 min × 16 h = ca. 96 cached calls/day plus the existing "force if GPS stale >6 h and not charging" logic for the Live upgrades. Settings hint shows the math next to the row.
- `_compute_sleep_secs()` in [services/vehicle/sync_service.py](services/vehicle/sync_service.py) handles both smart-window and the legacy hourly cadence for `cached`/`force` modes. Outside the window the loop sleeps until the window opens without firing any API calls.
- Interval options: 5 / 10 / 15 / 20 / 30 / 45 / 60 min. Minimum hardcoded to 5 min.

#### Unknown locations are always resolved to an address / POI
- **No more raw `53.12, 10.45` coordinates** in the Fahrtenbuch. Every parking event gets its `address` field populated via Nominatim reverse-geocoding. POIs (shops, restaurants, parking lots) are captured too because Nominatim's `display_name` leads with the POI name when one exists.
- **Background worker** fires on every `/trips` page load and fills addresses for any parking event that doesn't have one yet (up to 50 per run, 1 req/s per Nominatim ToS, permanent DB cache → after the first full pass it's a no-op).
- **New `POST /api/trips/geocode_missing`** for manual re-trigger.
- Trips table now shows: 🏠 Zuhause / 💼 Arbeit / ⭐ Favorit / full street address — never raw coordinates. While a new event is waiting to be resolved, the row shows "Adresse wird ermittelt…".
- New `geocode_missing_events()` helper in `services/trips_service.py`.

### Translations
- 8 new keys × 6 languages (`trips.home`, `trips.work`, `trips.resolving`, `set.api_smart_window_label`, `set.api_smart_from`, `set.api_smart_to`, `set.api_smart_every`, `set.api_smart_hint`).

## v2.4.3 (2026-04-09)

### Trips page is fast again
- **Background auto-fresh** — the live vehicle sync that runs when you open `/trips` no longer blocks page rendering. It now runs in a daemon thread, so the page renders in ~12 ms instead of 5-10 s waiting for Kia to wake the car. The page will show whatever GPS data we already have; the background sync drops in updated data that will appear on the next reload.
- **Threshold raised** from 30 minutes to 2 hours. With smart-mode enabled and the background-fresh debounce, the API counter doesn't get burned on every visit during the day.
- **5-minute debounce** so two `/trips` visits in quick succession only kick off one background sync (and the second one isn't told a stale "in flight" sync was a fresh sync).
- **GPS freshness indicator** in the toolbar: "GPS vor 12 min", "GPS vor 3 h", "GPS vor 2 Tagen". You can see at a glance how stale the map data is and decide whether to hit "Jetzt synchronisieren" manually.

### Translations
- 3 new keys × 6 languages.

## v2.4.2 (2026-04-09)

### Fahrtenbuch — actually working with sparse Kia polling

This release fixes a stack of subtle bugs that prevented parking events from being created on a real-world database with the Kia/Hyundai cached-mode sync.

#### Root cause fix
- **Parking hook now runs on EVERY save**, not only when `differs_from(last)` returns True. Previously, a force-refresh that delivered the *same* GPS coordinates as the existing latest row (because the car hadn't moved) would skip the hook entirely — so no parking event was ever created. Fixed in `_save_vehicle_sync` ([app.py](app.py)).

#### Backfill
- New `backfill_parking_events()` in `services/trips_service.py` replays every existing `VehicleSync` row chronologically through the parking hook. This catches up databases populated before v2.3.0 (no hook) or after weeks of cached polling where the hook only fired occasionally.
- **Auto-runs on startup** if the parking_events table is empty AND there is at least one VehicleSync row with GPS data.
- **`POST /api/trips/backfill`** for manual triggering. New "Aus Historie nachbauen" button on the `/trips` page.

#### Smart sync mode
- New `'smart'` option in Settings → Vehicle API alongside `cached` and `force`.
- Smart mode runs cached by default but **upgrades to a force-refresh when the latest GPS-bearing sync is older than 6 h** (configurable via `smart_force_max_hours`) and the car is not currently charging. This catches movement without burning the 12V battery on every cycle.
- Tracks `last_force_refresh_at` so the smart-mode decision logic has something to compare against.

#### Tighter trip durations
- New `last_seen_at` column on `parking_events` is updated on every sync that confirms the same position. The trip-duration calculation now uses `last_seen_at` of the previous event as the lower bound instead of `arrived_at`, which would have overstated the trip duration by the entire parking spell.
- Auto-migrated on startup.

#### Trips page auto-fresh
- Opening `/trips` automatically triggers a force vehicle sync if all of these are true: a brand is configured, auto-sync is enabled, the brand supports GPS (per the feature matrix), the latest GPS sync is >30 min old, and the daily API counter is below 180/200. Skipped silently otherwise. Means the map is current the moment you open the page.

#### Manual sync button
- **"Jetzt synchronisieren"** button on `/trips` triggers an immediate force refresh and reports back whether GPS came through or not.

#### Settings UX
- **Warning banner** when sync mode is `cached` and brand is Kia/Hyundai: "GPS für Fahrtenbuch erfordert Smart oder Live, oder manueller Sync (Live)".
- Last-sync line in Vehicle API card now shows a 📍 icon when the most recent row has GPS data.

### Translations
- 13 new translation keys × 6 languages.

## v2.4.1 (2026-04-09)

### Restart button
- **New "App neustarten" button** in Settings → App-Info, plus an inline "Jetzt neustarten" button that appears after saving HTTPS settings or generating a new certificate. No more manual `start.command` after switching HTTPS mode.
- **Restart-only mode** for `updater_helper.py`: `--staging-dir` is now optional. Without it the helper skips the file swap and the pip install, just waits for the parent PID and spawns a fresh `venv/bin/python app.py` with the same nohup-wrap, env-strip, and health check as the update flow.
- **`POST /api/restart`** triggers the same delayed-shutdown pattern as `/api/update/install`, and the Settings page polls until the app is back online and reloads the browser.

## v2.4.0 (2026-04-09)

### HTTPS / TLS support
- **Self-signed certificate** auto-generation via the `cryptography` library (preferred) or `openssl` CLI (fallback). Cert is stored in `data/ssl/server.{crt,key}` and reused across restarts. SAN entries cover `localhost`, `127.0.0.1`, and the LAN IP, so the same cert works on desktop AND smartphone.
- **Three modes** in Settings → "HTTPS / Sicherheit": `off` (HTTP), `auto` (self-signed), `custom` (paths to your own Let's Encrypt cert).
- **Cert metadata viewer** — subject, valid-until date, SHA256 fingerprint shown in the UI. Parsing falls back from `cryptography` to `openssl x509 -text` so it works without the library.
- **"Cert herunterladen"** button serves the public cert as a `.crt` download — install it on your iPhone/Android via Profile to get rid of browser warnings permanently.
- **HTTP/insecure warning** banner in Settings if the user accesses the app over HTTP from a non-localhost address (Geolocation API and PWA features won't work over plain HTTP).

### Brand feature matrix
- New `services/vehicle/feature_matrix.py` with hand-curated capabilities for all 14 brands across 10 features (SoC, GPS, 12V battery, SoH, recuperation, 30-day consumption, doors/locks, climate, tire pressure, live status).
- **`/api/vehicle/features/<brand>`** returns the matrix for the selected brand.
- **Settings → Vehicle API** shows a 10-item grid with green/yellow/red indicators when a brand is picked. No more "wait, why isn't my Polestar showing recuperation data" surprises.

### Tesla connector expansion
- **Tire pressure warnings** computed from `tpms_pressure_*` vs `tpms_rcp_*_value` recommended pressures.
- **Climate detail**: defrost, rear window heater, steering wheel heater.
- **Software update detection** via `vehicle_state.software_update.status`.
- **Charging session detail**: `minutes_to_full_charge`, `charge_energy_added`, charger voltage and current — exposed in `raw_data`.
- **Sentry mode state** for the security-conscious.

### Manual location for charges
- **Charge form** ([templates/input.html](templates/input.html)) gets a new "Standort der Ladestation" section with:
  - Free-text location name (e.g. "Aldi Berlin Mitte", "Ionity A2")
  - Lat/lon fields
  - **"Mein Standort"** button uses the browser's Geolocation API (works on smartphones over HTTPS or on localhost)
  - **"Zuhause"** / **"Arbeit"** quick-fill from your saved Settings locations
  - Reverse-geocoding via Nominatim auto-fills the name field if you didn't type one
  - **Clear** button
- Captured charges feed the existing `Charge.location_lat/lon/name` columns, which the **charging stations memory** in the highlights service already groups by location for "cheapest stations on my regular routes".

### Database
- New `AppConfig` keys: `ssl_mode`, `ssl_custom_cert`, `ssl_custom_key`. Auto-created on first save.

### Dependencies
- Added `cryptography>=42.0.0` to `requirements.txt` (previously optional via openssl CLI).

### i18n
- 47 new translation keys × 6 languages.

## v2.3.4 (2026-04-09)

### Favorites picker — visible feedback + diagnostics
- **Crosshair cursor + blue outline** on the map when in pick mode (home/work/favorite). Previously the user had no visual confirmation that the map was waiting for a click.
- **Console logging** of every step in the favorites flow (pickMode transitions, map clicks, POST results) so issues can be debugged from browser DevTools.
- **`e.preventDefault()` + `e.stopPropagation()`** on `btnAddFav` click — defensive against any parent form swallowing the event.
- **Auto-focus the name field** when "Bitte Name eingeben" warning fires.
- **Status message includes coordinates and name** after a favorite is saved, so the user sees concrete confirmation.
- **Refactored map click handler** into a named `handleMapClick` function with explicit early returns per branch — easier to reason about and reduces the chance of state bleed between branches.

## v2.3.3 (2026-04-09)

### The actual updater fix (root cause)
- **`debug=True` → `debug=False` in `app.py`** — the Werkzeug auto-reloader passes a listening socket to its child via the `WERKZEUG_SERVER_FD` environment variable. That env var was propagating from the dying Flask through `os._exit` → `updater.py` → `updater_helper.py` → freshly-spawned Flask, where `socket.fromfd(WERKZEUG_SERVER_FD)` then crashed with `OSError: [Errno 9] Bad file descriptor`. For a self-hosted app, debug mode is the wrong default anyway.
- **Helper strips `WERKZEUG_*` env vars** before spawning, as belt-and-suspenders for older `app.py` files that still have `debug=True`.

### Fixes
- **Favorites can now be set on the map** — the `btnAddFav` button was missing `type="button"` and used a brittle one-shot click handler. Both fixed: button now has explicit type, and the favorites flow uses the same `pickMode` pattern as home/work picking. Pressing Enter in the favorite name field now also triggers add-mode. Errors are logged to status with the actual response code.

## v2.3.2 (2026-04-09)

### Updater fixes (the actual restart problem)
- **`nohup`-wrap the new Python process**, not just the bash launcher. macOS Terminal.app sends SIGHUP to *every* process in its session when the window closes, even processes that called `setsid`. The v2.3.1 fix bypassed `start.sh` correctly but the bare `python app.py` was still vulnerable. v2.3.2 wraps it in `/usr/bin/nohup` which sets `SIG_IGN` for SIGHUP — survives terminal close.
- **Health check after spawn** — the helper now waits 4 seconds, verifies the spawned process is still alive (`p.poll() is None`), and probes port 7654 with a TCP socket. Failure is logged with the exit code instead of being silent.
- **More verbose logging** — every step in `_restart_app` is timestamped so future failures are debuggable from `updates/restart.log` alone.

## v2.3.1 (2026-04-09)

### Updater fixes
- **Helper restarts the app reliably** — `updater_helper.py` now spawns `venv/bin/python app.py` directly instead of going through `start.command` → `start.sh`. This bypasses the redundant pip install loop and the `set -e` shell pitfalls, dropping restart latency from ~15 s to ~3 s.
- **Port-release race fix** — wait 2 s after the parent Flask process dies before binding the port again, so we can't hit `EADDRINUSE`.
- **Restart log** — every restart attempt is logged to `updates/restart.log` with timestamps and stdout/stderr of the spawned process. Previously failures were silent because output went to `/dev/null`.
- **`_spawn_helper` prefers the staging helper** — `updater.py` now launches `staging/.../updater_helper.py` (the new release) instead of the in-place helper, so future updater bugfixes take effect on the very first update that ships them.

## v2.3.0 (2026-04-09)

### New Features

#### Driving log / Fahrtenbuch
- **Auto-detected parking events** — every vehicle sync hooks into a new `ParkingEvent` log. The car's location is checked against the last open event; >100 m means "moved", a new event is opened, the previous one is closed with arrival/departure odometer + SoC.
- **Home / Work / Favorites picker** — click on a Leaflet/OpenStreetMap card in Settings to set your home and work coordinates (drag-to-fine-tune supported). Optional named favorites for parents, vacation home, etc. All parking events are auto-classified as `home`/`work`/`favorite`/`other` with a 200 m radius. Reclassification runs whenever you change a location.
- **Trips page** at `/trips` — KPI cards (count, total km, drive time, commute km), Leaflet map with marker clustering colored by location label, full trips table with from/to/km/duration/avg-speed/SoC.
- **CSV + GPX export** — `/api/trips/export.csv` for the tax advisor, `/api/trips/export.gpx` for Google Earth / Komoot / OsmAnd.
- **PDF report** gets a new "Fahrtenbuch" section with the last 80 trips and a header showing home↔work km (relevant for German Pendlerpauschale).

#### Maintenance log / Wartungs-Logbuch
- **New `/maintenance` page** — track inspections, tires, brakes, wipers, 12V battery, cabin filter, MOT/TÜV with date, odometer, cost and free-text notes.
- **Smart reminders** — every entry can have a `next_due_km` and/or `next_due_date`. The page surfaces a "due soon / overdue" banner; the form auto-fills sensible defaults (e.g. inspection = 12 months / 30 000 km).
- **PDF report** gets a "Wartungs-Logbuch" section with the full history and total cost.

#### Charging stations memory
- **Lat/lon/name on `Charge`** — the input form now optionally captures the location of a charge.
- **`/api/highlights` returns charging stations** grouped by rounded coordinates with cheapest €/kWh, total kWh, count and last-used date — for finding the cheapest stations within your usual routes.

#### Range calculator
- **Realistic range estimate** at `/api/range` — uses live SoC, the configured battery capacity, the 30-day average consumption from the API (or fallback to lifetime average), and the current outdoor temperature from Open-Meteo at your home location. Applies a temperature penalty (1.30× below 0°C, 1.18× < 10°C, 1.06× < 20°C, 1.10× > 30°C). Shown as a dashboard card.

#### Weather correlation
- **Open-Meteo integration** — `services/weather_service.py` fetches daily mean temperatures for your home location with DB caching (no API key, no rate-limit issues for normal usage).
- **Dashboard chart** — bar (kWh/month) + line (avg outdoor °C) showing exactly why winter is more expensive.

#### Highlights / fun facts
- **Dashboard "Highlights" card** — cheapest charge, most expensive charge, biggest single charge, longest trip (km), fastest trip (avg km/h), longest park (days). Also rendered on a dedicated page in the PDF report.

#### Reverse geocoding
- **Nominatim integration** — `services/geocode_service.py` resolves coordinates to street addresses, with a permanent DB cache and a 1-second rate-limiter (Nominatim ToS). Used by parking events on demand.

#### THG quota reminder
- **Banner** between January 1 and March 31 if no THG quota is logged for the previous year — direct link to Settings.

### Database
- New tables: `parking_events`, `maintenance_log`, `geocode_cache`, `weather_cache` — auto-created on startup.
- New columns on `charges`: `location_lat`, `location_lon`, `location_name` — auto-migrated.

### i18n
- **83 new translation keys** in all 6 languages (DE, EN, FR, ES, IT, NL) — every new page, banner, button and tooltip is fully localized.

## v2.2.0 (2026-04-09)

### New Features
- **Real in-app updater** — the "Update verfügbar" button in Settings now actually rolls out the update on the user's machine instead of opening the GitHub release page in a browser. Click → confirm → the app downloads the new release zip, stages it, hands off to a detached `updater_helper.py` process, gracefully shuts itself down, the helper swaps files (preserving `venv/`, `data/`, `.git/`), runs `pip install -r requirements.txt` and re-launches the app via the platform start script. The settings page polls until the app comes back online and reloads the browser automatically.
- **`POST /api/update/install`** and **`GET /api/update/check`** routes drive the new flow.

### How it works
The trick is the detour through a standalone `updater_helper.py` script: the running Flask process cannot safely overwrite its own `app.py` and templates while still serving requests, so the helper runs in a separate detached subprocess that waits on the parent PID, then performs the file swap. Pattern adapted from `shelly-energy-analyzer`.

## v2.1.1 (2026-04-09)

### Fixes
- **Updater** — version comparison now uses semver tuples instead of plain string inequality. A user on a later dev version no longer sees an "update available" pointing at an older release, and `2.10.0` correctly sorts above `2.9.0`.

## v2.1.0 (2026-04-09)

### New Features
- **Vehicle history tracking** — every vehicle sync now persists battery (SoC), range, odometer, 12V battery, calculated SoH, total recuperated kWh, 30-day kWh/100km consumption, and GPS location. New rows are only stored when at least one tracked value has changed (compact, audit-friendly history).
- **Dashboard vehicle history widget** — 7 compact time-series mini-charts (SoC, range, odometer, 12V, SoH, recuperation, consumption) showing the evolution of all tracked metrics.
- **Vehicle location map** — small Leaflet/OpenStreetMap card on the dashboard showing where the car was last seen, with marker and zoom.
- **PDF report extended** — new "Fahrzeug-Historie" section with all 7 time-series charts, summary KPIs (km driven, SoH delta, recuperation delta) and the last known GPS position.

### Database
- New columns on `vehicle_syncs`: `battery_12v_percent`, `battery_soh_percent`, `total_regenerated_kwh`, `consumption_30d_kwh_per_100km`, `location_lat`, `location_lon` (auto-migrated on startup).

## v2.0.0 (2026-04-09)

### New Features
- **Multi-language support** — Deutsch, English, Français, Español, Italiano, Nederlands. Switchable in Settings → Sprache. 286 strings per locale, JSON-based fallback to German.
- **Marketing-ready README** — badges, screenshots section, problem/solution table, "why this app" pitch, GitHub topics for discoverability (electric-vehicle, ev-charging, kia, hyundai, tesla, …).

### Improvements
- Lightweight i18n service (`services/i18n.py`) with `t()` global, per-request language selection, format-string support.

## v1.9.0 (2026-04-09)

### New Features
- **6 additional vehicle brands** via API connectors:
  - **Tesla** (`teslapy`, OAuth refresh-token, miles → km auto-convert)
  - **Renault** & **Dacia** (`renault-api`, async)
  - **Polestar** (`pypolestar`, async)
  - **MG / SAIC** (`saic-ismart-client-ng`)
  - **Smart #1/#3** (`pySmartHashtag`)
  - **Porsche** (`pyporscheconnectapi`)
- Modular connector architecture preserved — Kia/Hyundai integration untouched, no token loss.
- All packages installable from Settings → Vehicle API UI (no terminal needed).

### Improvements
- **Dark / Light mode** toggle in navbar, inline boot script avoids flash, synced across browser tabs via `localStorage` storage event.
- **Local timestamps** — `datetime.utcnow` replaced with `datetime.now` everywhere; "Letzte Sync" no longer shows UTC.
- **Repo cleanup** — `.DS_Store`, `.claude/`, `*.command` added to `.gitignore` and untracked.
- **Dynamic copyright year** — footer no longer hardcoded to 2025.

## v1.8.4 (2026-04-08)

### Fixes
- Reverted experimental client-side OAuth wizard — Selenium-based token fetch (v1.5.4) is back as the only reliable approach for headed environments.

## v1.8.3 (2026-04-08)

### Fixes
- **SoH fallback** — when the EU API does not populate `BatteryManagement.SoH.Ratio` (most non-Kona vehicles), SoH is computed from `total_consumed_kwh / battery_kwh` and shown in the dashboard widget.

## v1.8.2 (2026-04-08)

### Fixes
- **Kia API unit conversion** — `totalPwrCsp` and `regenPwr` empirically use 0.1 kWh units (not Wh as the upstream library docs claim). Recuperation now matches dashboard expectations (~7.072 kWh, not 21.011).

## v1.8.1 (2026-04-08)

### Fixes
- **PDF "Gesamtübersicht" layout** — replaced overlapping manual y-positioning with a clean bordered KPI table.
- **Dashboard auto-refresh** — vehicle widget now actually fetches fresh cached data on page load (was only restoring from localStorage cache).
- **SoH on dashboard** — added new "SoH %" tile to the live vehicle widget.

## v1.8.0 (2026-04-08)

### New Features
- **PDF Report** — new "Report" button in navigation, generates multi-page PDF with:
  - KPI overview (costs, kWh, CO2, savings, consumption, recuperation)
  - 10 colorful charts (monthly costs/kWh/CO2 with averages, cumulative cost/kWh, CO2 break-even, price trend, charge count, AC/DC/PV pie charts, yearly comparison)
  - Detailed tables (AC/DC/PV statistics, yearly overview, monthly breakdown)
  - Auto-generated filename with car model and date

## v1.7.0 (2026-04-08)

### New Features
- **Start/Stop charge tracking** — buttons on input page trigger force-refresh from vehicle, auto-fill date/time/SoC/odometer
- **Live charge timer** — shows elapsed time, estimates kWh from time × AC power
- **Auto-stop** — polls every 10 min during charging, auto-stops when SoC reaches charge limit or car stops charging
- **CO2 from time range** — calculates weighted average CO2 from ENTSO-E for the charge period (start to end hour)
- **API rate limiter** — tracks daily Kia API calls (190/200 limit), counter shown on dashboard, auto-reset at midnight
- **Session persistence** — charge session survives tab switches and page reloads via localStorage

### Improvements
- Charge poll interval: 10 min (was 5 min) to respect Kia EU 200 calls/day limit
- Auto-sync minimum interval: 1 hour (was 30 min)
- Sync service respects daily API limit
- Settings: vehicleCredentials and syncSection render server-side when brand configured

## v1.6.0 (2026-04-08)
- **Cached vs Live refresh** — two buttons on dashboard: "Cached" reads server cache, "Live" wakes the car for fresh data
- **Force refresh fallback** — if Live returns null values (odometer, range, 12V), last known values are preserved
- **Settings sync modes** — "Sync (Cached)" and "Sync (Live)" buttons, auto-sync mode selector (Cached/Live)
- **Input force refresh** — vehicle fetch button in "Neue Ladung" always wakes the car
- **localStorage cache** — vehicle data persists across tab switches, no re-fetch needed
- **Hyundai token support** — token fetch now works for both Kia and Hyundai with brand-specific OAuth URLs

## v1.5.5 (2026-04-07)
- **Full vehicle live dashboard** — all available data from Kia/Hyundai displayed in 3-row widget
- **New data points** — doors/trunk/hood status, tire pressure warnings, 30-day consumption, Schuko charge time, registration date, Google Maps location link
- **Extended API** — `/api/vehicle/status` returns all vehicle data

## v1.5.4 (2026-04-07)
- **One-click Kia/Hyundai token fetch** — opens Chrome with mobile user-agent, user logs in + solves reCAPTCHA, token is auto-captured and saved
- **Working OAuth flow** — uses `peukiaidm-online-sales` client for initial login, then exchanges for CCSP refresh token
- **Clean settings UI** — brand selection, install buttons, delete/reset, manual token entry as fallback

## v1.5.1 (2026-04-07)
- **One-click package install** — install vehicle API packages directly from settings UI (no terminal needed)

## v1.5.0 (2026-04-07)

### New Features
- **Vehicle API integration** — connect your car to auto-fetch SoC, odometer, charging status
- **Supported brands** — Kia (UVO), Hyundai (Bluelink), VW (WeConnect), Skoda (MySkoda), Seat (MyCar), Cupra (MyCupra), Audi (myAudi)
- **Auto-fill on input** — "Von Fahrzeug abrufen" button fills SoC and odometer from vehicle API
- **Background sync service** — periodic vehicle status polling (configurable 1h–12h interval)
- **Vehicle sync history** — all synced data points stored in database
- **Settings UI** — Fahrzeug-API card with brand selection, credentials, connection test, manual sync, auto-sync toggle
- **Modular connector architecture** — plugin-based design, new brands can be added easily
- **Optional dependencies** — vehicle API packages only needed when used (graceful degradation)

## v1.4.4 (2026-04-04)
- **Average lines in all monthly charts** — dashed Ø lines for costs, kWh, and CO2

## v1.4.3 (2026-04-04)
- **Average line in monthly cost chart** — dashed line showing Ø cost per month

## v1.4.0 (2026-04-04)
- **Auto CO2 backfill** — missing CO2 values are automatically fetched from ENTSO-E after CSV import
- **Manual backfill button** — "CO₂ nachladen" in ENTSO-E settings with live progress
- **Background processing** — rate-limit aware with automatic retries

## v1.3.1 (2026-04-04)
- Fix uniform chart heights across all dashboard rows

## v1.3.0 (2026-04-04)

### New Features
- **PV charging** — third charge type "PV (Solar)" alongside AC/DC
- **PV system configuration** — kWp, annual yield, lifetime, production CO2 in settings
- **Auto-calculated PV CO2** — from system specs (e.g. 10kWp → ~42 g/kWh)
- **PV auto-fill** — selecting PV pre-fills CO2 and price fields
- **AC/DC/PV comparison** — dashboard table includes PV column when data exists
- **PV filter** — history filterable by PV charge type
- **Mobile-friendly charts** — responsive sizing, fewer ticks, smaller fonts, shorter legends on small screens

## v1.2.1 (2026-04-04)
- **CSV import via web UI** — upload Google Sheet CSV directly in settings (no CLI needed)
- Refactored import logic into reusable `import_csv_data()` function

## v1.2.0 (2026-04-04)

### New Features
- **Vehicle configuration** — car model, battery capacity, max AC power editable in settings
- **THG quota management** — add/delete yearly CO2 bonus payouts, deducted from total costs
- **Odometer tracking** — km field per charge, inline editing in history view
- **Charging hour** — select hour (00-23) for hour-specific ENTSO-E CO2 data
- **Recuperation tracking** — configurable kWh/km rate, total energy recovered, extra km, recuperation cycles
- **CO2 break-even chart** — cumulative CO2 savings vs. battery production with break-even line
- **Well-to-wheel CO2** — configurable fossil car WTW emissions (default 164 g/km DE average)
- **Auto-calculated charging losses** — from SoC difference and battery capacity when not manually entered
- **New dashboard KPIs** — net costs (after THG), consumption kWh/100km, cost per 100km, charge cycles, recuperation stats
- **CO2 charts** — monthly CO2 emissions bar chart, cumulative CO2 savings line chart
- **Improved dashboard layout** — AC/DC and yearly tables separated, full-width cost chart

### Fixes
- Fix ENTSO-E connection test button (hidden input override)
- Fix GitHub username in settings template and update checker
- Auto-migrate database schema (adds columns without data loss)

## v1.1.0 (2026-04-04)
- Vehicle configuration in settings
- THG quota tracking

## v1.0.2 (2026-04-04)
- Fix GitHub username in update checker and settings link

## v1.0.1 (2026-04-04)
- Fix ENTSO-E connection test button

## v1.0.0 (2026-04-04)
- Initial release
