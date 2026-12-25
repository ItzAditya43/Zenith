"""Opens SQLite databases, encrypted or not. Every connection in the app comes
from here, for two reasons:

- One SQLite library per process. When two copies of the library open the same
  file, one closing it drops the other's locks, which can corrupt it. So when
  SQLCipher is installed it's used for plain databases as well.
- Turning encryption on or off replaces the database file. `exclusive` makes
  that safe: it waits for open connections to finish and holds new ones back.

Other modules do `from app.db.engine import sqlite3` where they need the error
classes, `Row` or the connection type. Keys are managed in services/vault.py.
"""
from __future__ import annotations

import contextlib
import threading
import time
import weakref
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core.config import db_path

if TYPE_CHECKING:
    import sqlite3
    CIPHER = True
else:
    try:
        from sqlcipher3 import dbapi2 as sqlite3
        CIPHER = True
    except ImportError:  # no build for this platform: everything but encryption works
        import sqlite3
        CIPHER = False

_PLAIN_HEADER = b"SQLite format 3\x00"
WAIT_SECONDS = 60


class Locked(RuntimeError):
    """The database is encrypted and its key isn't available."""


class Busy(RuntimeError):
    """Something kept using the database."""


_gate = threading.Condition()
_owner: int | None = None  # the thread replacing the database file
_open: weakref.WeakSet[Any] = weakref.WeakSet()
_key: str | None = None  # hex
_encrypted: dict[str, bool] = {}  # by path; looked up once, see is_encrypted


class _Connection(sqlite3.Connection):
    """Knows whether it's still open, and which thread opened it."""

    def close(self) -> None:
        super().close()
        with _gate:
            _open.discard(self)
            _gate.notify_all()


def looks_encrypted(path: Path) -> bool | None:
    """None when there's no database there. Never call this on the live
    database while it's in use: closing the file would drop SQLite's locks."""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except FileNotFoundError:
        return None
    return head != _PLAIN_HEADER if head else None


def is_encrypted() -> bool:
    """Whether the live database is. Read from the file once, before the first
    connection, then remembered."""
    path = db_path()
    known = _encrypted.get(str(path))
    if known is None:
        found = looks_encrypted(path)
        # A new database in a data folder that has encryption on starts out encrypted.
        known = found if found is not None else (path.parent / "encryption.json").exists()
        _encrypted[str(path)] = known
    return known


def forget() -> None:
    """The live database file was replaced; look at it again. Inside `exclusive`."""
    _encrypted.pop(str(db_path()), None)


def set_key(key: bytes | None) -> None:
    global _key
    _key = key.hex() if key else None


def has_key() -> bool:
    return _key is not None


def raw(path: Path | str, key: bytes | str | None = None, *, readonly: bool = False, **kw: Any) -> sqlite3.Connection:
    """Open any database file, with its own key if it has one."""
    target = f"file:{path}?mode=ro" if readonly else str(path)
    conn = sqlite3.connect(target, uri=readonly, **kw)
    if key:
        conn.execute(f"PRAGMA key=\"x'{key if isinstance(key, str) else key.hex()}'\"")
    return conn


def connect(*, readonly: bool = False, **kw: Any) -> sqlite3.Connection:
    """Open the live database."""
    me = threading.get_ident()
    with _gate:
        # A thread that already holds a connection may open another, or it
        # would wait for `exclusive`, which waits for it.
        if _owner not in (None, me) and not any(c.opened_by == me for c in _open):
            if not _gate.wait_for(lambda: _owner is None, timeout=WAIT_SECONDS):
                raise Busy("The database is busy. Try again in a moment.")
        encrypted = is_encrypted()
        if encrypted and not _key:
            raise Locked("Zenith's data is encrypted and locked.")
        conn: Any = raw(db_path(), _key if encrypted else None, readonly=readonly, factory=_Connection, **kw)
        conn.opened_by = me
        _open.add(conn)
        return conn


def snapshot(dst: Path) -> None:
    """A consistent copy of the live database in a new file, encrypted if it is."""
    src = connect()
    try:
        out = raw(dst, _key if is_encrypted() else None)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()


@contextlib.contextmanager
def exclusive(timeout: float = 20) -> Iterator[None]:
    """No connections to the live database but this thread's own."""
    global _owner
    me = threading.get_ident()
    deadline = time.monotonic() + timeout
    with _gate:
        if not _gate.wait_for(lambda: _owner is None, timeout=timeout):
            raise Busy("The database is busy. Try again in a moment.")
        _owner = me
    try:
        from app.services import rag_service
        rag_service.reset_conn()  # the one that's kept open
        with _gate:
            while _open and time.monotonic() < deadline:
                _gate.wait(0.1)  # short, because one that's garbage collected doesn't notify
            if _open:
                raise Busy("Zenith is using the database right now. Wait for running tasks to finish and try again.")
        yield
    finally:
        with _gate:
            _owner = None
            _gate.notify_all()
