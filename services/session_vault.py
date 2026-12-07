# -*- coding: utf-8 -*-
"""Encrypt vendor web sessions at rest (v3.0.221).

A vendor web session (the cookies of a browser sign-in) is as good as the
password for as long as it lives. It is therefore never stored in the clear:
the database holds a Fernet token (AES-128-CBC + HMAC-SHA256), the key lives
in a file of its own next to the database (``data/.session-vault.key``, mode
0600). A copy of the database alone — an export, a backup of the .db file, a
database shared for a bug report — does not reveal a session.

Losing the key file only costs a new sign-in: :func:`open_` then raises
:class:`VaultError` and the account shows "please sign in again".
"""
from __future__ import annotations

import os
import threading

from cryptography.fernet import Fernet, InvalidToken

KEY_FILE = '.session-vault.key'
_lock = threading.Lock()


class VaultError(Exception):
    """The stored session cannot be decrypted (key missing or changed)."""


def _key_path(data_dir: str | None = None) -> str:
    if data_dir is None:
        from config import DATA_DIR
        data_dir = DATA_DIR
    return os.path.join(data_dir, KEY_FILE)


def _load_key(create: bool, data_dir: str | None = None) -> bytes | None:
    path = _key_path(data_dir)
    with _lock:
        try:
            with open(path, 'rb') as fh:
                key = fh.read().strip()
            if key:
                return key
        except FileNotFoundError:
            pass
        if not create:
            return None
        key = Fernet.generate_key()
        # O_EXCL: two threads (or processes) racing to create the key must
        # not each write their own — the loser re-reads the winner's.
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            with open(path, 'rb') as fh:
                return fh.read().strip()
        with os.fdopen(fd, 'wb') as fh:
            fh.write(key + b'\n')
        return key


def seal(plain: str, data_dir: str | None = None) -> str:
    key = _load_key(True, data_dir)
    return Fernet(key).encrypt(plain.encode('utf-8')).decode('ascii')


def open_(token: str, data_dir: str | None = None) -> str:
    key = _load_key(False, data_dir)
    if not key or not token:
        raise VaultError('no_key')
    try:
        return Fernet(key).decrypt(token.encode('ascii')).decode('utf-8')
    except (InvalidToken, ValueError):
        raise VaultError('bad_token') from None
