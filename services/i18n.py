"""Lightweight i18n system using JSON translation files."""
import json
import os
import threading

_TRANSLATIONS = {}
_LANG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'translations')
_DEFAULT_LANG = 'de'
_current_lang = _DEFAULT_LANG      # the last one set: for background work, which has no page
_thread = threading.local()        # each request keeps its own, so two browsers never mix

SUPPORTED_LANGUAGES = [
    ('de', 'Deutsch'),
    ('en', 'English'),
    ('fr', 'Francais'),
    ('es', 'Espanol'),
    ('it', 'Italiano'),
    ('nl', 'Nederlands'),
]


def _load_lang(lang):
    if lang not in _TRANSLATIONS:
        path = os.path.join(_LANG_DIR, f'{lang}.json')
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as f:
                _TRANSLATIONS[lang] = json.load(f)
        else:
            _TRANSLATIONS[lang] = {}
    return _TRANSLATIONS[lang]


def set_language(lang):
    global _current_lang
    if any(code == lang for code, _ in SUPPORTED_LANGUAGES):
        _current_lang = _thread.lang = lang
    _load_lang(get_language())


def get_language():
    return getattr(_thread, 'lang', None) or _current_lang


_MONTHS_EN = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
              'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


def format_date(d, lang=None, short=False):
    """A day as the page language writes it: 28.12.2026, 28 Dec 2026 (never
    12/28 or 28/12 in English, both readings exist), 28/12/2026, 28-12-2026.
    ``short`` leaves the year out. Takes a date or an ISO string; anything
    else comes back as it is. ``U.day`` in base.html is the browser's twin."""
    from datetime import date
    if isinstance(d, str):
        try:
            d = date.fromisoformat(d[:10])
        except ValueError:
            return d
    if d is None:
        return ''
    lang = lang or get_language()
    if lang == 'en':
        return f'{d.day} {_MONTHS_EN[d.month - 1]}' + ('' if short else f' {d.year}')
    if lang in ('fr', 'es', 'it'):
        return f'{d.day:02d}/{d.month:02d}' + ('' if short else f'/{d.year}')
    if lang == 'nl':
        return f'{d.day:02d}-{d.month:02d}' + ('' if short else f'-{d.year}')
    return f'{d.day:02d}.{d.month:02d}.' + ('' if short else f'{d.year}')


# Monday first, as each language writes it in front of a date.
_WEEKDAYS = {'de': ('Mo.,', 'Di.,', 'Mi.,', 'Do.,', 'Fr.,', 'Sa.,', 'So.,'),
             'en': ('Mon,', 'Tue,', 'Wed,', 'Thu,', 'Fri,', 'Sat,', 'Sun,'),
             'fr': ('lun.', 'mar.', 'mer.', 'jeu.', 'ven.', 'sam.', 'dim.'),
             'es': ('lun,', 'mar,', 'mié,', 'jue,', 'vie,', 'sáb,', 'dom,'),
             'it': ('lun', 'mar', 'mer', 'gio', 'ven', 'sab', 'dom'),
             'nl': ('ma', 'di', 'wo', 'do', 'vr', 'za', 'zo')}


def format_weekday(d, lang=None):
    """The day with its weekday: "Mo., 28.12."; the year only when it is not
    the current one."""
    from datetime import date
    if isinstance(d, str):
        try:
            d = date.fromisoformat(d[:10])
        except ValueError:
            return d
    if d is None:
        return ''
    lang = lang or get_language()
    name = _WEEKDAYS.get(lang, _WEEKDAYS['de'])[d.weekday()]
    return f'{name} {format_date(d, lang, short=d.year == date.today().year)}'


def format_month(d, lang=None):
    """``12/2026`` / ``Dec 2026``."""
    lang = lang or get_language()
    if lang == 'en':
        return f'{_MONTHS_EN[d.month - 1]} {d.year}'
    return f'{d.month:02d}/{d.year}'


def t(key, **kwargs):
    """Translate a key. Falls back to German, then to a caller-supplied
    ``default=`` string, and finally to the key itself.

    The ``default=`` kwarg lets templates ship with sensible inline
    fallbacks for keys that haven't been translated yet, instead of
    surfacing the bare key (e.g. "set.fleet_title") to the user. Any
    other kwargs are still forwarded to ``str.format()`` for
    placeholder substitution.
    """
    default = kwargs.pop('default', None)
    lang = get_language()
    text = _load_lang(lang).get(key)
    if text is None and lang != _DEFAULT_LANG:
        text = _load_lang(_DEFAULT_LANG).get(key)
    if text is None:
        text = default if default is not None else key
    # v3.0.155: unit tokens ({u_dist}, {u_cons} …) follow the km/mi setting.
    from services.units import fill
    text = fill(text)
    if kwargs:
        try:
            text = text.format(**kwargs)
        except (KeyError, IndexError):
            pass
    return text


def detect_language():
    """The first language in the browser's list that the app speaks."""
    try:
        from flask import request
        tags = [l for l, _q in request.accept_languages]
    except Exception:
        return None
    codes = {c for c, _ in SUPPORTED_LANGUAGES}
    for tag in tags:
        base = str(tag).replace('_', '-').split('-')[0].lower()
        if base in codes:
            return base
    return None


def apply_request_language():
    """The language of this request, from AppConfig or the browser."""
    from models.database import AppConfig
    # v3.0.155: no stored choice (or "auto") → the browser's language,
    # if the app speaks it. A stored choice always wins.
    lang = AppConfig.get('app_language') or 'auto'
    if lang == 'auto':
        lang = detect_language() or _DEFAULT_LANG
    set_language(lang)


def init_app(app):
    """Register t() as Jinja2 global and set language from AppConfig."""
    app.before_request(apply_request_language)

    app.jinja_env.globals['t'] = t
    app.jinja_env.globals['current_lang'] = get_language
    app.jinja_env.globals['supported_languages'] = SUPPORTED_LANGUAGES

    def _brand_label(key):
        """Human label for a stored ``api_brand`` key.

        The fleet table used to print the raw key ('skoda_api'), which is
        an internal identifier and means nothing to the person reading
        it. Falls back to the key so an unknown value is still visible
        rather than becoming an empty cell.

        A brand whose access is being retired carries its end date here
        too. Both Škoda connectors are simply called "Škoda", so the
        table showed the same word for the current interface and for the
        one that stops serving third parties in October 2026 — the one
        thing an owner sitting on the old access needs to be told, and
        the only place they would look. The dropdown in the form has
        said it all along; the overview did not.
        """
        try:
            from services.vehicle.catalog import by_key
            b = by_key(key or '')
            if b is None:
                return key or ''
            if b.legacy and b.sunset:
                return f'{b.label} — {t("set.brand_legacy_until", date=b.sunset)}'
            return b.label
        except Exception:
            return key or ''

    app.jinja_env.globals['brand_label'] = _brand_label

    # The car's make for display — never the integration (Home Assistant)
    # that reports it, never a raw brand key. See services/vehicle/maker.py.
    def _display_maker(vehicle):
        try:
            from services.vehicle.maker import display_maker
            return display_maker(vehicle) or ''
        except Exception:
            return ''

    def _maker_model_label(vehicle, sep=' · '):
        try:
            from services.vehicle.maker import maker_model_label
            return maker_model_label(vehicle, sep)
        except Exception:
            return (getattr(vehicle, 'model', None) or '') if vehicle is not None else ''

    app.jinja_env.globals['display_maker'] = _display_maker
    app.jinja_env.globals['maker_model_label'] = _maker_model_label
