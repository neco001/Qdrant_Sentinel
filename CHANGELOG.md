# CHANGELOG

## [2026-12-12] Debounce watchdoga liczy się co do akcji, nie tylko co do ścieżki

**Problem (wprowadzone w #7).** `_should_skip` używał klucza `{ścieżka: czas}`, więc para
zdarzeń DELETED → CREATED dla tej samej ścieżki w oknie 5 s wykonywała tylko usunięcie: wpis
`file_states` znikał i nic go nie przywracało. Tak robi `git reset --hard` z timera sync, gdy
nadpisuje plik (unlink + create). Pomiar na kruk: `mv probe.py .swp; mv .swp probe.py` → wiersz
`1 → 0` i cisza przez 30 s, plik na dysku jest. To samo zjadło `.gitignore` w
`qdr-sztab_efemerid` i `qdr-ai2b2c` (Sentinel dopisuje do niego, więc reset go nadpisuje).

**Zmiana.** Klucz to `(ścieżka, akcja)` — powtórzone CREATED nadal się zbija, ale DELETED nie
anuluje CREATED. Dodatkowo `_remove` sprawdza, czy plik już wrócił: jeśli tak, zamiast kasować
wpoście re-indeksuje (`index_file` i tak pomija ścieżkę o tym samym hashu).

**Testy.** `tests/test_watchdog_events.py`: 10 przypadków, dwa nowe (`delete_then_create`
i `recreated_file_keeps_its_entry`) czerwone na wersji z #7.

## [2026-12-12] Watchdog: pliki utworzone i usunięte też trafiają do indeksu

**Problem.** `SentinelHandler` obsługiwał wyłącznie `on_modified`. inotify zgłasza pojawienie
się pliku jako CREATED, więc plik dodany po starcie usługi nie wchodził do indeksu **aż do
restartu** — bez błędu, bez wpisu w `index_failures`, po prostu niewidoczny w `qdrant-find`.
Pomiar na kruk 12.12.2026: w `qdr-sztab_efemerid` 191 trackowanych plików bez wiersza w
`file_states` (głównie nowe artefakty `docs/cykl/**`), w `qdr-legalito` 22; w `szambonauci`
`scripts/gate.sh` (dodany w `079cfca`) dostał wiersz dopiero, kiedy go `touch`nąłem, czyli
dopiero zdarzenie MODIFIED. Usunięte pliki nie były obsługiwane w drugą stronę: punkty ich
chunków zostawały w kolekcji i `qdrant-find` zwracał kod, którego już nie ma.

**Zmiana.** `on_created` (plik → `index_file`), `on_deleted` i `on_moved` (stara ścieżka →
nowa metoda `remove_file`: usunięcie punktów po `payload.file_path` względnym oraz wierszy
`file_states` i `ov_mappings`), wspólny debounce i zamek dla mapy czasów (inotify dostarcza
zdarzenia z własnego wątku). Zdarzenia katalogów ignorowane — pliki w środku przychodzą
własnymi CREATED, a observer i tak jest rekursywny. Ścieżki poza `watch_paths` odrzucane.

**Testy.** `tests/test_watchdog_events.py`: 8 przypadków, 7 czerwonych na wersji przed zmianą.
Regresji brak: `test_index_file_dual_write.py test_lock_resolution.py test_cli_status.py tests/`
daje identyczny zbiór czerwieni (15) jak `origin/main`; liczba zielonych 143 → 151.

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
