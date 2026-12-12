"""Tests for the watchdog handler: new, changed, moved and deleted files.

Red before the fix: `SentinelHandler` implemented `on_modified` only, so a file that
*appeared* after the service started produced no index entry at all (inotify reports
CREATED, not MODIFIED), and a removed file left its points in Qdrant forever.
Measured on kruk 2026-12-12: `scripts/gate.sh` (added in `szambonauci@079cfca`) had no
`file_states` row until a `touch` created one; `qdr-sztab_efemerid` had 191 tracked files
with no row and none of them in `index_failures`.
"""
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


def build_sentinel(tmp_path, state_path):
    """A QdrantSentinel with every external client stubbed and state in a throwaway file."""
    import sentinel
    with patch.object(sentinel, "STATE_DB_PATH", str(state_path)), \
            patch.object(sentinel, "EMBEDDING_API_KEY", "test-key"), \
            patch.object(sentinel, "QdrantClient") as qdrant, \
            patch.object(sentinel, "EmbeddingServiceFactory"), \
            patch.object(sentinel, "OpenVikingClient"):
        obj = sentinel.QdrantSentinel([str(tmp_path)])
    obj.client = qdrant.return_value
    obj.client.collection_exists.return_value = True
    return obj


def event(path, is_directory=False):
    """A watchdog event with the attributes the handler reads."""
    return SimpleNamespace(src_path=str(path), dest_path="", is_directory=is_directory)


def test_created_event_indexes_the_file():
    """A file appearing after startup must reach the index without a restart."""
    import sentinel
    stub = MagicMock(watch_paths=[Path("/proj")])
    handler = sentinel.SentinelHandler(stub)
    path = Path("/proj/nowy/plik.py")
    with patch.object(Path, "is_file", return_value=True):
        handler.on_created(event(path))
    stub.index_file.assert_called_once_with(path, Path("/proj"))


def test_deleted_event_removes_the_file():
    import sentinel
    stub = MagicMock(watch_paths=[Path("/proj")])
    handler = sentinel.SentinelHandler(stub)
    path = Path("/proj/stary/plik.py")
    handler.on_deleted(event(path))
    stub.remove_file.assert_called_once_with(path, Path("/proj"))


def test_moved_event_forgets_source_and_indexes_target(tmp_path):
    import sentinel
    stub = MagicMock(watch_paths=[tmp_path])
    handler = sentinel.SentinelHandler(stub)
    source = tmp_path / "a.py"
    target = tmp_path / "b.py"
    target.write_text("x = 1\n", encoding="utf-8")
    moved = SimpleNamespace(src_path=str(source), dest_path=str(target), is_directory=False)
    handler.on_moved(moved)
    stub.remove_file.assert_called_once_with(source, tmp_path)
    stub.index_file.assert_called_once_with(target, tmp_path)


def test_directory_events_and_foreign_paths_are_ignored():
    import sentinel
    stub = MagicMock(watch_paths=[Path("/proj")])
    handler = sentinel.SentinelHandler(stub)
    with patch.object(Path, "is_file", return_value=True):
        handler.on_created(event(Path("/proj/new_dir"), is_directory=True))
        handler.on_created(event(Path("/inny/plik.py")))
        handler.on_deleted(event(Path("/inny/plik.py")))
    stub.index_file.assert_not_called()
    stub.remove_file.assert_not_called()


def test_debounce_still_applies_to_created_events():
    """Two CREATED events for one path in one burst must not double-embed the file."""
    import sentinel
    stub = MagicMock(watch_paths=[Path("/proj")])
    handler = sentinel.SentinelHandler(stub)
    path = Path("/proj/plik.py")
    with patch.object(Path, "is_file", return_value=True):
        handler.on_created(event(path))
        handler.on_created(event(path))
    assert stub.index_file.call_count == 1


def test_remove_file_clears_points_and_state(tmp_path):
    """`remove_file` deletes the Qdrant points for the path and both state tables."""
    import sentinel
    root = tmp_path / "projekt"
    root.mkdir()
    victim = root / "modul" / "plik.py"
    victim.parent.mkdir(parents=True)
    victim.write_text("print('bylo')\n", encoding="utf-8")
    state = tmp_path / "sentinel_state.db"
    s = build_sentinel(root, state)

    rel = "modul/plik.py"
    with patch.object(sentinel, "STATE_DB_PATH", str(state)):
        with sentinel.state_db() as conn:
            conn.execute("INSERT OR REPLACE INTO file_states (file_path, hash, last_indexed, collection_name) VALUES (?,?,?,?)",
                         (str(victim), "hash", time.time(), "qdr-projekt"))
            conn.execute("INSERT INTO ov_mappings (qdrant_id, ov_resource_id, file_path) VALUES (?,?,?)",
                         ("id-1", "ov-1", rel))

        assert s.remove_file(victim, root.resolve()) is True

        selector = s.client.delete.call_args.kwargs["points_selector"]
        condition = selector.must[0]
        assert condition.key == "file_path"
        assert condition.match.value == rel, "must match the payload path, which is relative"

        conn = sentinel.connect_state(str(state))
        try:
            assert conn.execute("SELECT COUNT(*) FROM file_states").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM ov_mappings").fetchone()[0] == 0
        finally:
            conn.close()


def test_remove_file_of_foreign_path_is_refused(tmp_path):
    import sentinel
    root = tmp_path / "projekt"
    root.mkdir()
    s = build_sentinel(root, tmp_path / "sentinel_state.db")
    assert s.remove_file(Path("/calc.sh"), root.resolve()) is False
    s.client.delete.assert_not_called()


def test_created_file_that_fails_is_queued_for_retry(tmp_path):
    """The watchdog path must use the retry queue from #3, not drop the file silently."""
    import sentinel
    root = tmp_path / "projekt"
    root.mkdir()
    state = tmp_path / "sentinel_state.db"
    s = build_sentinel(root, state)
    new = root / "nowy.py"
    new.write_text("print('nowy')\n", encoding="utf-8")
    s.embedding_service = MagicMock()
    s.embedding_service.embed_batch.side_effect = RuntimeError("endpoint 503")
    handler = sentinel.SentinelHandler(s)
    with patch.object(sentinel, "STATE_DB_PATH", str(state)):
        handler.on_created(event(new))
        assert str(new) in s.pending_failures
        assert [r[0] for r in s.load_failures()] == [str(new)]


def test_delete_then_create_in_one_burst_still_indexes(tmp_path):
    """A path removed and re-added immediately must not fall through the debounce.

    Red before the fix: the debounce was keyed by path only, so the CREATED event that
    followed DELETED within 5 s was dropped and the file lost its index entry. `git reset
    --hard` (run every 5 minutes by the sync timer) does exactly this to files it rewrites.
    """
    import sentinel
    stub = MagicMock(watch_paths=[tmp_path])
    handler = sentinel.SentinelHandler(stub)
    path = tmp_path / "plik.py"
    with patch.object(Path, "exists", return_value=False), patch.object(Path, "is_file", return_value=True):
        handler.on_deleted(event(path))
        handler.on_created(event(path))
    stub.remove_file.assert_called_once_with(path, tmp_path)
    assert stub.index_file.call_count == 1, "the recreated file was swallowed by the debounce"


def test_recreated_file_keeps_its_entry_when_delete_arrives_late(tmp_path):
    """If the file is back by the time DELETED is handled, keep the entry instead of dropping it."""
    import sentinel
    stub = MagicMock(watch_paths=[tmp_path])
    handler = sentinel.SentinelHandler(stub)
    path = tmp_path / "plik.py"
    with patch.object(Path, "exists", return_value=True):
        handler.on_deleted(event(path))
    stub.remove_file.assert_not_called()
    stub.index_file.assert_called_once_with(path, tmp_path)
