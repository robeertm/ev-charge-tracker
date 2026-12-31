# Fuel price sources

Adapters that fetch published weekly or monthly retail fuel prices per
country and region, so a charge can be compared with what the same distance
would have cost in a fuel car (comparison car x fuel price at the place and
time of the charge). Code: `services/fuel_price/sources/`.

The adapters are pure fetchers and parsers. They never write to the database:
every adapter returns rows in one format, the caller stores them (the
`fuel_prices` table). A row is a dict with `source`, `country` (ISO 3166-1
alpha-2), `region` (empty for the whole country, else an ISO 3166-2 code such
as `US-CA`, `JP-13`, `CA-ON`; the US oil districts use `PADD1` ...
`PADD5XCA`), `station_key` (the city name for city rows, else empty), `fuel`
(`petrol`, `diesel`, `lpg`), `grade` (`ron91`/`ron95`/... or `regular`/
`midgrade`/`premium`, `standard` for diesel and LPG), `period_start`,
`period_end` (ISO dates), `price` (major currency unit per `unit`, e.g.
pounds, not pence), `currency`, `unit` (`L` or `gal_us`) and `level`
(`country`, `region`, `city`). Rows computed from other rows carry
`derived: true`, estimates carry `estimated: true`.

## Sources

| Stage | Source | Coverage | Licence | Notes |
|---|---|---|---|---|
| 1 | EU Weekly Oil Bulletin (European Commission) | EU-27, weekly since 2005; Euro-super 95, diesel, LPG, with taxes | CC BY 4.0 | One XLSX; the link has a changing document id, read from the bulletin page each time |
| 1 | UK DESNZ Weekly road fuel prices | United Kingdom, weekly since 2003; unleaded and diesel pump price | OGL v3.0 | CSV links read from the GOV.UK content API; pence per litre, stored as GBP |
| 1 | US EIA retail pump prices (bulk `PET.zip`) | United States: nation, PADD districts, 9 states, 10 cities; regular, midgrade, premium, diesel | Public domain, "Source: EIA" | USD per US gallon (`unit` = `gal_us`). 55 MB, read line by line, only the needed series are kept, fetched once a week |
| 1 | Statistics Canada table 18-10-0001-01 | Canada, monthly, about 20 cities; self-service regular, premium, diesel | Statistics Canada Open Licence | Province and country rows are derived (unweighted mean of the cities, `derived`) |
| 1 | New Zealand MBIE weekly-table.csv | New Zealand, weekly | CC BY 4.0 | See "Known limits" |
| 1 | Japan ANRE oil product retail survey | Japan, weekly since 1990, 47 prefectures; regular, high-octane, diesel; yen per litre incl. tax | Public Data License 1.0 | Workbook link read from the results page; the site only answers browser-style requests |
| 1 | Malaysia data.gov.my `fuelprice` | Malaysia, weekly; RON95, RON97, diesel | CC BY 4.0 | Setting `fuel_prices_my_subsidised` chooses the market price (default) or the subsidised citizen price |
| 4 | World Bank Global Fuel Prices Database | about 170 countries, monthly, 12/2015 - 04/2025; USD per litre | ODbL 1.0 | Only for countries no stage 1 source covers. Attribution must be shown |
| 5 | Estimate | any country with a World Bank price | computed | Last published price x Brent ratio (EIA daily Brent, public domain). Always marked `estimated` and shown as "estimate" |

Each adapter module has `META` with the name, link, licence and the
attribution line to show next to the numbers.

## In the app: one-time window, report line, settings

`services/fuel_price/ui.py`, texts `fuelui.*` / `fuelset.*`, script `static/js/fuel_ui.js`.

* Marker `AppConfig fuel_intro_v1`, set at the first start of this version: `due` when the installation already has
  charges, `fresh` otherwise (no window, the run is allowed right away). The window claims the marker
  (`POST /api/fuel/intro/claim`, `due` -> `shown`), so it opens once per installation, on the dashboard or the report,
  and waits while another window is open. To see it again on a test installation set the marker back to `due`.
* `POST /api/fuel/intro/start` stores the confirmed fuel, country and key and starts the run; progress comes from
  `GET /api/fuel/backfill`.
* The report line appears while the run has never been confirmed or is running.
* Settings keys: `vehicles.fossil_ref_fuel` / `fossil_l_per_100km`, `fuel_price_fallback`, `home_country` /
  `home_region`, `fuel_prices_auto`, `fuel_sources_off` (comma-separated source names), `tankerkoenig_key` /
  `tankerkoenig_enabled`, `fuel_real_consumption` (`true` = on) and `fuel_real_consumption_pct`.
* Real-world surcharge: off by default. It applies to litres derived from the WLTP CO2 figure only. Basis: the
  European Commission's first report on on-board fuel consumption meters (2024, cars of 2021), petrol and diesel
  about 20 % above WLTP. CO2 figures are not changed.
* The key is write-only: no page and no API returns it.

## Fetching

* Only countries the user has charged in, plus the home country, are asked
  for. A country with a stage 1 source never goes to the World Bank.
* Checked once a week, plus a random offset of up to a day (same rhythm as the
  fuel-car catalogue). A source is also due when a new country joins.
* Checked before the swap: enough rows, well-formed, nearly all prices within
  0.3 - 4 EUR per litre equivalent, not suddenly far fewer rows than the last
  time. A failed fetch or check keeps the old data; the next attempt comes a
  day later (EIA: three days, its bulk file is fetched once a week, never per
  charge).
* Switch: Settings `fuel_prices_auto`, environment `EV_FUEL_PRICES=off`.
* Mirrors / overrides: `EV_FUEL_NZ_URL`, `EV_FUEL_WB_URL`.
* History kept: the last 10 years.

## Known limits

* **New Zealand**: the ministry's site sits behind a bot-protection service
  that answers scripted downloads with a challenge page. The adapter reports
  "blocked by the source" and keeps the old data; the parser (long and wide
  layout) is covered by tests only. A mirror can be set with `EV_FUEL_NZ_URL`.
  The adapter does not try to get around the protection.
* **World Bank**: the layout of the workbook is read tolerantly (sheet per fuel
  or one long sheet, countries by ISO code or English name); it was not checked
  against the live file when this was written (the catalogue API refused the
  build host with HTTP 429). The check before the swap decides whether what
  arrives is usable. Set the file address with `EV_FUEL_WB_URL` if the
  catalogue lookup finds no link.
* **Japan**: the site rejects requests that do not look like a browser (an
  empty answer), so this adapter alone sends a browser-style `User-Agent`.
* The estimate assumes an unchanged exchange rate unless the caller passes an
  `fx` function, and moves one to one with Brent, which over-states swings
  because taxes dilute them.

## Station history (France, Spain, Italy) and Tankerkönig live

Stage 1 sources at station level: `services/fuel_price/sources/fr_prix_carburants.py`,
`es_miteco.py`, `it_mimit.py`, shared pieces in `stations.py`. They are not part
of the weekly country loop (`ADAPTERS`): they need the places and days of the
user's charges, so they are listed in `STATION_ADAPTERS` and called as
`fetch(countries, get, since, points=[Point(day, lat, lon), ...], report=None)`
(`stations.points_from_charges` builds the points). Rows are in the format above
with `level` `area` (extra keys `lat`/`lon`, `stations`) or `region`. The caller
(S5) stores them and maps the grade names (`ron95` = Super 95, `ron98`, `e10`,
`standard`) onto those of the cache.

| Country | Source | Licence | History | Raw files |
|---|---|---|---|---|
| France | prix-carburants.gouv.fr: yearly ZIP (`opendata/annee/<year>`, from 2007) and daily ZIP (`opendata/jour/<yyyymmdd>`, last 28 days) | Licence Ouverte 2.0 | since 2007 | yearly ZIP 32-36 MB (about 400 MB of XML, read as a stream), daily ZIP 1.1 MB |
| Spain | MITECO REST `EstacionesTerrestresHist` (per province and day, whole-day file as a fallback) | public sector information, reuse with attribution | on request per day | JSON per province and day |
| Italy | MIMIT Osservaprezzi `prezzo_alle_8`: quarterly tar.gz archive (from 2015) and the file of the latest extraction; the separator is `\|` since 2026-02-10, `;` before | IODL 2.0 | since 2015, a quarter only once it is over | quarter about 50 MB, today's file 4 MB, station list 3.6 MB |

What is kept: while a file is read, the prices are condensed at once around the
user's charges - **area** = median of the stations within 5 km of the charge
position on the charge day (15 km when there is none within 5 km), stored with
the centre of a 0.01 degree cell, not the exact position; **region** = median
of all stations of the département / province that day. The downloaded files
are written to a private spool folder and deleted when the run is over (also on
errors); nothing else is kept. The position of a charge never leaves the
device: the bulk files are downloaded as they are and searched locally, no
request carries a position. Only countries and days the user has charged in are
loaded. `report` (a dict) receives `days_done`, `days_missing`, `errors`,
`downloaded_bytes` and `peak_raw_bytes`.

Space (measured): about 2.2 KB in the database per charge day (about 10 rows of
220 bytes: area and region for up to five grades); on disk during a run at most
one raw file at a time (France yearly: 31.7 MB measured, Italy quarter 50 MB,
Italy today 3.9 MB), gone afterwards. One France year of XML took 10 min on a
heavily loaded Pi (niced, load 45); the memory stays small because the XML is
streamed and only stations around a charge or in the charge's département are
kept.

Notes and limits:

* France: a station reports each price change; the price of a day is the last
  change on or before that day, not older than 14 days. Overseas départements
  are read like the others. E85 is left out.
* Italy: the self-service price is used, the served price only when there is no
  other; only "Benzina", "Gasolio" and "GPL" (special brands left out). The
  station register is the current one for every day (the quarterly archive of
  it is 110 MB each): a station that has since closed is missing. The register
  holds some stations with a wrong position (e.g. exactly the centre of a
  city); the region of a charge is therefore the one most stations around it
  belong to, not the nearest station's. A quarter is archived only after it is
  over: for the running quarter only the latest extraction is available, other
  days are reported in `days_missing` and found on a later run.
* Spain: the province of a charge is not known before the download, so the 3
  provinces whose capital is nearest are asked for per charge day (a pause of
  0.4 s between requests). The service answered HTTP 503 from the build host
  when this was written, so the JSON layout (`Latitud`, `Longitud (WGS84)`,
  `IDProvincia`, `Precio Gasolina 95 E5`, ...) is from the published
  description and covered by tests only; a failed fetch keeps the old data.
* A median of a few stations is as good as the register: `stations` says how
  many it is made of.

### Tankerkönig (Germany, live, off)

`tankerkoenig.py`: the Tankerkönig data (Markttransparenzstelle für Kraftstoffe,
CC BY 4.0) is available with an API key per user (one request per minute, no
regular mass requests not triggered by the user). So it is **off** unless the
user enters their own key (Settings `tankerkoenig_key`) AND turns on
`tankerkoenig_enabled`; `EV_TANKERKOENIG=off` overrides. For each NEW charge
`schedule(charge_id, day)` books ONE `list.php` request 1-10 minutes later at
random; `tick(describe, sink)` (called by the background loop) runs at most one
due job and never faster than one per minute (also at most 30 per day). The
position is rounded to 0.05 degree (about 5 km), radius 10 km, only the fuel of
the comparison car (`e5`/`e10`/`diesel`); the median of the open stations is one
`area` row for the charge day, marked `live`: "live from the charge day". A
charge older than yesterday gets nothing (no history), a failed request is not
repeated. The key is never logged, never returned by `status()`, never part of
an error text or of the state file. The Tankerkönig archive is CC BY-NC-SA and
only for checked accounts, so it is not used (option O2).

Attribution per source: the `META['attribution']` line of each module, to be
shown with a link next to the numbers.

### Not built (option O1)

Australia (NSW CC BY-SA, WA, QLD) as stage 1 area/region sources.

## Excluded sources

Not used, because the licence is unclear, needs payment or only allows
non-commercial use:

* GlobalPetrolPrices - paid data access, no free reuse.
* fuel-prices.eu - no reuse terms.
* AIP (Australian Institute of Petroleum) - terms do not allow reuse of the data.
* Opinet (Korea) - key and terms limit use to the registered application.
* E-Control (Austria) - no terms of use published for the price data.
* Mexico CNE, Chile, Argentina - licence unclear.
* South Africa - data only for non-commercial use.
