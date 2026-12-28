# -*- coding: utf-8 -*-
"""A Home Assistant that is briefly slow or away does not tear a poll apart.

Measured on the live instance: the network path is fine (about 50 ms for the
1 MB state list); the failed reads fall into minutes when Home Assistant
itself is stalled (own timeouts, event loop busy). So: a failed read is
tried again within the same poll (pause 10 s, then 30 s), a rejected token
is not, and every failed attempt is written to a log file that survives a
restart — without address, token or entity names.

No network: ``urllib.request.urlopen`` is replaced; the pause is a no-op.
"""
import io
import json
import os
import socket
import sys
import urllib.error

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services.vehicle import connector_homeassistant as H  # noqa: E402
from services.vehicle import ha_poll_log as L  # noqa: E402

URL = 'http://192.0.2.7:8123'
STATES = [{'entity_id': 'sensor.xpeng_g6_soc', 'state': '55',
           'attributes': {'unit_of_measurement': '%', 'device_class': 'battery'}},
          {'entity_id': 'sensor.xpeng_g6_odometer', 'state': '900',
           'attributes': {'unit_of_measurement': 'km', 'device_class': 'distance'}}]


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Script:
    """Answers from a list: an exception is raised, anything else is the JSON body."""

    def __init__(self, *steps):
        self.steps, self.calls, self.timeouts = list(steps), 0, []

    def __call__(self, req, timeout=None):
        self.calls += 1
        self.timeouts.append(timeout)
        step = self.steps.pop(0) if self.steps else STATES
        if isinstance(step, BaseException):
            raise step
        return _Resp(json.dumps(step).encode())


def _conn():
    return H.HomeAssistantConnector({'username': URL, 'password': 'tok-123', 'vin': 'xpeng_g6'})


def _lines():
    try:
        with open(L.path(), encoding='utf-8') as f:
            return [json.loads(x) for x in f if x.strip()]
    except OSError:
        return []


@pytest.fixture
def script(monkeypatch):
    def install(*steps):
        s = _Script(*steps)
        monkeypatch.setattr(H.urllib.request, 'urlopen', s)
        return s
    return install


@pytest.fixture
def pauses(monkeypatch):
    waited = []
    monkeypatch.setattr(H, '_sleep', waited.append)
    return waited


def test_a_read_that_timed_out_is_answered_by_the_second_try(script, pauses):
    s = script(socket.timeout('timed out'), STATES)
    st = _conn().get_status()
    assert st.soc_percent == 55 and st.odometer_km == 900
    assert s.calls == 2
    assert pauses == [10]
    assert s.timeouts == [H.DEFAULT_TIMEOUT, H.RETRY_TIMEOUT]
    ev = [r['ev'] for r in _lines()]
    assert ev == ['attempt', 'recovered']


def test_three_failed_reads_are_the_limit_and_the_error_is_the_old_one(script, pauses):
    s = script(socket.timeout('timed out'), socket.timeout('timed out'), socket.timeout('timed out'),
               STATES)
    with pytest.raises(H.HomeAssistantError) as e:
        _conn().get_status()
    assert e.value.kind == 'network' and 'timed out' in str(e.value)
    assert s.calls == 3, 'never more than 1 + len(RETRY_DELAYS) reads per poll'
    assert pauses == [10, 30]
    ev = [r['ev'] for r in _lines()]
    assert ev == ['attempt', 'attempt', 'attempt', 'gave_up']


def test_a_rejected_token_is_not_tried_again(script, pauses):
    s = script(urllib.error.HTTPError(URL, 401, 'no', {}, io.BytesIO(b'')))
    with pytest.raises(H.HomeAssistantError) as e:
        _conn().get_status()
    assert e.value.kind == 'token'
    assert s.calls == 1 and pauses == []
    assert _lines() == []


def test_a_5xx_is_tried_again_a_4xx_is_not(script, pauses):
    s = script(urllib.error.HTTPError(URL, 503, 'busy', {}, io.BytesIO(b'')), STATES)
    assert _conn().get_status().soc_percent == 55
    assert s.calls == 2
    assert _lines()[0]['kind'] == 'http_5xx'

    s = script(urllib.error.HTTPError(URL, 404, 'gone', {}, io.BytesIO(b'')), STATES)
    with pytest.raises(H.HomeAssistantError):
        _conn().get_status()
    assert s.calls == 1


def test_a_body_cut_off_in_the_middle_is_tried_again(monkeypatch, pauses):
    calls = []

    def fake(req, timeout=None):
        calls.append(1)
        return _Resp(b'[{"entity_id": "sensor.x' if len(calls) == 1 else json.dumps(STATES).encode())

    monkeypatch.setattr(H.urllib.request, 'urlopen', fake)
    assert _conn().get_status().soc_percent == 55
    assert len(calls) == 2 and _lines()[0]['kind'] == 'cut_off'


def test_the_test_button_does_not_wait(script, pauses):
    s = script(socket.timeout('timed out'))
    with pytest.raises(H.HomeAssistantError):
        _conn().verify_credentials()
    assert s.calls == 1 and pauses == []


def test_the_log_holds_no_address_no_token_no_entity(script, pauses):
    script(urllib.error.URLError(OSError(113, 'No route to host to http://192.0.2.7:8123/api/states')),
           urllib.error.URLError('host 192.0.2.7 and ha-host.tail0example.ts.net unreachable'), STATES)
    _conn().get_status()
    text = open(L.path(), encoding='utf-8').read()
    for secret in ('192.0.2.7', 'tok-123', 'xpeng_g6', 'tail0example', 'http://'):
        assert secret not in text, secret
    assert os.stat(L.path()).st_mode & 0o777 == 0o600


def test_per_day_counts_and_rotation(monkeypatch, tmp_path):
    monkeypatch.setattr(H, 'STATE_DIR', str(tmp_path / 'ha'))
    L.attempt_failed('/api/states', 1, 3, 'timeout', 20.0, 'timed out')
    L.attempt_failed('/api/states', 2, 3, 'timeout', 30.0, 'timed out')
    L.finished('/api/states', 'recovered', 3, 70.0)
    L.attempt_failed('/api/states', 1, 3, 'refused', 0.1, 'refused')
    L.finished('/api/states', 'gave_up', 3, 80.0)
    days = L.per_day(7)
    assert len(days) == 7
    today = days[-1]
    assert (today['attempts_failed'], today['recovered'], today['gave_up']) == (3, 1, 1)
    assert all(d['attempts_failed'] == 0 for d in days[:-1])

    monkeypatch.setattr(L, 'MAX_BYTES', 400)
    for _ in range(20):
        L.attempt_failed('/api/states', 1, 3, 'timeout', 20.0, 'timed out')
    assert os.path.exists(L.path() + '.1')
    assert os.path.getsize(L.path()) <= 400 + 200
    assert not os.path.exists(L.path() + '.2')


def test_an_unwritable_data_folder_does_not_break_the_poll(script, pauses, monkeypatch, tmp_path):
    blocker = tmp_path / 'file'
    blocker.write_text('x')
    monkeypatch.setattr(H, 'STATE_DIR', str(blocker / 'sub'))
    script(socket.timeout('timed out'), STATES)
    assert _conn().get_status().soc_percent == 55
