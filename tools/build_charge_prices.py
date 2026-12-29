#!/usr/bin/env python3
"""Build services/bundled/charge_prices.json.gz: what a kWh usually costs, per country.

    python3 tools/build_charge_prices.py            fetch Eurostat, write the file
    python3 tools/build_charge_prices.py --show DE   print one country of the current file

Used only as the last resort when neither a tariff nor a confirmed price is known (services/charge_prices.py), always
shown as an estimate. Works without a network: the file is part of the program.

Sources
* household / business: Eurostat nrg_pc_204 (2500-4999 kWh a year) and nrg_pc_205 (below 20 MWh a year), all taxes
  included, half-yearly. Reuse allowed with the source named (CC BY 4.0).
* EDITORIAL below: countries Eurostat does not cover, and the usual price at a public charger (AC / DC). Rounded by hand
  from published overviews (state of the date in AS_OF); there is no free official table for them.
"""
import gzip
import json
import sys
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / 'services' / 'bundled' / 'charge_prices.json.gz'
AS_OF = '2026-12'
API = 'https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/'
SINCE = '2017-S1'
CODES = {'EL': 'GR', 'UK': 'GB', 'EU27_2020': 'EU'}
# Kept in the national currency; every other country in euro (also those that joined the euro meanwhile: one series
# without a break).
NATIONAL = {'CZ': 'CZK', 'DK': 'DKK', 'HU': 'HUF', 'PL': 'PLN', 'RO': 'RON', 'SE': 'SEK', 'IS': 'ISK', 'NO': 'NOK',
            'TR': 'TRY'}

# country: (currency, household by half-year, business by half-year)
EDITORIAL = {
    'GB': ('GBP', {'2017-S1': .15, '2019-S1': .17, '2021-S1': .19, '2022-S1': .24, '2022-S2': .33, '2023-S1': .33,
                   '2023-S2': .28, '2024-S1': .25, '2024-S2': .24, '2025-S1': .26, '2026-S1': .27},
           {'2017-S1': .14, '2021-S1': .18, '2022-S2': .30, '2024-S1': .28, '2026-S1': .28}),
    'CH': ('CHF', {'2017-S1': .20, '2020-S1': .21, '2023-S1': .27, '2024-S1': .32, '2025-S1': .29, '2026-S1': .28},
           {'2017-S1': .19, '2023-S1': .26, '2024-S1': .30, '2026-S1': .27}),
    'US': ('USD', {'2017-S1': .13, '2021-S1': .137, '2022-S1': .15, '2023-S1': .16, '2024-S1': .165, '2025-S1': .172,
                   '2026-S1': .18}, {'2017-S1': .106, '2022-S1': .124, '2026-S1': .135}),
    'CA': ('CAD', {'2017-S1': .16, '2026-S1': .19}, {'2026-S1': .16}),
    'AU': ('AUD', {'2017-S1': .28, '2023-S1': .33, '2026-S1': .36}, {'2026-S1': .32}),
    'NZ': ('NZD', {'2017-S1': .29, '2024-S1': .33, '2026-S1': .37}, {'2026-S1': .27}),
    'JP': ('JPY', {'2017-S1': 25, '2022-S1': 31, '2026-S1': 32}, {'2026-S1': 28}),
    'CN': ('CNY', {'2026-S1': .55}, {'2026-S1': .75}),
    'KR': ('KRW', {'2017-S1': 125, '2023-S1': 150, '2026-S1': 160}, {'2026-S1': 170}),
    'IN': ('INR', {'2017-S1': 5.5, '2026-S1': 7}, {'2026-S1': 9.5}),
    'ZA': ('ZAR', {'2017-S1': 1.7, '2022-S1': 2.5, '2026-S1': 3.7}, {'2026-S1': 3.2}),
    'BR': ('BRL', {'2017-S1': .60, '2022-S1': .85, '2026-S1': .95}, {'2026-S1': .85}),
    'MX': ('MXN', {'2026-S1': 1.6}, {'2026-S1': 3.2}),
    'SG': ('SGD', {'2017-S1': .22, '2026-S1': .30}, {'2026-S1': .28}),
    'HK': ('HKD', {'2017-S1': 1.15, '2026-S1': 1.5}, {'2026-S1': 1.5}),
    'IL': ('ILS', {'2017-S1': .50, '2026-S1': .64}, {'2026-S1': .60}),
    'AE': ('AED', {'2026-S1': .35}, {'2026-S1': .42}),
    'UA': ('UAH', {'2017-S1': 1.3, '2021-S1': 1.68, '2023-S1': 2.64, '2024-S2': 4.32}, {'2021-S1': 3.2, '2026-S1': 8}),
}
# usual price at a public charger today: (AC, DC) in the currency of the country above
PUBLIC = {
    'DE': (.52, .60), 'AT': (.50, .60), 'CH': (.45, .65), 'FR': (.40, .55), 'BE': (.48, .67), 'NL': (.48, .68),
    'LU': (.42, .60), 'IT': (.62, .72), 'ES': (.42, .53), 'PT': (.45, .65), 'IE': (.52, .70), 'GB': (.54, .82),
    'FI': (.28, .37), 'EE': (.30, .38), 'LV': (.30, .42), 'LT': (.30, .41), 'SI': (.38, .55), 'SK': (.42, .54),
    'GR': (.45, .56), 'HR': (.40, .55), 'CY': (.35, .50), 'MT': (.35, .50), 'BG': (.33, .40), 'EU': (.45, .56),
    'DK': (3.2, 3.8), 'SE': (4.2, 5.5), 'NO': (4.5, 6.0), 'IS': (45, 65), 'PL': (1.9, 2.6), 'CZ': (9.5, 13),
    'HU': (180, 245), 'RO': (2.1, 2.6), 'TR': (9, 13), 'US': (.30, .54), 'CA': (.30, .60), 'AU': (.45, .65),
    'NZ': (.45, .80), 'JP': (45, 75), 'CN': (1.2, 1.3), 'KR': (300, 350), 'IN': (14, 20), 'ZA': (5.9, 7.5),
    'BR': (1.9, 2.3), 'MX': (5, 8), 'SG': (.60, .70), 'HK': (3, 4), 'IL': (1.3, 2.0), 'AE': (.70, 1.2), 'UA': (12, 17),
}
# units per euro, only used until the daily reference rates are there (or without a network)
FX = {'USD': 1.07, 'GBP': .835, 'CHF': .924, 'CAD': 1.53, 'AUD': 1.64, 'NZD': 1.99, 'SEK': 11.2, 'NOK': 10.6,
      'DKK': 7.47, 'ISK': 136, 'PLN': 4.44, 'CZK': 24.5, 'HUF': 366, 'RON': 5.35, 'BGN': 1.95583, 'TRY': 55,
      'JPY': 174, 'CNY': 7.14, 'KRW': 1430, 'INR': 100, 'ZAR': 19.1, 'BRL': 6.06, 'MXN': 21.3, 'SGD': 1.39,
      'HKD': 8.37, 'ILS': 3.55, 'AED': 3.92, 'UAH': 50}
# a country in no table: world average for a household, in USD
WORLD = ('USD', .16)


def eurostat(table, band, currency):
    url = (f'{API}{table}?format=JSON&lang=EN&siec=E7000&nrg_cons={band}&unit=KWH&tax=I_TAX&currency={currency}'
           f'&sinceTimePeriod={SINCE}')
    with urllib.request.urlopen(url, timeout=60) as r:
        d = json.load(r)
    geo = d['dimension']['geo']['category']['index']
    times = d['dimension']['time']['category']['index']
    out = {}
    for code, i in geo.items():
        row = {}
        for t, j in times.items():
            v = d['value'].get(str(i * len(times) + j))
            if v and v > 0:
                row[t] = round(v, 4)
        if row:
            out[CODES.get(code, code)] = row
    return out


def build():
    doc = {'v': 1, 'as_of': AS_OF, 'household': {}, 'business': {}, 'currency': {}, 'public': {}, 'fx': FX,
           'world': WORLD}
    for key, table, band in (('household', 'nrg_pc_204', 'KWH2500-4999'), ('business', 'nrg_pc_205', 'MWH_LT20')):
        eur, nac = eurostat(table, band, 'EUR'), eurostat(table, band, 'NAC')
        for cc in eur:
            if cc in EDITORIAL or cc == 'EA':
                continue
            cur = NATIONAL.get(cc, 'EUR')
            doc[key][cc] = nac.get(cc, {}) if cur != 'EUR' else eur[cc]
            doc['currency'][cc] = cur
    for cc, (cur, house, work) in EDITORIAL.items():
        doc['currency'][cc], doc['household'][cc], doc['business'][cc] = cur, house, work
    doc['public'] = {k: list(v) for k, v in PUBLIC.items()}
    missing = [cc for cc in PUBLIC if cc not in doc['household']]
    if missing or len(doc['household']) < 50:
        raise SystemExit(f'incomplete: {missing} {len(doc["household"])}')
    return doc


def main():
    if '--show' in sys.argv:
        doc = json.loads(gzip.decompress(OUT.read_bytes()))
        cc = sys.argv[-1].upper()
        print({k: doc[k].get(cc) for k in ('currency', 'household', 'business', 'public')})
        return
    raw = json.dumps(build(), sort_keys=True, separators=(',', ':')).encode()
    OUT.write_bytes(gzip.compress(raw, 9, mtime=0))
    print(OUT, len(raw), 'bytes,', OUT.stat().st_size, 'compressed')


if __name__ == '__main__':
    main()
