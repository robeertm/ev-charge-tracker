"""Plain-language text for failures (no status codes, tracebacks or JSON).

``describe(exc)`` maps an exception to one of a few kinds and returns a
translated sentence that ends with a "what now?" hint. The raw exception is
logged by the caller, never shown.
"""
import logging
import re

from services.i18n import t

logger = logging.getLogger(__name__)

_AUTH = re.compile(r'\b(401|403)\b|unauthori[sz]ed|forbidden|invalid[ _-]?(grant|token|credential|password)|'
                   r'expired|login|auth|credential|password|passwort|token|pin\b', re.I)
_NET = re.compile(r'timed? ?out|timeout|connection|connect|resolve|dns|unreachable|network|'
                  r'max retries|name or service|ssl|certificate|refused|reset by peer|\b(502|503|504)\b', re.I)
_RATE = re.compile(r'\b429\b|too many|rate.?limit|abusing|throttl', re.I)
_FILE = re.compile(r'codec|decode|parse|csv|xlsx|zip|header|column|spalte|unicode|expected|delimiter|'
                   r'not a (zip|valid)|badzipfile|format|jsondecode', re.I)


def kind_of(exc):
    """'auth' | 'rate' | 'network' | 'file' | 'other' for an exception."""
    k = getattr(exc, 'kind', None)
    if k in ('auth', 'rate', 'network'):
        return k
    name = type(exc).__name__
    text = f'{name} {exc}'
    if _RATE.search(text):
        return 'rate'
    if isinstance(exc, (ConnectionError, TimeoutError)) or _NET.search(text):
        return 'network'
    if _AUTH.search(text):
        return 'auth'
    if isinstance(exc, (UnicodeError, ValueError, KeyError)) or _FILE.search(text):
        return 'file'
    return 'other'


def describe(exc, *, name=None, context='connector', log=True):
    """Translated plain sentence for ``exc``.

    context: 'connector' (manufacturer link), 'import' (file import) or
    'generic'. ``name`` is the vehicle name for connector messages.
    """
    if log:
        logger.warning('friendly_error %s: %s: %s', context, type(exc).__name__, exc)
    kind = kind_of(exc)
    if context == 'import' and kind in ('file', 'other', 'auth'):
        key = 'errx.import_file'
    elif context == 'connector' and kind == 'file':
        key = 'errx.connector_other'
    elif kind == 'file':
        key = 'errx.generic'
    elif kind == 'other':
        key = 'errx.connector_other' if context == 'connector' else 'errx.generic'
    elif kind == 'network':
        key = 'errx.connector_network' if context == 'connector' else 'errx.network'
    elif kind == 'rate':
        key = 'errx.connector_rate' if context == 'connector' else 'errx.rate'
    else:  # auth
        key = 'errx.connector_auth' if context == 'connector' else 'errx.generic'
    return t(key, name=name or '')
