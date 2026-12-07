# -*- coding: utf-8 -*-
"""Taking over an xpengtoolkit set-up from the "Add XPENG" page.

The same takeover as the command lines of :mod:`services.xpeng_app_profile`
and :mod:`services.xpeng_app_accounts`, driven by a file picker instead of a
shell: the driver picks xpengtoolkit's folder, some of its files, or a zip or
tar of them, ticks that the other client of the session is stopped, and
presses one button.

* Known files are collected **by base name** (:data:`KNOWN`); everything else
  in a folder or archive is ignored. Nothing is written to disk and nothing is
  executed — ``xpeng_api.py`` is parsed with ``ast`` as before.
* The whole set is checked before anything is stored, so a half set never
  replaces a working profile or sign-in.
* With the confirmation ticked, the app profile (when the set carries one) and
  the second account's sign-in are stored sealed, and the car switches to the
  live access.

Errors are :class:`TakeoverError` with a short word for the page; ``missing``
lists the file names a set lacks, ``detail`` the checker's own word.
"""
from __future__ import annotations

import io
import tarfile
import zipfile
import zlib

from services import xpeng_app_accounts as accounts
from services import xpeng_app_profile as profile

#: Base name -> key. Profile keys come from xpengtoolkit's certificate folder
#: and integration, sign-in keys from its onboarding files or Home Assistant.
KNOWN = {**profile.XTK_FILES, **accounts.TOKEN_FILES,
         'core.config_entries': 'config_entries'}
ARCHIVES = ('.zip', '.tar', '.tar.gz', '.tgz')
MAX_FILE = 2_000_000
#: One upload (the page sends only known files and archives).
MAX_UPLOAD = 30_000_000
MAX_ARCHIVE = 25_000_000
#: Unpacked size of a gzip archive and entries per archive.
MAX_UNPACKED = 100_000_000
MAX_MEMBERS = 5000
MAX_PARTS = 40

_PROFILE_KEYS = set(profile.XTK_FILES.values())
_NAME_OF = {v: k for k, v in KNOWN.items()}


class TakeoverError(ValueError):
    def __init__(self, word: str, *, missing=(), detail: str = ''):
        super().__init__(word)
        self.word = word
        self.missing = sorted(missing)
        self.detail = detail

    def as_dict(self) -> dict:
        out = {'ok': False, 'error': self.word}
        if self.missing:
            out['missing'] = self.missing
        if self.detail:
            out['detail'] = self.detail
        return out


# ── collecting ────────────────────────────────────────────────────────
def is_wanted(name: str) -> bool:
    """Would :func:`collect` look at a file of this name? (Mirrors the page.)"""
    base = _base(name)
    return base in KNOWN or base.lower().endswith(ARCHIVES)


def _base(name: str) -> str:
    return str(name or '').replace('\\', '/').rsplit('/', 1)[-1]


def collect(parts) -> dict:
    """``{key: text}`` from ``(file name, bytes)`` pairs, archives unpacked."""
    found: dict[str, str] = {}

    def put(name: str, data: bytes):
        key = KNOWN.get(_base(name))
        if not key:
            return
        if len(data) > MAX_FILE:
            raise TakeoverError('file_too_large', missing=[_base(name)])
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise TakeoverError('bad_file', missing=[_base(name)]) from None
        if key in found:
            if found[key].strip() != text.strip():
                # Two different copies (e.g. an old backup in a sub-folder):
                # guessing would take the wrong one half of the time.
                raise TakeoverError('duplicate_files', missing=[_base(name)])
            return
        found[key] = text

    n = 0
    for name, data in parts:
        n += 1
        if n > MAX_PARTS:
            raise TakeoverError('too_many_files')
        low = _base(name).lower()
        if low.endswith('.zip'):
            _from_zip(data, put)
        elif low.endswith(('.tar', '.tar.gz', '.tgz')):
            _from_tar(data, put)
        else:
            put(name, data)
    return found


def _from_zip(data: bytes, put):
    if len(data) > MAX_ARCHIVE:
        raise TakeoverError('file_too_large')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_MEMBERS:
                raise TakeoverError('too_many_files')
            for info in infos:
                if info.is_dir() or _base(info.filename) not in KNOWN:
                    continue
                if info.file_size > MAX_FILE:
                    raise TakeoverError('file_too_large', missing=[_base(info.filename)])
                with zf.open(info) as fh:
                    # Read past the limit by one byte: a header that lies
                    # about the size cannot unpack more than that.
                    put(info.filename, fh.read(MAX_FILE + 1))
    except TakeoverError:
        raise
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError,
            EOFError, ValueError, zlib.error):
        # RuntimeError: encrypted entry. NotImplementedError: odd compression.
        raise TakeoverError('bad_archive') from None


def _from_tar(data: bytes, put):
    if len(data) > MAX_ARCHIVE:
        raise TakeoverError('file_too_large')
    if data[:2] == b'\x1f\x8b':
        # Unpack gzip ourselves, with a ceiling: a small archive must not
        # expand into gigabytes on the way to the tar reader.
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            data = d.decompress(data, MAX_UNPACKED + 1)
        except zlib.error:
            raise TakeoverError('bad_archive') from None
        if len(data) > MAX_UNPACKED or d.unconsumed_tail:
            raise TakeoverError('file_too_large')
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as tf:
            for i, m in enumerate(tf):
                if i >= MAX_MEMBERS:
                    raise TakeoverError('too_many_files')
                if not m.isreg() or _base(m.name) not in KNOWN:
                    continue      # links, devices, folders, other files
                if m.size > MAX_FILE:
                    raise TakeoverError('file_too_large', missing=[_base(m.name)])
                fh = tf.extractfile(m)
                if fh is not None:
                    put(m.name, fh.read(MAX_FILE + 1))
    except TakeoverError:
        raise
    except (tarfile.TarError, OSError, EOFError, ValueError):
        raise TakeoverError('bad_archive') from None


# ── checking and storing ──────────────────────────────────────────────
def _names(keys) -> list[str]:
    return [_NAME_OF[k] for k in keys]


def _profile(found: dict):
    """A new profile from the set, None to keep the stored one."""
    have = _PROFILE_KEYS & set(found)
    if not have:
        if profile.exists():
            return None
        raise TakeoverError('no_profile_files', missing=_names(_PROFILE_KEYS))
    if have != _PROFILE_KEYS:
        raise TakeoverError('profile_incomplete', missing=_names(_PROFILE_KEYS - have))
    try:
        return profile.from_xpengtoolkit({k: found[k] for k in _PROFILE_KEYS})
    except profile.ProfileError as exc:
        raise TakeoverError('profile_bad', detail=str(exc)) from None


def _session(found: dict, vehicle) -> dict:
    """The second account's sign-in from the set."""
    token_keys = set(accounts.TOKEN_FILES.values())
    if token_keys & set(found):
        need = {'tokens', 'tenant'}
        if not need <= set(found):
            raise TakeoverError('signin_incomplete', missing=_names(need - set(found)))
        try:
            return accounts.from_xpengtoolkit(found)
        except accounts.BadSession as exc:
            raise TakeoverError('signin_bad', detail=str(exc)) from None
    if 'config_entries' in found:
        try:
            docs = accounts.from_ha_config_entries(found['config_entries'])
        except accounts.BadSession as exc:
            raise TakeoverError('signin_bad', detail=str(exc)) from None
        vin = str(getattr(vehicle, 'api_vin', '') or '').strip().upper()
        if len(docs) > 1 and vin:
            docs = [d for d in docs if (d.get('vin') or '') == vin] or docs
        if not docs:
            raise TakeoverError('no_entry')
        if len(docs) > 1:
            raise TakeoverError('several_entries')
        return docs[0]
    raise TakeoverError('no_signin_files', missing=_names(('tokens', 'tenant')))


def take_over(found: dict, vehicle_id: int, *, moved: bool) -> dict:
    """Check the whole set, then store it and switch the car to live values."""
    from models.database import Vehicle, db
    try:
        v = db.session.get(Vehicle, int(vehicle_id))
    except (TypeError, ValueError):
        v = None
    if v is None:
        raise TakeoverError('bad_vehicle')
    if not found:
        raise TakeoverError('nothing_found')
    new_profile = _profile(found)
    session = _session(found, v)
    if not moved:
        # One session, one client: the other one must be stopped first,
        # or both are signed out by XPENG.
        raise TakeoverError('move_not_confirmed')
    if new_profile is not None:
        profile.save(new_profile)
    try:
        acc = accounts.save(v.id, session, use_for_car=True)
    except accounts.BadSession as exc:
        raise TakeoverError('signin_bad', detail=str(exc)) from None
    return {'ok': True, 'vehicle_id': v.id, 'vin_tail': acc.report_vin_tail,
            'profile': new_profile is not None}
