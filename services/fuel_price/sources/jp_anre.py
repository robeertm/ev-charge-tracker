"""Japan ANRE (Agency for Natural Resources and Energy) weekly retail survey.

"Oil product retail market survey" (石油製品小売市況調査), weekly since
1990, by prefecture: regular and high-octane gasoline and light oil (diesel)
at stations, cash price in yen per litre, tax included. One workbook with a
sheet per product ("週次ファイル"); the link is read from the survey results
page. Public Data License 1.0 (compatible with CC BY 4.0).

The ministry's site answers clients that do not look like a browser with an
empty page, so this adapter (and only this one) sends a browser-style
``User-Agent``.
"""
from __future__ import annotations

import html
import re
from datetime import date
from typing import Callable, Optional

from . import base

SOURCE = 'jp_anre'
STAGE = 1
COUNTRIES = frozenset({'JP'})
PAGE_URL = 'https://www.enecho.meti.go.jp/statistics/petroleum_and_lpgas/pl007/results.html'
SITE = 'https://www.enecho.meti.go.jp'
META = base.meta(
    'Agency for Natural Resources and Energy (METI, Japan) - Oil product retail market survey',
    PAGE_URL, 'Public Data License 1.0',
    'Source: Agency for Natural Resources and Energy, Ministry of Economy, Trade '
    'and Industry (Japan), Oil product retail market survey, Public Data License 1.0')
MIN_ROWS = 1000

# sheet title starts with → (fuel, grade)
_SHEETS = (('ハイオク', 'petrol', 'premium'), ('レギュラー', 'petrol', 'regular'),
           ('軽油', 'diesel', 'standard'))
# prefecture name as printed in the header (spaces removed) → ISO 3166-2:JP
_PREFECTURES = {
    '北海道': 'JP-01', '北海道局': 'JP-01', '青森': 'JP-02', '岩手': 'JP-03', '宮城': 'JP-04',
    '秋田': 'JP-05', '山形': 'JP-06', '福島': 'JP-07', '茨城': 'JP-08', '栃木': 'JP-09',
    '群馬': 'JP-10', '埼玉': 'JP-11', '千葉': 'JP-12', '東京': 'JP-13', '神奈川': 'JP-14',
    '新潟': 'JP-15', '富山': 'JP-16', '石川': 'JP-17', '福井': 'JP-18', '山梨': 'JP-19',
    '長野': 'JP-20', '岐阜': 'JP-21', '静岡': 'JP-22', '愛知': 'JP-23', '三重': 'JP-24',
    '滋賀': 'JP-25', '京都': 'JP-26', '大阪': 'JP-27', '兵庫': 'JP-28', '奈良': 'JP-29',
    '和歌山': 'JP-30', '鳥取': 'JP-31', '島根': 'JP-32', '岡山': 'JP-33', '広島': 'JP-34',
    '山口': 'JP-35', '徳島': 'JP-36', '香川': 'JP-37', '愛媛': 'JP-38', '高知': 'JP-39',
    '福岡': 'JP-40', '佐賀': 'JP-41', '長崎': 'JP-42', '熊本': 'JP-43', '大分': 'JP-44',
    '宮崎': 'JP-45', '鹿児島': 'JP-46', '沖縄': 'JP-47'}
_NATION = '全国'


def weekly_url(page_html: str) -> str:
    """Link of the weekly workbook ("【週次ファイル】") on the results page."""
    for m in re.finditer(r'<a[^>]*href="([^"]+\.xlsx)"[^>]*>(.*?)</a>', page_html, re.S):
        label = html.unescape(re.sub(r'<[^>]+>', '', m.group(2)))
        if '週次ファイル' in label:
            href = html.unescape(m.group(1))
            return href if href.startswith('http') else SITE + href
    raise base.SourceError('weekly workbook not linked on the results page')


def parse(data: bytes, since: Optional[date] = None) -> list:
    wb = base.xlsx_sheets(data)
    oldest = base.cutoff(since)
    rows = []
    for ws in wb.worksheets:
        spec = next(((f, g) for pre, f, g in _SHEETS if ws.title.strip().startswith(pre)), None)
        if spec is None:
            continue
        it = ws.iter_rows(values_only=True)
        header = next(it, None)
        if not header:
            continue
        cols = []                            # (index, level, region)
        for i, h in enumerate(header):
            name = re.sub(r'\s+', '', str(h or ''))
            if name == _NATION:
                cols.append((i, 'country', ''))
            elif name in _PREFECTURES:
                cols.append((i, 'region', _PREFECTURES[name]))
        if not cols:
            continue
        for rec in it:
            d = base.as_date(rec[1]) if rec and len(rec) > 1 else None
            if d is None or d < oldest:
                continue
            period = base.week_of(d)
            for i, level, region in cols:
                if i >= len(rec):
                    continue
                v = base.num(rec[i], 30, 1000)           # yen per litre
                if v is None:
                    continue
                rows.append(base.make_row(SOURCE, 'JP', spec[0], spec[1], period, v, 'JPY',
                                          'L', level, region))
    if not rows:
        raise base.SourceError('no prices found in the weekly workbook')
    return rows


def fetch(countries, get: Callable, since: Optional[date] = None) -> list:
    if countries is not None and 'JP' not in set(countries):
        return []
    page = get(PAGE_URL, browser=True).decode('utf-8', 'replace')
    data = get(weekly_url(page), browser=True, max_bytes=40 * 1024 * 1024)
    return parse(data, since)
