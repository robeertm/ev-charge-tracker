"""The wallbox link — pulling home charges from a Shelly Energy Analyzer.

Two programs know half of a home charge each. This one knows *which* car was
plugged in, what its state of charge did and how far it then drove. The energy
analyzer in the house knows how many kilowatt-hours actually went through the
wallbox and — where a grid meter and a PV or battery series cover the window —
how many of them came from the sun, from the house battery and from the grid,
and what that really cost. Neither can work out the other's half.

This module fetches the analyzer's half and files it against our charges.

Four rules it is built on, each of them a way it could have gone wrong quietly:

* **We fetch; nothing is pushed at us.** The analyzer never writes here. A push
  would arrive with no idea which car it belongs to, and matching is precisely
  the thing only this side can do.
* **A measurement is kept, not merged.** Every fetched charge becomes a
  :class:`WallboxCharge` row of its own. What the meter saw stays intact even
  when the user edits the charge entry, and adoption into the entry keeps the
  previous values so it can be undone.
* **A match must be unambiguous or it is not a match.** With two cars on one
  wallbox the meter cannot say which was plugged in. Where more than one car
  fits the window, the reading is filed as *ambiguous* and left for a human —
  never guessed, and never silently attached to the first candidate.
* **An unmeasured share is null, not zero.** "No sun measured" and "no sun"
  are different statements, and only one of them may be shown as 0 %.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

# ── Configuration keys (AppConfig) ────────────────────────────────────────
K_ENABLED = 'shelly_enabled'
K_URL = 'shelly_url'
K_TOKEN = 'shelly_token'
K_VERIFY = 'shelly_verify_ssl'
K_TOL = 'shelly_match_tolerance_min'
K_APPLY = 'shelly_apply_mode'
K_BACKFILL = 'shelly_backfill_days'
K_LAST_TS = 'shelly_last_sync_ts'
K_LAST_RESULT = 'shelly_last_result'

# How far the two clocks may disagree and still describe the same charge.
# Our own window comes from car syncs — the cloud reports a state change minutes
# after it happened, and an auto-detected charge is bracketed by two polls that
# can be an hour apart. The wallbox, by contrast, knows to the second. 90
# minutes is wide enough for that lag and far narrower than the gap between two
# charges of the same car on the same day.
DEFAULT_TOLERANCE_MIN = 90

# Two candidates whose start times lie this close together cannot be told apart
# by timing alone. If they belong to different cars, that is an ambiguity and
# not a ranking.
AMBIGUOUS_WITHIN_S = 30 * 60

DEFAULT_BACKFILL_DAYS = 90

#: How far behind the last poll a routine poll asks. The analyzer withholds a
#: charge until it has been over for its settle window; a charge that was still
#: settling on our last poll ended less than that before it — asking "since
#: that poll" would skip it for good. Filing is by id, so an overlap costs
#: nothing. The hour on top is for a session the analyzer's log closes late.
SINCE_OVERLAP_GRACE_S = 3600
DEFAULT_SETTLE_MIN = 20


def since_for(last_ts, info=None):
    """The ``since`` a routine poll should ask with, given our last poll.

    🔴 Not ``last_ts`` itself. That lost a real charge (2026-09-15): it ended
    a minute before a poll, was withheld as "still settling", and the next
    poll asked since that first poll — the charge, now settled, ended before
    it. At a 30-minute poll and a 20-minute settle two charges in three went
    that way; only the backfill ever delivered anything.
    """
    try:
        settle_min = int(float((info or {}).get('settle_minutes')))
    except (TypeError, ValueError, AttributeError):
        settle_min = DEFAULT_SETTLE_MIN
    if settle_min < 0:
        settle_min = DEFAULT_SETTLE_MIN
    return max(0, int(last_ts) - settle_min * 60 - SINCE_OVERLAP_GRACE_S)


#: For this many days a reading that is still open — and a home charge that
#: never got one — keeps being asked about on every routine poll.
NACHFRAGE_TAGE = 3


def nachfrage_seit(now_ts=None):
    """How far back a routine poll must reach so that nothing unsettled of
    the last ``NACHFRAGE_TAGE`` days drops out of its window — or None.

    🔴 16.12.2026. ``since_for`` only reaches an hour and a bit behind the last
    poll. A reading refused as incomplete (``conflict``) or still unmatched
    was therefore never asked about again once its end slid out of that
    window: the analyzer later had the complete answer and nobody asked for
    it ("new 0, updated 0" all day long — the same quiet as on 15.09.). Two
    kinds of unsettled thing count:

    * an open reading (anything not matched) that ended in the window;
    * an AC charge of a car bound to the wallbox, without a reading, from the
      window — its reading may come late (the analyzer withholds a charge
      whose start it does not have yet) and must not be lost then.
    """
    from models.database import Charge, WallboxCharge
    now_ts = int(now_ts or time.time())
    grenze = now_ts - NACHFRAGE_TAGE * 86400
    starts = []
    for wc in (WallboxCharge.query
               .filter(WallboxCharge.match_state != 'matched',
                       WallboxCharge.end_ts >= grenze).all()):
        starts.append(int(wc.start_ts or wc.end_ts))
    vids = [v.id for v in linked_vehicles()]
    if vids:
        ab = datetime.fromtimestamp(grenze).date()
        for c in (Charge.query
                  .filter(Charge.vehicle_id.in_(vids),
                          Charge.wallbox_charge_id.is_(None),
                          Charge.date >= ab).all()):
            if (c.charge_type or 'AC').upper() == 'DC':
                continue
            cs, _ = charge_window(c)
            if cs is not None:
                starts.append(max(grenze, int(cs.timestamp())))
    if not starts:
        return None
    return max(0, min(starts) - SINCE_OVERLAP_GRACE_S)
# What the analyzer's link will hand out in one request.
MAX_DAYS = 400

_sync_lock = threading.Lock()
_sync_running = False
_sync_thread = None


# ══════════════════════════════════════════════════════════════════════════
# Settings
# ══════════════════════════════════════════════════════════════════════════

def _truthy(v, default=False):
    if v is None:
        return default
    return str(v).strip().lower() in ('1', 'true', 'yes', 'on')


def settings():
    """The link's configuration, already coerced. Call inside an app context."""
    from models.database import AppConfig
    try:
        tol = int(float(AppConfig.get(K_TOL, DEFAULT_TOLERANCE_MIN)))
    except (TypeError, ValueError):
        tol = DEFAULT_TOLERANCE_MIN
    try:
        days = int(float(AppConfig.get(K_BACKFILL, DEFAULT_BACKFILL_DAYS)))
    except (TypeError, ValueError):
        days = DEFAULT_BACKFILL_DAYS
    apply_mode = str(AppConfig.get(K_APPLY, 'auto') or 'auto').strip().lower()
    if apply_mode not in ('auto', 'always', 'never'):
        apply_mode = 'auto'
    return {
        'enabled': _truthy(AppConfig.get(K_ENABLED), False),
        'url': str(AppConfig.get(K_URL, '') or '').strip().rstrip('/'),
        'token': str(AppConfig.get(K_TOKEN, '') or '').strip(),
        # The analyzer serves HTTPS with a certificate it signed itself — it is
        # a box on the home network, not a public site, and there is no
        # authority that could vouch for it. Verification is therefore off by
        # default and can be turned on by anyone who installed a real
        # certificate. The link token is what actually protects the channel.
        'verify_ssl': _truthy(AppConfig.get(K_VERIFY), False),
        'tolerance_min': max(5, min(720, tol)),
        'apply_mode': apply_mode,
        'backfill_days': max(1, min(MAX_DAYS, days)),
    }


def configured(cfg=None):
    cfg = cfg or settings()
    return bool(cfg['enabled'] and cfg['url'] and cfg['token'])


# ══════════════════════════════════════════════════════════════════════════
# Talking to the analyzer
# ══════════════════════════════════════════════════════════════════════════

class LinkError(RuntimeError):
    """A failure worth showing the user verbatim — it names what to fix."""


def _get(cfg, route, params=None, timeout=25):
    import requests
    url = '%s/api/v1/ev/%s' % (cfg['url'], route)
    try:
        r = requests.get(
            url, params=params or {}, timeout=timeout,
            verify=cfg['verify_ssl'],
            headers={'X-EV-Link-Token': cfg['token'],
                     'Accept': 'application/json'},
        )
    except requests.exceptions.SSLError as e:
        raise LinkError('TLS: %s' % e) from e
    except requests.exceptions.RequestException as e:
        raise LinkError('unreachable: %s' % e) from e
    if r.status_code in (401, 403):
        raise LinkError('rejected (%d) — the link token does not match, or the '
                        'link is switched off in the analyzer' % r.status_code)
    if r.status_code == 404:
        raise LinkError('no link endpoint (404) — the analyzer is older than '
                        'the wallbox link')
    if r.status_code >= 400:
        raise LinkError('HTTP %d' % r.status_code)
    try:
        data = r.json()
    except ValueError as e:
        # An HTML login page answering 200 is the classic shape of this: the
        # request reached *something*, just not the link.
        raise LinkError('not a JSON answer — is the address the analyzer?') from e
    if not isinstance(data, dict) or not data.get('ok'):
        raise LinkError(str((data or {}).get('error') or 'refused'))
    return data.get('data') or {}


def probe(cfg=None):
    """Ask who is at the other end. Used by the "test" button and before a sync."""
    cfg = cfg or settings()
    if not cfg['url']:
        raise LinkError('no address configured')
    if not cfg['token']:
        raise LinkError('no link token configured')
    return _get(cfg, 'info', timeout=12)


def fetch_charges(cfg, days=None, since_ts=None):
    params = {}
    if since_ts:
        params['since'] = int(since_ts)
    else:
        params['days'] = int(days or DEFAULT_BACKFILL_DAYS)
    return _get(cfg, 'charges', params, timeout=60)


def fetch_curve(cfg, start_ts, end_ts):
    return _get(cfg, 'curve', {'start': int(start_ts), 'end': int(end_ts)}, timeout=45)


# ══════════════════════════════════════════════════════════════════════════
# Storing what came back
# ══════════════════════════════════════════════════════════════════════════

def store_charges(payload):
    """Upsert the fetched charges. Returns (new, updated).

    Idempotent by ``(device_key, source_id)`` — and, because that is not
    enough, by the charge's end as well.

    🔴 The id is ``md5(device:start:end)``, and this used to say it stops moving
    once a charge is over. It does not. The analyzer answers out of the samples
    it has: a charge whose first minutes have not reached its database yet comes
    back with a LATER start, which is a different id, which is a second row for
    one physical charge. Measured on a real installation — one charge offered
    five times, its start creeping forward by exactly the poll interval each
    time, until 14 of 27 open readings were ghosts of four real charges.

    A meter cannot end two sessions on one device in the same second, so a row
    with the same device and the same end IS this charge. Of two answers about
    it, keep the one reporting MORE energy: an incomplete answer always loses
    some — a truncated head, or a hole in the middle that reads as a pause —
    and never invents any. Deciding on the start instead would have thrown away
    the very case this exists for, where a charge came back with the right
    window and half the kilowatt-hours.

    Only for readings no charge entry is built on yet: a matched reading is
    somebody's evidence, and a fetch must not rewrite it underneath them.

    🔴 And two kinds of row never come back at all:

    * one somebody **discarded** — deleting it leaves nothing to recognise it
      by, so a full fetch would file it again and quietly undo the clean-up;
    * one whose charge is already **matched** and that brings no more energy —
      that is the same physical charge offered again, i.e. a ghost. One that
      brings MORE energy is let in, because that is how an incomplete reading
      gets corrected (see MIN_SHARE_OF_SOC_GAIN).
    """
    from models.database import db, DiscardedReading, WallboxCharge
    key_default = str((payload.get('wallbox') or {}).get('device_key') or '')
    neu = upd = weg = 0
    for c in payload.get('charges') or []:
        sid = str(c.get('id') or '').strip()
        if not sid:
            continue
        dev = str(c.get('device_key') or key_default)
        anfang = int(c.get('start_ts') or 0)
        ende = int(c.get('end_ts') or 0)
        if _ist_verworfen(dev, sid, ende):
            weg += 1
            continue
        row = WallboxCharge.query.filter_by(device_key=dev, source_id=sid).first()
        if row is None and ende > 0:
            # A reading already carrying a charge entry counts as a twin too —
            # the charge is filed, and an answer with no more energy in it is
            # the same charge said twice. Before this, those slipped past the
            # filter below and became ghosts beside a settled entry.
            #
            # 🔴 v3.0.231: a twin is a reading of the same device with the
            # same end OR with both ends within a few minutes. The analyzer
            # answered about one charge first from its live samples (end
            # 10:03:48, 5.116 kWh) and later from its minute data (end
            # 10:03:00, 4.806 kWh): two ids, two ends, two rows for one
            # charge, twice in ten days. Merely overlapping is NOT enough
            # here: the analyzer also sends readings that span several
            # sessions (64 kWh over three charges), and those must not
            # replace a single one. Partial readings inside another are
            # folded afterwards by ``merge_twins``.
            fest = (_zwillinge(dev, anfang, ende)
                    .filter(WallboxCharge.match_state == 'matched')
                    .order_by(WallboxCharge.start_ts.asc())
                    .first())
            if fest is not None and (
                    _f(c.get('energy_kwh')) is None
                    or float(c.get('energy_kwh') or 0) <= float(fest.energy_kwh or 0)):
                fest.fetched_at = datetime.now()
                upd += 1
                continue
            zwilling = (_zwillinge(dev, anfang, ende)
                        .filter(WallboxCharge.match_state != 'matched')
                        .order_by(WallboxCharge.energy_kwh.desc(),
                                  WallboxCharge.start_ts.asc())
                        .first())
            if zwilling is not None:
                if _f(c.get('energy_kwh')) is None or (
                        float(c.get('energy_kwh') or 0)
                        <= float(zwilling.energy_kwh or 0)):
                    # The view we already hold saw at least as much: this one
                    # carries nothing new. Note that we looked.
                    zwilling.fetched_at = datetime.now()
                    upd += 1
                    continue
                # This one saw more of the same charge. It takes over the row
                # that is already there, so nothing pointing at it is
                # orphaned. Counted once, below.
                row = zwilling
                row.source_id = sid
        if row is None and ende > 0 and anfang > 0:
            # 🔴 16.12.2026: the same charge with a DIFFERENT start. The
            # analyzer answered about one charge first without its head
            # (19:57:21–23:38:27, 25.3 kWh — the first two hours were in
            # neither its database nor its live buffer yet) and a day later
            # completely (18:10:00–23:38:00, 35.98 kWh). Start 107 min apart,
            # end 27 s apart: no twin by either rule above, so the complete
            # answer would have become a second row beside the refused one.
            art, alt = _umfasst(dev, anfang, ende, _f(c.get('energy_kwh')))
            if art == 'ersetzen':
                logger.info('Wallbox link: reading %s (%s kWh, %s) is the same '
                            'charge told completely (%.3f kWh) — taken over',
                            alt.id, alt.energy_kwh, alt.match_state,
                            float(c.get('energy_kwh') or 0))
                row = alt
                row.source_id = sid
                # Re-decided from scratch on this pass: the refusal was about
                # the numbers that are being replaced.
                row.match_state = 'unmatched'
                row.match_note = None
            elif art == 'gebucht':
                # A charge is filed on this one already, and this answer adds
                # nothing to it — the same charge said again, not a new one.
                alt.fetched_at = datetime.now()
                upd += 1
                continue
        if row is None:
            row = WallboxCharge(device_key=dev, source_id=sid,
                                match_state='unmatched')
            db.session.add(row)
            neu += 1
        else:
            upd += 1
        row.start_ts = anfang
        row.end_ts = ende
        row.energy_kwh = _f(c.get('energy_kwh'))
        # Passed through exactly as sent — the analyzer sends null where nothing
        # was measured, and turning that into 0.0 here would invent a fact.
        row.solar_kwh = _f(c.get('solar_kwh'))
        row.battery_kwh = _f(c.get('battery_kwh'))
        row.grid_kwh = _f(c.get('grid_kwh'))
        row.cost_eur = _f(c.get('cost_eur'))
        row.cost_model = str(c.get('cost_model') or 'fixed')
        row.coverage = _f(c.get('coverage'))
        row.avg_power_w = _f(c.get('avg_power_w'))
        row.peak_power_w = _f(c.get('peak_power_w'))
        row.session_count = int(c.get('session_count') or 1)
        row.fetched_at = datetime.now()
    db.session.commit()
    if weg:
        logger.info('Wallbox link: %d discarded reading(s) offered again, '
                    'left out', weg)
    return neu, upd


def _ueberlappend(device_key, start_ts, end_ts):
    """Query: readings of this device whose window overlaps [start, end].

    A reading without a start (legacy) counts by its end alone."""
    from models.database import WallboxCharge
    q = WallboxCharge.query.filter(WallboxCharge.device_key == device_key)
    if not start_ts:
        return q.filter(WallboxCharge.end_ts == end_ts)
    return q.filter(WallboxCharge.start_ts < end_ts,
                    WallboxCharge.end_ts > start_ts)


#: Two readings whose start AND end each lie this close are one charge told
#: twice (live samples to the second, minute data to the minute).
ZWILLING_GRENZE_S = 300
#: A reading inside another may stick out by this much and still be a part
#: of it (a truncated head, a minute rounded the other way).
TEIL_RAND_S = 120


def _zwillinge(device_key, start_ts, end_ts):
    """Query: readings that are this one told again — same end, or both ends
    within ``ZWILLING_GRENZE_S``."""
    from sqlalchemy import and_, or_
    from models.database import WallboxCharge
    q = WallboxCharge.query.filter(WallboxCharge.device_key == device_key)
    if not start_ts:
        return q.filter(WallboxCharge.end_ts == end_ts)
    g = ZWILLING_GRENZE_S
    return q.filter(or_(
        WallboxCharge.end_ts == end_ts,
        and_(WallboxCharge.start_ts.between(start_ts - g, start_ts + g),
             WallboxCharge.end_ts.between(end_ts - g, end_ts + g))))


def _umfasst(device_key, start_ts, end_ts, energy_kwh):
    """Is a new answer one charge we already hold, with other bounds?

    Returns ``(art, row)``:

    * ``('ersetzen', row)`` — exactly one reading of this device meets the new
      window, it is still open (unmatched, ambiguous or refused as
      incomplete), one of the two windows lies inside the other, and the new
      answer carries MORE energy. The fuller answer takes the row over.
    * ``('gebucht', row)`` — the one reading it meets is matched, lies
      inside/around it the same way, and the new answer brings no more
      energy: nothing to file.
    * ``(None, None)`` — anything else, decided as before.

    🔴 "Exactly one" is what keeps two real charges two. A reading that
    spans several sessions (one reading over three charges, 64 kWh, has
    happened) overlaps more than one row and never replaces a single one;
    and two charges a few minutes apart do not lie inside each other.
    """
    treffer = _ueberlappend(device_key, start_ts, end_ts).all()
    if len(treffer) != 1:
        return None, None
    alt = treffer[0]
    if not alt.start_ts or not alt.end_ts:
        return None, None

    class _W:
        pass
    neu = _W()
    neu.start_ts, neu.end_ts = start_ts, end_ts
    if not (_liegt_in(alt, neu) or _liegt_in(neu, alt)):
        return None, None
    e_neu = float(energy_kwh or 0)
    e_alt = float(alt.energy_kwh or 0)
    if alt.match_state == 'matched':
        return (('gebucht', alt) if energy_kwh is None or e_neu <= e_alt
                else (None, None))
    if energy_kwh is not None and e_neu > e_alt:
        return 'ersetzen', alt
    return None, None


def _gleiche_grenzen(a, b):
    return (abs(int(a.start_ts) - int(b.start_ts)) <= ZWILLING_GRENZE_S
            and abs(int(a.end_ts) - int(b.end_ts)) <= ZWILLING_GRENZE_S)


def _liegt_in(klein, gross):
    return (int(gross.start_ts) - TEIL_RAND_S <= int(klein.start_ts)
            and int(klein.end_ts) <= int(gross.end_ts) + TEIL_RAND_S)


_MESSWERTE = ('start_ts', 'end_ts', 'energy_kwh', 'solar_kwh', 'battery_kwh',
              'grid_kwh', 'cost_eur', 'cost_model', 'coverage', 'avg_power_w',
              'peak_power_w', 'session_count')


def merge_twins(specs=None, pv_co2=None):
    """Fold readings that describe one charge into one row. Returns a count.

    v3.0.231, for what ``store_charges`` let in before (measured on three
    installs: partial readings of one charge — 24.8 kWh inside a matched
    50.0 kWh session — open for two months). Only two shapes are folded, and
    a reading tied to a charge is never deleted:

    * **told twice** — both ends within ``ZWILLING_GRENZE_S``: the one tied
      to a charge stays, else the one with more energy. A twin with MORE
      energy than the tied one hands its numbers over (that is how an
      incomplete reading gets corrected) and an adopted measurement is
      adopted again;
    * **a part inside a whole** — a reading with no more energy lying inside
      another that is tied to a charge or is a single session.

    🔴 Not folded: a reading that merely overlaps, or a whole that spans
    several sessions. The analyzer also reports one reading over three
    charges (64 kWh); merging that into one of them would count the other
    two twice.
    """
    from models.database import db, Charge, WallboxCharge
    weg = 0
    rows = (WallboxCharge.query
            .filter(WallboxCharge.start_ts.isnot(None),
                    WallboxCharge.end_ts.isnot(None))
            .order_by(WallboxCharge.device_key.asc(),
                      WallboxCharge.start_ts.asc()).all())
    geloescht = set()

    def gebunden(r):
        return r.match_state == 'matched' or bool(r.charge_id)

    def e(r):
        return float(r.energy_kwh or 0)

    for bleibt in sorted(rows, key=lambda r: (not gebunden(r), -e(r), r.id)):
        if bleibt.id in geloescht:
            continue
        for r in rows:
            if (r.id == bleibt.id or r.id in geloescht or gebunden(r)
                    or r.device_key != bleibt.device_key):
                continue
            zwilling = _gleiche_grenzen(r, bleibt)
            teil = (not zwilling and _liegt_in(r, bleibt) and e(r) <= e(bleibt)
                    and (gebunden(bleibt) or int(bleibt.session_count or 1) <= 1))
            if not zwilling and not teil:
                continue
            voller = zwilling and e(r) > e(bleibt)
            if voller and not gebunden(bleibt):
                continue                     # the fuller one is its own keeper
            if voller and any(o.id not in (r.id, bleibt.id) and gebunden(o)
                              and o.device_key == r.device_key
                              and int(o.start_ts) < int(r.end_ts)
                              and int(o.end_ts) > int(r.start_ts) for o in rows):
                continue                     # would reach into another charge
            werte = {k: getattr(r, k) for k in _MESSWERTE} if voller else None
            sid = r.source_id
            logger.info('Wallbox link: reading %s is %s of %s (%.3f vs %.3f kWh), '
                        'folded%s' % (r.id, 'a twin' if zwilling else 'a part',
                                      bleibt.id, e(r), e(bleibt),
                                      ' — its fuller numbers taken over' if voller else ''))
            db.session.delete(r)
            db.session.flush()
            geloescht.add(r.id)
            weg += 1
            if werte:
                for k, v in werte.items():
                    setattr(bleibt, k, v)
                bleibt.source_id = sid
                bleibt.fetched_at = datetime.now()
                charge = (db.session.get(Charge, bleibt.charge_id)
                          if bleibt.charge_id else None)
                if charge is not None and bleibt.applied_at is not None \
                        and bleibt.undone_at is None:
                    bk, eff = (specs or _default_specs)(charge.vehicle_id)
                    apply_measurement(bleibt, charge, bk, eff, pv_co2)
    if weg:
        db.session.commit()
    return weg


#: A reading that tells a charge already filed on another reading MORE
#: completely. Not a state of its own matching — a proposal: it hangs on the
#: charge the older reading belongs to (``charge_id``), the charge keeps the
#: figures it has, and a person decides.
FULLER = 'fuller'


def vollere_fassung_zu(wc):
    """The matched reading this open one tells more completely — or None.

    v3.0.278. Measured on a real installation: a charge was filed on the
    reading 19:03–22:29 (23.86 kWh) and the analyzer later answered the same
    evening completely, 16:31–22:29 (39.47 kWh). Same end, a start 2.5 hours
    earlier: no twin, so the fuller answer became a second, loose row beside
    the filed one — and match_one never offered it to the charge, because a
    charge holds one reading only.

    Exactly one reading of the device overlaps this one, it is matched, it
    lies inside this one and carries less energy. "Exactly one" keeps real
    charges apart: a reading spanning several sessions overlaps several rows
    and is never taken for the fuller version of one of them.
    """
    from models.database import WallboxCharge
    if not wc.start_ts or not wc.end_ts or not wc.energy_kwh:
        return None
    treffer = (_ueberlappend(wc.device_key, int(wc.start_ts), int(wc.end_ts))
               .filter(WallboxCharge.id != wc.id).all())
    if len(treffer) != 1:
        return None
    alt = treffer[0]
    if (alt.match_state != 'matched' or not alt.charge_id
            or not alt.start_ts or not alt.end_ts):
        return None
    if not _liegt_in(alt, wc):
        return None
    if float(wc.energy_kwh) <= float(alt.energy_kwh or 0):
        return None
    return alt


def als_vollere_fassung_ablegen(wc, alt):
    """File ``wc`` as the proposal it is, on the charge ``alt`` belongs to."""
    wc.match_state = FULLER
    wc.match_note = ('fuller reading of a charge already filed: %.2f kWh vs '
                     '%.2f kWh' % (float(wc.energy_kwh or 0),
                                   float(alt.energy_kwh or 0)))[:200]
    wc.charge_id = alt.charge_id
    wc.vehicle_id = alt.vehicle_id
    wc.matched_at = datetime.now()


def vollere_uebernehmen(wc, specs=None, pv_co2=None):
    """A person accepted the fuller reading: its numbers replace the older one's.

    Returns ``(older_reading, None)`` or ``(None, reason)``. The fuller row is
    folded into the older one the way ``merge_twins`` does it, so everything
    that points at the older reading — the charge, the curve, the undo values —
    stays valid. A charge the reading was taken over into gets the new figures
    taken over again; one a person had kept (confirmed by hand, undone) keeps
    what it has, and the new numbers wait on the reading until somebody applies
    them.
    """
    from models.database import db, Charge, WallboxCharge
    if wc.match_state != FULLER or not wc.charge_id:
        return None, 'not a fuller reading'
    alt = (WallboxCharge.query
           .filter(WallboxCharge.id != wc.id,
                   WallboxCharge.charge_id == wc.charge_id,
                   WallboxCharge.match_state == 'matched').first())
    if alt is None:
        return None, 'the reading it belongs to is gone'
    werte = {k: getattr(wc, k) for k in _MESSWERTE}
    sid = wc.source_id
    db.session.delete(wc)
    db.session.flush()
    for k, v in werte.items():
        setattr(alt, k, v)
    alt.source_id = sid
    alt.fetched_at = datetime.now()
    charge = db.session.get(Charge, alt.charge_id)
    if charge is not None and alt.applied_at is not None and alt.undone_at is None:
        bk, eff = (specs or _default_specs)(charge.vehicle_id)
        apply_measurement(alt, charge, bk, eff, pv_co2)
    return alt, None


def messung_im_fenster(vehicle_id, start, end, slack_min=5):
    """The one reading of a box this car is linked to that lies inside the
    window [start, end] — or None.

    Used by the SoC-jump detector: between two polls the car's SoC rose,
    and the meter knows when. Only a reading nobody else holds counts, and
    only when it is the ONLY one in the window: two readings in one bracket
    could be two cars, and the detector must not choose.
    """
    from models.database import db, Vehicle, WallboxCharge
    v = db.session.get(Vehicle, vehicle_id) if vehicle_id is not None else None
    if v is None or not getattr(v, 'wallbox_link_enabled', False):
        return None
    lo = int((start - timedelta(minutes=slack_min)).timestamp())
    hi = int((end + timedelta(minutes=slack_min)).timestamp())
    q = WallboxCharge.query.filter(WallboxCharge.start_ts >= lo,
                                   WallboxCharge.end_ts <= hi)
    eigene = str(getattr(v, 'wallbox_device_key', '') or '').strip()
    if eigene:
        q = q.filter(WallboxCharge.device_key == eigene)
    treffer = q.all()
    if len(treffer) != 1:
        return None
    wc = treffer[0]
    if wc.charge_id and wc.vehicle_id not in (None, vehicle_id):
        return None
    if not wc.energy_kwh or float(wc.energy_kwh) <= 0:
        return None
    return wc


def _ist_verworfen(device_key, source_id, end_ts):
    """Was this reading thrown away before?

    By id, and by its end as well: the analyzer offers one charge again with a
    later start while its samples settle, which changes the id — and a meter
    cannot end two sessions on one device in the same second.
    """
    from models.database import DiscardedReading
    q = DiscardedReading.query.filter(DiscardedReading.device_key == device_key)
    if q.filter(DiscardedReading.source_id == source_id).first() is not None:
        return True
    # 16.12.2026: to the second is not enough — the same end comes back from
    # the analyzer's minute data rounded (23:38:27 → 23:38:00).
    if end_ts and q.filter(DiscardedReading.end_ts.between(
            int(end_ts) - TEIL_RAND_S, int(end_ts) + TEIL_RAND_S)).first() is not None:
        return True
    return False


def merke_verworfen(wc):
    """Keep the record of a reading about to be deleted."""
    from models.database import db, DiscardedReading
    if _ist_verworfen(wc.device_key, wc.source_id, wc.end_ts):
        return None
    d = DiscardedReading(device_key=wc.device_key, source_id=wc.source_id,
                         start_ts=wc.start_ts, end_ts=wc.end_ts,
                         energy_kwh=wc.energy_kwh)
    db.session.add(d)
    return d


def _f(v):
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ══════════════════════════════════════════════════════════════════════════
# Matching a reading to a charge
# ══════════════════════════════════════════════════════════════════════════

def charge_window(c):
    """(start, end) of one of our charge entries, as local naive datetimes.

    The entry stores a date and whole hours, not timestamps — that is the
    resolution the app has always had. So the window is the hour the charge
    started through the end of the hour it finished in, rolling over midnight
    when the end hour is the smaller one. Where no end hour was ever recorded
    (legacy rows, manual entries) the window is the start hour alone and the
    match tolerance does the rest.
    """
    if c.date is None:
        return None, None
    start = datetime(c.date.year, c.date.month, c.date.day,
                     int(c.charge_hour or 0), 0, 0)
    if c.charge_end_hour is None:
        return start, start + timedelta(hours=1)
    end = datetime(c.date.year, c.date.month, c.date.day,
                   int(c.charge_end_hour), 0, 0) + timedelta(hours=1)
    if end <= start:
        end += timedelta(days=1)
    return start, end


def _minute_window(c):
    """(start, end) of an entry to the minute (charge_kind's reading)."""
    from services.charge_kind import charge_window as _cw
    return _cw(c)


def _overlaps(a0, a1, b0, b1, tol):
    """Do the two windows meet, allowing each side to be off by ``tol``?"""
    return (a0 - tol) < b1 and (a1 + tol) > b0


def linked_vehicles(device_key=''):
    """Cars whose owner said they charge on this wallbox.

    A car with no explicit device key is bound to *the* wallbox — the one the
    analyzer itself is set up for — which is the whole answer in a household
    with one box. A car that names a different box is not a candidate here.
    """
    from models.database import Vehicle
    out = []
    for v in Vehicle.query.filter_by(wallbox_link_enabled=True).all():
        own = str(v.wallbox_device_key or '').strip()
        if own and device_key and own != device_key:
            continue
        out.append(v)
    return out


def _candidates(wc, vehicles, tol_min):
    """Our charge entries that could be this wallbox reading. Ranked.

    Every gate here says no for a reason worth being able to quote:

    * a DC charge happened at a fast charger, not on a wallbox at home;
    * an entry already tied to a *different* reading is taken — a wallbox
      charge and a charge entry are one to one;
    * a car that was not bound to this wallbox is nobody's candidate;
    * and the windows have to actually meet.
    """
    from models.database import Charge, WallboxCharge
    if not vehicles:
        return []
    vids = [v.id for v in vehicles]
    ws = datetime.fromtimestamp(int(wc.start_ts))
    we = datetime.fromtimestamp(int(wc.end_ts))
    tol = timedelta(minutes=tol_min)
    # One day either side of the wallbox window is all a match can ever span;
    # the tolerance is hours, not days.
    lo = (ws - timedelta(days=1)).date()
    hi = (we + timedelta(days=1)).date()

    rows = (Charge.query
            .filter(Charge.vehicle_id.in_(vids))
            .filter(Charge.date >= lo, Charge.date <= hi)
            .all())
    out = []
    for c in rows:
        if (c.charge_type or 'AC').upper() == 'DC':
            continue
        if c.wallbox_charge_id and c.wallbox_charge_id != wc.id:
            continue
        if _sicher_woanders(c):
            # v3.0.245: a charge that stood somewhere else (work, or away
            # from every place this box was ever found at) is not this box's
            # reading, however well the clock fits — on a shared box that
            # clock may well be the other household's car.
            continue
        cs, ce = charge_window(c)
        if cs is None:
            continue
        if not _overlaps(cs, ce, ws, we, tol):
            continue
        if 'time_window' in (c.review_reason or ''):
            # v3.0.231: a SoC jump whose time is only known between two
            # polls far apart. It may take a reading only when that reading
            # is the only one of this box inside the window — otherwise the
            # meter could be telling about a different car.
            _s, _e = _minute_window(c)
            if _s is None or not (_s - tol <= ws and we <= _e + tol):
                continue
            andere = (_ueberlappend(wc.device_key, int(_s.timestamp()),
                                    int(_e.timestamp()))
                      .filter(WallboxCharge.id != wc.id).count())
            if andere:
                continue
        delta = abs((cs - ws).total_seconds())
        # Energy is the tie-breaker, never a gate: the wallbox measures at the
        # wall and our entry may hold a theoretical figure derived from the
        # state of charge, so they legitimately differ by the charge losses.
        de = (abs(float(c.kwh_loaded) - float(wc.energy_kwh or 0))
              if c.kwh_loaded is not None and wc.energy_kwh else 1e6)
        out.append((delta, de, c))
    out.sort(key=lambda t: (t[0], t[1]))
    return out


def _sicher_woanders(c):
    """Did this charge demonstrably happen away from the wallbox?

    Only a known place counts. Work is never the wallbox; any other place is
    away only once the box's place is known from earlier readings and this
    charge is near none of them (nor home) — before that, nothing is known
    and nothing is ruled out.
    """
    from models.database import Charge
    op = (c.operator or '').strip()
    if op:
        # An operator never seen on a charge this box measured (e.g. "work"
        # on an imported charge that carries the home coordinate by default)
        # names another charger.
        bekannt = {(x.operator or '').strip() for x in
                   Charge.query.filter(Charge.wallbox_charge_id.isnot(None),
                                       Charge.operator.isnot(None))
                   .limit(200).all()}
        bekannt.discard('')
        if bekannt and op not in bekannt:
            return True
    lat, lon = c.location_lat, c.location_lon
    if lat is None or lon is None:
        return False
    try:
        from services.trips_service import _classify_location
        label = _classify_location(lat, lon)[0]
    except Exception:
        return False
    if label == 'home':
        return False
    if label == 'work':
        return True
    if _am_wallbox_ort(c):
        return False
    return (Charge.query
            .filter(Charge.wallbox_charge_id.isnot(None),
                    Charge.location_lat.isnot(None))
            .first()) is not None


def match_one(wc, vehicles, tol_min):
    """Decide what this reading belongs to. Returns (state, charge, note)."""
    cands = _candidates(wc, vehicles, tol_min)
    if not cands:
        return 'unmatched', None, 'no charge of a linked car falls in this window'
    best = cands[0]
    rivals = [c for c in cands[1:]
              if c[2].vehicle_id != best[2].vehicle_id
              and abs(c[0] - best[0]) < AMBIGUOUS_WITHIN_S]
    if rivals:
        # 🔴 Never resolved by "whoever is closer". Two cars, two charges within
        # half an hour of the same window — the wallbox saw one of them and
        # cannot say which. Guessing here would put a stranger's kilowatt-hours
        # into someone's running costs and nobody would ever notice.
        names = sorted({str(c[2].vehicle_id) for c in [best] + rivals})
        return ('ambiguous', None,
                'more than one car has a charge in this window (vehicle ids %s)'
                % ', '.join(names))
    return 'matched', best[2], ''


#: Above this share of sun + house battery a home charge is a PV charge. The
#: app has had that category since long before the meter existed; what was
#: missing was somebody to tick it. 90 % leaves room for the few minutes of
#: grid a charge takes while a cloud passes without demoting the whole charge.
PV_SCHWELLE = 0.90


def _apply_wanted(mode, charge):
    """Should the meter's kWh and cost be taken over into the entry?

    ``never``  — annotate only; the entry keeps whatever it says.
    ``always`` / ``auto`` — the meter wins.

    🔑 A charge at your own wallbox is the one case where there is nothing to
    weigh up: the meter sat in the wire, the entry holds whatever the car
    reported about its own battery, and the two are not equal — charge losses
    alone are several percent. "auto" used to protect a typed-in price here,
    which sounds careful but leaves the worse number standing in exactly the
    place where a better one exists. Every adoption stays reversible (the old
    values live on the reading), so nothing is lost by preferring the meter.
    """
    return mode != 'never'


#: Smallest share of the battery's own SoC gain a reading may report before it
#: is treated as incomplete rather than low.
#:
#: 🔑 A meter in the wall cannot have delivered LESS energy than the battery
#: demonstrably gained: everything it counted went through the charger, and a
#: charger loses energy rather than making it. So a reading below the SoC gain
#: is not a small charge, it is a PARTIAL ANSWER — the log computes sessions
#: out of the samples it has, and while a long charge is still moving from the
#: live buffer into the database, a hole in the middle reads as two sessions
#: with a pause and only the covered parts get counted. Taking that over
#: silently halves a charge, and nothing in the entry looks wrong afterwards.
#:
#: The comparison needs room: SoC resolution is one percent, usable capacity is
#: an estimate and the BMS recalibrates. Measured over 32 real charges of one
#: car, metered energy ÷ SoC gain ran from 0.88 to 2.28 (median 1.11) — while
#: the two readings that were provably incomplete sat at 0.59 and 0.48. 0.75
#: has clear air on both sides.
#:
#: 🔴 Only the LOW side is a gate. A high ratio is ordinary — a charge that
#: tops off an almost full battery moves the SoC hardly at all — and must never
#: block anything.
MIN_SHARE_OF_SOC_GAIN = 0.75


def contradicts_the_battery(wc, charge, battery_kwh):
    """Why this reading must not be taken over, or ``None`` when it may.

    Silent about everything it cannot judge: no SoC window, no capacity or no
    energy means no evidence, and no evidence is not an objection.
    """
    gain = charge.soc_charged
    if gain is None and charge.soc_from is not None and charge.soc_to is not None:
        gain = charge.soc_to - charge.soc_from
    if not gain or gain <= 0 or not battery_kwh or not wc.energy_kwh:
        return None
    net = float(gain) / 100.0 * float(battery_kwh)
    share = float(wc.energy_kwh) / net if net > 0 else None
    if share is None or share >= MIN_SHARE_OF_SOC_GAIN:
        return None
    return ('meter reports %.3f kWh but the battery gained %d %% = %.2f kWh — '
            'the reading looks incomplete, not low' % (wc.energy_kwh, gain, net))


def typ_aus_anteil(wc):
    """'PV' or 'AC' for a measured home charge — or None when unmeasured.

    Only a KNOWN split may re-type a charge. Where the analyzer reports
    nothing (no meters in that house), the entry keeps the type it has: an
    unmeasured charge is not evidence of grid power.

    🔴 "Known" is not "cost_model == 'source'". That says how the price was
    worked out; a house with no PV pays a flat tariff and still knows its mix
    exactly — all grid. Asking the wrong one would have left those houses
    without the very typing they benefit from.
    """
    if not wc.energy_kwh:
        return None
    if wc.solar_kwh is None or wc.battery_kwh is None or wc.grid_kwh is None:
        return None
    eigen = float(wc.solar_kwh or 0) + float(wc.battery_kwh or 0)
    return 'PV' if (eigen / float(wc.energy_kwh)) >= PV_SCHWELLE else 'AC'


#: The note the app writes onto a charge it detected by itself. A charge the
#: meter has confirmed must not keep asking to be checked — so this exact text
#: (and only this one) is replaced. Anything a person typed stays untouched.
_GEMESSEN_NOTIZ = 'Automatisch erkannt \u00b7 an der Wallbox gemessen'
_PRUEFNOTIZ_ZURUECK = 'Automatisch erkannt (keine App-Session) \u2014 bitte pr\u00fcfen'


def _ist_pruefnotiz(text):
    """Is this the app's own "please check" note, rather than a person's?

    The app writes two of them (no app session / SoC jump), both ending in the
    same words, and since v3.0.245 a third one while the wallbox reading is
    on its way. Matching on whole notes — and not on a substring somewhere in
    the middle — keeps a note somebody typed themselves out of reach.
    """
    from services.charge_kind import is_review_note
    return is_review_note(text)


def co2_aus_mischung(wc, netz_g, pv_g):
    """The charge's own CO2 intensity, weighted by where its kWh came from.

    The app books one intensity per charge. For a charge at a wallbox that is
    a fiction: 5.63 kWh of sunshine and 0.011 kWh of grid were booked at the
    grid mix, which overstated a nearly carbon-free charge roughly tenfold.

    ``netz_g`` is the grid intensity for the charge window (ENTSO-E, exactly
    what the entry carried before), ``pv_g`` the owner's own PV intensity from
    Settings — production CO2 amortised over the system's yield and lifetime.

    🔑 The house battery counts as own generation, the same way the analyzer
    prices it: what comes out of it went in from the roof. A house that charges
    its battery off the grid at night would be flattered here — the analyzer
    cannot tell those apart today, and inventing a third number would be worse
    than saying so.

    Returns None where anything needed is missing: an unmeasured mix, no PV
    figure, no grid figure. **Never** a guess.
    """
    if netz_g is None or pv_g is None:
        return None
    if not wc.energy_kwh or wc.solar_kwh is None or wc.battery_kwh is None \
            or wc.grid_kwh is None:
        return None
    eigen = float(wc.solar_kwh) + float(wc.battery_kwh)
    netz = float(wc.grid_kwh)
    summe = eigen + netz
    if summe <= 0:
        return None
    return int(round((eigen * float(pv_g) + netz * float(netz_g)) / summe))


def _zeit_von_der_messung(wc, charge):
    """Give an auto charge found from a SoC jump the meter's start and end.

    v3.0.231. Such a charge only knows that it happened between two polls —
    up to a day apart. The meter knows when, to the minute. Only for a charge
    the app filed itself from a SoC jump and only when the reading lies
    inside its window: a time a person typed is never moved.
    """
    from services.charge_kind import (SOC_RISE_NOTE, is_review_note,
                                      charge_window as _cw)
    reason = charge.review_reason or ''
    soc_sprung = (charge.notes or '') == SOC_RISE_NOTE or 'soc_jump' in reason
    if not soc_sprung and not is_review_note(charge.notes):
        return False
    if not charge.needs_review:
        return False
    cs, ce = _cw(charge)
    if cs is None or not wc.start_ts or not wc.end_ts:
        return False
    ws = datetime.fromtimestamp(int(wc.start_ts))
    we = datetime.fromtimestamp(int(wc.end_ts))
    slack = timedelta(minutes=5)
    if soc_sprung:
        if not (cs - slack <= ws and we <= ce + slack):
            return False
    else:
        # v3.0.245: a charge the car-side detector filed from its charging
        # flag knows start and end only to the poll — on 12.12.2026 10:41 to
        # 12:11 for a charge the meter saw from 10:11 to 11:59. Matched to
        # this reading, it takes the meter's times. The windows must still
        # meet; a reading hours away is not this charge's clock.
        if not _overlaps(cs, ce, ws, we, timedelta(minutes=DEFAULT_TOLERANCE_MIN)):
            return False
    charge.date = ws.date()
    charge.charge_hour = ws.hour
    charge.charge_start_min = ws.minute
    charge.charge_end_hour = we.hour
    charge.charge_end_min = we.minute
    if 'time_window' in reason:
        charge.review_reason = ','.join(
            r for r in reason.split(',') if r and r != 'time_window') or 'ok'
    return True


def apply_measurement(wc, charge, battery_kwh=None, efficiency=None, pv_co2=None):
    """Take the meter's numbers into the charge entry — reversibly.

    What stood there before is kept on the reading, so the adoption can be
    undone exactly. Only the energy and the money move: state of charge,
    odometer, location and notes belong to the car and the meter knows nothing
    about them.
    """
    from services.price_estimate import clear as _clear_estimate
    _clear_estimate(charge)     # the meter's price replaces a guess, for good
    _before = charge.loss_basis()
    if wc.applied_at is None:
        wc.prev_kwh_loaded = charge.kwh_loaded
        wc.prev_total_cost = charge.total_cost
        wc.prev_eur_per_kwh = charge.eur_per_kwh
        wc.prev_needs_review = charge.needs_review
        wc.prev_charge_type = charge.charge_type
    charge.kwh_loaded = round(float(wc.energy_kwh or 0), 3)
    # The per-kWh price becomes an *effective* one: with surplus charging the
    # sun and the battery cost nothing, so the mixed price of a charge is lower
    # than the tariff — and that is exactly the number the running-cost figures
    # should be built on.
    if wc.energy_kwh:
        charge.eur_per_kwh = round(float(wc.cost_eur or 0) / float(wc.energy_kwh), 4)
    # calculate_fields would multiply price × kWh again and round to cents;
    # letting it do so keeps every derived figure consistent with the rest of
    # the app rather than introducing a second way of computing a total.
    # The CO2 of a mixed charge is a mix too. Always computed from the ORIGINAL
    # grid intensity (kept on the reading), never from a value this function
    # wrote itself — otherwise a second pass would mix the mix.
    # 🔴 The base is the ORIGINAL grid intensity, and it is recorded only when
    # something actually changes. Recording it on every adoption looked
    # harmless and quietly disabled the catch-up: a row whose CO2 could not be
    # mixed yet (no PV figure in Settings) was marked "done" and never looked
    # at again.
    _pv_g = pv_co2() if callable(pv_co2) else pv_co2
    _basis = (wc.prev_co2_g_per_kwh if wc.prev_co2_g_per_kwh is not None
              else charge.co2_g_per_kwh)
    _misch = co2_aus_mischung(wc, _basis, _pv_g)
    if _misch is not None and _misch != charge.co2_g_per_kwh:
        if wc.prev_co2_g_per_kwh is None:
            wc.prev_co2_g_per_kwh = charge.co2_g_per_kwh
        charge.co2_g_per_kwh = _misch

    # v3.0.223: the meter's kWh replaced the estimate the loss was derived
    # from — derive it again from the measured figure and the car's own pack.
    charge.drop_stale_loss(_before)
    charge.calculate_fields(battery_kwh, efficiency)

    # 🔑 A charge the house meter has measured is not a charge that needs
    # checking. The flag asks "is this entry right?" — and the answer just
    # arrived from the wire, with a curve behind it. Leaving the red row
    # standing would tell the owner to go and verify a number that is now
    # better than anything they could type.
    _zeit_von_der_messung(wc, charge)
    charge.needs_review = False
    if _ist_pruefnotiz(charge.notes):
        charge.notes = _GEMESSEN_NOTIZ
    # v3.0.245: the reading is here — "waiting for" / "missing" no longer
    # describe this charge, and flag, note and reasons say the same again.
    _ohne_wallbox_gruende(charge)
    _preis_bekannt(wc, charge)

    # The app has had a PV category since long before the meter existed; what
    # was missing was somebody to tick it. Only a MEASURED split may do so —
    # see typ_aus_anteil.
    typ = typ_aus_anteil(wc)
    if typ:
        charge.charge_type = typ

    wc.applied_at = datetime.now()
    wc.undone_at = None          # taking it over again settles the argument


def hole_versaeumtes_nach(mode, specs=None, pv_co2=None):
    """Settle matched readings the matcher will never look at again.

    ``match_all`` deliberately retries only what is NOT matched — a settled
    match should not be re-decided on every pass. The price is that two kinds
    of reading get stuck once they are matched:

    * one the rule of the day declined (``never``, or the old ``auto`` that
      spared a typed-in price). Changing the setting afterwards, or changing
      the rule as v3.0.129 does, would otherwise reach new charges only;
    * one taken over before v3.0.129, which is filed but still asks to be
      checked and is still typed by hand.

    Both are settled here, once each: the first gets the measurement, the
    second gets the flag and the type. 🔴 A reading somebody has explicitly
    undone is left alone — an automatism that re-does what a person just undid
    is not an automatism, it is a fight.
    """
    if mode == 'never':
        return {'applied': 0, 'retyped': 0}
    from models.database import db, Charge, WallboxCharge
    rows = (WallboxCharge.query
            .filter(WallboxCharge.match_state == 'matched',
                    WallboxCharge.charge_id.isnot(None),
                    WallboxCharge.undone_at.is_(None))
            .all())
    tally = {'applied': 0, 'retyped': 0, 'co2': 0, 'price': 0}
    _pv_g = pv_co2() if callable(pv_co2) else pv_co2
    for wc in rows:
        charge = db.session.get(Charge, wc.charge_id)
        if charge is None:
            continue
        if wc.applied_at is None:
            bk, eff = (specs or _default_specs)(charge.vehicle_id)
            apply_measurement(wc, charge, bk, eff, pv_co2)
            tally['applied'] += 1
            continue

        # 🔴 Each of the two jobs below has to be its own question. They were
        # written as one chain, and a row that had already been re-typed then
        # never had its CO2 looked at again — the very rows on the screen that
        # started this.
        if wc.prev_co2_g_per_kwh is None:
            misch = co2_aus_mischung(wc, charge.co2_g_per_kwh, _pv_g)
            if misch is not None and misch != charge.co2_g_per_kwh:
                wc.prev_co2_g_per_kwh = charge.co2_g_per_kwh
                charge.co2_g_per_kwh = misch
                bk, eff = (specs or _default_specs)(charge.vehicle_id)
                charge.calculate_fields(bk, eff)
                tally['co2'] += 1

        # Taken over before v3.0.278, when the stale "no price" reason was
        # left standing beside a measured price.
        if _preis_bekannt(wc, charge):
            tally['price'] += 1

        if wc.prev_needs_review is None:
            # Filed before the typing rule existed: record what we found (the
            # undo needs it) and bring the entry along.
            wc.prev_needs_review = bool(charge.needs_review)
            wc.prev_charge_type = charge.charge_type
            charge.needs_review = False
            if _ist_pruefnotiz(charge.notes):
                charge.notes = _GEMESSEN_NOTIZ
            _ohne_wallbox_gruende(charge)
            typ = typ_aus_anteil(wc)
            if typ:
                charge.charge_type = typ
            tally['retyped'] += 1
    if any(tally.values()):
        db.session.commit()
        logger.info('Wallbox link: caught up %d adoption(s), %d re-typed, '
                    '%d CO2 mixes', tally['applied'], tally['retyped'],
                    tally['co2'])
    return tally


def unapply_measurement(wc, charge, battery_kwh=None, efficiency=None):
    """Put back what the entry said before the meter's numbers were adopted."""
    if wc.applied_at is None:
        return False
    _before = charge.loss_basis()
    charge.kwh_loaded = wc.prev_kwh_loaded
    charge.eur_per_kwh = wc.prev_eur_per_kwh
    charge.total_cost = wc.prev_total_cost
    # Undo is not undo if it puts back two of four things. The review flag and
    # the type were changed by the adoption, so they come back with it — and
    # the note goes back to asking, because that is what the entry said.
    if wc.prev_needs_review is not None:
        charge.needs_review = bool(wc.prev_needs_review)
        if charge.needs_review and charge.notes == _GEMESSEN_NOTIZ:
            from services.charge_kind import review_note_for
            charge.notes = review_note_for(charge)
    if wc.prev_charge_type is not None:
        charge.charge_type = wc.prev_charge_type
    if wc.prev_co2_g_per_kwh is not None:
        charge.co2_g_per_kwh = wc.prev_co2_g_per_kwh
    charge.drop_stale_loss(_before)
    charge.calculate_fields(battery_kwh, efficiency)
    wc.applied_at = None
    wc.undone_at = datetime.now()
    wc.prev_kwh_loaded = wc.prev_total_cost = wc.prev_eur_per_kwh = None
    wc.prev_needs_review = wc.prev_charge_type = None
    wc.prev_co2_g_per_kwh = None
    return True


# ══════════════════════════════════════════════════════════════════════════
# Waiting for the wallbox (v3.0.245)
# ══════════════════════════════════════════════════════════════════════════
#
# 12.12.2026: a small car charged at its own wallbox, the car-side detector filed
# the charge at 12:11 the moment the car reported "not charging" — as "please
# check", with kWh estimated from the SoC. The meter's reading was ready at
# 12:20 (the analyzer holds a session back for 20 minutes after it ends, so its
# id stops moving) and fetched at 12:43, because the link only asked every 30
# minutes. For half an hour a perfectly ordinary home charge asked its owner to
# check it, and the owner did — by saving the edit form, which cleared the flag
# and left the note asking.
#
# Now: a home charge of a car bound to the wallbox is filed as WAITING for the
# reading, the link is woken at once and asks every two minutes while anything
# waits. Only when no reading has come 30 minutes after the charge ended (90
# while the analyzer still reports a session settling) does it turn into
# "please check" — the measurement really is missing then.

WARTE_GRUND = 'wallbox_pending'
FEHLT_GRUND = 'wallbox_missing'
#: Minutes after a charge's end before a missing reading counts as missing.
WARTE_MIN = 30
#: ... and while the analyzer still holds a session back as settling.
WARTE_MAX_MIN = 90
#: The link asks this often while a charge waits for its reading.
NACHFASS_S = 120
#: Never two passes closer together than this, however often it is woken.
MIN_ABSTAND_S = 30
#: A charge this close to where earlier wallbox readings were filed stands at
#: the wallbox, even where that is not the place called "home".
WALLBOX_ORT_M = 300.0

_wecker = threading.Event()


def wecken():
    """Ask the link loop for a pass now (a home charge just ended)."""
    _wecker.set()


def _ohne_wallbox_gruende(charge):
    from services.charge_kind import WALLBOX_REASONS
    if charge.review_reason is None:
        return
    rest = [r for r in charge.review_reason.split(',')
            if r and r not in WALLBOX_REASONS]
    charge.review_reason = ','.join(rest) or 'ok'


def _preis_bekannt(wc, charge):
    """Drop ``price_unknown`` once the meter has brought a price.

    The reason says "no price could be found for this charge". A reading with
    a cost and the energy it was measured over IS a price (the effective one
    ``apply_measurement`` writes into the entry), so the reason is stale from
    then on — and an entry that is measured and priced kept asking for one.
    Returns True when something changed.
    """
    if wc.cost_eur is None or not wc.energy_kwh or charge.eur_per_kwh is None:
        return False
    teile = [r for r in (charge.review_reason or '').split(',') if r]
    if 'price_unknown' not in teile:
        return False
    rest = [r for r in teile if r != 'price_unknown']
    charge.review_reason = ','.join(rest) or 'ok'
    return True


def _am_wallbox_ort(charge):
    """Does this charge stand where the wallbox is?

    Home (the app's own 200 m), or within ``WALLBOX_ORT_M`` of a charge a
    wallbox reading was already filed against. The second matters where the
    box is not at "home": a household may share a box down the road, away
    from the address saved as home.
    """
    lat, lon = charge.location_lat, charge.location_lon
    if lat is None or lon is None:
        return False
    try:
        from services.trips_service import _classify_location, _haversine_m
        if _classify_location(lat, lon)[0] == 'home':
            return True
        from models.database import Charge
        d = 0.004
        q = Charge.query.filter(
            Charge.wallbox_charge_id.isnot(None),
            Charge.location_lat.between(lat - d, lat + d),
            Charge.location_lon.between(lon - 2 * d, lon + 2 * d))
        if charge.id is not None:
            q = q.filter(Charge.id != charge.id)
        for c in q.limit(20).all():
            if _haversine_m(lat, lon, c.location_lat, c.location_lon) <= WALLBOX_ORT_M:
                return True
    except Exception:
        logger.debug('wallbox place unknown', exc_info=True)
    return False


def koennte_an_der_wallbox_sein(charge):
    """Is a wallbox reading to be expected for this freshly filed charge?

    Only with the link switched on and set up, for a car bound to the wallbox,
    for an AC (or PV) charge standing at the wallbox's place. Everything else —
    a fast charger, a charge at work, a car nobody bound — gets no reading, and
    waiting for one would only delay the honest "please check".
    """
    from models.database import db, Vehicle
    try:
        if not configured():
            return False
    except Exception:
        return False
    if (charge.charge_type or 'AC').upper() not in ('AC', 'PV'):
        return False
    v = db.session.get(Vehicle, charge.vehicle_id) if charge.vehicle_id else None
    if v is None or not getattr(v, 'wallbox_link_enabled', False):
        return False
    if charge.location_lat is not None and charge.location_lon is not None:
        return _am_wallbox_ort(charge)
    # No place on the entry (no parking stop known yet): the car's own
    # readings inside the charge window say where it stood.
    from models.database import VehicleSync
    from services.charge_kind import charge_window as _cw
    cs, ce = _cw(charge)
    if cs is None:
        return False
    rows = (VehicleSync.query
            .filter(VehicleSync.vehicle_id == charge.vehicle_id,
                    VehicleSync.timestamp >= cs - timedelta(minutes=1),
                    VehicleSync.timestamp <= ce + timedelta(minutes=1),
                    VehicleSync.location_lat.isnot(None))
            .all())
    if not rows:
        return False

    class _Ort:
        id = charge.id

    def _hier(s):
        o = _Ort()
        o.location_lat, o.location_lon = s.location_lat, s.location_lon
        return _am_wallbox_ort(o)
    return all(_hier(s) for s in rows)


def als_wartend_markieren(charge):
    """File an auto charge as waiting for its wallbox reading. True if so.

    The flag stays set — the kWh are still an estimate and must stay out of
    the efficiency and price statistics until measured. What changes is what
    the entry SAYS: it waits, it does not ask anybody to check anything.
    """
    from services.charge_kind import WALLBOX_WAIT_NOTE, is_review_note
    if not charge.needs_review or charge.wallbox_charge_id is not None:
        return False
    if not is_review_note(charge.notes):
        return False
    if not koennte_an_der_wallbox_sein(charge):
        return False
    charge.notes = WALLBOX_WAIT_NOTE
    gruende = [r for r in (charge.review_reason or '').split(',')
               if r and r not in ('ok', FEHLT_GRUND)]
    if WARTE_GRUND not in gruende:
        gruende.append(WARTE_GRUND)
    charge.review_reason = ','.join(gruende)
    return True


def _wartende_query():
    from models.database import Charge
    return (Charge.query
            .filter(Charge.needs_review.is_(True),
                    Charge.wallbox_charge_id.is_(None),
                    Charge.review_reason.like('%' + WARTE_GRUND + '%')))


def gibt_wartende():
    try:
        return _wartende_query().first() is not None
    except Exception:
        return False


def _ladeende(charge):
    from services.charge_kind import charge_window as _cw
    _, ende = _cw(charge)
    kandidaten = [t for t in (ende, charge.created_at) if t is not None]
    return max(kandidaten) if kandidaten else None


def wartende_pruefen(pending_settle=None, now=None, push=None):
    """Turn charges whose reading never came into "please check". Returns n.

    ``pending_settle``: how many sessions the analyzer still holds back as
    settling on the last pass (None = unknown, e.g. it was unreachable). While
    it holds one back, a reading IS on its way and the charge keeps waiting —
    up to ``WARTE_MAX_MIN``.
    """
    from models.database import db
    from services.charge_kind import review_note_for, WALLBOX_WAIT_NOTE
    now = now or datetime.now()
    n = 0
    for c in _wartende_query().all():
        if WARTE_GRUND not in (c.review_reason or '').split(','):
            continue
        ende = _ladeende(c)
        if ende is None:
            continue
        alter = (now - ende).total_seconds() / 60.0
        grenze = WARTE_MAX_MIN if (pending_settle or 0) > 0 else WARTE_MIN
        if alter < grenze:
            continue
        if c.notes == WALLBOX_WAIT_NOTE:
            c.notes = review_note_for(c)
        c.review_reason = ','.join(
            [r for r in c.review_reason.split(',') if r and r != WARTE_GRUND]
            + [FEHLT_GRUND])
        n += 1
        logger.info('Wallbox link: no reading for charge %s %.0f min after it '
                    'ended — now "please check"', c.id, alter)
        if push is not None:
            try:
                push(c)
            except Exception:
                logger.debug('push failed', exc_info=True)
    if n:
        db.session.commit()
    return n


#: How much of the wall energy at least reaches the pack, and how much a car
#: at most uses per km — both on the generous side, so the refutation below
#: only speaks where nothing else is physically possible.
MIN_ANTEIL_IM_AKKU = 0.75
MAX_KWH_PRO_KM = 0.25
#: Further margin in SoC points for BMS recalibration and SoC rounding.
GEGENBEWEIS_RAND_PCT = 10
#: Energy a plugged-in car may draw from the box without it showing in the
#: SoC at all: preconditioning, battery heating in winter, standby.
MAX_NEBENVERBRAUCH_KWH = 5.0


def widerlegt(wc, vehicle, specs=None):
    """Why this car can NOT have taken this reading — or None.

    The other half of a shared wallbox (v3.0.245). Two cars of two
    households charge at one box, and each household's tracker sees only its
    own car. The tracker files a reading only on positive evidence that its
    own car drew it; this is the counter-question, asked with the car's own
    readings around the window: had it taken X kWh, its battery would have
    gained at least (X − 5 kWh preconditioning/standby) × 0.75 — minus the
    most the km it drove in between can have cost, minus 10 points. A battery
    that ended LOWER than that did not take the energy. On 06.12.2026 the
    small car went 64 % → 58 % over 6 km across a 14.99 kWh reading — it
    would have needed at least +12 %.

    🔴 Silent wherever it cannot judge: no reading on either side, no
    odometer, no capacity. And small readings are never refuted — standby
    top-ups of a few kWh hide inside the margin by design (see
    ``beleg_fuer_dieses_auto``, route C).
    """
    from models.database import VehicleSync
    if not wc.energy_kwh or not wc.start_ts or not wc.end_ts:
        return None
    bk, _ = (specs or _default_specs)(vehicle.id)
    if not bk:
        return None
    ws = datetime.fromtimestamp(int(wc.start_ts))
    we = datetime.fromtimestamp(int(wc.end_ts))
    vor = (VehicleSync.query
           .filter(VehicleSync.vehicle_id == vehicle.id,
                   VehicleSync.timestamp <= ws,
                   VehicleSync.soc_percent.isnot(None))
           .order_by(VehicleSync.timestamp.desc()).first())
    nach = (VehicleSync.query
            .filter(VehicleSync.vehicle_id == vehicle.id,
                    VehicleSync.timestamp >= we,
                    VehicleSync.soc_percent.isnot(None))
            .order_by(VehicleSync.timestamp.asc()).first())
    if vor is None or nach is None:
        return None
    if (ws - vor.timestamp) > timedelta(days=WEG_D_MAX_TAGE) \
            or (nach.timestamp - we) > timedelta(days=WEG_D_MAX_TAGE):
        return None
    if vor.odometer_km is None or nach.odometer_km is None:
        return None
    km = max(0.0, float(nach.odometer_km) - float(vor.odometer_km))
    noetig = ((float(wc.energy_kwh) - MAX_NEBENVERBRAUCH_KWH)
              * MIN_ANTEIL_IM_AKKU / float(bk) * 100.0
              - km * MAX_KWH_PRO_KM / float(bk) * 100.0
              - GEGENBEWEIS_RAND_PCT)
    gesehen = float(nach.soc_percent) - float(vor.soc_percent)
    if noetig <= 0 or gesehen >= noetig:
        return None
    return ('%s did not take it: its battery went %s -> %s %% over %d km, '
            'taking %.2f kWh needs at least +%.0f %%'
            % (vehicle.name, vor.soc_percent, nach.soc_percent, int(km),
               float(wc.energy_kwh), noetig))


#: v3.0.245 one-off repairs, each under its own flag.
_HEIL_NOTIZ_FLAG = 'heal_review_notes_v3_0_245'
_HEIL_ZEIT_FLAG = 'heal_wallbox_times_v3_0_245'
#: Meter times for measured auto charges filed from this day on (the day the
#: rule changed) — older entries keep what they say.
_HEIL_ZEIT_AB = datetime(2026, 12, 12)


def heile_notizen_und_zeiten():
    """Make flag and note agree; give today's measured charges meter times.

    * An auto charge somebody confirmed (flag cleared) still saying "please
      check" now says "confirmed" — only the app's own notes, never a text a
      person typed.
    * A charge the meter was adopted into from 12.12.2026 on takes the meter's
      start and end, as one filed from now on does.
    Each runs once per database. Returns ``(notes, times)``.
    """
    from models.database import db, AppConfig, Charge, WallboxCharge
    from services.charge_kind import CONFIRMED_NOTE, is_review_note, SOC_RISE_NOTE
    n_notiz = n_zeit = 0
    if not AppConfig.get(_HEIL_NOTIZ_FLAG, ''):
        for c in Charge.query.filter(Charge.needs_review.isnot(True)).all():
            if is_review_note(c.notes):
                c.notes = CONFIRMED_NOTE
                _ohne_wallbox_gruende(c)
                n_notiz += 1
        AppConfig.set(_HEIL_NOTIZ_FLAG, '1')
    if not AppConfig.get(_HEIL_ZEIT_FLAG, ''):
        for wc in (WallboxCharge.query
                   .filter(WallboxCharge.match_state == 'matched',
                           WallboxCharge.charge_id.isnot(None),
                           WallboxCharge.applied_at >= _HEIL_ZEIT_AB,
                           WallboxCharge.undone_at.is_(None)).all()):
            c = db.session.get(Charge, wc.charge_id)
            if c is None or c.notes != _GEMESSEN_NOTIZ:
                continue
            if 'soc_jump' in (c.review_reason or '') or not wc.start_ts or not wc.end_ts:
                continue
            ws = datetime.fromtimestamp(int(wc.start_ts))
            we = datetime.fromtimestamp(int(wc.end_ts))
            neu = (ws.date(), ws.hour, ws.minute, we.hour, we.minute)
            alt = (c.date, c.charge_hour, c.charge_start_min,
                   c.charge_end_hour, c.charge_end_min)
            if neu != alt:
                (c.date, c.charge_hour, c.charge_start_min,
                 c.charge_end_hour, c.charge_end_min) = neu
                n_zeit += 1
        AppConfig.set(_HEIL_ZEIT_FLAG, '1')
    db.session.commit()
    if n_notiz or n_zeit:
        logger.info('Wallbox link: %d note(s) made to agree with the flag, '
                    '%d charge(s) given the meter times', n_notiz, n_zeit)
    return n_notiz, n_zeit


def _default_specs(vehicle_id):
    """(battery kWh, charge efficiency) — the fallback when nobody passes one.

    The app has its own self-calibrating versions of both; they live next to
    the routes and pulling them in from here would make this module import the
    application it is a part of. So the caller hands them over, and this is
    what is used when it does not: the car's own capacity, and the fleet
    average loss the app falls back to before it has learned anything.
    """
    from config import Config
    from models.database import db, Vehicle
    v = db.session.get(Vehicle, vehicle_id) if vehicle_id else None
    bk = float(getattr(v, 'battery_kwh', None) or 0) or float(
        getattr(Config, 'BATTERY_CAPACITY_KWH', 0) or 0) or None
    return bk, 0.88


# ══════════════════════════════════════════════════════════════════════════
# A reading nobody claims can become the charge itself
# ══════════════════════════════════════════════════════════════════════════

#: 🔑 The meter is the one witness the brand's cloud cannot mislead. Until
#: now it could only ever DECORATE an entry the car-side detector had
#: already found — so every weakness of that detector cost a whole charge,
#: while the measurement sat next to it holding exactly what was missing.
#: Three times in four days, each time a different weakness:
#:
#:   28.09.  the drive home was not subtracted from the starting SoC
#:   29.09.  a stale charging flag aborted the fallback detector
#:   30.09.  the only sync before the charging flag was already an HOUR
#:           INSIDE the charge — no sync at all between 07:02 and 16:40 —
#:           so the "SoC before the charge" was in truth a SoC during it:
#:           85 -> 87, a 2 % gain, under the 3 % threshold, whole charge
#:           dropped, while the meter had 4.956 kWh to the watt-hour.
#:
#: Patching the fourth weakness the same way would be a treadmill. So the
#: meter may file the charge itself where the car can be SHOWN to have been
#: charging — and stays silent where it cannot.
#:
#: 🔴 Silent is the important half. Two of this wallbox's readings belong to
#: a visitor's car (26.07. 13.2 kWh, 31.07. 31.9 kWh) and look exactly like
#: a big home charge. Neither route below fires for them.

#: The note a charge carries that the meter filed on its own. It says where
#: the number came from; the kilowatt-hours are measured, so nothing here
#: asks to be checked.
_AUS_MESSUNG_NOTIZ = ('Aus der Wallbox-Messung angelegt \u00b7 '
                      'Ladestand nicht erfasst')


def _steht_zuhause(sync):
    """Was the car at its own place when this sync was taken?

    Uses the app's own answer to that question — the same 200 m around the
    saved home that the trip list and the car-side detector use. A second
    radius of my own would be a second truth.
    """
    if sync is None or sync.location_lat is None or sync.location_lon is None:
        return False
    from services.trips_service import _classify_location
    return _classify_location(sync.location_lat, sync.location_lon)[0] == 'home'


def _letzter_sync(vehicle_id, bis):
    from models.database import VehicleSync
    return (VehicleSync.query
            .filter(VehicleSync.vehicle_id == vehicle_id,
                    VehicleSync.timestamp <= bis)
            .order_by(VehicleSync.timestamp.desc()).first())


def _erster_sync(vehicle_id, ab):
    from models.database import VehicleSync
    return (VehicleSync.query
            .filter(VehicleSync.vehicle_id == vehicle_id,
                    VehicleSync.timestamp > ab)
            .order_by(VehicleSync.timestamp.asc()).first())


def mitbewerber_an_dieser_box(vehicle, wc, tol_min):
    """Cars of this household that could just as well have been at this box.

    Route C rests on a sentence about the BOX — *nothing else ever charges
    here*. A second car in the same installation makes that sentence false,
    and the owner must not have to remember to withdraw the tick on the FIRST
    car when they add the second. So the question is put to the data on every
    pass instead of to a checkbox that was ticked while the household had one
    car. A guard that depends on somebody updating a different record is a
    hope, not a property.

    A car is ruled out only by something that actually rules it out:

    * it names a **different** wallbox — its owner has said it charges
      elsewhere;
    * or a sync taken inside the window places it away from home.

    Everything else counts as a rival, **including a car that was never
    asked**. That is the safe direction: a rival makes route C go quiet, the
    reading stays open with its reason, and the owner can file it by hand.
    Treating silence as absence would book one car's kilowatt-hours onto the
    other, and nobody would ever notice.

    🔑 Deliberately NOT a criterion: ``wallbox_link_enabled``. That switch
    says whether we fetch readings for a car, not where it charges. The
    dangerous case is exactly the second car that is in the fleet while its
    link is still off.
    """
    from models.database import Vehicle, VehicleSync
    ws = datetime.fromtimestamp(int(wc.start_ts))
    we = datetime.fromtimestamp(int(wc.end_ts))
    eigene_box = str(getattr(vehicle, 'wallbox_device_key', '') or '').strip()
    rivalen = []
    for v in Vehicle.query.filter(Vehicle.id != vehicle.id).all():
        fremde_box = str(getattr(v, 'wallbox_device_key', '') or '').strip()
        if fremde_box and eigene_box and fremde_box != eigene_box:
            continue
        woanders = (VehicleSync.query
                    .filter(VehicleSync.vehicle_id == v.id,
                            VehicleSync.timestamp >= ws,
                            VehicleSync.timestamp <= we,
                            VehicleSync.location_lat.isnot(None))
                    .order_by(VehicleSync.timestamp.asc()).all())
        if woanders and not any(_steht_zuhause(s) for s in woanders):
            continue
        rivalen.append(v)
    return rivalen


def beleg_fuer_dieses_auto(wc, vehicle, tol_min):
    """Proof that THIS car was the one drawing — or ``None``.

    Three independent routes, any one is enough, none is a guess:

    A  the car itself reported ``is_charging`` inside the window;
    B  the car stood at home across the whole window — same odometer on
       both sides — and its battery was fuller afterwards. A battery that
       gains while the car does not move was charging; there is no other
       way for it to gain.
    C  the owner has declared that nothing else ever charges on this box,
       and nothing inside the window contradicts it.

    Measured over all 45 readings of one wallbox, the two that provably
    belong to a visitor are refused by A and B: through the first the house
    car sat at 100 % and never moved, and over the second it LOST charge.

    🔴 A and B need the car to be ASKED at the right moment. Where the cloud
    is polled every few hours and a charge lasts half an hour, that moment
    almost never falls inside the window: on one install not a single sync
    landed in either of two real charges, and both were refused although the
    meter had them to the watt-hour. Route C exists for exactly that, and it
    is not a weaker B — it is a different question, put to the only party
    that can answer it.
    """
    from models.database import VehicleSync
    ws = datetime.fromtimestamp(int(wc.start_ts))
    we = datetime.fromtimestamp(int(wc.end_ts))
    tol = timedelta(minutes=int(tol_min or 90))
    im_fenster = (VehicleSync.query
                  .filter(VehicleSync.vehicle_id == vehicle.id,
                          VehicleSync.timestamp >= ws,
                          VehicleSync.timestamp <= we)
                  .order_by(VehicleSync.timestamp.asc()).all())
    if any(s.is_charging for s in im_fenster):
        return 'the car reported charging inside this window'

    # v3.0.231: the reading before the window counts while its state was
    # CONFIRMED within the tolerance — a car read every hour writes no row
    # while nothing changes, so the last row is often days old although the
    # car was asked ten minutes before the charge began.
    vor = _letzter_sync(vehicle.id, ws)
    if vor is not None and vor.seen_until < ws - tol:
        vor = None
    nach = (VehicleSync.query
            .filter(VehicleSync.vehicle_id == vehicle.id,
                    VehicleSync.timestamp >= we,
                    VehicleSync.timestamp <= we + tol)
            .order_by(VehicleSync.timestamp.asc()).first())
    def _weg_b():
        if not _steht_zuhause(vor) or not _steht_zuhause(nach):
            return None
        if (vor.odometer_km is not None and nach.odometer_km is not None
                and nach.odometer_km != vor.odometer_km):
            return None
        if (vor.soc_percent is None or nach.soc_percent is None
                or nach.soc_percent <= vor.soc_percent):
            return None
        return ('the car stood at home and its battery gained %s -> %s %%'
                % (vor.soc_percent, nach.soc_percent))

    b = _weg_b()
    if b:
        return b

    d = _weg_d(wc, vehicle, ws, we)
    if d:
        return d

    # ── C ─────────────────────────────────────────────────────────────────
    # The owner states that nothing else is ever plugged into this box. The
    # meter cannot know that and the car cannot prove it; only the person who
    # lives there can say it, and they say it per car, off by default.
    #
    # 🔴 C does not lower B's bar, it asks a different question — and it then
    # looks for a REFUTATION rather than a proof. The one thing that genuinely
    # rules this car out is a sync taken INSIDE the window that places it
    # somewhere else: a car that is not at the box cannot be drawing from it.
    #
    # 🔑 Deliberately NOT treated as a refutation: a state of charge that did
    # not rise. Both real cases that reached this point ended the window at the
    # value they started it at. In one the car had stood plugged in and full
    # for 36 hours and the box replaced ~2 kWh of standby draw — 100 % before,
    # 100 % after. In the other it drove 19 km home and then took 3.73 kWh, and
    # the two cancelled to the percentage point. Standby draw, preconditioning
    # and charging losses cannot be recovered from two state-of-charge
    # readings; a rule that pretends otherwise discards real charges and keeps
    # the appearance of rigour.
    if getattr(vehicle, 'wallbox_exclusive', False):
        woanders = [s for s in im_fenster
                    if s.location_lat is not None and not _steht_zuhause(s)]
        if woanders:
            return None
        # 🔴 v3.0.150: and the declaration has to still be true. It speaks
        # about the box, so a second car of the same household that could
        # have been standing there takes it apart — whatever the tick on
        # this car still says. See ``mitbewerber_an_dieser_box``.
        if mitbewerber_an_dieser_box(vehicle, wc, tol_min):
            return None
        return ('this wallbox serves only this car, as set by its owner'
                + ('; and the car was at home inside the window'
                   if im_fenster else ''))
    return None


#: Route D looks this far back for the reading before the window.
WEG_D_MAX_TAGE = 7


def _weg_d(wc, vehicle, ws, we):
    """Route D (v3.0.231): the car's SoC jumped across exactly this reading.

    The last reading before the window and the first after it show the same
    odometer, the car at home on both, and a fuller battery afterwards — and
    this reading is the ONLY one of the box in between. A battery that gains
    while the car does not move was charging; at home, on this box. Unlike
    route B the reading before may be days old: the odometer proves the car
    stood all the time, and "only one reading in between" proves which of
    the box's charges it was. Twingo, 09.12.2026: last row 07.12. 14:38 at
    53 %, next row 09.12. 10:08 at 67 %, same odometer, one reading
    09:34–10:03 in between — refused as "nothing shows which car", because
    route B wanted a row at most 90 min before the start.
    """
    from models.database import WallboxCharge
    vor = _letzter_sync(vehicle.id, ws)
    nach = _erster_sync(vehicle.id, we)
    if vor is None or nach is None:
        return None
    if (ws - vor.timestamp) > timedelta(days=WEG_D_MAX_TAGE):
        return None
    if vor.odometer_km is None or nach.odometer_km is None \
            or vor.odometer_km != nach.odometer_km:
        return None
    if vor.soc_percent is None or nach.soc_percent is None \
            or nach.soc_percent <= vor.soc_percent:
        return None
    if not _steht_zuhause(vor) or not _steht_zuhause(nach):
        return None
    lo = int(vor.seen_until.timestamp())
    hi = int(nach.timestamp.timestamp())
    andere = (_ueberlappend(wc.device_key, lo, hi)
              .filter(WallboxCharge.id != wc.id).count())
    if andere:
        return None
    return ('the car stood at home (same odometer) and its battery gained '
            '%s -> %s %% across this reading, the only one of the box in '
            'between' % (vor.soc_percent, nach.soc_percent))


def _schon_gebucht(wc, vehicle, tol_min):
    """The charge entry this window already belongs to, if there is one.

    Deliberately WITHOUT the gates `_candidates` applies: there the question is
    which entry a reading may be attached to, so an entry already carrying a
    different reading is no candidate. Here the question is whether a charge
    exists at all — and that one counts most of all.
    """
    from models.database import Charge
    ws = datetime.fromtimestamp(int(wc.start_ts))
    we = datetime.fromtimestamp(int(wc.end_ts))
    tol = timedelta(minutes=int(tol_min or 90))
    lo = (ws - timedelta(days=1)).date()
    hi = (we + timedelta(days=1)).date()
    for c in (Charge.query
              .filter(Charge.vehicle_id == vehicle.id)
              .filter(Charge.date >= lo, Charge.date <= hi).all()):
        cs, ce = charge_window(c)
        if cs is None:
            continue
        if _overlaps(cs, ce, ws, we, tol):
            return c
    return None


def _ladung_aus_messung_bauen(wc, v, energie, beleg, danach=None):
    """Build the charge entry for this reading. ONE place, two callers.

    Lifted out of ``aus_der_messung_anlegen`` unchanged in v3.0.150, so that
    the by-hand route below files an entry that is identical in every field
    to an automatically filed one. A second copy of this would drift, and the
    two would stop being comparable in the statistics without anyone noticing.
    """
    from models.database import db, Charge, AppConfig
    ws = datetime.fromtimestamp(int(wc.start_ts))
    we = datetime.fromtimestamp(int(wc.end_ts))
    # The state of charge it ENDED at — but only when the car demonstrably
    # did not move in between, otherwise that reading is from after a drive.
    bezug = _letzter_sync(v.id, we)
    soc_to = None
    if (danach is not None and danach.soc_percent is not None
            and _steht_zuhause(danach)
            and bezug is not None and bezug.odometer_km is not None
            and danach.odometer_km == bezug.odometer_km):
        soc_to = danach.soc_percent

    heim = AppConfig.get('home_label', 'Home') or 'Home'
    _lat = AppConfig.get('home_lat', '')
    _lon = AppConfig.get('home_lon', '')
    c = Charge(
        vehicle_id=v.id,
        date=ws.date(),
        charge_hour=ws.hour,
        charge_start_min=ws.minute,
        charge_end_hour=we.hour,
        charge_end_min=we.minute,
        odometer=(bezug.odometer_km if bezug is not None else None),
        kwh_loaded=round(energie, 3),
        charge_type='AC',
        # 🔴 Left empty on purpose. The whole reason this entry exists is
        # that nobody measured the state of charge before the charge — the
        # app supports an opaque charge, and an invented pair of bounds
        # would poison the SoC statistics and the efficiency base for good.
        soc_from=None,
        soc_to=soc_to,
        location_lat=(float(_lat) if _lat not in (None, '') else None),
        location_lon=(float(_lon) if _lon not in (None, '') else None),
        location_name=heim,
        operator=heim,
        notes=_AUS_MESSUNG_NOTIZ,
        needs_review=True,
    )
    db.session.add(c)
    db.session.flush()            # the id is needed to tie the reading to it
    logger.info(
        "Wallbox link: filed charge %s from reading %s (%.3f kWh, %s - %s) — %s"
        % (c.id, wc.id, energie, ws.strftime('%Y-%m-%d %H:%M'),
           we.strftime('%H:%M'), beleg)
    )
    return c


def auf_wunsch_anlegen(wc, vehicle, cfg):
    """File this reading as a new charge for the car the OWNER names.

    Returns ``(charge, reason)`` exactly like the automatic route.

    Why this exists. With two electric cars on one box and a cloud that is
    polled every few hours, a charge can be measured to the watt-hour while
    neither car was ever asked during its window. The automatic route then
    files nothing — correctly, because it must not guess between two cars.
    But the energy was real and it belongs in somebody's running costs, and
    the one party who knows whose is the person who plugged the cable in.
    Before v3.0.150 they could only attach a reading to a charge that already
    existed, which is no help in precisely the case where none does.

    🔑 The owner's word replaces the PROOF, not the plausibility checks. A
    window that already holds an entry for this car is still refused — that
    guard exists because a shifting analyzer window once produced a second
    charge for a day that already had one, and no decision of the owner's
    makes a duplicate right.

    🔑 Deliberately dropped here, unlike the automatic route: the minimum
    energy and the "the car side may still file it" gate. Both answer the
    question *should this be filed WITHOUT being asked?* — and the answer to
    that is no longer wanted once somebody has been asked and has answered.
    """
    if vehicle is None:
        return None, 'no car named'
    energie = float(wc.energy_kwh or 0.0)
    if energie <= 0:
        return None, 'nothing measured'
    ueberlappt = _schon_gebucht(wc, vehicle, (cfg or {}).get('tolerance_min'))
    if ueberlappt is not None:
        return None, ('a charge is already filed for this window (entry %s)'
                      % ueberlappt.id)
    we = datetime.fromtimestamp(int(wc.end_ts))
    beleg = 'filed for %s by its owner' % vehicle.name
    c = _ladung_aus_messung_bauen(wc, vehicle, energie, beleg,
                                  _erster_sync(vehicle.id, we))
    return c, beleg


def aus_der_messung_anlegen(wc, vehicles, cfg, specs=None):
    """Make this reading its own charge entry. Returns ``(charge, reason)``.

    ``charge`` is ``None`` when nothing was filed; ``reason`` then says why,
    in words worth putting in front of the owner.
    """
    # Imported here on purpose: the threshold belongs to the car-side
    # detector and must stay ONE number. A copy in this file would drift.
    from app import _AUTO_CHARGE_MIN_SOC_GAIN

    if not vehicles:
        return None, 'no car is linked to this wallbox'
    energie = float(wc.energy_kwh or 0.0)
    if energie <= 0:
        return None, 'nothing measured'

    # 🔴 v3.0.150: which of the linked cars can be SHOWN to have taken this
    # energy? Until now this path refused outright as soon as a second car
    # was linked to the box — and that is the wrong question. With one car
    # "is exactly one car linked?" and "which car was it?" happen to have the
    # same answer; with two they do not, and the household that adds a second
    # electric car lost the whole path overnight, with one line of reason per
    # reading as the only notice. The question asked here is the same one for
    # one car and for five: put it to each of them, and file only if exactly
    # one answers. Two answers is an ambiguity, and guessing between two cars
    # is the one thing this file has refused to do since ``match_one``.
    # v3.0.245: a car whose own readings show it cannot have taken this
    # energy is out — the counter-question to the proof below. On a box two
    # households share, the reading then belongs to the other household's
    # car, and the note says why it was not filed here.
    widerlegungen = []
    offen = []
    for _v in vehicles:
        _w = widerlegt(wc, _v, specs)
        if _w:
            widerlegungen.append(_w)
        else:
            offen.append(_v)
    belege = []
    for _v in offen:
        _b = beleg_fuer_dieses_auto(wc, _v, cfg.get('tolerance_min'))
        if _b:
            belege.append((_v, _b))
    if not belege:
        if widerlegungen and not offen:
            return None, 'not a car of this household: ' + '; '.join(widerlegungen)
        return None, 'nothing shows which car was the one charging'
    if len(belege) > 1:
        return None, ('more than one car could have taken this energy (%s)'
                      % ', '.join(str(_v.name) for _v, _ in belege))
    v, beleg = belege[0]
    bk, eff = (specs or _default_specs)(v.id)
    if not bk:
        return None, 'no battery size known for %s' % v.name

    # As large as the smallest thing this app calls a charge. The car-side
    # detector draws that line at a SoC gain of _AUTO_CHARGE_MIN_SOC_GAIN;
    # at the wall the same gain is that share of the battery plus the charge
    # losses. Same bar, measured instead of inferred — on one wallbox it
    # lands at 1.89 kWh and separates eight short plug-ins (0.33 … 1.74 kWh,
    # nobody ever called them charges) from every reading ever matched to
    # one (4.16 kWh and up).
    mindest = _AUTO_CHARGE_MIN_SOC_GAIN / 100.0 * float(bk) / float(eff or 1.0)
    if energie < mindest:
        return None, ('%.3f kWh is under what counts as a charge here (%.2f kWh)'
                      % (energie, mindest))

    we = datetime.fromtimestamp(int(wc.end_ts))
    # 🔴 The car side has to have had its turn first. Its trigger is the sync
    # that reports is_charging=0 after a charge — before that arrives it may
    # still file the entry itself, and the day would end up with two.
    danach = _erster_sync(v.id, we)
    if danach is None:
        return None, 'no sync after this window yet — the car side may still file it'

    # 🔴 Is this window already filed? `match_one` said no, but it asks a
    #    narrower question: it skips a charge that is tied to ANOTHER reading,
    #    because a reading and an entry are one to one. For creating, that is
    #    the wrong question — the question here is whether a charge exists at
    #    all, and one that already carries a different reading is exactly the
    #    case that matters.
    #    Found the hard way on a live system: a full re-fetch answered about
    #    two charges again with a window shifted by minutes, so neither the
    #    reading nor the entry matched, and this function filed a SECOND
    #    charge for a day that already had one. Both had to be deleted by
    #    hand. The analyzer's idea of a window moves while its samples settle;
    #    an entry's does not.
    ueberlappt = _schon_gebucht(wc, v, cfg.get('tolerance_min'))
    if ueberlappt is not None:
        return None, ('a charge is already filed for this window (entry %s)'
                      % ueberlappt.id)

    return _ladung_aus_messung_bauen(wc, v, energie, beleg, danach), beleg


#: Match note of a reading that arrived after its entry was confirmed by hand.
BESTAETIGT_NOTIZ = ('arrived after the entry was confirmed by hand — linked, '
                    'figures not taken over')


def von_hand_bestaetigt(charge):
    """Did a person confirm this auto-detected entry in the edit form?

    Saving the form turns the app's "please check" note into the confirmed
    one and clears the flag (app.py, edit route). Whatever the entry holds
    after that is the person's word — a late reading must not overwrite it
    unasked."""
    from services.charge_kind import CONFIRMED_NOTE
    return (not charge.needs_review
            and (charge.notes or '').strip() == CONFIRMED_NOTE)


def match_all(cfg=None, device_key='', specs=None, pv_co2=None):
    """Re-decide every reading that is not settled yet. Returns a tally.

    Readings already matched are left alone; *ambiguous* and *unmatched* ones
    are retried on every pass, because the missing half often arrives later —
    the car syncs, the entry appears, and the same reading then matches
    cleanly. That is why nothing is ever thrown away for being unmatched.
    """
    from models.database import db, WallboxCharge
    cfg = cfg or settings()
    vehicles = linked_vehicles(device_key)
    tally = {'matched': 0, 'ambiguous': 0, 'unmatched': 0, 'applied': 0,
             'conflict': 0, 'created': 0, FULLER: 0}
    open_rows = (WallboxCharge.query
                 .filter(WallboxCharge.match_state != 'matched')
                 .order_by(WallboxCharge.start_ts.asc())
                 .all())
    for wc in open_rows:
        # 🔴 v3.0.278: a fuller telling of a charge that is filed already is
        # not a candidate for another charge and not a reading to file anew —
        # it is a proposal on the charge it completes.
        alt = vollere_fassung_zu(wc)
        if alt is not None:
            als_vollere_fassung_ablegen(wc, alt)
            tally[FULLER] = tally.get(FULLER, 0) + 1
            continue
        state, charge, note = match_one(wc, vehicles, cfg['tolerance_min'])
        # Nobody claimed it. Before it is written off as open, the meter gets
        # to file the charge itself — see aus_der_messung_anlegen. Bound to
        # the same switch that governs taking numbers over: on "annotate
        # only" the link may not create entries either.
        if state == 'unmatched' and _apply_wanted(cfg['apply_mode'], None):
            neu, grund = aus_der_messung_anlegen(wc, vehicles, cfg, specs)
            if neu is not None:
                state, charge, note = 'matched', neu, ''
                tally['created'] += 1
            elif grund:
                # 🔴 Why it was NOT filed belongs in front of the owner. An
                # open reading with no reason beside it is the thing nobody
                # can act on.
                note = '%s; not filed: %s' % (note, grund)
        wc.match_state = state
        wc.match_note = note[:200] if note else None
        wc.matched_at = datetime.now()
        if state == 'matched' and charge is not None:
            bk, eff = (specs or _default_specs)(charge.vehicle_id)
            einwand = contradicts_the_battery(wc, charge, bk)
            if einwand:
                # 🔴 Found the right entry and still writes nothing. The
                # reading claims less energy than the battery gained, so it
                # cannot be the whole charge — and half a charge taken over
                # silently is worse than none, because afterwards the entry
                # looks measured. It stays open, names the entry it belongs
                # to and says why, and every later pass tries again: the log
                # usually answers completely once its samples have settled.
                state = 'conflict'
                wc.match_state = state
                wc.match_note = einwand[:200]
                wc.charge_id = charge.id
                wc.vehicle_id = charge.vehicle_id
                tally[state] = tally.get(state, 0) + 1
                continue
            wc.charge_id = charge.id
            wc.vehicle_id = charge.vehicle_id
            cs, _ = charge_window(charge)
            wc.match_delta_s = int(abs((cs - datetime.fromtimestamp(wc.start_ts))
                                       .total_seconds()))
            charge.wallbox_charge_id = wc.id
            if wc.applied_at is None and von_hand_bestaetigt(charge):
                # 🔴 16.12.2026: the reading came after a person had already
                # confirmed (and possibly corrected) the entry. Linked — the
                # curve and the measured figures are there to see — but the
                # entry keeps what the person saved. Recorded like an undo,
                # so the catch-up below does not take it over either; one
                # POST to /api/wallbox/charge/<id>/apply does.
                wc.undone_at = datetime.now()
                wc.match_note = BESTAETIGT_NOTIZ
                tally['held'] = tally.get('held', 0) + 1
            elif _apply_wanted(cfg['apply_mode'], charge):
                apply_measurement(wc, charge, bk, eff, pv_co2)
                tally['applied'] += 1
        else:
            wc.charge_id = None
            wc.vehicle_id = None
        tally[state] = tally.get(state, 0) + 1
    db.session.commit()
    return tally


# ══════════════════════════════════════════════════════════════════════════
# One full pass
# ══════════════════════════════════════════════════════════════════════════

def sync(app, days=None, full=False, specs=None, pv_co2=None):
    """Fetch, store, match. Returns a result dict; never raises at the caller."""
    from models.database import AppConfig
    import json as _json
    with app.app_context():
        cfg = settings()
        res = {'ok': False, 'ts': int(time.time()), 'new': 0, 'updated': 0,
               'matched': 0, 'ambiguous': 0, 'unmatched': 0, 'applied': 0,
               'conflict': 0, 'retyped': 0, 'co2': 0,
               'error': None}
        if not configured(cfg):
            res['error'] = 'not configured'
            # A charge filed as waiting while the link was on must not wait
            # for ever once it is switched off.
            _frist(res, None)
            return res
        try:
            info = probe(cfg)
            dev = str((info.get('wallbox') or {}).get('device_key') or '')
            if days is None:
                last = AppConfig.get(K_LAST_TS, '')
                try:
                    last_ts = int(float(last)) if last else 0
                except (TypeError, ValueError):
                    last_ts = 0
                # A first run, or one after a long outage, walks the configured
                # backfill window; a routine one asks only for what is new.
                if full or not last_ts or (time.time() - last_ts) > cfg['backfill_days'] * 86400:
                    payload = fetch_charges(cfg, days=cfg['backfill_days'])
                else:
                    seit = since_for(last_ts, info)
                    offen = nachfrage_seit()
                    if offen is not None and offen < seit:
                        seit = offen
                    payload = fetch_charges(cfg, since_ts=seit)
            else:
                payload = fetch_charges(cfg, days=int(days))
            neu, upd = store_charges(payload)
            res['twins'] = merge_twins(specs=specs, pv_co2=pv_co2)
            tally = match_all(cfg, dev, specs=specs, pv_co2=pv_co2)
            nach = hole_versaeumtes_nach(cfg['apply_mode'], specs=specs,
                                         pv_co2=pv_co2)
            tally['applied'] = tally.get('applied', 0) + nach['applied']
            tally['retyped'] = nach['retyped']
            tally['co2'] = nach['co2']
            res.update({'ok': True, 'new': neu, 'updated': upd,
                        'pending_settle': int(payload.get('pending_settle') or 0),
                        'wallbox': (payload.get('wallbox') or {}).get('name') or dev})
            res.update({k: tally.get(k, 0)
                        for k in ('matched', 'ambiguous', 'unmatched',
                                  'conflict', 'applied', 'retyped', 'co2',
                                  'created', 'held', FULLER)})
            # 🔴 A charge this link filed itself has no grid intensity yet.
            # The car-side detector fetches one for its own window; the
            # self-healing backfill otherwise only runs at boot — so a
            # meter-filed charge would sit without CO2 until the next
            # restart, which is exactly the kind of half-filled row that
            # looks complete. Rate limited and a no-op when nothing is
            # missing, same call the sync paths already make.
            if tally.get('created'):
                try:
                    from services.co2_backfill import start_backfill
                    start_backfill(app)
                except Exception as e:      # noqa: BLE001
                    logger.warning('CO2 backfill could not be kicked: %s', e)
            AppConfig.set(K_LAST_TS, res['ts'])
        except LinkError as e:
            res['error'] = str(e)
            logger.warning('Wallbox link: %s', e)
        except Exception as e:            # noqa: BLE001 — a background pass must not die
            res['error'] = '%s: %s' % (type(e).__name__, e)
            logger.exception('Wallbox link sync failed')
        _frist(res, res.get('pending_settle') if res.get('ok') else None)
        try:
            AppConfig.set(K_LAST_RESULT, _json.dumps(res))
        except Exception:
            logger.debug('could not store the link result', exc_info=True)
        return res


def _frist(res, pending_settle):
    """v3.0.245: waiting charges past their deadline become "please check"."""
    try:
        push = None
        try:
            from app import _push_charge_notice
            push = lambda c: _push_charge_notice(c, 'charge detected')  # noqa: E731
        except Exception:
            push = None
        res['waiting_expired'] = wartende_pruefen(pending_settle, push=push)
        res['waiting'] = _wartende_query().count()
    except Exception:
        logger.debug('wallbox deadline check failed', exc_info=True)


def last_result():
    """The last pass, for the settings page. Never raises."""
    from models.database import AppConfig
    import json as _json
    try:
        raw = AppConfig.get(K_LAST_RESULT, '')
        return _json.loads(raw) if raw else None
    except Exception:
        return None


def is_running():
    return _sync_running


def start_sync(app, days=None, full=False, specs=None, pv_co2=None):
    """Run a pass in the background. False if one is already going."""
    global _sync_running, _sync_thread
    with _sync_lock:
        if _sync_running:
            return False
        _sync_running = True

    def _run():
        global _sync_running
        try:
            sync(app, days=days, full=full, specs=specs, pv_co2=pv_co2)
        finally:
            _sync_running = False

    _sync_thread = threading.Thread(target=_run, daemon=True,
                                    name='wallbox-link-sync')
    _sync_thread.start()
    return True


def start_loop(app, interval_s=1800, specs=None, pv_co2=None):
    """A quiet poll while the app runs — and a quick one while a charge waits.

    Half-hourly when nothing waits: the analyzer withholds a charge until it
    has been over for about twenty minutes, so polling faster only asks the
    same question more often. 🔴 v3.0.245: that rhythm alone made a home
    charge ask its owner to be checked for up to 50 minutes (12.12.2026: ready
    at 12:20, fetched at 12:43). Now the car-side detector wakes the loop the
    moment it files a home charge (``wecken``), and while any charge waits for
    its reading the loop asks every ``NACHFASS_S`` seconds.
    """
    def _loop():
        # Let the app finish booting — the first pass runs a full backfill and
        # there is no reason for it to compete with startup.
        time.sleep(90)
        try:
            with app.app_context():
                heile_notizen_und_zeiten()
        except Exception:
            logger.debug('wallbox heal failed', exc_info=True)
        letzter = 0.0
        while True:
            try:
                with app.app_context():
                    on = configured()
                    if not on:
                        wartende_pruefen(None)
                if on:
                    letzter = time.time()
                    sync(app, specs=specs, pv_co2=pv_co2)
            except Exception:
                logger.debug('wallbox link loop', exc_info=True)
            try:
                with app.app_context():
                    warten = gibt_wartende()
            except Exception:
                warten = False
            pause = NACHFASS_S if warten else max(300, int(interval_s))
            _wecker.wait(pause)
            _wecker.clear()
            rest = MIN_ABSTAND_S - (time.time() - letzter)
            if rest > 0:
                time.sleep(rest)

    threading.Thread(target=_loop, daemon=True, name='wallbox-link-loop').start()
