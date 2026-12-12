# Running Sentinel on Linux (systemd user service)

Sentinel should run on **one** machine, next to Qdrant. Several instances would pay for
embeddings several times and write the same points to the same collections.

## Install

```bash
git clone https://github.com/neco001/Qdrant_Sentinel.git ~/sentinel && cd ~/sentinel
uv sync --no-dev
cp projects.json.example projects.json        # watch_paths: the checkouts below
cp deploy/checkouts.list.example checkouts.list
# put QDRANT_URL / EMBEDDING_* into ~/sentinel/.env (mode 0600)

mkdir -p ~/.config/systemd/user
cp deploy/systemd/*.service deploy/systemd/*.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now qdrant-sentinel-sync.timer qdrant-sentinel.service
loginctl enable-linger "$USER"                # start at boot, without logging in
```

## Dedicated checkouts

Sentinel indexes whatever lies in a watched directory, so do not point it at a working tree.
Create a clean clone per project/branch (`git clone --branch main --single-branch ...`) and add
it to `projects.json` (`watch_paths`). The timer pulls new commits every 5 minutes and Sentinel
re-indexes the changed files.

The timer reads `watch_paths`, so registering a project there is enough. `checkouts.list`
(`SENTINEL_CHECKOUTS`) is an optional extra list - use it only for a checkout that has no
`projects.json` entry. Paths under `~/repos`, `~/worktrees` or `.claude/worktrees` are refused:
the timer runs `git reset --hard` and must never reach a repository someone edits.

Until 2026-12-12 the two lists had to be maintained by hand and the script exited 2 without
`checkouts.list`; a project missing there stayed frozen (szambonauci: 50 commits behind, timer
green, `qdrant-find` serving a stale index). Tests: `tests/test_sync_checkouts.py`.

The collection name is derived from the directory name; for `<project>/main`
or `<project>/develop` it is `qdr-<project>`.

## Adding a project

1. Clone it into a dedicated directory.
2. Add the path to `projects.json` (`watch_paths`).
3. `systemctl --user restart qdrant-sentinel`

## Operating

```bash
systemctl --user status qdrant-sentinel.service
journalctl --user -u qdrant-sentinel.service -f
systemctl list-timers --user | grep sentinel
```

## Known behaviour

- The first scan of a large repository takes hours (embedding calls are the bottleneck).
- During a big scan the log can show `database is locked` for single files (the state DB is
  written from many threads). Those files are not recorded as indexed; restart the service
  after the scan finishes and they are picked up again.
