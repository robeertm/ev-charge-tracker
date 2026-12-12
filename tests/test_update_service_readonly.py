"""Reading the rollback notice must survive a read-only install folder."""
from pathlib import Path

from services import update_service


def test_read_and_clear_survive_an_unwritable_updates_dir(monkeypatch):
    def boom():
        raise PermissionError('read-only install folder')
    monkeypatch.setattr(update_service, '_updates_dir', boom)
    assert update_service.read_last_rollback() is None
    update_service.clear_last_rollback()  # must not raise
