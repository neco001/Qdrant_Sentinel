# CHANGELOG

## [2026-12-12] Sync checkoutów czyta projects.json, nie tylko checkouts.list

**Problem.** Timer `qdrant-sentinel-sync` przechodził po `~/sentinel/checkouts.list` i wychodził
z kodem 2, gdy pliku nie było. Lista jest duplikatem `watch_paths` z `projects.json`, a projekt
pominięty w niej nigdy nie był fetchowany — indeks stał na starym commicie bez żadnego błędu.
Pomiar 12.12.2026 na kruk: `~/indeks/szambonauci/main` 50 commitów za `origin/main`, timer
„success” dla trzech znanych checkoutów, `ostatni zapis 6 h temu`.

**Zmiana.** Skrypt bierze ścieżki z `projects.json` (`watch_paths`) i z `checkouts.list` (unia,
lista = opcjonalny nadpisanie), ostrzega gdy lista ma coś, czego nie ma w `watch_paths`,
odmawia resetu katalogów pod `~/repos`, `~/worktrees`, `.claude/worktrees`, a katalog bez `.git`
pominięty z `watch_paths` traktuje jako informację, nie błąd.

**Testy.** `tests/test_sync_checkouts.py` (7 przypadków, 6 czerwonych na poprzedniej wersji).
