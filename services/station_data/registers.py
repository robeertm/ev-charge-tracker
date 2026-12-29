# -*- coding: utf-8 -*-
"""National charging-point registers: one open file per country, downloaded
at most once a month and only once a charge lies in that country, then
searched locally. Nothing about the charge is sent — the request is the same
for every install.

Ready: Germany (Bundesnetzagentur, CC BY 4.0) and France (IRVE consolidation
on data.gouv.fr, Licence Ouverte 2.0). The other countries are described but
stay off until a source is open AND needs no key (OpenStreetMap covers them).
"""
from __future__ import annotations

import csv
import io
import re

from . import net
from .base import Adapter, kind_from, parse_power, station

DE_PAGE_URL = ('https://www.bundesnetzagentur.de/DE/Fachthemen/ElektrizitaetundGas/'
               'E-Mobilitaet/start.html')
_DE_FILE = re.compile(r'https://data\.bundesnetzagentur\.de/[^"\'\s<>]*'
                      r'Ladesaeulenregister[^"\'\s<>]*\.csv', re.I)
FR_FILE_URL = 'https://www.data.gouv.fr/fr/datasets/r/eb76d20a-8501-400e-b336-d85724de5435'

DE = Adapter(
    key='register:de',
    name='Ladesäulenregister (Bundesnetzagentur)',
    licence='CC BY 4.0',
    licence_url='https://creativecommons.org/licenses/by/4.0/',
    attribution='Bundesnetzagentur',
    url='https://www.bundesnetzagentur.de/ladesaeulenkarte',
    mode='country', countries=('DE',),
    bbox=(47.20, 5.80, 55.10, 15.10),
)
FR = Adapter(
    key='register:fr',
    name='Base nationale des IRVE (data.gouv.fr)',
    licence='Licence Ouverte 2.0',
    licence_url='https://www.etalab.gouv.fr/licence-ouverte-open-licence/',
    attribution='data.gouv.fr — Etalab, IRVE consolidation',
    url=('https://www.data.gouv.fr/fr/datasets/'
         'fichier-consolide-des-bornes-de-recharge-pour-vehicules-electriques/'),
    mode='country', countries=('FR',),
    bbox=(41.30, -5.20, 51.20, 9.70),
)
# Described, not used (see ``note``): OpenStreetMap answers there.
NL = Adapter(
    key='register:nl', name='NDW charging point open data', mode='country',
    licence='open data (terms to be verified)', licence_url='https://www.ndw.nu/',
    attribution='NDW', url='https://www.ndw.nu/', countries=('NL',), ready=False,
    note='format (OCPI feed) and licence not yet verified',
)
GB = Adapter(
    key='register:gb', name='National Chargepoint Registry (closed)', mode='country',
    licence='OGL v3.0', licence_url=('https://www.nationalarchives.gov.uk/doc/'
                                     'open-government-licence/version/3/'),
    attribution='Office for Zero Emission Vehicles',
    url='https://www.gov.uk/guidance/find-and-use-data-on-public-electric-vehicle-chargepoints',
    countries=('GB',), ready=False,
    note=('the registry closed in 2024; its successor is open data each operator '
          'publishes under the Public Charge Point Regulations 2023 — no single file'),
)
US = Adapter(
    key='register:us', name='Alternative Fuels Data Center (NREL)', mode='country',
    licence='U.S. government open data', licence_url='https://developer.nrel.gov/',
    attribution='U.S. Department of Energy, NREL', url='https://afdc.energy.gov/',
    countries=('US',), needs_key=True, ready=False, note='needs an API key',
)
NO = Adapter(
    key='register:no', name='NOBIL', mode='country',
    licence='NOBIL open data terms', licence_url='https://info.nobil.no/',
    attribution='NOBIL', url='https://info.nobil.no/', countries=('NO',),
    needs_key=True, ready=False, note='needs an API key',
)

ALL = (DE, FR, NL, GB, US, NO)


def de_file_url() -> str:
    """The register file carries its date in the name: read the link from the
    publisher's page."""
    html = net.fetch(DE_PAGE_URL, timeout=60)
    m = _DE_FILE.search(html.decode('utf-8', 'replace') if isinstance(html, bytes) else html)
    if not m:
        raise ValueError('register link not found on the publisher page')
    return m.group(0).replace('&amp;', '&')


def file_url(adapter: Adapter) -> str:
    if adapter.key == 'register:de':
        return de_file_url()
    if adapter.key == 'register:fr':
        return FR_FILE_URL
    raise ValueError(f'no file for {adapter.key}')


def _text_lines(path: str):
    with open(path, 'rb') as fh:
        head = fh.read(65536)
    enc = 'utf-8-sig'
    try:
        head.decode('utf-8')
    except UnicodeDecodeError as e:
        if e.start < len(head) - 4:      # not just a character cut at the end
            enc = 'cp1252'
    return io.open(path, 'r', encoding=enc, errors='replace', newline='')


def _num(value):
    try:
        return float(str(value).strip().replace(',', '.'))
    except (TypeError, ValueError):
        return None


def _merge(acc: dict, st: dict, ident=None) -> None:
    """One record per station: the files list every charging device (DE) or
    every charging point (FR); rows at the same spot of the same operator fold
    into one, keeping the highest power, DC if any is DC, the points summed."""
    key = ident or (round(st['lat'], 5), round(st['lon'], 5), (st['operator'] or '').casefold())
    old = acc.get(key)
    if old is None:
        acc[key] = st
        return
    if st['power_kw'] and (old['power_kw'] or 0) < st['power_kw']:
        old['power_kw'] = st['power_kw']
    if st['kind'] == 'DC' or old['kind'] is None:
        old['kind'] = st['kind'] or old['kind']
    if st.get('price') != old.get('price'):
        old.pop('price', None)           # two prices at one spot: neither
    if st['capacity']:
        old['capacity'] = (old['capacity'] or 0) + st['capacity']


def parse_de(path: str) -> list[dict]:
    """Bundesnetzagentur register CSV: a preamble, then the header row
    (``Betreiber`` … ``Breitengrad;Längengrad``), semicolons, decimal commas."""
    acc: dict = {}
    with _text_lines(path) as fh:
        reader = csv.reader(fh, delimiter=';')
        header = None
        for row in reader:
            if header is None:
                if 'Betreiber' in row and any(c.startswith('Breitengrad') for c in row):
                    header = {name.strip(): i for i, name in enumerate(row)}
                continue
            if len(row) < len(header) // 2:
                continue

            def col(*names):
                for n in names:
                    i = header.get(n)
                    if i is not None and i < len(row) and row[i].strip():
                        return row[i].strip()
                return None
            plugs = ' '.join(row[i] for n, i in header.items()
                             if n.startswith('Steckertypen') and i < len(row))
            power = parse_power(col('Nennleistung Ladeeinrichtung [kW]', 'Anschlussleistung'))
            dc = 'DC' in plugs.upper().split() or 'CHADEMO' in plugs.upper()
            street = ' '.join(x for x in (col('Straße'), col('Hausnummer')) if x)
            name = col('Standortbezeichnung') or ', '.join(x for x in (street, col('Ort')) if x)
            st = station(_num(col('Breitengrad')), _num(col('Längengrad')),
                         col('Anzeigename (Karte)', 'Betreiber'), name, power,
                         kind_from(power, dc), col('Anzahl Ladepunkte'))
            if st:
                _merge(acc, st)
    return list(acc.values())


def _true(value) -> bool:
    return str(value or '').strip().lower() in ('true', '1', 'vrai', 'yes', 'oui')


def parse_fr(path: str) -> list[dict]:
    """IRVE consolidation (schema 2.x): one row per charging point, commas."""
    acc: dict = {}
    with _text_lines(path) as fh:
        for row in csv.DictReader(fh):
            lat, lon = _num(row.get('consolidated_latitude')), _num(row.get('consolidated_longitude'))
            if lat is None or lon is None:
                m = re.findall(r'-?\d+(?:\.\d+)?', row.get('coordonneesXY') or '')
                if len(m) == 2:
                    lon, lat = float(m[0]), float(m[1])     # "[lon, lat]"
            power = parse_power(row.get('puissance_nominale'))
            dc = _true(row.get('prise_type_combo_ccs')) or _true(row.get('prise_type_chademo'))
            op = (row.get('nom_operateur') or '').strip() or (row.get('nom_enseigne') or '').strip() \
                or (row.get('nom_amenageur') or '').strip()
            st = station(lat, lon, op, row.get('nom_station'), power, kind_from(power, dc), 1,
                         price=row.get('tarification'))
            if st:
                # by spot and operator: some operators give every charging point
                # its own station id
                _merge(acc, st)
    return list(acc.values())


def parse(adapter: Adapter, path: str) -> list[dict]:
    if adapter.key == 'register:de':
        return parse_de(path)
    if adapter.key == 'register:fr':
        return parse_fr(path)
    raise ValueError(f'no parser for {adapter.key}')
