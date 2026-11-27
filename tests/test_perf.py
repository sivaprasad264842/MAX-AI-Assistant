"""Caches added for performance must stay consistent with the data on disk."""
import json
import os
import time

import numpy as np

from memory.store import Store


def test_vector_cache_appends_instead_of_reloading(tmp_path):
    s = Store(tmp_path / "m.db")
    s.add_memory("fact", "a", np.array([1, 0, 0], dtype=np.float32))
    ids, _, _, mat = s.vectors()  # builds the cache
    assert ids and mat.shape == (1, 3)
    calls = []
    real_execute = s.db.execute

    class Spy:
        def __getattr__(self, n):
            return getattr(s.db_real, n)

        def execute(self, sql, *a):
            calls.append(sql)
            return real_execute(sql, *a)

    s.db_real, s.db = s.db, Spy()
    s.add_memory("exchange", "b", np.array([0, 1, 0], dtype=np.float32), conv_id="c1")
    ids2, kinds2, convs2, mat2 = s.vectors()
    assert not any("SELECT id,kind,conv_id,embedding" in c for c in calls), "cache was reloaded from SQLite"
    s.db = s.db_real
    # identical to a cold reload
    s._vec_cache = None
    cold = s.vectors()
    assert ids2 == cold[0] and kinds2 == cold[1] and convs2 == cold[2]
    assert np.array_equal(mat2, cold[3])


def test_vector_cache_still_invalidates_on_delete_and_update(tmp_path):
    s = Store(tmp_path / "m.db")
    a = s.add_memory("fact", "a", np.array([1, 0], dtype=np.float32))
    s.add_memory("fact", "b", np.array([0, 1], dtype=np.float32))
    s.vectors()
    s.delete_memory(a)
    assert s.vectors()[0] == [a + 1]
    s.update_memory(a + 1, "b2", np.array([1, 1], dtype=np.float32))
    assert np.array_equal(s.vectors()[3], np.array([[1, 1]], dtype=np.float32))


def test_vector_cache_skips_mismatched_dimension(tmp_path):
    s = Store(tmp_path / "m.db")
    s.add_memory("fact", "a", np.array([1, 0], dtype=np.float32))
    s.vectors()
    s.add_memory("fact", "b", np.array([1, 0, 0], dtype=np.float32))  # embedding model changed
    assert s.vectors()[3].shape == (1, 2)


def test_conversation_indexes_exist(tmp_path):
    s = Store(tmp_path / "m.db")
    names = {r[0] for r in s.db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_conv_updated", "idx_conv_channel_device"} <= names
    plan = " ".join(r[-1] for r in s.db.execute(
        "EXPLAIN QUERY PLAN SELECT id FROM conversations ORDER BY updated DESC LIMIT 100"))
    assert "idx_conv_updated" in plan


def test_gallery_meta_cache_refreshes_when_sidecar_changes(cfg):
    from core.app import Max

    app = Max(cfg, with_voice=False)
    d = app.jobs.images_dir
    (d / "a.png").write_bytes(b"png")
    side = d / "a.json"
    side.write_text(json.dumps({"prompt": "old"}), encoding="utf-8")
    assert app.jobs.list_images()[0]["prompt"] == "old"
    side.write_text(json.dumps({"prompt": "new"}), encoding="utf-8")
    later = time.time() + 5
    os.utime(side, (later, later))
    assert app.jobs.list_images()[0]["prompt"] == "new"
    side.unlink()
    assert app.jobs.list_images()[0]["prompt"] == ""
    app.store.close()
