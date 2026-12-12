# CHANGELOG

## [2026-12-12] Stan bazy: WAL, busy_timeout, kolejka ponowień (#2)

**Problem.** 31 plików projektu `szambonauci` nie weszło do indeksu z `database is locked`
i zostało nieindeksowane na stałe: wiersz w `file_states` zapisywano na końcu udanego
indeksowania, a po skanie startowym pracował wyłącznie `Observer` (zdarzenia plików), więc
niezmieniony plik nie dostał drugiej szansy. W logu komunikat, w stanie indeksu cisza.

**Pomiar.** Python 3.12.3, 20 watków, 200 plików, obca transakcja `BEGIN EXCLUSIVE` trzymana 6 s:
stary wzorzec gubi 2 wierszy (198/200) i trwa 40,9 s; po naprawie 200/200 w 2,4 s.
Sam współbieżny zapis (bez obcej transakcji) błędu nie powoduje — to obcy writer był wyzwalaczem.

**Zmiana.**

- `connect_state()` / `state_db()`: WAL, `busy_timeout=30 s`, `synchronous=NORMAL`, zamek pisarza
  w procesie i **pewne zamknięcie** połączenia (`with sqlite3.connect()` commituje, ale nie zamyka).
- Wszystkie zapisy stanu (`file_states`, `ov_mappings`) idą przez `state_db()`.
- Nowa tabela `index_failures` + kolejka `pending_failures`: plik, którego próba nie powiodła się,
  jest zapisany z powodem i liczbą prób; `initial_scan` po puli wątków robi sekwencyjną rundę
  ponowień (`retry_failures`, domyślnie 2), a przy starcie podbiera też kolejkę z poprzedniego procesu.
- Podsumowanie skanu w logu (`Initial scan: N files walked, retried X, Y files still not indexed`)
  i `index_failure_counts()` do odczytu bez grzebania w `journalctl`.
- `chunk_text` tnie linie dłuższe niż `chunk_size` — wcześniej minifikowany JS albo source map
  stawały się jednym chunkiem i endpoint embeddingów odrzucał żądanie (`136207 > 131072 tokenów`).
- Testy: `test_state_lock_retry.py` (7 przypadków, wszystkie czerwone na kodzie przed zmianą).

## SOS Sync - 2026-07-01 12:54:37

## [2026-07-01 11:36:22] 8f6a3f0b-ec45-422d-84d6-3d93834c2e5e

**Advice**: Audit `SyncHTTPClient` and `SyncOpenViking` to ensure they share an identical method signature for the core 80% of operations used by `OpenVikingClient`. If `SyncHTTPClient` is missing methods, implement stubs or raise `NotImplementedError` with clear messages. This prevents runtime AttributeErrors during the fallback switch.

---

## SOS Sync - 2026-07-01 11:57:06

## [2026-07-01 11:36:22] 8f6a3f0b-ec45-422d-84d6-3d93834c2e5e

**Advice**: Audit `SyncHTTPClient` and `SyncOpenViking` to ensure they share an identical method signature for the core 80% of operations used by `OpenVikingClient`. If `SyncHTTPClient` is missing methods, implement stubs or raise `NotImplementedError` with clear messages. This prevents runtime AttributeErrors during the fallback switch.

---

## [2026-07-01 11:36:22] 3188d81f-e95c-4f8a-b875-145ae6230f43

**Advice**: Run the OpenViking server in the background. Start a separate Python process instantiating `OpenVikingClient`. Perform a write operation. Verify that no 'database is locked' error occurs and that the data is persisted via the HTTP server. Stop the server and verify the client falls back to embedded mode automatically.

---

## SOS Sync - 2026-06-29 21:47:12

## [2026-06-29 21:43:06] 5beed494-fef8-49dd-84aa-6be7ebbd0c13

**Advice**: Zmodyfikuj shared_config.py, aby dodać pole provider do EmbeddingsConfig, które będzie określać, który dostawca embeddingów ma być używany (np. "openai-compatible" lub "byteplus-ark"). Upewnij się, że pole ma wartość domyślną, aby zachować zgodność wsteczną.

---

## SOS Sync - 2026-06-29 21:46:46

## [2026-06-29 21:40:40] 989e0d0d-b8eb-41db-b785-8ad7e820b8d4

**Advice**: Stwórz interfejs IEmbeddingService z metodą embed_documents i embed_query. Następnie utwórz abstrakcyjną klasę BaseEmbeddingService, która będzie przechowywać wspólne logiki (np. walidacja parametrów). Plik: src/embedding_service/base.py

---

## SOS Sync - 2026-06-28 22:33:24

## [2026-06-28 22:32:13] 9fe685ab-3044-4562-900a-c42e2a21a083

**Advice**: Run the test suite to ensure:
1. test_security_red_fail.py passes (validates the new guards).
2. test_openviking_native.py and test_openviking_client.py pass (validates no regression in existing 17 tests).
3. Confirm that safe paths (e.g., './local_file.txt') are still accepted.

---

## SOS Sync - 2026-06-28 22:32:54

## [2026-06-28 22:32:13] 2bd5b81b-7b75-47e4-b80d-f1a40067c836

**Advice**: Modify openviking_client.py. 
1. Add the following 4 module-level functions at the top of the file (after imports, before the class):
   - `_is_path_traversal_attempt(path: str) -> bool`: Check for '../' or '..\\'.
   - `_contains_null_bytes(path: str) -> bool`: Check for '\x00'.
   - `_is_valid_path_for_add_resource(path: str) -> bool`: Combine checks, log warning if blocked, return True if safe.
   - `_is_empty_or_whitespace(query: str) -> bool`: Check for None, empty, or whitespace.
2. In `add_resource(self, path)`: Insert the validation check `if not _is_valid_path_for_add_resource(path): return None` immediately after the `self._client is None` check (approx line 97) and BEFORE the `try` block.
3. In `find_resources(self, query)`: Insert the validation check `if _is_empty_or_whitespace(query): return []` immediately after the `self._client is None` check (approx line 141) and BEFORE the `try` block.
4. Ensure logging uses `logger.warning` for security blocks.
5. Do NOT modify any other logic or imports.

---

