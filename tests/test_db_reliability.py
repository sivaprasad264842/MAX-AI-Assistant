"""Database reliability: concurrent writers, deletion, verified backups and the documented restore."""
import shutil
import sqlite3
import threading

import numpy as np

from memory.store import Store


def test_concurrent_writers_lose_nothing(tmp_path):
    s = Store(tmp_path / "m.db")
    convs = [s.create_conversation(device=f"d{i}") for i in range(8)]
    errors = []

    def writer(cid: str) -> None:
        try:
            for n in range(200):
                s.add_message(cid, "user", f"{cid} message {n}")
                if n % 50 == 0:
                    s.add_memory("exchange", f"{cid} {n}", np.ones(4, dtype=np.float32), conv_id=cid)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(c,)) for c in convs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    for c in convs:
        msgs = s.get_messages(c)
        assert len(msgs) == 200
        assert [m.content for m in msgs] == [f"{c} message {n}" for n in range(200)]  # order kept, nothing mixed
    assert len(s.vectors()[0]) == 8 * 4
    assert s.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_deleting_a_chat_removes_its_recall_memories_but_keeps_facts(tmp_path):
    s = Store(tmp_path / "m.db")
    keep, drop = s.create_conversation(), s.create_conversation()
    s.add_memory("exchange", "secret from deleted chat", np.ones(3, dtype=np.float32), conv_id=drop)
    s.add_memory("exchange", "from kept chat", np.ones(3, dtype=np.float32), conv_id=keep)
    s.add_memory("fact", "User's sister is Anu", np.ones(3, dtype=np.float32), conv_id=drop)
    s.vectors()  # warm the cache so we also check it is invalidated
    assert s.delete_conversation(drop)
    texts = {r[0] for r in s.db.execute("SELECT text FROM memories")}
    assert texts == {"from kept chat", "User's sister is Anu"}
    assert len(s.vectors()[0]) == 2
    assert s.get_messages(drop) == []


def test_backup_is_verified_and_documented_restore_works(tmp_path):
    live = tmp_path / "data" / "max.db"
    s = Store(live)
    cid = s.create_conversation(title="before backup")
    s.add_message(cid, "user", "hello")
    s.add_memory("fact", "User owns a cat", np.ones(3, dtype=np.float32))
    backup = tmp_path / "backups" / "max_1.db"
    s.backup_to(backup)
    assert backup.exists()
    # things go wrong after the backup
    s.delete_conversation(cid)
    s.db.execute("DELETE FROM memories")
    s.db.commit()
    s.close()
    # docs/SETUP.md: "stop MAX and copy backups\max_<date>.db over data\max.db"
    for extra in ("-wal", "-shm"):
        (live.parent / f"max.db{extra}").unlink(missing_ok=True)
    shutil.copy2(backup, live)
    r = Store(live)
    assert r.get_conversation(cid)["title"] == "before backup"
    assert [m.content for m in r.get_messages(cid)] == ["hello"]
    assert [m.text for m in r.list_memories("fact")] == ["User owns a cat"]


def test_backup_that_fails_integrity_check_is_removed(tmp_path, monkeypatch):
    s = Store(tmp_path / "m.db")
    dest = tmp_path / "b.db"
    real = sqlite3.connect

    class Corrupt(sqlite3.Connection):
        def execute(self, sql, *a):
            if "integrity_check" in sql:
                return super().execute("SELECT 'page 3 is never used'")
            return super().execute(sql, *a)

    monkeypatch.setattr(sqlite3, "connect", lambda p, *a, **k: real(p, *a, factory=Corrupt, **k))
    try:
        s.backup_to(dest)
        raise AssertionError("expected failure")
    except RuntimeError as e:
        assert "integrity" in str(e)
    assert not dest.exists()
