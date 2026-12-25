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
