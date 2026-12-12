"""Tests for `deploy/sync_checkouts.sh` (the timer that feeds Sentinel's indexes).

Red before the fix: the script synced only `~/sentinel/checkouts.list` and exited 2 without
it, so a project registered in `projects.json` (`watch_paths`) but missing from the list was
never fetched. Measured on kruk 2026-12-12: `~/indeks/szambonauci/main` sat 50 commits behind
`origin/main` while the timer logged success for the three checkouts it knew about.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "sync_checkouts.sh"
IDENTITY = ("-c", "user.email=test@example.com", "-c", "user.name=test",
            "-c", "commit.gpgsign=false")


def git(*args, cwd=None):
    subprocess.run(["git", *[str(a) for a in args]], cwd=str(cwd) if cwd else None,
                   check=True, capture_output=True, text=True)


def commit(cwd, *args):
    git(*IDENTITY, *args, cwd=cwd)


def head(clone):
    out = subprocess.run(["git", "-C", str(clone), "rev-parse", "--short", "HEAD"],
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


@pytest.fixture
def env(tmp_path):
    """A throwaway HOME with a bare upstream, two indexing clones and a Sentinel config dir."""
    home = tmp_path / "home"
    (home / "sentinel").mkdir(parents=True)
    upstream = tmp_path / "upstream.git"
    git("init", "-q", "--bare", "--initial-branch=main", upstream)

    work = tmp_path / "work"
    work.mkdir()
    git("init", "-q", "--initial-branch=main", cwd=work)
    (work / "a.txt").write_text("pierwsza\n", encoding="utf-8")
    commit(work, "add", "a.txt")
    commit(work, "commit", "-q", "-m", "first")
    git("remote", "add", "origin", upstream, cwd=work)
    git("push", "-q", "origin", "main", cwd=work)

    clones = {}
    for name in ("projekt", "drugi"):
        clone = home / "indeks" / name / "main"
        clone.parent.mkdir(parents=True)
        git("clone", "-q", "--branch", "main", "--single-branch", upstream, clone)
        clones[name] = clone

    # New commit on the remote, which every clone has to pick up.
    (work / "b.txt").write_text("druga\n", encoding="utf-8")
    commit(work, "add", "b.txt")
    commit(work, "commit", "-q", "-m", "second")
    git("push", "-q", "origin", "main", cwd=work)

    def run(checkouts_list=None, projects=None):
        if checkouts_list is not None:
            (home / "sentinel" / "checkouts.list").write_text(checkouts_list, encoding="utf-8")
        if projects is not None:
            (home / "sentinel" / "projects.json").write_text(json.dumps(projects), encoding="utf-8")
        return subprocess.run(["bash", str(SCRIPT)], env=dict(os.environ, HOME=str(home)),
                              capture_output=True, text=True)

    return {"home": home, "clone": clones["projekt"], "drugi": clones["drugi"], "run": run}


def test_syncs_checkout_listed_only_in_projects_json(env):
    """Registering a project in projects.json is enough: no second list to forget."""
    before = head(env["clone"])
    result = env["run"](projects={"watch_paths": [str(env["clone"])]})
    assert result.returncode == 0, result.stderr
    assert head(env["clone"]) != before, "checkout did not advance: " + result.stdout
    assert (env["clone"] / "b.txt").exists(), "reset --hard did not update the working tree"


def test_works_without_checkouts_list(env):
    """The timer used to exit 2 when the optional list file was missing."""
    result = env["run"](projects={"watch_paths": [str(env["clone"])]})
    assert result.returncode == 0, result.stderr
    assert str(env["clone"]) in result.stdout


def test_list_still_syncs_and_warns_about_paths_missing_from_projects(env):
    """A path kept only in the list is still updated, but the drift is announced."""
    before = head(env["drugi"])
    result = env["run"](checkouts_list=f"{env['drugi']}  # indeks\n",
                        projects={"watch_paths": [str(env["clone"])]})
    assert result.returncode == 0, result.stderr
    assert head(env["drugi"]) != before, "checkout from the list was not synced"
    assert "warning" in result.stderr.lower(), result.stderr
    assert str(env["drugi"]) in result.stderr, result.stderr


def test_working_repository_is_refused(env):
    """`git reset --hard` must never touch a directory the developer edits."""
    working = env["home"] / "repos" / "projekt"
    working.parent.mkdir(parents=True, exist_ok=True)
    git("clone", "-q", env["clone"], working)
    (working / "a.txt").write_text("niezatwierdzona praca\n", encoding="utf-8")
    (working / "brud.py").write_text("pliku nie ma w gicie\n", encoding="utf-8")

    result = env["run"](checkouts_list=f"{working}\n", projects={"watch_paths": [str(env["clone"])]})
    assert result.returncode == 1, "a working repository must be reported as an error"
    assert "refused" in result.stderr, result.stderr
    assert (working / "a.txt").read_text(encoding="utf-8") .strip() == "niezatwierdzona praca", "reset --hard zabrało zmianę"
    assert (working / "brud.py").exists(), "katalog roboczy został nadpisany"


def test_plain_watched_directory_is_skipped_not_fatal(env):
    """Sentinel can index a directory that is not a clone; that must not break the timer."""
    plain = env["home"] / "indeks" / "katalog"
    plain.mkdir(parents=True)
    result = env["run"](projects={"watch_paths": [str(env["clone"]), str(plain)]})
    assert result.returncode == 0, result.stderr
    assert "skipped (no git checkout)" in result.stdout, result.stdout


def test_listed_missing_checkout_is_an_error(env):
    """A path someone put on the list by hand must not be ignored in silence."""
    result = env["run"](checkouts_list=f"{env['home']}/indeks/brak/main\n",
                        projects={"watch_paths": [str(env["clone"])]})
    assert result.returncode == 1
    assert "not a git checkout" in result.stderr, result.stderr


def test_no_sources_is_a_loud_error(env):
    """An empty configuration must not look like a successful run."""
    result = env["run"]()
    assert result.returncode == 2
    assert "no paths to sync" in result.stderr
