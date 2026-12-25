"""Encryption of everything you've written or uploaded, on disk.

What's covered: the database (chats, notes, memories, search indexes, agent
recordings) through SQLCipher, and uploaded files through AES-GCM. What isn't:
settings (their secrets are encrypted separately, see crypto_service), the log,
and folders the agent and its tools work in.

One random 128-bit secret opens it all. The computer's keyring holds it, so
Zenith starts without asking; the recovery code is the same secret written
down. `encryption.json` in the data folder says that encryption is on and which
secret it uses, never the secret. The secret is never taken out of the keyring
by Zenith, because older backups may still need it.

Turning it on or off can be interrupted at any point: `encryption.json` is
written first and says where things should end up, each file is replaced in one
step, and `finish` picks up whatever is left at the next start.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeVar

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import data_dir, db_path, upload_dir
from app.core.logging import get_logger
from app.db import engine

log = get_logger(__name__)
T = TypeVar("T")

SERVICE = "Zenith"
MAGIC = b"ZENITHF1"  # starts every encrypted file
SUFFIX = ".enc"
KEYRING_WAIT = 25  # seconds; the desktop may be asking for the keyring's password


class VaultError(RuntimeError):
    """Something to tell the user."""


# ---- the secret, and what's made from it ------------------------------------------

def _derive(secret: bytes, purpose: str, length: int = 32) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=None, info=f"zenith/{purpose}/v1".encode()).derive(secret)


def key_id(secret: bytes) -> str:
    return _derive(secret, "id", 8).hex()


def db_key(secret: bytes) -> bytes:
    return _derive(secret, "database")


def to_code(secret: bytes) -> str:
    """The secret and a checksum, in groups of four: XXXX-XXXX-…"""
    text = base64.b32encode(secret + hashlib.sha256(secret).digest()[:4]).decode()
    return "-".join(text[i:i + 4] for i in range(0, len(text), 4))


def from_code(code: str) -> bytes:
    text = "".join(ch for ch in code.upper() if ch.isalnum()).translate(str.maketrans("018", "OIB"))
    try:
        blob = base64.b32decode(text)
    except ValueError:
        blob = b""
    if len(blob) != 20 or hashlib.sha256(blob[:16]).digest()[:4] != blob[16:]:
        raise VaultError("That isn't a complete recovery code. It has 8 groups of 4 letters and digits.")
    return blob[:16]


# ---- the keyring -------------------------------------------------------------------

def _patiently(fn: Callable[[], T]) -> T:
    """Keyring calls block for as long as the desktop's own prompt is open."""
    out: dict[str, Any] = {}

    def run() -> None:
        try:
            out["value"] = fn()
        except Exception as exc:  # noqa: BLE001 — backends raise their own kinds
            out["error"] = exc

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(KEYRING_WAIT)
    if t.is_alive():
        raise VaultError("The system keyring didn't answer. It may be waiting for its password.")
    if "error" in out:
        log.warning("vault.keyring_failed", error=type(out["error"]).__name__)
        raise VaultError("The system keyring can't be used right now. It may be locked, or not running.") from out["error"]
    return out["value"]


def _read_keyring(kid: str) -> bytes | None:
    import keyring

    code = _patiently(lambda: keyring.get_password(SERVICE, kid))
    try:
        secret = from_code(code) if code else None
    except VaultError:
        return None
    return secret if secret and key_id(secret) == kid else None


def _write_keyring(secret: bytes) -> None:
    import keyring

    kid = key_id(secret)
    _patiently(lambda: keyring.set_password(SERVICE, kid, to_code(secret)))
    if _read_keyring(kid) != secret:
        raise VaultError("The system keyring didn't keep the key.")


def unavailable() -> str | None:
    """Why encryption can't be turned on here, if it can't."""
    if not engine.CIPHER:
        return "This build of Zenith doesn't include database encryption."
    try:
        import keyring
        from keyring.backends import fail
        kr = keyring.get_keyring()
        # `priority` below 1 is keyring's own mark for "not recommended", e.g. plain files.
        if isinstance(kr, fail.Keyring) or float(getattr(kr, "priority", 0)) < 1:
            return "No system keyring was found on this computer, so there's nowhere safe to keep the key."
    except Exception as exc:  # noqa: BLE001
        log.warning("vault.keyring_missing", error=str(exc))
        return "No system keyring was found on this computer, so there's nowhere safe to keep the key."
    return None


# ---- state ---------------------------------------------------------------------------

_secret: bytes | None = None
_offered: bytes | None = None  # shown to the user, not in use yet
_problem: str | None = None    # why we're locked
_working = threading.Lock()


def _info_path() -> Path:
    return data_dir() / "encryption.json"


def info() -> dict | None:
    """{"key_id", "on"}: `on` is false while encryption is being turned off."""
    try:
        d = json.loads(_info_path().read_text())
        return d if isinstance(d, dict) and d.get("key_id") else None
    except (OSError, ValueError):
        return None


def _write_info(kid: str, on: bool) -> None:
    _replace(_info_path(), json.dumps({"version": 1, "key_id": kid, "on": on}).encode())


def _replace(path: Path, data: bytes) -> None:
    """Write a file so that after a crash it's either the old one or the new one."""
    tmp = path.with_name(path.name + ".new")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _use(secret: bytes | None) -> None:
    global _secret, _problem
    _secret = secret
    engine.set_key(db_key(secret) if secret else None)
    if secret:
        _problem = None


def on() -> bool:
    return bool((info() or {}).get("on"))


def locked() -> str | None:
    """Why the data can't be opened, or None."""
    return _problem


def _opens(secret: bytes) -> bool:
    if not engine.is_encrypted():
        return True
    try:
        conn = engine.raw(db_path(), db_key(secret), timeout=10)
        try:
            conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
            return True
        finally:
            conn.close()
    except engine.sqlite3.DatabaseError:
        return False


def start() -> None:
    """At startup, before the database is opened: get the key, and finish
    anything that was interrupted. Afterwards `locked` says if it worked."""
    global _problem
    _use(None)
    _problem = None
    state = info()
    if not state:
        if engine.is_encrypted():
            _problem = "Zenith's data is encrypted. Enter the recovery code to open it."
        return
    if not engine.CIPHER:
        _problem = "Zenith's data is encrypted, and this build can't open it."
        return
    try:
        secret = _read_keyring(state["key_id"])
    except VaultError as exc:
        _problem = str(exc)
        return
    if not secret:
        _problem = "The key to Zenith's data isn't in this computer's keyring."
        return
    if not _opens(secret):
        _problem = "The key in this computer's keyring doesn't open Zenith's data."
        return
    _use(secret)
    finish()


def unlock(code: str) -> str | None:
    """Open the data with the recovery code and put the key back in the
    keyring. Returns a warning if that last part didn't work."""
    if not _problem:
        return None
    secret = from_code(code)
    state = info()
    if (state and state["key_id"] != key_id(secret)) or not _opens(secret):
        raise VaultError("That recovery code is for other data. Check that it's the one saved for this Zenith.")
    if not state:
        _write_info(key_id(secret), True)
    _use(secret)
    warning = None
    try:
        _write_keyring(secret)
    except VaultError as exc:
        warning = f"{exc} You'll need the recovery code again next time."
    finish()
    return warning


def offer() -> str:
    """A new recovery code to show. Nothing changes until `enable`."""
    global _offered
    if reason := unavailable():
        raise VaultError(reason)
    if info():
        raise VaultError("Encryption is already on.")
    _offered = secrets.token_bytes(16)
    return to_code(_offered)


def enable(typed: str) -> None:
    """`typed` is the end of the code, proof that it was saved."""
    global _offered
    if info():
        raise VaultError("Encryption is already on.")
    if not _offered:
        raise VaultError("Start again to get a recovery code.")
    clean = "".join(ch for ch in typed.upper() if ch.isalnum())
    if len(clean) < 8 or not to_code(_offered).replace("-", "").endswith(clean):
        raise VaultError("That doesn't match the last two groups of the recovery code.")
    if not _working.acquire(blocking=False):
        raise VaultError("Already working on it.")
    try:
        _check_space()
        _write_keyring(_offered)
        _use(_offered)
        _write_info(key_id(_offered), True)
        _offered = None
        try:
            _convert_db()
        except Exception:
            if not engine.is_encrypted():  # the database hasn't changed; undo the rest
                _info_path().unlink(missing_ok=True)
                _convert_files()  # anything uploaded in the meantime
                _use(None)
            raise
        if _convert_files():
            raise VaultError("The database is encrypted, but some attachments couldn't be. Zenith will try again at the next start.")
        log.info("vault.enabled")
    finally:
        _working.release()


def disable() -> None:
    state = info()
    if not state or not _secret:
        raise VaultError("Encryption isn't on.")
    if not _working.acquire(blocking=False):
        raise VaultError("Already working on it.")
    try:
        _check_space()
        _write_info(state["key_id"], False)
        try:
            _convert_db()
        except Exception:
            if engine.is_encrypted():
                _write_info(state["key_id"], True)
            raise
        if _convert_files():
            raise VaultError("Some attachments couldn't be decrypted. The key was kept; restart Zenith to try again.")
        _info_path().unlink(missing_ok=True)
        _use(None)
        log.info("vault.disabled")
    finally:
        _working.release()


def finish() -> None:
    """Bring the data to the state `encryption.json` asks for."""
    state = info()
    if not state or not _secret:
        return
    _convert_db()
    failed = _convert_files()
    if not state["on"] and not failed:
        _info_path().unlink(missing_ok=True)
        _use(None)


def adopt(secret: bytes | None) -> None:
    """A backup is about to replace the data: use its key from now on. A plain
    backup (None) leaves encryption as it was, and `finish` encrypts it."""
    if secret is None:
        return
    _write_keyring(secret)
    _use(secret)
    _write_info(key_id(secret), True)


def find_secret(kid: str, code: str = "") -> bytes | None:
    """The secret with this id: the one in use, in the keyring, or given."""
    if code.strip():
        given = from_code(code)
        return given if key_id(given) == kid else None
    if _secret and key_id(_secret) == kid:
        return _secret
    try:
        return _read_keyring(kid)
    except VaultError:
        return None


def status() -> dict:
    state = info()
    return {"on": bool(state and state["on"]), "locked": _problem, "working": _working.locked(),
            "unavailable": None if state else unavailable(), "plain_copies": _plain_copies() if state else []}


def code() -> str:
    if not _secret:
        raise VaultError("Encryption isn't on.")
    return to_code(_secret)


def _plain_copies() -> list[str]:
    """Copies of the database from before encryption, which it doesn't touch."""
    out = []
    for pattern in ("zenith.db.*", "*.db", "backup-before-restore-*/zenith.db"):
        for p in data_dir().glob(pattern):
            if p != db_path() and not p.name.startswith(("zenith.db-", "zenith.db.convert")) and engine.looks_encrypted(p) is False:
                out.append(str(p.relative_to(data_dir())))
    out += [str(p.relative_to(data_dir())) for p in upload_dir().rglob("*") if p.is_file() and p.suffix != SUFFIX and not p.name.endswith(".new")]
    return sorted(set(out))


# ---- the database ------------------------------------------------------------------

def _check_space() -> None:
    need = db_path().stat().st_size * 2.2 if db_path().exists() else 0
    biggest = max((f.stat().st_size for f in upload_dir().iterdir() if f.is_file()), default=0)
    if shutil.disk_usage(data_dir()).free < need + biggest + 50_000_000:
        raise VaultError("There isn't enough free disk space for this.")


def _tables(conn: engine.sqlite3.Connection, schema: str) -> dict[str, int]:
    """Row counts, to compare two copies. Virtual tables are left out: their
    contents are in ordinary tables that are counted."""
    names = [r[0] for r in conn.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type = 'table'"
                                        " AND sql NOT LIKE 'CREATE VIRTUAL%'")]
    return {n: conn.execute('SELECT COUNT(*) FROM {}."{}"'.format(schema, n.replace('"', '""'))).fetchone()[0] for n in names}


def _convert_db() -> None:
    """Write a copy of the database in the other form, check it, and put it in
    the old one's place."""
    want = on()
    path = db_path()
    if engine.is_encrypted() == want or not path.exists():
        return
    assert _secret
    key = db_key(_secret)
    new = path.with_name("zenith.db.convert")
    t0 = time.monotonic()
    with engine.exclusive():
        for p in (new, new.with_name(new.name + "-journal")):
            p.unlink(missing_ok=True)
        conn = engine.raw(path, None if want else key, timeout=5, isolation_level=None)
        try:
            # Out of WAL mode: leaves one file, and fails if another process has it open.
            conn.execute("PRAGMA locking_mode=EXCLUSIVE")
            try:
                mode = conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            except engine.sqlite3.OperationalError:
                mode = "busy"
            if mode != "delete":
                raise VaultError("Another program is using Zenith's database. Close it and try again.")
            conn.execute("ATTACH DATABASE ? AS other KEY \"{}\"".format(f"x'{key.hex()}'" if want else ""), (str(new),))
            conn.execute("SELECT sqlcipher_export('other')")
            conn.execute(f"PRAGMA other.user_version={int(conn.execute('PRAGMA main.user_version').fetchone()[0])}")
            if _tables(conn, "main") != _tables(conn, "other"):
                raise VaultError("The converted copy of the database wasn't complete, so nothing was changed.")
            conn.execute("DETACH DATABASE other")
            _check_copy(new, key if want else None)
            with open(new, "rb+") as f:
                os.fsync(f.fileno())
        except BaseException:
            conn.close()
            new.unlink(missing_ok=True)
            raise
        conn.close()
        os.replace(new, path)
        for side in ("-wal", "-shm", "-journal"):
            path.with_name(path.name + side).unlink(missing_ok=True)
        engine.forget()
    log.info("vault.database_converted", encrypted=want, ms=round((time.monotonic() - t0) * 1000))


def _check_copy(path: Path, key: bytes | None) -> None:
    if engine.looks_encrypted(path) is not (key is not None):
        raise VaultError("The converted copy of the database came out wrong, so nothing was changed.")
    conn = engine.raw(path, key)
    try:
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
        torn = conn.execute("PRAGMA cipher_integrity_check").fetchall() if key else []
    finally:
        conn.close()
    if ok != "ok" or torn:
        raise VaultError("The converted copy of the database didn't pass its check, so nothing was changed.")


# ---- uploaded files ----------------------------------------------------------------
# A plain upload is <id>_<name>, an encrypted one <id>.enc with the name inside,
# since names give things away too. The folder is the authority, not the
# attachments table: files of a chat in the trash aren't in the table.

_UPLOAD = re.compile(r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?:_(.+)|\.enc)", re.DOTALL)


def _file_key() -> bytes:
    if not _secret:
        raise engine.Locked("Zenith's data is encrypted and locked.")
    return _derive(_secret, "files")


def _seal(attachment_id: str, filename: str, data: bytes) -> bytes:
    nonce, name = os.urandom(12), filename.encode()[:60_000]
    return MAGIC + nonce + AESGCM(_file_key()).encrypt(nonce, len(name).to_bytes(2, "big") + name + data, attachment_id.encode())


def _unseal(path: Path) -> tuple[str, bytes]:
    blob, n = path.read_bytes(), len(MAGIC)
    try:
        if not blob.startswith(MAGIC):
            raise InvalidTag
        inner = AESGCM(_file_key()).decrypt(blob[n:n + 12], blob[n + 12:], path.name.removesuffix(SUFFIX).encode())
    except (InvalidTag, ValueError) as exc:
        raise VaultError("This attachment is damaged, or was encrypted with another key.") from exc
    size = int.from_bytes(inner[:2], "big")
    return inner[2:2 + size].decode(errors="replace"), inner[2 + size:]


def store_upload(attachment_id: str, filename: str, data: bytes) -> Path:
    """Write an uploaded file the way files are kept at the moment."""
    if on():
        path = upload_dir() / (attachment_id + SUFFIX)
        _replace(path, _seal(attachment_id, filename, data))
    else:
        path = upload_dir() / f"{attachment_id}_{Path(filename).name}"
        _replace(path, data)
    return path


def locate(attachment_id: str, stored: str) -> Path:
    """Where an upload is now. The path saved with it is out of date after
    encryption was turned on or off, or a backup came from another computer."""
    path = Path(stored)
    if path.exists():
        return path
    sealed = upload_dir() / (attachment_id + SUFFIX)
    if sealed.exists():
        return sealed
    return next((p for p in sorted(upload_dir().glob(f"{attachment_id}_*"))), path)


def read_file(path: Path) -> bytes:
    return _unseal(path)[1] if path.suffix == SUFFIX else path.read_bytes()


@contextmanager
def plain_file(path: Path, filename: str) -> Iterator[Path]:
    """The file as other programs can read it (ffmpeg, tesseract, PDF tools).
    For an encrypted one that's a temporary copy only you can open, deleted
    when the block ends."""
    if path.suffix != SUFFIX:
        yield path
        return
    with tempfile.TemporaryDirectory(prefix="zenith-file-") as folder:
        copy = Path(folder) / ("file" + Path(filename).suffix.lower())
        copy.write_bytes(read_file(path))
        yield copy


def _convert_files() -> int:
    """Bring every upload to the current form. Returns how many couldn't be."""
    want, failed = on(), 0
    found: dict[str, list[Path]] = {}
    for p in sorted(upload_dir().iterdir()):
        m = _UPLOAD.fullmatch(p.name)
        if m and p.is_file():
            found.setdefault(m[1], []).append(p)
    for aid, paths in found.items():
        try:
            sealed = [p for p in paths if p.suffix == SUFFIX and "_" not in p.name]
            plain = [p for p in paths if p not in sealed]
            if len(plain) > 1:  # audio that older versions extracted next to a video
                plain = [p for p in plain if not p.name.endswith(".extracted.wav")] or plain[:1]
            keep = (sealed if want else plain)[:1]
            if keep and want:
                _unseal(keep[0])  # it's complete, so the plain one can go
            if not keep:
                source = (plain if want else sealed)[0]
                name, data = (source.name[37:], source.read_bytes()) if want else _unseal(source)
                keep = [store_upload(aid, name, data)]
                if read_file(keep[0]) != data:
                    raise VaultError("The copy doesn't match.")
            for p in paths:
                if p not in keep:
                    p.unlink(missing_ok=True)
        except (OSError, VaultError) as exc:
            failed += 1
            log.warning("vault.file_failed", id=aid, error=str(exc))
    return failed
