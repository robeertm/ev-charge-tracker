"""ECB euro reference rates: the exchange rates of the fuel-price cascade.

Source: European Central Bank, euro foreign exchange reference rates
(about 30 currencies, one value per working day, free to reuse with the
source named). Kept in ``fx_rates`` as ``1 EUR = rate currency``.

Lookups (``rate``, ``convert``) read only the table: offline they answer
from what is there. A day without a rate (weekend, holiday, not fetched yet)
takes the last rate before it, at most ``MAX_AGE_DAYS`` old; older means
"no rate" and the caller goes on without converting.

Network happens only in ``update`` (called by the loop): the database is
read first, the transaction is closed, then the file is fetched, then the
rows are written - never a network call inside an open write transaction.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import threading
import time
import urllib.request
import zipfile
from datetime import date, datetime, timedelta
from typing import Callable, Iterable, Optional

logger = logging.getLogger(__name__)

SOURCE = 'ecb'
BASE = 'EUR'
NAME = 'European Central Bank - euro foreign exchange reference rates'
LICENCE = 'Free reuse with the source named'
ATTRIBUTION = 'Source: European Central Bank (ECB)'
LINK = ('https://www.ecb.europa.eu/stats/policy_and_exchange_rates/'
        'euro_reference_exchange_rates/html/index.en.html')
_ECB = 'https://www.ecb.europa.eu/stats/eurofxref/'
URL_DAILY = _ECB + 'eurofxref-daily.xml'
URL_90D = _ECB + 'eurofxref-hist-90d.xml'
URL_HIST = _ECB + 'eurofxref-hist.zip'

MAX_AGE_DAYS = 7               # fallback: last rate at most a week before the day
LOOKBACK_DAYS = 14             # history starts this long before the first charge
MAX_DOWNLOAD = 16 * 1024 * 1024
STATE_KEY = 'fx_rates_state'
CHECK_EVERY_H = 12
RETRY_AFTER_FAIL_H = 6
LOOP_TICK_S = 3600
FIRST_DELAY_S = 180

_CUR_RE = re.compile(r'^[A-Z]{3}$')
_loop_started = False


class FxError(Exception):
    pass


# ── parsing ─────────────────────────────────────────────────────────────
def _row(day, cur, rate) -> Optional[tuple]:
    cur = str(cur or '').strip().upper()
    if not _CUR_RE.match(cur) or cur == BASE:
        return None
    try:
        r = float(str(rate).strip())
    except (TypeError, ValueError):
        return None
    if not (r > 0) or r != r or r == float('inf'):
        return None
    if isinstance(day, str):
        try:
            day = date.fromisoformat(day.strip())
        except ValueError:
            return None
    return day, cur, r


def parse_xml(text) -> list:
    """[(day, currency, rate)] from an ECB eurofxref XML (daily or 90 days)."""
    try:
        from defusedxml import ElementTree as ET  # noqa: N817
    except ImportError:  # pragma: no cover - defusedxml is in requirements
        import xml.etree.ElementTree as ET  # noqa: N817
    if isinstance(text, bytes):
        text = text.decode('utf-8')
    try:
        root = ET.fromstring(text)
    except Exception as exc:  # noqa: BLE001
        raise FxError('not an ECB rate file: %s' % exc) from exc
    out = []
    for cube in root.iter():
        if not cube.tag.endswith('Cube') or 'time' not in cube.attrib:
            continue
        day = cube.attrib['time']
        for c in cube:
            r = _row(day, c.attrib.get('currency'), c.attrib.get('rate'))
            if r:
                out.append(r)
    return out


def parse_hist_csv(text: str, since: Optional[date] = None) -> list:
    """[(day, currency, rate)] from eurofxref-hist.csv; days before ``since``
    are skipped (the full file goes back to 1999)."""
    reader = csv.reader(io.StringIO(text))
    try:
        head = [h.strip() for h in next(reader)]
    except StopIteration:
        return []
    if not head or head[0].lower() != 'date':
        raise FxError('not an ECB history file')
    out = []
    for line in reader:
        if not line:
            continue
        try:
            day = date.fromisoformat(line[0].strip())
        except ValueError:
            continue
        if since and day < since:
            continue
        for cur, val in zip(head[1:], line[1:]):
            r = _row(day, cur, val)
            if r:
                out.append(r)
    return out


def parse_hist_zip(blob: bytes, since: Optional[date] = None) -> list:
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith('.csv')]
            if not names:
                raise FxError('no CSV in the ECB archive')
            info = zf.getinfo(names[0])
            if info.file_size > MAX_DOWNLOAD * 4:
                raise FxError('ECB archive too large')
            text = zf.read(names[0]).decode('utf-8')
    except zipfile.BadZipFile as exc:
        raise FxError('not a ZIP archive') from exc
    return parse_hist_csv(text, since)


# ── the table ───────────────────────────────────────────────────────────
def store_rates(rows: Iterable[tuple], source: str = SOURCE) -> dict:
    """Insert or update ``(day, currency, rate)`` rows. Returns counts."""
    from models.database import FxRate, db
    rows = [r for r in rows if r]
    counts = {'new': 0, 'changed': 0, 'same': 0}
    if not rows:
        return counts
    days = sorted({r[0] for r in rows})
    have = {}
    for x in FxRate.query.filter(FxRate.base == BASE, FxRate.source == source,
                                 FxRate.day >= days[0], FxRate.day <= days[-1]).all():
        have[(x.day, x.currency)] = x
    for day, cur, rate in rows:
        old = have.get((day, cur))
        if old is None:
            obj = FxRate(day=day, base=BASE, currency=cur, rate=rate, source=source)
            db.session.add(obj)
            have[(day, cur)] = obj
            counts['new'] += 1
        elif abs((old.rate or 0) - rate) > 1e-12:
            old.rate = rate
            counts['changed'] += 1
        else:
            counts['same'] += 1
    db.session.commit()
    if counts['new'] or counts['changed']:
        from services.fuel_price import core
        core.bump_generation()
    return counts


def rate(currency: str, day: date, max_age_days: int = MAX_AGE_DAYS) -> Optional[tuple]:
    """(units of ``currency`` per 1 EUR, day of that rate) on ``day`` or the
    last working day before it (at most ``max_age_days``); None without one.
    EUR itself is (1.0, None)."""
    cur = str(currency or '').strip().upper()
    if cur == BASE:
        return 1.0, None
    if not _CUR_RE.match(cur) or day is None:
        return None
    from models.database import FxRate
    x = (FxRate.query
         .filter(FxRate.base == BASE, FxRate.currency == cur,
                 FxRate.day <= day, FxRate.day >= day - timedelta(days=max_age_days))
         .order_by(FxRate.day.desc(), FxRate.id.desc())
         .first())
    return (x.rate, x.day) if x else None


def convert(amount: float, src: str, dst: str, day: date) -> Optional[tuple]:
    """(``amount`` in ``dst``, oldest rate day used) - via the euro; None
    when a rate is missing. Same currency: (amount, None)."""
    s = str(src or '').strip().upper()
    d = str(dst or '').strip().upper()
    if amount is None:
        return None
    if s == d:
        return float(amount), None
    rs = rate(s, day)
    rd = rate(d, day)
    if rs is None or rd is None:
        return None
    days = [x for x in (rs[1], rd[1]) if x is not None]
    return float(amount) / rs[0] * rd[0], (min(days) if days else None)


def latest_day() -> Optional[date]:
    from models.database import FxRate, db
    return db.session.query(db.func.max(FxRate.day)).scalar()


def earliest_day() -> Optional[date]:
    from models.database import FxRate, db
    return db.session.query(db.func.min(FxRate.day)).scalar()


# ── fetching ────────────────────────────────────────────────────────────
def env_disabled() -> bool:
    return os.environ.get('EV_FX_RATES', '').strip().lower() in ('0', 'off', 'false', 'no')


def _http_get(url: str, timeout: float = 60.0) -> bytes:
    if not url.lower().startswith('https://'):
        raise FxError('only https sources')
    req = urllib.request.Request(url, headers={'User-Agent': 'EV-Charge-Tracker (self-hosted)'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - https only
        body = resp.read(MAX_DOWNLOAD + 1)
    if len(body) > MAX_DOWNLOAD:
        raise FxError('answer larger than %d MB' % (MAX_DOWNLOAD // 1048576))
    return body


def _first_charge_day() -> Optional[date]:
    from models.database import Charge, db
    return db.session.query(db.func.min(Charge.date)).scalar()


ECB_FIRST_DAY = date(1999, 1, 4)


def plan(today: date, last: Optional[date], first_charge: Optional[date],
         earliest: Optional[date] = None) -> tuple:
    """(url, since) - which ECB file is needed: the full history from before
    the first charge, the last 90 days, or only today's rates. Charges added
    later that are older than the table (an import) fetch the history again
    from their day."""
    if last is not None and first_charge and earliest:
        want = max(first_charge - timedelta(days=LOOKBACK_DAYS), ECB_FIRST_DAY)
        if want < earliest - timedelta(days=5):
            return URL_HIST, want
    if last is None:
        since = (first_charge - timedelta(days=LOOKBACK_DAYS)) if first_charge else \
            today - timedelta(days=MAX_AGE_DAYS + 1)
        return (URL_HIST if since < today - timedelta(days=85) else URL_90D), since
    gap = (today - last).days
    if gap > 85:
        return URL_HIST, last
    if gap > 3:
        return URL_90D, last
    return URL_DAILY, last


def _end_transaction() -> None:
    """Session clean before the network: pending work is committed, an open
    read transaction is closed."""
    from models.database import db
    if db.session.new or db.session.dirty or db.session.deleted:
        db.session.commit()
    else:
        db.session.rollback()


def _state() -> dict:
    from models.database import AppConfig
    try:
        return json.loads(AppConfig.get(STATE_KEY) or '{}')
    except (TypeError, ValueError):
        return {}


def _save_state(st: dict) -> None:
    from models.database import AppConfig
    AppConfig.set(STATE_KEY, json.dumps(st, sort_keys=True))


def update(fetch: Optional[Callable[[str], bytes]] = None, now: Optional[datetime] = None,
           force: bool = False) -> dict:
    """Fetch what is missing and store it. Never raises; a failure keeps the
    table as it is and is noted in the state."""
    now = now or datetime.now()
    fetch = fetch or _http_get
    if env_disabled() and not force:
        return {'result': 'disabled'}
    from models.database import db
    st = _state()
    try:
        url, since = plan(now.date(), latest_day(), _first_charge_day(), earliest_day())
        _end_transaction()
        blob = fetch(url)                      # the only network step
        rows = parse_hist_zip(blob, since) if url == URL_HIST else parse_xml(blob)
        if since:
            rows = [r for r in rows if r[0] >= since]
        if not rows:
            raise FxError('no rates in the answer')
        counts = store_rates(rows)
        st.update({'checked_at': now.isoformat(timespec='seconds'), 'last_error': None,
                   'last_result': 'ok', 'file': url.rsplit('/', 1)[-1],
                   'next_check': (now + timedelta(hours=CHECK_EVERY_H)).isoformat(timespec='seconds')})
        _save_state(st)
        logger.info('exchange rates: %d new, %d changed (%s)', counts['new'],
                    counts['changed'], st['file'])
        return {'result': 'ok', **counts}
    except Exception as exc:  # noqa: BLE001 - offline, bad answer
        db.session.rollback()
        msg = str(exc)[:300] or exc.__class__.__name__
        st.update({'checked_at': now.isoformat(timespec='seconds'), 'last_error': msg,
                   'last_result': 'failed',
                   'next_check': (now + timedelta(hours=RETRY_AFTER_FAIL_H)).isoformat(timespec='seconds')})
        try:
            _save_state(st)
        except Exception:  # noqa: BLE001
            db.session.rollback()
        logger.warning('exchange rates: update failed, keeping the table: %s', msg)
        return {'result': 'failed', 'error': msg}


def due(now: Optional[datetime] = None) -> bool:
    nxt = _state().get('next_check')
    if not nxt:
        return True
    try:
        return (now or datetime.now()) >= datetime.fromisoformat(nxt)
    except ValueError:
        return True


def tick() -> Optional[dict]:
    if env_disabled() or not due():
        return None
    return update()


def status() -> dict:
    st = _state()
    return {'source': NAME, 'link': LINK, 'licence': LICENCE, 'attribution': ATTRIBUTION,
            'latest_day': (latest_day() or None), 'last_error': st.get('last_error'),
            'checked_at': st.get('checked_at'), 'next_check': st.get('next_check'),
            'auto': not env_disabled()}


def start_loop(app) -> bool:
    """Background check, once per process; not under the test runner."""
    global _loop_started
    import sys
    if _loop_started or 'pytest' in sys.modules or env_disabled():
        return False
    _loop_started = True

    def _loop():
        time.sleep(FIRST_DELAY_S)
        while True:
            try:
                with app.app_context():
                    tick()
            except Exception:  # noqa: BLE001
                logger.debug('exchange-rate loop', exc_info=True)
            time.sleep(LOOP_TICK_S)

    threading.Thread(target=_loop, daemon=True, name='fx-rates-loop').start()
    return True
