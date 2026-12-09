# Bug log

Defects found during development (docs/05 §7). Every entry is something that actually
happened; entries are added as they occur, never reconstructed afterwards.

| Date | Symptom | How found | Root cause | Fix | Regression test |
|---|---|---|---|---|---|
| 2026-12-09 | The source file's MD5 could describe different bytes from the rows that were parsed: `DataLoader` let pandas read the file from its path, then opened the file a second time to hash it. If the file changed between the two reads, the digest recorded for traceability would not match the data loaded. | `pytest --cov` report during stage A: `ingestion/loader.py` at 96%, with the `OSError` branch of the hashing helper never executed. Looking at why that branch existed showed the second read. | Parsing and hashing were two independent reads of the same path. | `DataLoader.load` reads the file once with `Path.read_bytes()`, parses those bytes through `io.BytesIO` and hashes the same bytes; the separate hashing helper was removed. Fixed before the loader was first committed (722d65e). | `tests/unit/test_loader.py::test_md5_and_rows_come_from_one_read` serves a byte snapshot that differs from the file on disk and asserts that both the rows and the MD5 come from the snapshot. Checked that it fails when the second read is reintroduced. |
