# Charging invoice import

`POST /api/import/charging-invoice` takes the sessions of one charging provider's
invoice and files them against the charges the tracker already knows:

- a session that matches a charge gives that charge the **billed price** (marked "price from invoice"),
- a session the tracker never saw becomes a **new charge** (marked "from invoice"),
- a session that could belong to more than one charge, or only half fits, goes to a
  **list to confirm** in *Settings → Invoice import*,
- the **same invoice sent twice changes nothing**.

The endpoint is meant for programs that read invoices for you — for example the
self-hosted mail assistant [Postwache](https://github.com/robeertm/Postwache),
which forwards the invoices of your charging providers here — but anything that
can send JSON can use it: a script, a home automation, a spreadsheet macro.

The body is described by a versioned JSON Schema:
[`charging-invoice.schema.json`](charging-invoice.schema.json) (version 1).

## Switching it on

1. *Settings → Invoice import → Create token*. The token is shown **once**; the
   tracker stores only its SHA-256 hash. Copy it into the sending program.
2. Copy the address shown on the same card (it ends in
   `/api/import/charging-invoice`).
3. *Renew* replaces the token (the old one stops working at once), *Delete*
   switches the import off: without a token the endpoint answers `404`.

Every request carries the token as a bearer token:

```
Authorization: Bearer <token>
Content-Type: application/json
```

The token can only feed this endpoint. It cannot read anything else, change
settings or delete charges, and the web login is not needed for this path.

## The document

```json
{
  "schema_version": 1,
  "provider": "Example Charge",
  "invoice": {
    "number_sha256": "403af1972c5119c695cb25aecd58b9db124f0a05a4b6cf414eceafb6975eb317",
    "date": "2026-11-03",
    "period": {"from": "2026-10-01", "to": "2026-10-31"},
    "currency": "EUR",
    "total": 25.15
  },
  "items": [
    {
      "ref": "S-0042",
      "start": "2026-10-12T15:22:00+02:00",
      "end": "2026-10-12T15:45:00+02:00",
      "kwh": 36.0,
      "price": 20.16,
      "charge_type": "DC",
      "location": "Example Street 1, Sample Town",
      "evse_id": "DE*EXA*E0001*1"
    }
  ],
  "base_fee": {"amount": 4.99, "from": "2026-10-01", "to": "2026-10-31"}
}
```

| Field | Required | Meaning |
|---|---|---|
| `schema_version` | yes | Always `1`. |
| `provider` | yes | Provider name as it should appear in the tracker (1–64 characters). Compared case-insensitively with known providers. |
| `invoice.number_sha256` | yes | SHA-256 (lowercase hex) of the invoice number as printed, whitespace around it removed. The number itself is never sent. With `provider` it identifies the invoice. |
| `invoice.period.from` / `.to` | yes | Billing period, both days included. |
| `invoice.date` | no | Invoice date. |
| `invoice.currency` | no | ISO 4217, default `EUR`. Must equal the tracker's currency (no conversion). |
| `invoice.total` | no | Invoice total (informational). |
| `items[]` | yes | One entry per session, 0–500 entries. |
| `items[].start` | yes | ISO 8601 date-time. Without an offset it is local time of the tracker. |
| `items[].end` | no | ISO 8601 date-time. Recommended: without it only the start is compared. |
| `items[].kwh` | yes | Billed energy, > 0. |
| `items[].price` | yes | Gross amount of the line, session and blocking fees included. |
| `items[].session_fee`, `items[].blocking_fee` | no | Parts of `price` that are fees; kept apart in the tracker. |
| `items[].unit_price` | no | Printed price per kWh (informational). |
| `items[].charge_type` | no | `AC` or `DC`. Otherwise inferred from kWh and duration (above 24.2 kW average = DC). |
| `items[].location`, `items[].evse_id`, `items[].ref` | no | Shown in the tracker; never used to match. |
| `base_fee` | no | Base fee billed for `from`..`to` (see below). |
| `vehicle_id` | no | Car that new charges belong to. Needed to create charges when the tracker has more than one active car. |
| `tolerance` | no | `minutes` (1–240, default 45), `kwh_percent` (0–50, default 20), `kwh_min` (0–10, default 1.5). |
| `dry_run` | no | `true` = answer as usual, write nothing. Same as `?dry_run=1`. |

How to compute the hash of an invoice number, e.g. in a shell:

```sh
printf '%s' 'INV-2026-0001' | sha256sum
```

## How a session is matched

For every item the tracker looks at the charges of all active cars (or only the
given `vehicle_id`):

- **Time:** the charge's window overlaps the session, or its start is at most
  `tolerance.minutes` away from the session's start. A charge that only knows its
  day (no clock time) fits on the same day.
- **Energy:** the charge's kWh is within `kwh_percent` of the billed kWh, but at
  least `kwh_min` kWh apart is always accepted.
- A charge that already took its price from an invoice is not matched again.

| Situation | Result |
|---|---|
| exactly one charge fits time **and** energy (and the charge has a clock time) | `changed` — price, fees and billed kWh go into that charge |
| no charge fits the time | `accepted` — a new charge "from invoice" is created |
| several charges fit, or one fits the time but not the energy, or one fits only by the day | `unmatched` — listed in the settings to confirm |
| this session (same provider, start, end and kWh) was imported before | `duplicate` — nothing happens |

What `changed` writes: the price per kWh is `(price − session_fee − blocking_fee) / kwh`,
the fees go into the charge's fee fields, the billed kWh replace the charge's
estimate (unless a wallbox meter measured that charge), and the provider is set
when the charge had none. A discount already applied to the charge stays and comes
off the new price. Location and charging point of the invoice only fill empty fields.

Unmatched items stay in *Settings → Invoice import* (all of them, 20 per page) until
they settle by themselves (below) or someone assigns them to one of the suggested
charges, creates a new charge from them, or discards them.

### Settling by itself

Lines left in the list to confirm are looked at again by the tracker — at its start
and after every import — and settle by themselves when the answer is clear:

- exactly **one free charge on the same day** whose energy is within 3 % (or 0.5 kWh)
  of the billed kWh and whose operator is the provider or empty takes the invoice
  price, marked "price from invoice";
- **one day off** counts only when no charge of the day fits the energy and the
  charge already has the invoice's price;
- two lines for the same charge, several fitting charges or a different operator
  stay open.

Every line that stays open names its reason. A line that settled by itself is
listed under *Assigned by itself* with **Undo**: the charge gets its old values
back and the line is not settled by itself again. Before more than a few lines are
written the database is backed up. `python scripts/invoice_auto_settle.py --data-dir
<folder with ev_tracker.db>` shows what would happen (counts, reasons, sums per
year); `--apply` runs it. `EV_NO_INVOICE_AUTO=1` switches the automatic run off.

### Base fee

`base_fee.amount` is spread over `from`..`to` and turned into a monthly amount
(a full calendar month = the amount itself). If the provider already has a fee
period covering that range with the same monthly amount, nothing changes
(`known`). If it has none there, a new period is added **for review**: it is
shown under *Settings → Base fees* and counts only after it was confirmed
(`added`). If a period with a different amount covers the range, nothing is
changed and the answer says `differs`.

## Answer

`200 OK` for a processed invoice (also for a dry run and for a duplicate):

```json
{
  "ok": true,
  "schema_version": 1,
  "result": "imported",
  "dry_run": false,
  "provider": "Example Charge",
  "counts": {"accepted": 0, "changed": 1, "duplicate": 0, "unmatched": 0},
  "items": [
    {"index": 0, "ref": "S-0042", "status": "changed", "charge_id": 546}
  ],
  "base_fee": {"status": "added", "monthly": 4.99}
}
```

- `result`: `imported`, `duplicate` (this invoice was imported before — nothing
  was written, `counts` repeats every item as `duplicate`) or `dry_run`.
- `items[].status`: `accepted`, `changed`, `duplicate` or `unmatched`.
- `items[].charge_id`: the charge that was changed or created (in a dry run: the
  charge that would be changed; `null` for one that would be created).
- `items[].reason` (only for `unmatched`): `several_candidates`, `energy_differs`,
  `day_only`, `already_invoiced`, `vehicle_unknown`.
- `items[].candidates` (only for `unmatched`): ids of the charges that came into question.
- `base_fee.status`: `none`, `known`, `added`, `differs`.

## Errors

Every error is JSON with an `error` code.

| Status | `error` | Meaning |
|---|---|---|
| 400 | `invalid_json` | The body is not JSON (or not an object). |
| 400 | `unsupported_schema_version` | `schema_version` is missing or not `1`. |
| 400 | `invalid_payload` | The body does not follow the schema. `details` lists `{"path": "items[2].kwh", "error": "required"}` entries (`required`, `type`, `range`, `format`, `unknown_field`, `too_many`, `too_long`). |
| 401 | `unauthorized` | Token missing or wrong (`WWW-Authenticate: Bearer`). |
| 404 | `not_found` | The import is switched off (no token created). |
| 413 | `too_large` | Body larger than 1 MB. |
| 422 | `currency_mismatch` | `invoice.currency` differs from the tracker's currency. |
| 422 | `vehicle_unknown` | `vehicle_id` names no car of this tracker. |
| 429 | `too_many_attempts` | Too many failed tokens in the last minute (counted for all callers); retry after `Retry-After` seconds. |
| 503 | `setup_pending` | The tracker is still in its first-run setup. |

## Example with curl

```sh
curl -sS https://tracker.example/api/import/charging-invoice?dry_run=1 \
  -K <(printf 'header = "Authorization: Bearer %s"\n' "$TRACKER_INVOICE_TOKEN") \
  -H 'Content-Type: application/json' \
  --data @invoice.json
```

Reading the header from a pipe keeps the token out of the process list. Drop
`?dry_run=1` once the answer looks right.

## Privacy

The tracker stores per invoice: provider, the hash of the invoice number, period,
the time of the import and the counts; per item: start, end, kWh, amounts,
location, charging point id and the reference. It never asks for or stores the
invoice number itself, an address of the account holder or any login of the
provider. Deleting the token does not delete imported data.
