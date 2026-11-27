"""A human-readable index of every chat: <data>/memory/chat_index.md (headline, date, size, summary).

The chats themselves live in the SQLite database; this file is for you to skim or search with any editor.
MAX finds old topics with the search_past_chats tool, which reads the database directly.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from memory.store import Store


def write_chat_index(store: Store, path: Path) -> int:
    convs = store.conversations_since(0, limit=100_000)
    lines = ["# MAX chat index", "",
             f"Every conversation, newest first. Updated {time.strftime('%d %b %Y %H:%M')}. "
             "Ask MAX \"what did we talk about <topic>?\" to search them.", ""]
    day = None
    for c in convs:
        d = time.strftime("%A %d %B %Y", time.localtime(c["updated"]))
        if d != day:
            lines += ["", f"## {d}", ""]
            day = d
        title = c["title"].replace("\n", " ").strip() or "Chat"
        lines.append(f"- **{title}** — {time.strftime('%H:%M', time.localtime(c['updated']))}, "
                     f"{c['n']} messages, {c['channel']} (`{c['id']}`)")
        if c.get("summary"):
            lines.append(f"  - {c['summary'][:400].replace(chr(10), ' ')}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return len(convs)
