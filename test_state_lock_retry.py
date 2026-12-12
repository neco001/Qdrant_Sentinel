"""Tests for the state database access and the retry queue (#2).

Red before the fix: with `delete` journaling and no busy timeout, a writer that
meets a foreign exclusive transaction raises `database is locked`, the state row is
never written and the watchdog never revisits an unchanged file — so files quietly
disappear from the index. Measured on kruk (Python 3.12.3, 20 threads, 200 files,
6 s foreign transaction): 198/200 rows before the fix, 200/200 after.
"""
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture
def state_path(tmp_path):
    """Path of a throwaway state database, wired into the module under test."""
    import sentinel
    path = str(tmp_path / "sentinel_state.db")
    with patch.object(sentinel, "STATE_DB_PATH", path):
        yield path


def make_sentinel(state_path, watch_root):
    """A QdrantSentinel with every external client replaced by a stub."""
    import sentinel
    with patch.object(sentinel, "EMBEDDING_API_KEY", "test-key"), \
            patch.object(sentinel, "QdrantClient") as qdrant, \
            patch.object(sentinel, "EmbeddingServiceFactory") as factory, \
            patch.object(sentinel, "OpenVikingClient"):
        obj = sentinel.QdrantSentinel([str(watch_root)])
    obj.embedding_service = factory.create.return_value
    obj.client = qdrant.return_value
    obj.client.collection_exists.return_value = True
    return obj


def test_state_db_uses_wal_and_busy_timeout(state_path):
    """The state connection must survive a lock held by someone else."""
    import sentinel
    conn = sentinel.connect_state(state_path)
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == int(
            sentinel.STATE_BUSY_TIMEOUT_SECONDS * 1000
        )
    finally:
        conn.close()


def test_state_db_closes_connections(state_path):
    """`with sqlite3.connect()` commits but does not close; leaked connections keep locks."""
    import sentinel
    for _ in range(50):
        with sentinel.state_db(state_path) as conn:
            conn.execute("SELECT 1")
    fd_dir = Path(f"/proc/{os.getpid()}/fd")
    if not fd_dir.is_dir():
        pytest.skip("no /proc on this platform")
    def targets():
        """Descriptors pointing at the state database (other fds may close mid-scan)."""
        found = []
        for link in fd_dir.iterdir():
            try:
                found.append(os.readlink(link))
            except OSError:
                continue
        return found

    leaked = [t for t in targets() if t.startswith(str(state_path))]
    assert leaked == [], f"{len(leaked)} state connections leaked"


def test_concurrent_writes_lose_nothing_against_foreign_lock(state_path):
    """20 worker threads plus a foreign writer holding the database: every row lands."""
    import sentinel
    conn = sentinel.connect_state(state_path)
    conn.execute("""CREATE TABLE IF NOT EXISTS file_states (
        file_path TEXT PRIMARY KEY, hash TEXT, last_indexed REAL, collection_name TEXT)""")
    conn.commit()
    conn.close()

    blocker_stop = threading.Event()

    def hold_exclusive():
        """Stand-in for any other writer on this database (watchdog, TOML/gitignore pass,
        gh-history sync, rebuild) that keeps its transaction longer than 5 s did in production."""
        other = sqlite3.connect(state_path, timeout=1.0)
        try:
            other.execute("BEGIN EXCLUSIVE")
            other.execute("INSERT OR REPLACE INTO file_states VALUES ('blokada','h',0,'qdr-x')")
            blocker_stop.wait(3.0)
            other.commit()
        finally:
            other.close()

    holder = threading.Thread(target=hold_exclusive, daemon=True)
    holder.start()
    time.sleep(0.2)  # make sure the exclusive transaction is open before the pool starts

    def write(i):
        with sentinel.state_db(state_path) as worker_conn:
            worker_conn.execute(
                "INSERT OR REPLACE INTO file_states (file_path, hash, last_indexed, collection_name) VALUES (?,?,?,?)",
                (f"/tmp/f{i}.py", f"hash{i}", time.time(), "qdr-test"),
            )

    errors = []
    with ThreadPoolExecutor(max_workers=20) as pool:
        futures = [pool.submit(write, i) for i in range(120)]
        for f in futures:
            try:
                f.result()
            except sqlite3.OperationalError as err:
                errors.append(str(err))

    blocker_stop.set()
    holder.join(timeout=5)

    conn = sentinel.connect_state(state_path)
    try:
        rows = conn.execute("SELECT COUNT(*) FROM file_states WHERE collection_name='qdr-test'").fetchone()[0]
    finally:
        conn.close()
    assert errors == [], f"database is locked raised {len(errors)} times"
    assert rows == 120, f"lost {120 - rows} state rows"


def test_chunk_text_splits_lines_over_the_chunk_size(tmp_path):
    """A minified line must not become one chunk bigger than the model's context."""
    import sentinel
    long_line = "x" * 5000
    chunks = sentinel.QdrantSentinel.chunk_text(MagicMock(), long_line, chunk_size=1000)
    assert chunks, "no chunks produced"
    assert max(len(c) for c in chunks) <= 1000, [len(c) for c in chunks]
    assert "".join(chunks).replace("\n", "") == long_line


def test_failed_file_is_queued_and_cleared_after_retry(tmp_path, state_path):
    """A lock error must not end the file's life: it is queued, retried, then forgotten."""
    import sentinel
    root = tmp_path / "proj"
    root.mkdir()
    victim = root / "a.py"
    victim.write_text("print('hello')\n", encoding="utf-8")
    s = make_sentinel(state_path, root)

    failures = []

    def locked(batch):
        raise sqlite3.OperationalError("database is locked")

    s.embedding_service.embed_batch.side_effect = locked
    assert s.index_file(victim, root) is False
    queued = s.load_failures()
    assert [row[0] for row in queued] == [str(victim)], queued
    assert str(victim) in s.pending_failures
    assert sentinel.index_failure_counts(state_path, readonly=True) == {"qdr-proj": 1}

    # The transient cause is gone; the retry pass must finish the job and clear the queue.
    s.embedding_service.embed_batch.side_effect = None
    s.embedding_service.embed_batch.return_value = [[0.0] * s.VECTOR_SIZE for _ in range(50)]
    outcome = s.retry_failures({str(victim): root})
    assert outcome["retried"] >= 1
    assert outcome["still_failing"] == 0
    assert s.load_failures() == []
    conn = sentinel.connect_state(state_path)
    try:
        rows = conn.execute("SELECT hash FROM file_states WHERE file_path = ?", (str(victim),)).fetchall()
    finally:
        conn.close()
    assert rows, "retry did not write the state row"


def test_index_failure_counts_on_database_without_the_table(state_path):
    """A state database from before #2 has no queue table: report zero, do not crash."""
    import sentinel
    legacy = str(Path(state_path).with_name("legacy.db"))
    conn = sqlite3.connect(legacy)
    conn.execute("CREATE TABLE file_states (file_path TEXT PRIMARY KEY, hash TEXT, last_indexed REAL, collection_name TEXT)")
    conn.commit()
    conn.close()
    assert sentinel.index_failure_counts(legacy, readonly=True) == {}


def test_up_to_date_file_clears_its_failure(tmp_path, state_path):
    """A file whose hash already matches the index is consistent: drop it from the queue."""
    import sentinel
    root = tmp_path / "proj"
    root.mkdir()
    good = root / "b.py"
    good.write_text("x = 1\n", encoding="utf-8")
    s = make_sentinel(state_path, root)
    s._record_failure(good, "qdr-proj", "sqlite3.OperationalError: database is locked")
    assert s.load_failures()

    s.embedding_service.embed_batch.return_value = [[0.0] * s.VECTOR_SIZE for _ in range(50)]
    conn = sentinel.connect_state(state_path)
    try:
        conn.execute("INSERT OR REPLACE INTO file_states (file_path, hash, last_indexed, collection_name) VALUES (?,?,?,?)",
                     (str(good), s.get_file_hash(good), time.time(), "qdr-proj"))
        conn.commit()
    finally:
        conn.close()

    assert s.index_file(good, root) is True
    assert s.load_failures() == []
