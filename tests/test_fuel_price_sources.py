# -*- coding: utf-8 -*-
"""Fuel price source adapters (S3): parsers, check before the swap, weekly
clock, estimate. Every download is a small invented fixture built here -
nothing touches the network.

Run with:  python3 -m pytest tests/test_fuel_price_sources.py
"""
import io
import json
import os
import random
import sys
import zipfile
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

openpyxl = pytest.importorskip('openpyxl')

from services.fuel_price.sources import (base, ca_statcan, countries, estimate,   # noqa: E402
                                         eu_oil_bulletin, jp_anre, my_datagov,
                                         nz_mbie, runner, uk_desnz, us_eia,
                                         worldbank, national_for, ADAPTERS)

SINCE = date(2020, 1, 1)


def _xlsx(sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets:
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _weeks(start, n):
    return [start + timedelta(days=7 * i) for i in range(n)]


# ── base ──────────────────────────────────────────────────────────────
def test_row_has_every_key_and_rounds():
    r = base.make_row('x', 'DE', 'petrol', 'ron95', base.week_of(date(2026, 12, 21)), 1.234567891, 'EUR')
    assert set(base.ROW_KEYS) <= set(r)
    assert r['period_start'] == '2026-12-21' and r['period_end'] == '2026-12-27'
    assert r['price'] == 1.23457 and r['unit'] == 'L' and r['level'] == 'country'
    assert base.month_of(2026, 12) == ('2026-12-01', '2026-12-31')
    assert base.month_of(2026, 2) == ('2026-02-01', '2026-02-28')


def test_num_and_dates():
    assert base.num('1,234.5') == 1234.5 and base.num('1,5') == 1.5
    assert base.num(None) is None and base.num('..') is None and base.num(True) is None
    assert base.num(5, 10, 20) is None
    assert base.as_date('21/12/2026') == date(2026, 12, 21)
    assert base.as_date('20261221') == date(2026, 12, 21)
    assert base.as_date('2026-12-21T00:00') == date(2026, 12, 21)
    assert base.as_date('nonsense') is None


def _rows(price, n=30, currency='EUR', unit='L'):
    return [base.make_row('x', 'DE', 'petrol', 'ron95', ('2026-01-05', '2026-01-11'),
                          price, currency, unit) for _ in range(n)]


def test_validate_plausibility_and_shrink():
    assert base.validate(_rows(1.8)) is None
    assert 'rows' in base.validate(_rows(1.8, 5))
    assert 'plausible' in base.validate(_rows(18.0))          # pence by mistake
    assert 'plausible' in base.validate(_rows(0.05))
    assert base.validate(_rows(3.5, currency='USD', unit='gal_us')) is None   # about 0.83 EUR/L
    assert 'plausible' in base.validate(_rows(1.8, currency='XXX'))
    assert 'current data' in base.validate(_rows(1.8, 30), previous=200)
    bad = _rows(1.8)
    del bad[0]['fuel']
    assert base.validate(bad) == 'malformed row'


def test_http_get_recognises_bot_protection(monkeypatch):
    class Resp:
        def __init__(self, body):
            self.body = body

        def read(self, n):
            return self.body[:n]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(base.urllib.request, 'urlopen',
                        lambda req, timeout: Resp(b'<html><script src="/_Incapsula_Resource?x"></script>'))
    with pytest.raises(base.SourceError, match='blocked'):
        base.http_get('https://example.invalid/x.csv')
    monkeypatch.setattr(base.urllib.request, 'urlopen', lambda req, timeout: Resp(b''))
    with pytest.raises(base.SourceError, match='empty'):
        base.http_get('https://example.invalid/x.csv')


# ── EU Weekly Oil Bulletin ─────────────────────────────────────────────
PAGE = ('<a href="/document/download/aaa_en?filename=Weekly%20Oil%20Bulletin%20Weekly%20prices%20with'
        '%20Taxes%20-%202026-09-21.xlsx">week</a>'
        '<a href="/document/download/906e60ca_en?filename=Weekly_Oil_Bulletin_Prices_History_maticni_4web.xlsx&amp;x=1">h</a>')


def _eu_book():
    head = ['Consumer prices', 'CTR', 'EU_price_with_tax_euro95', 'EU_price_with_tax_diesel', 'CTR',
            'DE_price_with_tax_euro95', 'DE_price_with_tax_diesel', 'DE_price_with_tax_heating_oil',
            'DE_price_with_tax_LPG', 'CTR', 'EL_price_with_tax_euro95', 'CTR', 'UK_price_with_tax_euro95']
    sub = [None] * len(head)
    unit = ['Date'] + [None] * (len(head) - 1)
    data = []
    for d in _weeks(date(2024, 1, 1), 60):
        data.append([datetime(d.year, d.month, d.day), 'EU_', 1700.0, 1800.0, 'DE_', 1850.5, 1790.0, 1100.0,
                     None, 'EL_', 1950.0, 'UK_', 1900.0])
    return _xlsx([('Prices with taxes', [head, sub, unit] + data), ('Prices wo taxes', [head])])


def test_eu_finds_history_link_on_the_page():
    url = eu_oil_bulletin.find_history_url(PAGE)
    assert url.startswith('https://energy.ec.europa.eu/document/download/906e60ca_en')
    assert '&x=1' in url and 'amp;' not in url
    with pytest.raises(base.SourceError):
        eu_oil_bulletin.find_history_url('<a href="/other.html">x</a>')


def test_eu_parse_codes_units_and_filter():
    rows = eu_oil_bulletin.parse(_eu_book(), {'DE', 'GR'}, SINCE)
    cs = {r['country'] for r in rows}
    assert cs == {'DE', 'GR'}                      # EU aggregate and UK columns left out
    de = [r for r in rows if r['country'] == 'DE' and r['fuel'] == 'petrol']
    assert len(de) == 60 and de[0]['price'] == pytest.approx(1.8505)
    assert de[0]['grade'] == 'ron95' and de[0]['currency'] == 'EUR' and de[0]['unit'] == 'L'
    assert not [r for r in rows if r['fuel'] == 'lpg']           # empty cells give no row
    assert all(r['level'] == 'country' and r['region'] == '' for r in rows)
    old = eu_oil_bulletin.parse(_eu_book(), {'DE'}, date(2024, 12, 1))
    assert min(r['period_start'] for r in old) >= '2024-12-01'


def test_eu_fetch_reads_page_then_file():
    seen = []

    def get(url, **kw):
        seen.append(url)
        return PAGE.encode() if url == eu_oil_bulletin.PAGE_URL else _eu_book()

    rows = eu_oil_bulletin.fetch({'DE', 'US'}, get, SINCE)
    assert seen[0] == eu_oil_bulletin.PAGE_URL and 'Prices_History' in seen[1]
    assert {r['country'] for r in rows} == {'DE'}
    assert eu_oil_bulletin.fetch({'US'}, get) == []


# ── UK DESNZ ──────────────────────────────────────────────────────────
UK_HEAD = ('Date,ULSP (Ultra low sulphur unleaded petrol) Pump price in pence/litre,'
           'ULSD (Ultra low sulphur diesel) Pump price in pence/litre,'
           'ULSP (Ultra low sulphur unleaded petrol) Duty rate in pence/litre,'
           'ULSD (Ultra low sulphur diesel) Duty rate in pence/litre,'
           'ULSP VAT percentage rate,ULSD VAT percentage rate\n')


def _uk_csv(start, n, p=150.6, d=184.7):
    lines = ['%s,%s,%s,52.95,52.95,20,20' % (w.strftime('%d/%m/%Y'), p + i / 10, d + i / 10)
             for i, w in enumerate(_weeks(start, n))]
    return '\ufeff' + UK_HEAD + '\n'.join(lines) + '\n'


def test_uk_parse_pence_to_pounds():
    rows = uk_desnz.parse(_uk_csv(date(2024, 1, 1), 5), SINCE)
    assert len(rows) == 10
    p = [r for r in rows if r['fuel'] == 'petrol'][0]
    assert p['price'] == 1.506 and p['currency'] == 'GBP' and p['country'] == 'GB'
    assert p['period_start'] == '2024-01-01' and p['grade'] == 'ron95'
    assert not [r for r in rows if 'Duty' in str(r)]
    with pytest.raises(base.SourceError):
        uk_desnz.parse('Date,Other\n01/01/2024,1\n')


def test_uk_fetch_merges_the_two_files_and_dedups_overlap():
    api = {'details': {'attachments': [
        {'title': 'x', 'url': 'https://assets.example/new.csv'},
        {'title': 'x', 'url': 'https://assets.example/old.csv'},
        {'title': 'x', 'url': 'https://assets.example/file.xlsx'}]}}
    files = {'https://assets.example/new.csv': _uk_csv(date(2024, 3, 4), 50),
             'https://assets.example/old.csv': _uk_csv(date(2024, 1, 1), 12)}

    def get(url, **kw):
        return json.dumps(api).encode() if url == uk_desnz.API_URL else files[url].encode('utf-8')

    rows = uk_desnz.fetch({'GB'}, get, SINCE)
    starts = sorted({r['period_start'] for r in rows})
    assert len(starts) == len(set(starts)) == 59            # 12 + 50 weeks, three overlap weeks
    assert base.validate(rows, min_rows=uk_desnz.MIN_ROWS) is None
    assert uk_desnz.fetch({'DE'}, get) == []
    with pytest.raises(base.SourceError):
        uk_desnz.csv_urls(b'{"details": {"attachments": []}}')


# ── US EIA ────────────────────────────────────────────────────────────
def _series(sid, name, pts, units='Dollars per Gallon'):
    return json.dumps({'series_id': sid, 'name': name, 'units': units, 'f': 'W',
                       'data': [[d.strftime('%Y%m%d'), v] for d, v in pts]})


def _eia_zip():
    weeks = list(reversed(_weeks(date(2024, 1, 1), 70)))
    pts = lambda base_v: [(w, base_v + i / 100) for i, w in enumerate(weeks)]      # noqa: E731
    lines = [
        _series('PET.EMM_EPMR_PTE_NUS_DPG.W', 'U.S. Regular', pts(3.1)),
        _series('PET.EMM_EPMM_PTE_NUS_DPG.W', 'U.S. Midgrade', pts(3.5)),
        _series('PET.EMM_EPMP_PTE_NUS_DPG.W', 'U.S. Premium', pts(3.9)),
        _series('PET.EMD_EPD2D_PTE_NUS_DPG.W', 'U.S. No 2 Diesel', pts(3.8)),
        _series('PET.EMM_EPMR_PTE_R5XCA_DPG.W', 'West Coast except California', pts(3.4)),
        _series('PET.EMM_EPMR_PTE_R10_DPG.W', 'East Coast', pts(3.0)),
        _series('PET.EMM_EPMR_PTE_SCA_DPG.W', 'California', pts(4.6)),
        _series('PET.EMM_EPMR_PTE_Y05LA_DPG.W', 'Los Angeles', pts(4.7)),
        _series('PET.EMM_EPMR_PTE_YORD_DPG.W', 'Chicago', pts(3.6)),
        _series('PET.EMM_EPMR_PTE_SZZ_DPG.W', 'A state we do not keep', pts(3.0)),
        _series('PET.EMM_EPMRR_PTE_NUS_DPG.W', 'Reformulated, not kept', pts(3.0)),
        _series('PET.EMM_EPMR_PTE_NUS_DPG.M', 'Monthly, not kept', pts(3.0)),
        _series('PET.EMM_EPMR_PTE_STX_DPG.W', 'Texas in euro?', pts(3.0), units='Dollars per Barrel'),
        _series('PET.RBRTE.D', 'Brent', [(date(2024, 1, 1) + timedelta(days=i), 80 + i / 10)
                                          for i in range(400)][::-1], units='Dollars per Barrel'),
        '{"category_id":"1"}',
        'not json at all',
    ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('PET.txt', '\n'.join(lines) + '\n')
    return buf.getvalue()


def test_eia_keeps_only_the_needed_series():
    rows, brent = us_eia.parse_zip(_eia_zip(), SINCE)
    keys = {(r['level'], r['region'], r['station_key'], r['fuel'], r['grade']) for r in rows}
    assert ('country', '', '', 'petrol', 'regular') in keys
    assert ('country', '', '', 'petrol', 'midgrade') in keys
    assert ('country', '', '', 'petrol', 'premium') in keys
    assert ('country', '', '', 'diesel', 'standard') in keys
    assert ('region', 'PADD5XCA', '', 'petrol', 'regular') in keys
    assert ('region', 'PADD1', '', 'petrol', 'regular') in keys
    assert ('region', 'US-CA', '', 'petrol', 'regular') in keys
    assert ('city', 'US-CA', 'Los Angeles', 'petrol', 'regular') in keys
    assert ('city', 'US-IL', 'Chicago', 'petrol', 'regular') in keys
    assert len(keys) == 9                                # nothing else got through
    assert all(r['unit'] == 'gal_us' and r['currency'] == 'USD' and r['country'] == 'US' for r in rows)
    assert len(brent) == 400 and brent['2024-01-01'] == 80
    nus = [r for r in rows if r['level'] == 'country' and r['grade'] == 'regular']
    assert len(nus) == 70 and nus[0]['period_end'] > nus[0]['period_start']


def test_eia_fetch_and_country_filter():
    calls = []

    def get(url, **kw):
        calls.append(url)
        return _eia_zip()

    rows, brent = us_eia.fetch_with_brent({'US'}, get, SINCE)
    assert rows and brent and calls == [us_eia.BULK_URL]
    rows, brent = us_eia.fetch_with_brent({'DE'}, get, SINCE)           # only for the Brent series
    assert rows == [] and brent
    with pytest.raises(base.SourceError):
        us_eia.parse_zip(b'this is no zip')
    assert base.validate(us_eia.parse_zip(_eia_zip(), SINCE)[0], min_rows=100) is None


# ── Statistics Canada ─────────────────────────────────────────────────
def _statcan_csv():
    head = ('"REF_DATE","GEO","DGUID","Type of fuel","UOM","UOM_ID","SCALAR_FACTOR","SCALAR_ID","VECTOR",'
            '"COORDINATE","VALUE","STATUS","SYMBOL","TERMINATED","DECIMALS"\n')
    fuels = {'Regular unleaded gasoline at self service filling stations': 160.0,
             'Premium unleaded gasoline at self service filling stations': 185.0,
             'Diesel fuel at self service filling stations': 170.0,
             'Regular unleaded gasoline at full service filling stations': 999.0,
             'Household heating fuel': 1.0}
    geos = ['Toronto, Ontario', 'Ottawa-Gatineau, Ontario part, Ontario/Quebec', "St. John's, Newfoundland and Labrador",
            'Charlottetown and Summerside, Prince Edward Island', 'Ottawa, Ontario', 'Canada']
    out = [head]
    for m in range(1, 7):
        for g_i, g in enumerate(geos):
            for f, v in fuels.items():
                val = '' if (g == 'Ottawa, Ontario' and m == 6 and f.startswith('Diesel')) else v + g_i + m
                out.append('"2026-%02d","%s","x","%s","Cents per litre","57","units","0","v1","1.1","%s","","","","1"\n'
                           % (m, g, f, val))
    out.append('"1999-01","Toronto, Ontario","x","Diesel fuel at self service filling stations","Cents per litre",'
               '"57","units","0","v1","1.1","60.0","","","","1"\n')
    return ''.join(out)


def test_statcan_cities_provinces_and_country():
    rows = ca_statcan.parse_csv(_statcan_csv(), SINCE)
    assert not [r for r in rows if r['period_start'].startswith('1999')]
    cities = {r['station_key'] for r in rows if r['level'] == 'city'}
    assert cities == {'Toronto', "St. John's", 'Charlottetown and Summerside', 'Ottawa'}
    t = [r for r in rows if r['station_key'] == 'Toronto' and r['grade'] == 'regular'
         and r['period_start'] == '2026-01-01'][0]
    assert t['price'] == pytest.approx(1.61) and t['region'] == 'CA-ON' and t['currency'] == 'CAD'
    assert t['period_end'] == '2026-01-31'
    prov = [r for r in rows if r['level'] == 'region' and r['region'] == 'CA-ON'
            and r['grade'] == 'regular' and r['period_start'] == '2026-01-01'][0]
    assert prov['derived'] is True and prov['price'] == pytest.approx((1.61 + 1.65) / 2)
    nat = [r for r in rows if r['level'] == 'country' and r['grade'] == 'regular'
           and r['period_start'] == '2026-01-01']
    assert len(nat) == 1 and nat[0]['derived'] is True
    # a missing value is no row, the other cities of the month still count
    june = [r for r in rows if r['fuel'] == 'diesel' and r['station_key'] == 'Ottawa'
            and r['period_start'] == '2026-06-01']
    assert june == []
    assert base.validate(rows, min_rows=50) is None


def test_statcan_fetch_reads_link_then_zip_with_fallback_link():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('18100001_MetaData.csv', 'x,y\n1,2\n')
        zf.writestr('18100001.csv', _statcan_csv().encode('utf-8-sig'))
    calls = []

    def get(url, **kw):
        calls.append(url)
        if url == ca_statcan.API_URL:
            return b'{"status":"SUCCESS","object":"https://www150.statcan.gc.ca/n1/tbl/csv/18100001-eng.zip"}'
        return buf.getvalue()

    assert ca_statcan.fetch({'CA'}, get, SINCE)
    assert calls[1].endswith('18100001-eng.zip')
    calls.clear()

    def get2(url, **kw):
        if url == ca_statcan.API_URL:
            raise base.SourceError('api down')
        calls.append(url)
        return buf.getvalue()

    assert ca_statcan.fetch({'CA'}, get2, SINCE) and calls == [ca_statcan.FALLBACK_ZIP]
    with pytest.raises(base.SourceError):
        ca_statcan.zip_url(b'{"status":"FAILED"}')


# ── Japan ─────────────────────────────────────────────────────────────
JP_PAGE = ('<a href="/files/000008123.xlsx">12月23日（水）結果詳細版（Excel形式：26KB）</a>'
           '<a href="/files/000008124.xlsx">1990年（平成2年）8月27日～ <br>【週次ファイル】（Excel形式：2.1MB）</a>')


def _jp_book():
    def sheet(title, base_price):
        head = [title + '\n現金価格※', '調査日', '全         国', '北 海 道 局', '青  森', '東  北  局', '東  京', '沖  縄']
        data = []
        for i, d in enumerate(_weeks(date(2024, 1, 1), 40)):
            data.append([None, datetime(d.year, d.month, d.day), base_price + i, base_price + 2, None,
                         base_price - 1, base_price + 3, base_price + 5])
        return title, [head] + data
    return _xlsx([sheet('ハイオク', 170), sheet('レギュラー', 160), sheet('軽油', 150),
                  ('灯油店頭', [['灯油店頭', '調査日', '全         国'], [None, datetime(2024, 1, 1), 1800]])])


def test_jp_link_and_parse():
    assert jp_anre.weekly_url(JP_PAGE) == 'https://www.enecho.meti.go.jp/files/000008124.xlsx'
    with pytest.raises(base.SourceError):
        jp_anre.weekly_url('<a href="/files/1.xlsx">nothing</a>')
    rows = jp_anre.parse(_jp_book(), SINCE)
    regions = {r['region'] for r in rows}
    assert regions == {'', 'JP-01', 'JP-13', 'JP-47'}      # bureau column left out, empty cells give no row
    tokyo = [r for r in rows if r['region'] == 'JP-13' and r['grade'] == 'regular'][0]
    assert tokyo['price'] == 163 and tokyo['currency'] == 'JPY' and tokyo['level'] == 'region'
    nat = [r for r in rows if r['level'] == 'country' and r['fuel'] == 'diesel']
    assert len(nat) == 40 and nat[0]['grade'] == 'standard'
    assert not [r for r in rows if r['fuel'] not in ('petrol', 'diesel')]    # kerosene sheet ignored
    assert base.validate(rows, min_rows=100) is None


def test_jp_fetch_uses_browser_style_requests():
    flags = []

    def get(url, **kw):
        flags.append(kw.get('browser'))
        return JP_PAGE.encode() if url == jp_anre.PAGE_URL else _jp_book()

    assert jp_anre.fetch({'JP'}, get, SINCE) and flags == [True, True]
    assert jp_anre.fetch({'DE'}, get) == []


def test_jp_prefecture_table_is_complete():
    codes = {v for k, v in jp_anre._PREFECTURES.items()}
    assert codes == {'JP-%02d' % i for i in range(1, 48)}


# ── New Zealand ───────────────────────────────────────────────────────
def test_nz_long_layout_cents_and_variable():
    lines = ['Week,Fuel,Variable,Value,Unit']
    for i, w in enumerate(_weeks(date(2024, 1, 1), 40)):
        d = w.isoformat()
        lines += ['%s,Regular Petrol 91,Adjusted retail price,%s,cents per litre' % (d, 270 + i),
                  '%s,Premium Petrol 95,Adjusted retail price,%s,cents per litre' % (d, 280 + i),
                  '%s,Diesel,Adjusted retail price,%s,cents per litre' % (d, 200 + i),
                  '%s,Diesel,Wholesale margin,%s,cents per litre' % (d, 20),
                  '%s,Diesel,Fuel tax,%s,cents per litre' % (d, 70)]
    rows = nz_mbie.parse('\n'.join(lines), SINCE)
    assert len(rows) == 120
    assert {(r['fuel'], r['grade']) for r in rows} == {('petrol', 'ron91'), ('petrol', 'ron95'), ('diesel', 'standard')}
    p91 = [r for r in rows if r['grade'] == 'ron91'][0]
    assert p91['price'] == pytest.approx(2.7) and p91['currency'] == 'NZD'
    assert base.validate(rows, min_rows=nz_mbie.MIN_ROWS) is None


def test_nz_wide_layout():
    text = 'Week,Regular petrol 91 retail price,Diesel retail price\n2024-01-01,2.71,2.01\n2024-01-08,2.72,\n'
    rows = nz_mbie.parse(text, SINCE)
    assert [(r['grade'], r['price']) for r in rows] == [('standard', 2.01), ('ron91', 2.71), ('ron91', 2.72)]


def test_nz_blocked_page_is_a_source_error():
    def get(url, **kw):
        return b'<html><head><META NAME="robots"></head><body>challenge</body></html>'
    with pytest.raises(base.SourceError, match='blocked'):
        nz_mbie.fetch({'NZ'}, get)


# ── Malaysia ──────────────────────────────────────────────────────────
def _my_json():
    recs = []
    for i, w in enumerate(_weeks(date(2024, 1, 4), 60)):
        recs.append({'date': w.isoformat(), 'ron95': 2.05 + i / 100, 'ron97': 3.47, 'diesel': 2.15,
                     'ron95_budi95': 1.99 if i > 20 else None, 'diesel_budi': None, 'series_type': 'level'})
        recs.append({'date': w.isoformat(), 'ron95': 0.05, 'ron97': 0.0, 'diesel': -0.05, 'series_type': 'change_weekly'})
    return json.dumps(recs).encode()


def test_my_market_versus_subsidised_price():
    market = my_datagov.parse(_my_json(), False, SINCE)
    assert len(market) == 180                                     # change rows skipped
    r95 = [r for r in market if r['grade'] == 'ron95']
    assert r95[30]['price'] == pytest.approx(2.35) and r95[0]['currency'] == 'MYR'
    sub = my_datagov.parse(_my_json(), True, SINCE)
    s95 = [r for r in sub if r['grade'] == 'ron95']
    assert s95[0]['price'] == pytest.approx(2.05) and s95[30]['price'] == 1.99     # falls back where none
    assert [r['price'] for r in sub if r['fuel'] == 'diesel'][0] == 2.15
    assert base.validate(market, min_rows=my_datagov.MIN_ROWS) is None
    with pytest.raises(base.SourceError):
        my_datagov.parse(b'<html>maintenance</html>')


# ── World Bank ────────────────────────────────────────────────────────
def _wb_wide():
    months = [datetime(2024, m, 1) for m in range(1, 13)] + [datetime(2025, m, 1) for m in range(1, 5)]
    head = ['Country Name', 'ISO3'] + months
    rows = [head]
    for name, iso, v in (('Brazil', 'BRA', 1.1), ('Germany', 'DEU', 2.0), ('Kenya', 'KEN', 1.4),
                         ('Atlantis', 'XXX', 1.0)):
        rows.append([name, iso] + [v + i / 100 for i in range(len(months))])
    rows.append(['Peru', 'PER'] + [None] * len(months))
    return head, rows


def test_worldbank_wide_sheets_per_fuel():
    _, rows = _wb_wide()
    data = _xlsx([('Gasoline - regular', rows), ('Diesel', rows), ('Notes', [['Some text', 'here']])])
    out = worldbank.parse_xlsx(data, {'BR', 'KE'}, date(2015, 1, 1))
    assert {r['country'] for r in out} == {'BR', 'KE'}
    assert {(r['fuel'], r['grade']) for r in out} == {('petrol', 'regular'), ('diesel', 'standard')}
    last = worldbank.last_month(out, 'BR', 'petrol', 'regular')
    assert last['period_start'] == '2025-04-01' and last['period_end'] == '2025-04-30'
    assert last['currency'] == 'USD' and last['price'] == pytest.approx(1.25)


def test_worldbank_long_layout_with_names():
    rows = [['Country', 'Fuel', 'Date', 'Price (USD/litre)']]
    for m in range(1, 13):
        rows.append(['Viet Nam', 'Diesel', datetime(2024, m, 1), 0.9])
        rows.append(['Türkiye', 'Gasoline premium', '2024-%02d' % m, 1.3])
        rows.append(['Nowhere', 'Diesel', datetime(2024, m, 1), 1.0])
    out = worldbank.parse_xlsx(_xlsx([('Data', rows)]), None, date(2015, 1, 1))
    assert {(r['country'], r['fuel'], r['grade']) for r in out} == {
        ('VN', 'diesel', 'standard'), ('TR', 'petrol', 'premium')}
    assert len(out) == 24


def test_worldbank_catalogue_link_and_env(monkeypatch):
    rec = {'a': {'resources': [{'url': 'https://x.example/doc.pdf'},
                               {'url': 'https://files.example/fuel.xlsx?v=2'}, {'url': 'https://f.example/f.csv'}]}}
    assert worldbank.find_download(json.dumps(rec).encode()) == 'https://files.example/fuel.xlsx?v=2'
    with pytest.raises(base.SourceError):
        worldbank.find_download(b'{"a": []}')
    monkeypatch.setenv('EV_FUEL_WB_URL', 'https://mirror.example/f.xlsx')
    seen = []
    _, rows = _wb_wide()

    def get(url, **kw):
        seen.append(url)
        return _xlsx([('Diesel', rows)])

    assert worldbank.fetch({'BR'}, get, date(2015, 1, 1)) and seen == ['https://mirror.example/f.xlsx']


def test_country_table():
    assert countries.to_alpha2('DEU') == 'DE' and countries.to_alpha2('de') == 'DE'
    assert countries.to_alpha2('Korea, Rep.') == 'KR' and countries.to_alpha2('South Korea') == 'KR'
    assert countries.to_alpha2('Türkiye') == 'TR' and countries.to_alpha2('Côte d\'Ivoire') == 'CI'
    assert countries.to_alpha2('Atlantis') == '' and countries.to_alpha2(None) == ''
    assert len(countries.ALPHA3) > 200 and len(set(countries.ALPHA3.values())) == len(countries.ALPHA3)


# ── estimate ──────────────────────────────────────────────────────────
def _brent(start, days, value):
    return {(start + timedelta(days=i)).isoformat(): value(i) for i in range(days)}


def test_estimate_scales_with_brent_and_is_marked():
    last = base.make_row('worldbank', 'BR', 'petrol', 'regular', base.month_of(2025, 4), 1.2, 'USD')
    brent = _brent(date(2025, 4, 1), 400, lambda i: 60.0 if i < 30 else 90.0)
    rows = estimate.estimate_rows(last, brent, date(2025, 6, 30))
    assert rows and all(r['estimated'] is True and r['source'] == 'estimate' for r in rows)
    assert rows[0]['period_start'] == '2025-05-05'                # first Monday after the last month
    assert rows[0]['price'] == pytest.approx(1.8)                 # 90 / 60
    assert rows[-1]['period_start'] <= '2025-06-30'
    assert rows[0]['currency'] == 'USD' and rows[0]['country'] == 'BR'
    spike = _brent(date(2025, 4, 1), 100, lambda i: 60.0 if i < 30 else 600.0)
    assert estimate.estimate_rows(last, spike, date(2025, 6, 1))[0]['price'] == pytest.approx(2.4)   # capped x2
    assert estimate.estimate_rows(last, {}, date(2025, 6, 1)) == []


def test_estimate_follows_exchange_rate_when_given():
    last = base.make_row('worldbank', 'BR', 'diesel', 'standard', base.month_of(2025, 4), 6.0, 'BRL')
    brent = _brent(date(2025, 4, 1), 100, lambda i: 60.0)
    rows = estimate.estimate_rows(last, brent, date(2025, 5, 12),
                                  fx=lambda cur, d: 5.0 if d <= '2025-04-30' else 5.5)
    assert rows[0]['price'] == pytest.approx(6.6)


# ── the weekly clock ──────────────────────────────────────────────────
class Sink:
    def __init__(self):
        self.calls = []

    def __call__(self, source, rows, meta, info):
        self.calls.append((source, len(rows), meta, info))


def _uk_get(fail=False, price=150.6, diesel=184.7):
    api = {'details': {'attachments': [{'url': 'https://assets.example/a.csv'}]}}

    def get(url, **kw):
        if fail:
            raise OSError('offline')
        if url == uk_desnz.API_URL:
            return json.dumps(api).encode()
        return _uk_csv(date(2024, 1, 1), 120, p=price, d=diesel).encode('utf-8')
    return get


NOW = datetime(2026, 12, 25, 10, 0)


def test_plan_stages():
    plan = runner.plan({'DE', 'GB', 'US', 'JP', 'BR', 'ZA'})
    assert plan['eu_oil_bulletin'] == {'DE'} and plan['uk_desnz'] == {'GB'}
    assert plan['worldbank'] == {'BR', 'ZA'} and 'us_eia' in plan
    assert national_for('FR').SOURCE == 'eu_oil_bulletin' and national_for('CH') is None
    assert runner.normalise(['de', 'x', None, 'FRA'], home='at') == {'DE', 'AT'}
    assert [m.STAGE for m in ADAPTERS][-1] == 4


def test_run_sinks_checked_rows_and_keeps_the_weekly_clock(tmp_path):
    sink = Sink()
    res = runner.run(['GB'], sink, get=_uk_get(), data_dir=str(tmp_path), now=NOW, since=SINCE,
                     rng=random.Random(1))
    assert [r['result'] for r in res] == ['updated']
    src, n, meta, info = sink.calls[0]
    assert src == 'uk_desnz' and n == 240 and meta['license'].startswith('Open Government')
    assert 'Open Government Licence' in meta['attribution']
    st = runner.read_state(str(tmp_path))['uk_desnz']
    nxt = datetime.fromisoformat(st['next_check'])
    assert NOW + timedelta(days=7) <= nxt <= NOW + timedelta(days=8)
    # not due: no download at all
    res = runner.run(['GB'], sink, get=_uk_get(fail=True), data_dir=str(tmp_path),
                     now=NOW + timedelta(days=3), since=SINCE)
    assert res == [{'source': 'uk_desnz', 'result': 'up_to_date'}] and len(sink.calls) == 1
    # due after a week; a new country makes the source due earlier
    res = runner.run(['GB'], sink, get=_uk_get(), data_dir=str(tmp_path), now=NOW + timedelta(days=8),
                     since=SINCE)
    assert res[0]['result'] == 'updated' and len(sink.calls) == 2


def test_run_failure_and_failed_check_keep_the_old_data(tmp_path):
    sink = Sink()
    runner.run(['GB'], sink, get=_uk_get(), data_dir=str(tmp_path), now=NOW, since=SINCE)
    later = NOW + timedelta(days=8)
    res = runner.run(['GB'], sink, get=_uk_get(fail=True), data_dir=str(tmp_path), now=later, since=SINCE)
    assert res[0]['result'] == 'failed' and 'offline' in res[0]['error'] and len(sink.calls) == 1
    st = runner.read_state(str(tmp_path))['uk_desnz']
    assert st['last_result'] == 'failed' and st['rows'] == 240            # the old count stays
    assert datetime.fromisoformat(st['next_check']) == later + timedelta(hours=24)
    # a file whose prices are far off (9 pounds a litre) is not swapped in
    res = runner.run(['GB'], sink, get=_uk_get(price=900.0, diesel=900.0), data_dir=str(tmp_path),
                     now=later + timedelta(days=2), since=SINCE)
    assert res[0]['result'] == 'failed' and 'plausible' in res[0]['error'] and len(sink.calls) == 1


def test_run_refuses_a_suddenly_much_smaller_file(tmp_path):
    sink = Sink()
    runner.run(['GB'], sink, get=_uk_get(), data_dir=str(tmp_path), now=NOW, since=SINCE)

    def small(url, **kw):
        if url == uk_desnz.API_URL:
            return json.dumps({'details': {'attachments': [{'url': 'https://assets.example/a.csv'}]}}).encode()
        return _uk_csv(date(2026, 1, 5), 60).encode('utf-8')           # 120 rows, was 240... still >40 %
    res = runner.run(['GB'], sink, get=small, data_dir=str(tmp_path), now=NOW + timedelta(days=8), since=SINCE)
    assert res[0]['result'] == 'updated'

    def tiny(url, **kw):
        if url == uk_desnz.API_URL:
            return json.dumps({'details': {'attachments': [{'url': 'https://assets.example/a.csv'}]}}).encode()
        return _uk_csv(date(2026, 1, 5), 55).encode('utf-8')           # 110 rows vs 120
    st = runner.read_state(str(tmp_path))['uk_desnz']
    st['rows'] = 1000
    runner._write_json(runner._path(runner.STATE_NAME, str(tmp_path)), {'uk_desnz': st})
    res = runner.run(['GB'], sink, get=tiny, data_dir=str(tmp_path), now=NOW + timedelta(days=20), since=SINCE)
    assert res[0]['result'] == 'failed' and 'current data' in res[0]['error']


def test_run_switches(tmp_path, monkeypatch):
    sink = Sink()
    monkeypatch.setenv('EV_FUEL_PRICES', 'off')
    assert runner.auto_enabled() is False
    assert runner.run(['GB'], sink, get=_uk_get(), data_dir=str(tmp_path), now=NOW) == [
        {'source': None, 'result': 'disabled'}]
    assert runner.tick(lambda: ['GB'], sink, get=_uk_get(), data_dir=str(tmp_path)) is None
    assert sink.calls == []
    monkeypatch.delenv('EV_FUEL_PRICES')
    assert runner.tick(lambda: ['GB'], sink, get=_uk_get(), data_dir=str(tmp_path))[0]['result'] == 'updated'


def test_run_world_bank_then_brent_estimate(tmp_path, monkeypatch):
    sink = Sink()
    last = base.make_row('worldbank', 'BR', 'petrol', 'regular', base.month_of(2025, 4), 1.2, 'USD')
    wb_rows = [dict(last, period_start=base.month_of(2024, 1 + i % 12)[0], period_end=base.month_of(2024, 1 + i % 12)[1])
               for i in range(600)] + [last]
    monkeypatch.setattr(worldbank, 'fetch', lambda c, g, s=None: wb_rows)
    brent = _brent(date(2025, 4, 1), 600, lambda i: 60.0 + (i > 40) * 6.0)
    monkeypatch.setattr(us_eia, 'fetch_with_brent', lambda c, g, s=None: ([], brent))
    now = datetime(2025, 7, 1, 9, 0)
    res = runner.run(['BR'], sink, get=lambda *a, **k: b'', data_dir=str(tmp_path), now=now, since=date(2015, 1, 1))
    assert [r['source'] for r in res] == ['us_eia', 'worldbank', 'estimate']
    names = [c[0] for c in sink.calls]
    assert names == ['worldbank', 'estimate']                   # no US rows were asked for
    est_rows = sink.calls[1][1]
    assert est_rows > 5 and sink.calls[1][2]['attribution'].startswith('Estimate')
    assert os.path.exists(tmp_path / runner.BRENT_NAME)
    assert 'last_values' in runner.read_state(str(tmp_path))['worldbank']
    assert 'last_values' not in runner.status(str(tmp_path))['sources']['worldbank']
    # a week later the clocks say "not yet", the estimate is still refreshed from stored values
    res = runner.run(['BR'], sink, get=lambda *a, **k: b'', data_dir=str(tmp_path),
                     now=now + timedelta(days=2), since=date(2015, 1, 1))
    assert [r['result'] for r in res if r['source'] == 'worldbank'] == ['up_to_date']
    assert res[-1]['source'] == 'estimate'


def test_every_adapter_declares_the_contract():
    for m in ADAPTERS:
        assert m.SOURCE and m.STAGE in (1, 4) and callable(m.fetch)
        assert {'name', 'link', 'license', 'attribution'} <= set(m.META)
        assert m.COUNTRIES is None or all(len(c) == 2 for c in m.COUNTRIES)
    # a country is served by exactly one national source
    seen = {}
    for m in ADAPTERS:
        for c in (m.COUNTRIES or ()):
            assert c not in seen, (c, seen.get(c), m.SOURCE)
            seen[c] = m.SOURCE
