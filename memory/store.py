"""SQLite storage for conversations, messages and memories (facts + past exchanges)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations(
  id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT 'New chat', channel TEXT NOT NULL DEFAULT 'text',
  device TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL,
  summary TEXT NOT NULL DEFAULT '', summarized_upto INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, conv_id TEXT NOT NULL, role TEXT NOT NULL,
  content TEXT NOT NULL, meta TEXT, created REAL NOT NULL,
  FOREIGN KEY(conv_id) REFERENCES conversations(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conv_id, id);
CREATE TABLE IF NOT EXISTS memories(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, text TEXT NOT NULL,
  conv_id TEXT, created REAL NOT NULL, embedding BLOB);
CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind);
CREATE INDEX IF NOT EXISTS idx_conv_updated ON conversations(updated);
CREATE INDEX IF NOT EXISTS idx_conv_channel_device ON conversations(channel, device, updated);
"""


@dataclass
class Message:
    id: int
    conv_id: str
    role: str
    content: str
    meta: dict[str, Any]
    created: float


@dataclass
class MemoryItem:
    id: int
    kind: str
    text: str
    created: float


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=15)
        self.db.row_factory = sqlite3.Row
        with self._lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.executescript(SCHEMA)
            self.db.commit()
        self._vec_cache: tuple[list[int], list[str], list[str], np.ndarray] | None = None

    def close(self) -> None:
        with self._lock:
            self.db.close()

    # ---- conversations ---------------------------------------------------
    def create_conversation(self, title: str = "New chat", channel: str = "text", device: str = "") -> str:
        cid = uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            self.db.execute(
                "INSERT INTO conversations(id,title,channel,device,created,updated) VALUES(?,?,?,?,?,?)",
                (cid, title, channel, device, now, now),
            )
            self.db.commit()
        return cid

    def get_conversation(self, cid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.db.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
        return dict(row) if row else None

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.db.execute(
                "SELECT id,title,channel,device,created,updated FROM conversations ORDER BY updated DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def latest_conversation(self, channel: str, device: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.db.execute(
                "SELECT * FROM conversations WHERE channel=? AND device=? ORDER BY updated DESC LIMIT 1",
                (channel, device),
            ).fetchone()
        return dict(row) if row else None

    def rename_conversation(self, cid: str, title: str) -> None:
        with self._lock:
            self.db.execute("UPDATE conversations SET title=? WHERE id=?", (title[:80], cid))
            self.db.commit()

    def delete_conversation(self, cid: str) -> bool:
        with self._lock:
            cur = self.db.execute("DELETE FROM conversations WHERE id=?", (cid,))
            self.db.execute("DELETE FROM messages WHERE conv_id=?", (cid,))
            # Recall snippets made from this chat go too, or a deleted chat could resurface in later answers.
            # Facts the user asked MAX to remember are kept (they're managed in Settings > Memory).
            gone = self.db.execute("DELETE FROM memories WHERE kind='exchange' AND conv_id=?", (cid,)).rowcount
            self.db.commit()
            if gone:
                self._vec_cache = None
        return cur.rowcount > 0

    def set_summary(self, cid: str, summary: str, upto_id: int) -> None:
        with self._lock:
            self.db.execute(
                "UPDATE conversations SET summary=?, summarized_upto=? WHERE id=?", (summary, upto_id, cid)
            )
            self.db.commit()

    # ---- messages --------------------------------------------------------
    def add_message(self, cid: str, role: str, content: str, meta: dict[str, Any] | None = None) -> int:
        now = time.time()
        with self._lock:
            cur = self.db.execute(
                "INSERT INTO messages(conv_id,role,content,meta,created) VALUES(?,?,?,?,?)",
                (cid, role, content, json.dumps(meta) if meta else None, now),
            )
            self.db.execute("UPDATE conversations SET updated=? WHERE id=?", (now, cid))
            self.db.commit()
            return int(cur.lastrowid or 0)

    def get_messages(self, cid: str, after_id: int = 0, limit: int | None = None) -> list[Message]:
        if limit is None:
            q = "SELECT * FROM messages WHERE conv_id=? AND id>? ORDER BY id"
            args: tuple[Any, ...] = (cid, after_id)
        else:  # the newest `limit` messages, returned oldest first
            q = ("SELECT * FROM (SELECT * FROM messages WHERE conv_id=? AND id>? ORDER BY id DESC LIMIT ?) "
                 "ORDER BY id")
            args = (cid, after_id, limit)
        with self._lock:
            rows = self.db.execute(q, args).fetchall()
        return [
            Message(r["id"], r["conv_id"], r["role"], r["content"], json.loads(r["meta"]) if r["meta"] else {}, r["created"])
            for r in rows
        ]

    def count_messages_after(self, cid: str, after_id: int) -> int:
        with self._lock:
            return int(self.db.execute(
                "SELECT COUNT(*) FROM messages WHERE conv_id=? AND id>?", (cid, after_id)
            ).fetchone()[0])

    # ---- chat history search ---------------------------------------------
    def search_messages(self, terms: list[str], since: float = 0.0, limit: int = 60) -> list[dict[str, Any]]:
        """User/assistant messages containing any of the terms, newest first, with their chat's title."""
        terms = [t for t in terms if t][:8]
        if not terms:
            return []
        like = " OR ".join(["m.content LIKE ? ESCAPE '!'"] * len(terms))
        esc = ["%" + t.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%" for t in terms]
        with self._lock:
            rows = self.db.execute(
                "SELECT m.conv_id, m.role, m.content, m.created, c.title, c.updated FROM messages m "
                "JOIN conversations c ON c.id = m.conv_id "
                f"WHERE m.role IN ('user','assistant') AND m.created >= ? AND ({like}) "
                "ORDER BY m.id DESC LIMIT ?", (since, *esc, limit)).fetchall()
        return [dict(r) for r in rows]

    def conversations_since(self, since: float, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.db.execute(
                "SELECT c.id, c.title, c.created, c.updated, c.summary, c.channel, "
                "(SELECT COUNT(*) FROM messages m WHERE m.conv_id = c.id AND m.role IN ('user','assistant')) AS n "
                "FROM conversations c WHERE c.updated >= ? ORDER BY c.updated DESC LIMIT ?", (since, limit)).fetchall()
        return [dict(r) for r in rows if r["n"]]

    # ---- memories --------------------------------------------------------
    def add_memory(self, kind: str, text: str, embedding: np.ndarray | None, conv_id: str | None = None) -> int:
        blob = embedding.astype(np.float32).tobytes() if embedding is not None else None
        with self._lock:
            cur = self.db.execute(
                "INSERT INTO memories(kind,text,conv_id,created,embedding) VALUES(?,?,?,?,?)",
                (kind, text, conv_id, time.time(), blob),
            )
            self.db.commit()
            mid = int(cur.lastrowid or 0)
            self._append_vector(mid, kind, conv_id, embedding)
            return mid

    def _append_vector(self, mid: int, kind: str, conv_id: str | None, embedding: np.ndarray | None) -> None:
        """Add one row to the recall cache instead of dropping it: every chat turn stores an exchange, and
        reloading every embedding from SQLite on the next turn made recall O(all memories) per turn."""
        c = self._vec_cache
        if c is None or embedding is None:
            return
        v = embedding.astype(np.float32).reshape(1, -1)
        ids, kinds, convs, mat = c
        if len(ids) and mat.shape[1] != v.shape[1]:
            return  # mismatched model; vectors() skips it too
        self._vec_cache = ([*ids, mid], [*kinds, kind], [*convs, conv_id or ""],
                           np.vstack([mat, v]) if len(ids) else v)

    def update_memory(self, mid: int, text: str, embedding: np.ndarray | None) -> None:
        blob = embedding.astype(np.float32).tobytes() if embedding is not None else None
        with self._lock:
            self.db.execute("UPDATE memories SET text=?, embedding=?, created=? WHERE id=?", (text, blob, time.time(), mid))
            self.db.commit()
            self._vec_cache = None

    def list_memories(self, kind: str = "fact") -> list[MemoryItem]:
        with self._lock:
            rows = self.db.execute("SELECT id,kind,text,created FROM memories WHERE kind=? ORDER BY id", (kind,)).fetchall()
        return [MemoryItem(r["id"], r["kind"], r["text"], r["created"]) for r in rows]

    def delete_memory(self, mid: int) -> bool:
        with self._lock:
            cur = self.db.execute("DELETE FROM memories WHERE id=?", (mid,))
            self.db.commit()
            self._vec_cache = None
        return cur.rowcount > 0

    def vectors(self) -> tuple[list[int], list[str], list[str], np.ndarray]:
        """(ids, kinds, conv_ids, matrix) for all memories with embeddings. Cached until the next write."""
        with self._lock:
            if self._vec_cache is not None:
                return self._vec_cache
            rows = self.db.execute(
                "SELECT id,kind,conv_id,embedding FROM memories WHERE embedding IS NOT NULL").fetchall()
            ids, kinds, convs, vecs = [], [], [], []
            dim = None
            for r in rows:
                v = np.frombuffer(r["embedding"], dtype=np.float32)
                if dim is None:
                    dim = v.shape[0]
                if v.shape[0] != dim:
                    continue  # embedding model changed; skip mismatched rows
                ids.append(r["id"])
                kinds.append(r["kind"])
                convs.append(r["conv_id"] or "")
                vecs.append(v)
            mat = np.vstack(vecs) if vecs else np.zeros((0, 1), dtype=np.float32)
            self._vec_cache = (ids, kinds, convs, mat)
            return self._vec_cache

    def memory_texts(self, ids: list[int]) -> dict[int, str]:
        if not ids:
            return {}
        with self._lock:
            rows = self.db.execute(
                f"SELECT id,text FROM memories WHERE id IN ({','.join('?' * len(ids))})", ids
            ).fetchall()
        return {r["id"]: r["text"] for r in rows}

    def backup_to(self, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            target = sqlite3.connect(str(dest))
            try:
                self.db.backup(target)
                ok = target.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                target.close()
        if ok != "ok":  # a backup that can't be restored is worse than none: say so loudly
            dest.unlink(missing_ok=True)
            raise RuntimeError(f"backup failed integrity check: {ok}")
