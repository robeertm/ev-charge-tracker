"""Spain - MITECO "Precios de carburantes en las gasolineras" (station level).

Ministerio para la Transición Ecológica y el Reto Demográfico, public sector
information that may be reused with the source named. The REST service
answers one day of one province as JSON:

  ``.../ServiciosRESTCarburantes/PreciosCarburantes/EstacionesTerrestresHist/FiltroProvincia/<dd-mm-yyyy>/<province id>``

and one whole day (all of Spain, several MB) as
``.../EstacionesTerrestresHist/<dd-mm-yyyy>`` - used only when a province
request does not work. Station fields: ``Latitud``, ``Longitud (WGS84)``
(decimal comma), ``IDProvincia``, ``Precio Gasolina 95 E5``,
``Precio Gasolina 95 E10``, ``Precio Gasolina 98 E5``, ``Precio Gasoleo A``,
``Precio Gases licuados del petr\u00f3leo``.

The province of a charge is not known before the download, so the three
provinces whose capital is nearest are asked for each charge day (a charge
near a border still finds its stations); the province of the nearest
station then names the region. The pause between two requests is polite
(``PAUSE_S``).
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date
from typing import Callable, Optional

from . import base, stations as st

logger = logging.getLogger(__name__)

SOURCE = 'es_miteco'
STAGE = 1
COUNTRIES = frozenset({'ES'})
PAGE_URL = 'https://geoportalgasolineras.es/'
HOST = 'https://sedeaplicaciones.minetur.gob.es/ServiciosRESTCarburantes/PreciosCarburantes/'
PROVINCE_URL = HOST + 'EstacionesTerrestresHist/FiltroProvincia/%s/%s'
DAY_URL = HOST + 'EstacionesTerrestresHist/%s'
MAX_DOWNLOAD = 60 * 1024 * 1024
PAUSE_S = 0.4
NEAREST_PROVINCES = 3
MIN_ROWS = 1
META = base.meta(
    'Ministerio para la Transición Ecológica y el Reto Demográfico - Geoportal de gasolineras',
    PAGE_URL, 'Public sector information, reuse with attribution',
    'Source: Ministerio para la Transición Ecológica y el Reto Demográfico (MITECO), '
    'Geoportal de gasolineras',
    levels=['area', 'region'])
LAT_RANGE = (27.0, 44.5)
LON_RANGE = (-19.0, 5.5)
FUEL_FIELDS = (('Precio Gasolina 95 E5', 'petrol', 'ron95'),
               ('Precio Gasolina 95 E10', 'petrol', 'e10'),
               ('Precio Gasolina 98 E5', 'petrol', 'ron98'),
               ('Precio Gasolina 98 E10', 'petrol', 'ron98'),
               ('Precio Gasoleo A', 'diesel', 'standard'),
               ('Precio Gases licuados del petróleo', 'lpg', 'standard'))
# INE province id → (ISO 3166-2:ES code, capital latitude, capital longitude)
PROVINCES = {
    '01': ('VI', 42.85, -2.67), '02': ('AB', 38.99, -1.86), '03': ('A', 38.35, -0.48),
    '04': ('AL', 36.84, -2.46), '05': ('AV', 40.66, -4.70), '06': ('BA', 38.88, -6.97),
    '07': ('PM', 39.57, 2.65), '08': ('B', 41.39, 2.17), '09': ('BU', 42.34, -3.70),
    '10': ('CC', 39.47, -6.37), '11': ('CA', 36.53, -6.29), '12': ('CS', 39.99, -0.04),
    '13': ('CR', 38.99, -3.93), '14': ('CO', 37.89, -4.78), '15': ('C', 43.37, -8.40),
    '16': ('CU', 40.07, -2.14), '17': ('GI', 41.98, 2.82), '18': ('GR', 37.18, -3.60),
    '19': ('GU', 40.63, -3.17), '20': ('SS', 43.32, -1.98), '21': ('H', 37.26, -6.95),
    '22': ('HU', 42.14, -0.41), '23': ('J', 37.78, -3.79), '24': ('LE', 42.60, -5.57),
    '25': ('L', 41.62, 0.62), '26': ('LO', 42.47, -2.45), '27': ('LU', 43.01, -7.56),
    '28': ('M', 40.42, -3.70), '29': ('MA', 36.72, -4.42), '30': ('MU', 37.98, -1.13),
    '31': ('NA', 42.82, -1.64), '32': ('OR', 42.34, -7.86), '33': ('O', 43.36, -5.85),
    '34': ('P', 42.01, -4.53), '35': ('GC', 28.12, -15.43), '36': ('PO', 42.43, -8.64),
    '37': ('SA', 40.97, -5.66), '38': ('TF', 28.47, -16.25), '39': ('S', 43.46, -3.81),
    '40': ('SG', 40.95, -4.12), '41': ('SE', 37.39, -5.98), '42': ('SO', 41.76, -2.47),
    '43': ('T', 41.12, 1.25), '44': ('TE', 40.35, -1.11), '45': ('TO', 39.86, -4.02),
    '46': ('V', 39.47, -0.38), '47': ('VA', 41.65, -4.72), '48': ('BI', 43.26, -2.93),
    '49': ('ZA', 41.50, -5.75), '50': ('Z', 41.65, -0.89), '51': ('CE', 35.89, -5.32),
    '52': ('ML', 35.29, -2.94),
}
ISO_OF = {k: 'ES-' + v[0] for k, v in PROVINCES.items()}


# ── parsing ─────────────────────────────────────────────────────────────
def parse(data, province: str = '') -> list:
    """Stations of an answer: ``[(lat, lon, region, {(fuel, grade): price})]``."""
    try:
        doc = json.loads(data if isinstance(data, str) else bytes(data).decode('utf-8-sig', 'replace'))
    except ValueError as exc:
        raise base.SourceError('answer is no JSON: %s' % exc)
    if not isinstance(doc, dict) or not isinstance(doc.get('ListaEESSPrecio'), list):
        raise base.SourceError('no station list in the answer')
    if str(doc.get('ResultadoConsulta') or 'OK').upper() != 'OK':
        raise base.SourceError('service answered: %s' % str(doc.get('ResultadoConsulta'))[:80])
    out = []
    for e in doc['ListaEESSPrecio']:
        if not isinstance(e, dict):
            continue
        lat = st.coord(e.get('Latitud'), *LAT_RANGE)
        lon = st.coord(e.get('Longitud (WGS84)'), *LON_RANGE)
        if lat is None or lon is None:
            continue
        pid = str(e.get('IDProvincia') or province or '').strip().zfill(2)
        region = ISO_OF.get(pid, '')
        prices = {}
        for key, fuel, grade in FUEL_FIELDS:
            v = base.num(e.get(key), 0.2, 6.0)
            if v is not None and (fuel, grade) not in prices:
                prices[(fuel, grade)] = v
        if prices:
            out.append((lat, lon, region, prices))
    return out


def nearest_provinces(lat: float, lon: float, n: int = NEAREST_PROVINCES) -> list:
    ranked = sorted(PROVINCES, key=lambda k: st.haversine_km(lat, lon, PROVINCES[k][1], PROVINCES[k][2]))
    return ranked[:n]


def _fmt(d: date) -> str:
    return d.strftime('%d-%m-%Y')


# ── fetching ────────────────────────────────────────────────────────────
def fetch(countries, get: Callable, since: Optional[date] = None, points=None,
          report: Optional[dict] = None, spool_dir: Optional[str] = None,
          today: Optional[date] = None, sleep: Callable = time.sleep) -> list:
    if countries is not None and 'ES' not in set(countries):
        return []
    today = today or date.today()
    oldest = base.cutoff(since) if since else date(2007, 1, 1)
    pts = [p for p in st.clean_points(points) if oldest <= p.day <= today]
    if not pts:
        return []
    cond = st.Condenser(pts)
    need = {}                                   # (day, province) -> True
    for p in pts:
        for pid in nearest_provinces(p.lat, p.lon):
            need[(p.day, pid)] = True
    done, missing, errors = set(), set(), []
    whole_day = {}
    asked = 0
    with st.Spool(spool_dir) as spool:
        for (d, pid) in sorted(need):
            if asked:
                sleep(PAUSE_S)
            asked += 1
            stations = None
            try:
                path = spool.fetch(get, PROVINCE_URL % (_fmt(d), pid), max_bytes=MAX_DOWNLOAD)
                with open(path, 'rb') as fh:
                    stations = parse(fh.read(), pid)
                spool.drop(path)
            except Exception as exc:  # noqa: BLE001 - try the whole-day file once per day
                if d not in whole_day:
                    try:
                        sleep(PAUSE_S)
                        path = spool.fetch(get, DAY_URL % _fmt(d), max_bytes=MAX_DOWNLOAD)
                        with open(path, 'rb') as fh:
                            whole_day[d] = parse(fh.read())
                        spool.drop(path)
                    except Exception as exc2:  # noqa: BLE001
                        whole_day[d] = None
                        errors.append('%s: %s' % (_fmt(d), str(exc2)[:160] or str(exc)[:160]))
                if whole_day.get(d):
                    want = ISO_OF[pid]
                    stations = [s for s in whole_day[d] if s[2] == want]
            if stations is None:
                missing.add(d)
                continue
            done.add(d)
            for lat, lon, region, prices in stations:
                cond.add_station(d, lat, lon, region, prices)
        stats = spool.stats()
    missing -= done
    rows = cond.rows(SOURCE, 'ES')
    st.report_into(report, days_done=sorted(done), days_missing=sorted(missing),
                   errors=errors, rows=len(rows), **stats)
    if not rows and errors:
        raise base.SourceError('; '.join(errors[:3]))
    return rows
