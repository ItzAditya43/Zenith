"""Encryption at rest: turning it on and off, interruptions, a missing key,
and backups in every combination."""
from __future__ import annotations

import io
import threading
import time
import zipfile

import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend

from app.core.config import db_path, upload_dir
from app.db import engine, storage
from app.services import attachments, rag_service, trash_service, vault

SECRET_TEXT = "the plan is zebra-orchid-42"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40

pytestmark = pytest.mark.skipif(not engine.CIPHER, reason="no SQLCipher build here")


class FakeKeyring(KeyringBackend):
    priority = 5  # type: ignore[assignment]

    def __init__(self):
        super().__init__()
        self.kept: dict[tuple[str, str], str] = {}
        self.broken = False

    def _check(self):
        if self.broken:
            raise RuntimeError("locked")

    def get_password(self, service, username):
        self._check()
        return self.kept.get((service, username))

    def set_password(self, service, username, password):
        self._check()
        self.kept[(service, username)] = password

    def delete_password(self, service, username):
        del self.kept[(service, username)]


@pytest.fixture
def ring(monkeypatch):
    before, fake = keyring.get_keyring(), FakeKeyring()
    keyring.set_keyring(fake)
    yield fake
    keyring.set_keyring(before)
    vault._use(None)
    vault._problem = vault._offered = None


@pytest.fixture
def data(temp_data_dir, ring):
    """A chat with a file, one in the trash with a file, and a search index."""
    storage.init_db()
    chat = storage.create_conversation("Plans")
    att = attachments.save_upload("zebra notes.txt", SECRET_TEXT.encode(), conversation_id=chat["id"])
    storage.add_message(chat["id"], "user", SECRET_TEXT, attachments=[{"id": att.id, "name": att.filename, "kind": att.kind}])
    old = storage.create_conversation("Old")
    gone = attachments.save_upload("gone.txt", b"trashed file", conversation_id=old["id"])
    storage.add_message(old["id"], "user", "bye")
    trash = storage.delete_conversation(old["id"])
    rag_service.index_document(att.id, SECRET_TEXT + " and more words to index", chat["id"])
    return {"chat": chat["id"], "att": att.id, "gone": gone.id, "trash": trash, "dir": temp_data_dir}


def turn_on() -> str:
    code = vault.offer()
    vault.enable(code[-9:])
    return code


def restart():
    """What a new process would know."""
    rag_service.reset_conn()
    vault._use(None)
    engine._encrypted.clear()
    vault.start()


def on_disk(folder) -> bytes:
    return b"".join(p.read_bytes() for p in folder.rglob("*") if p.is_file() and p.name != "zenith.log")


def check_all_there(data):
    assert [m["content"] for m in storage.get_messages(data["chat"])] == [SECRET_TEXT]
    att = attachments.get(data["att"])
    assert att.filename == "zebra notes.txt" and att.read() == SECRET_TEXT.encode()
    with att.opened() as p:
        assert p.suffix == ".txt" and p.read_bytes() == SECRET_TEXT.encode()
    assert storage.search_conversations("zebra")
    with storage._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] > 0
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


# ---- the code -------------------------------------------------------------------------

def test_recovery_code_round_trip_and_typos():
    s = bytes(range(16))
    code = vault.to_code(s)
    assert len(code.split("-")) == 8 and vault.from_code(code) == s
    assert vault.from_code(code.lower().replace("-", " ")) == s
    assert vault.from_code(code.replace("O", "0").replace("I", "1").replace("B", "8")) == s
    wrong = ("A" if code[0] != "A" else "C") + code[1:]
    for bad in (wrong, code[:-1], "", "hello", code + "AAAA"):
        with pytest.raises(vault.VaultError):
            vault.from_code(bad)


# ---- on and off --------------------------------------------------------------------------

def test_nothing_readable_is_left_on_disk(data):
    assert SECRET_TEXT.encode() in on_disk(data["dir"])
    code = turn_on()
    assert engine.is_encrypted() and vault.on()
    raw = on_disk(data["dir"])
    for text in (SECRET_TEXT.encode(), b"zebra", b"trashed file", b"gone.txt", code.encode(), code.replace("-", "").encode()):
        assert text not in raw, text
    assert not any(b"zebra" in p.name.encode() for p in data["dir"].rglob("*"))
    check_all_there(data)
    # New things are encrypted too, in the write-ahead log as well.
    storage.add_message(data["chat"], "user", "fresh kiwi message")
    new = attachments.save_upload("kiwi.png", PNG)
    assert new.path.name == new.id + ".enc" and new.read() == PNG and new.size == len(PNG)
    raw = on_disk(data["dir"])
    assert b"kiwi" not in raw and PNG not in raw


def test_off_again_gives_everything_back(data):
    turn_on()
    vault.disable()
    assert not engine.is_encrypted() and not vault.info() and vault.status()["on"] is False
    check_all_there(data)
    assert not list(upload_dir().glob("*.enc"))
    trash_service.restore(data["trash"])
    assert attachments.get(data["gone"]).read() == b"trashed file"
    restart()
    assert vault.locked() is None
    check_all_there(data)


def test_a_trashed_chat_restored_while_on(data):
    turn_on()
    trash_service.restore(data["trash"])
    att = attachments.get(data["gone"])
    assert att.filename == "gone.txt" and att.read() == b"trashed file"
    attachments.cleanup(att.id)
    assert not list(upload_dir().glob(f"{att.id}*"))


def test_enable_needs_the_end_of_the_code(data):
    with pytest.raises(vault.VaultError, match="Start again"):
        vault.enable("AAAABBBB")
    code = vault.offer()
    for typed in ("", code[-4:], "ZZZZ-ZZZZ"):
        with pytest.raises(vault.VaultError):
            vault.enable(typed)
    assert not engine.is_encrypted() and not vault.info()
    vault.enable(code[-9:].lower())
    with pytest.raises(vault.VaultError, match="already on"):
        vault.offer()


def test_same_file_with_another_id_or_a_flipped_bit_is_refused(data):
    turn_on()
    p = attachments.get(data["att"]).path
    other = p.with_name("00000000-0000-0000-0000-000000000000.enc")
    other.write_bytes(p.read_bytes())
    with pytest.raises(vault.VaultError):
        vault.read_file(other)
    blob = bytearray(p.read_bytes())
    blob[-1] ^= 1
    p.write_bytes(blob)
    with pytest.raises(vault.VaultError):
        vault.read_file(p)


# ---- when something goes wrong ------------------------------------------------------------

def test_no_keyring_means_no_encryption(data, ring):
    from keyring.backends import fail
    keyring.set_keyring(fail.Keyring())
    assert "keyring" in vault.status()["unavailable"]
    with pytest.raises(vault.VaultError):
        vault.offer()
    keyring.set_keyring(ring)
    code = vault.offer()
    ring.broken = True
    with pytest.raises(vault.VaultError):
        vault.enable(code[-9:])
    assert not engine.is_encrypted() and not vault.info()
    check_all_there(data)


def test_failed_check_changes_nothing(data, monkeypatch):
    before = db_path().read_bytes()[:16]

    def bad(*_a):
        raise vault.VaultError("no good")
    monkeypatch.setattr(vault, "_check_copy", bad)
    with pytest.raises(vault.VaultError, match="no good"):
        turn_on()
    assert db_path().read_bytes()[:16] == before and not vault.info() and not engine.has_key()
    assert not (data["dir"] / "zenith.db.convert").exists()
    check_all_there(data)


class PowerCut(BaseException):
    pass


@pytest.mark.parametrize("turning_on", [True, False])
@pytest.mark.parametrize("where", ["before the database", "before the swap", "before the files", "between the files"])
def test_interrupted_and_finished_at_the_next_start(data, monkeypatch, where, turning_on):
    if not turning_on:
        turn_on()

    def cut(*_a, **_k):
        raise PowerCut
    with monkeypatch.context() as m:
        if where == "before the database":
            m.setattr(vault, "_convert_db", cut)
        elif where == "before the swap":
            m.setattr(vault, "_check_copy", cut)
        elif where == "before the files":
            m.setattr(vault, "_convert_files", cut)
        else:
            real, calls = vault.store_upload, []

            def once(*a):
                if calls:
                    raise PowerCut
                calls.append(1)
                return real(*a)
            m.setattr(vault, "store_upload", once)
        # `except Exception` cleanup doesn't run for a PowerCut, as in real life.
        with pytest.raises(PowerCut):
            turn_on() if turning_on else vault.disable()
    vault._working = threading.Lock()
    assert vault.info(), "the plan is on disk before anything changes"
    restart()
    assert vault.locked() is None
    assert engine.is_encrypted() is turning_on and vault.on() is turning_on
    check_all_there(data)
    kinds = {p.suffix == ".enc" for p in upload_dir().iterdir()}
    assert kinds == {turning_on}


def test_waits_for_work_in_progress(data):
    started, done = threading.Event(), []

    def writer():
        with storage._conn() as conn:
            conn.execute("UPDATE conversations SET title = 'slow one' WHERE id = ?", (data["chat"],))
            started.set()
            time.sleep(0.4)
        done.append(1)
    t = threading.Thread(target=writer)
    t.start()
    assert started.wait(5)
    turn_on()
    assert done
    t.join()
    assert storage.get_conversation(data["chat"])["title"] == "slow one"


def test_writes_during_the_change_arrive(data):
    """Threads that keep writing are held back, not failed, and nothing is lost."""
    stop, wrote, errors = threading.Event(), [], []

    def writer(k):
        i = 0
        while not stop.is_set():
            try:
                storage.add_message(data["chat"], "user", f"w{k}-{i}")
                wrote.append(f"w{k}-{i}")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
            i += 1
            time.sleep(0.002)
    threads = [threading.Thread(target=writer, args=(k,)) for k in range(3)]
    for t in threads:
        t.start()
    turn_on()
    time.sleep(0.05)
    vault.disable()
    time.sleep(0.05)
    stop.set()
    for t in threads:
        t.join()
    assert not errors and len(wrote) > 5
    kept = {m["content"] for m in storage.get_messages(data["chat"])}
    assert set(wrote) <= kept


def test_busy_database_gives_up_cleanly(data, monkeypatch):
    conn = engine.connect(check_same_thread=False)
    out: list = []

    def other():
        with pytest.raises(engine.Busy), engine.exclusive(timeout=0.3):
            pass
        out.append("ok")
    t = threading.Thread(target=other)
    t.start()
    t.join()
    conn.close()
    assert out == ["ok"]
    check_all_there(data)


# ---- the key is gone ------------------------------------------------------------------------

def test_locked_until_the_recovery_code_is_entered(data, ring):
    code = turn_on()
    ring.kept.clear()
    restart()
    assert "keyring" in vault.locked()
    with pytest.raises(engine.Locked):
        storage.get_messages(data["chat"])
    with pytest.raises(vault.VaultError, match="other data"):
        vault.unlock(vault.to_code(b"x" * 16))
    assert vault.locked()
    assert vault.unlock(code) is None and vault.locked() is None
    check_all_there(data)
    restart()  # and it's back in the keyring
    assert vault.locked() is None


def test_recovery_code_works_without_a_keyring_or_the_info_file(data, ring):
    code = turn_on()
    (data["dir"] / "encryption.json").unlink()
    ring.broken = True
    restart()
    assert vault.locked()
    assert "next time" in vault.unlock(code)
    check_all_there(data)


def test_api_while_locked(data, ring):
    code = turn_on()
    ring.kept.clear()
    rag_service.reset_conn()
    vault._use(None)
    from app.main import app
    with TestClient(app) as c:
        s = c.get("/api/encryption/status").json()
        assert s["locked"] and s["on"] is True
        r = c.get("/api/conversations")
        assert r.status_code == 423 and r.json()["code"] == "encryption_locked"
        assert c.get("/api/health").status_code != 423  # it may still be 503, without Ollama
        assert c.post("/api/encryption/code").status_code == 423
        assert c.post("/api/encryption/retry").json()["locked"]
        assert c.post("/api/encryption/unlock", json={"code": "nope"}).status_code == 409
        r = c.post("/api/encryption/unlock", json={"code": code})
        assert r.json() == {"locked": None, "warning": None}
        assert app.state.loops
        assert any(x["id"] == data["chat"] for x in c.get("/api/conversations").json())


def test_api_on_and_off(client, ring):
    c = client.post("/api/conversations", json={"title": "x"}).json()
    code = client.post("/api/encryption/offer").json()["code"]
    assert client.post("/api/encryption/enable", json={"typed": "wrongone"}).status_code == 409
    s = client.post("/api/encryption/enable", json={"typed": code[-9:]}).json()
    assert s["on"] is True and s["locked"] is None
    assert client.post("/api/encryption/code").json()["code"] == code
    up = client.post("/api/upload", files={"file": ("a b.txt", b"hello file", "text/plain")}, data={"conversation_id": c["id"]}).json()
    r = client.get(f"/api/attachments/{up['id']}/download")
    assert r.content == b"hello file" and "a%20b.txt" in r.headers["content-disposition"]
    assert client.get("/api/diagnostics/bundle/preview").status_code == 200
    key = client.post("/api/api-keys", json={"name": "k", "scope": "full"})
    if key.status_code == 200:
        token = key.json().get("key") or key.json().get("token")
        assert client.post("/api/encryption/code", headers={"Authorization": f"Bearer {token}"}).status_code == 403
    assert client.post("/api/encryption/disable").json()["on"] is False


def test_old_plain_copies_are_pointed_out(data):
    engine.snapshot(data["dir"] / "zenith.db.before-1.0.0")
    turn_on()
    assert vault.status()["plain_copies"] == ["zenith.db.before-1.0.0"]


# ---- backups ---------------------------------------------------------------------------------

def make_backup() -> bytes:
    from app.api.backup import _build_backup_zip
    return _build_backup_zip()


def restore(client, raw, code=""):
    return client.post("/api/backup/restore", files={"file": ("b.zip", raw, "application/zip")}, data={"confirm": "true", "code": code})


@pytest.fixture
def app_client(data):
    from app.main import app
    with TestClient(app) as c:
        yield c


def test_encrypted_backup_comes_back_on_a_new_computer(app_client, data, ring):
    code = turn_on()
    raw = make_backup()
    assert SECRET_TEXT.encode() not in b"".join(zipfile.ZipFile(io.BytesIO(raw)).read(n) for n in zipfile.ZipFile(io.BytesIO(raw)).namelist())
    vault.disable()
    ring.kept.clear()  # a computer that has never seen this key
    with storage._conn() as conn:
        conn.execute("DELETE FROM messages")
    f = {"file": ("b.zip", raw, "application/zip")}
    rep = app_client.post("/api/backup/inspect", files=f).json()
    assert rep["ok"] is False and rep["needs_code"] is True
    assert app_client.post("/api/backup/inspect", files=f, data={"code": vault.to_code(b"y" * 16)}).json()["needs_code"] is True
    assert restore(app_client, raw).status_code == 400
    assert not engine.is_encrypted()
    rep = app_client.post("/api/backup/inspect", files=f, data={"code": code}).json()
    assert rep["ok"] is True and rep["counts"]["messages"] == 1 and rep["notes"]
    assert restore(app_client, raw, code).status_code == 200
    assert engine.is_encrypted() and vault.code() == code
    check_all_there(data)
    restart()
    assert vault.locked() is None


def test_plain_backup_is_encrypted_on_the_way_in(app_client, data):
    raw = make_backup()
    turn_on()
    assert restore(app_client, raw).status_code == 200
    assert engine.is_encrypted() and all(p.suffix == ".enc" for p in upload_dir().iterdir())
    check_all_there(data)


def test_backup_of_this_computer_needs_no_code(app_client, data):
    turn_on()
    raw = make_backup()
    vault.disable()  # the key stays in the keyring for this
    assert restore(app_client, raw).status_code == 200
    assert engine.is_encrypted()
    check_all_there(data)
    snap = next(data["dir"].glob("backup-before-restore-*"))
    assert engine.looks_encrypted(snap / "zenith.db") is False


def test_restore_that_cant_keep_the_key_changes_nothing(app_client, data, ring):
    code = turn_on()
    raw = make_backup()
    vault.disable()
    ring.broken = True
    assert restore(app_client, raw, code).status_code == 409
    assert not engine.is_encrypted() and not vault.info()
    check_all_there(data)


def test_one_sqlite_library_everywhere():
    """See engine.py: two in one process can corrupt a database."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "app"
    offenders = [str(p.relative_to(root)) for p in root.rglob("*.py") if p.name != "engine.py"
                 and any(line.strip().startswith(("import sqlite3", "from sqlite3")) for line in p.read_text().splitlines())]
    assert offenders == [] and engine.sqlite3.__name__ == "sqlcipher3.dbapi2"

