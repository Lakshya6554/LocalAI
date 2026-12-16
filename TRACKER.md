# LocalAI delivery tracker

[Implementation plan](IMPLEMENTATION_PLAN.md) · [Product requirements](PRD_Doc.md)

- **Current milestone** M5 — Grounded answers and MVP
- **Next task** M5.1 — Connect `ask` to semantic retrieval and a configurable local generation provider
- **Progress** 4 of 10 core milestone gates passed

Check off tasks when their behavior has been verified. When passing a milestone gate, add the test command, result, or other evidence below it and update the progress above. Keep any blocker with the affected task.

## M1 — Foundation and workspace

- [x] **M1.1** Choose the supported Python and OS baseline. Set up the installable Python package, Typer entry point, and pytest.
- [x] **M1.2** Implement repeatable `localai init` with workspace configuration, SQLite schema and migrations, and directories for local storage, models, cache, and logs.
- [x] **M1.3** Implement `add`, `list`, and confirmed `remove`. Validate canonical paths and permissions, reject duplicates, and define how overlapping roots are handled.
- [x] **M1 gate** Initialize twice and verify multiple registrations persist across CLI invocations. Confirm that removing a registration leaves the original folder and files intact.

Verification on macOS with Python 3.13.9. An editable install succeeded, all four tests passed with `python -m pytest`, and the installed CLI passed a separate-process smoke test. The Python baseline is 3.11+. Overlapping roots are rejected.

## M2 — File scanner and queue

- [x] **M2.1** Recursively discover supported types, apply configurable exclusions, enforce registered-root boundaries, and handle inaccessible files and symlinks safely. Skip the active workspace when scanning a registered ancestor directory.
- [x] **M2.2** Track file identity, metadata, and content hashes. Compare scans to identify new, changed, moved, and deleted files while preserving records from incomplete scans.
- [x] **M2.3** Add SQLite-backed processing jobs with bounded workers, idempotent retries, interruption recovery, and inspectable failures.
- [x] **M2.4** Connect initial scans to `add`, expose manual reconciliation through `reindex`, and report counts, failures, last scan, and available storage usage through `status`.
- [x] **M2 gate** Scan nested fixtures twice, verify unchanged files create no duplicate jobs, and restart during processing to verify unfinished jobs resume.

Verification on macOS with Python 3.13.9. `python -m pytest` covers repeated scans, changes, exclusions, incomplete scans, and queue recovery. An installed CLI smoke test verified that rescanning produced no duplicate job and a separate worker process reclaimed the same job after its lease expired.

## M3 — Document extraction

- [x] **M3.1** Define the shared extraction format and register processors. Extract TXT and Markdown with locations such as line ranges and headings.
- [x] **M3.2** Extract PDF text per page and DOCX headings, paragraphs, and tables.
- [x] **M3.3** Extract CSV rows and XLSX sheets with bounded memory and capture headers and row locations.
- [x] **M3 gate** Verify all six MVP formats produce source locations and a malformed file leaves the rest of its batch processable.
- [ ] **M3 follow-up after MVP** Extract PPTX titles and text and verify results resolve to the correct slide.

Verification on macOS with Python 3.13.9. `python -m pytest` verified location metadata for all six formats, isolated a malformed CSV without publishing partial text, and covered updates, deletions, and stale job leases.

## M4 — Chunking and semantic search

- [x] **M4.1** Chunk text along document boundaries where practical and preserve source locations with each chunk.
- [x] **M4.2** Select the local Qdrant mode and embedding model. Initialize vector storage and persist the embedding model version to support rebuilds.
- [x] **M4.3** Connect indexing to the persisted extraction state. Verify retryable vector replacement and cleanup for changed files, deletions, and removed folders.
- [x] **M4.4** Implement semantic `search` with snippets, source locations, and optional folder and file-type filters.
- [x] **M4 gate** A paraphrase retrieves the expected chunk and source. Reindexing without content changes skips redundant embeddings, and an interrupted index write leaves results consistent.

M4 uses on-disk Qdrant local mode and the Sentence Transformers model `sentence-transformers/all-MiniLM-L6-v2` at revision `c9745ed1d9f207416be6d2e6f8de32d1f16199bf`. On macOS with Python 3.13.9, the installed CLI ranked the travel-expense document first for a reimbursement paraphrase while using the cached model offline. `python -m pytest` verified source locations, filters, unchanged-file handling, and recovery after a partial vector write.

## M5 — Grounded answers and MVP

- [ ] **M5.1** Implement `ask` with query analysis, shared retrieval, bounded context, and a configurable generation provider. Document and verify a local provider, plus explicit consent for any cloud processing.
- [ ] **M5.2** Resolve citations to original file locations and handle multi-file questions, conflicting passages, and insufficient evidence. Test that instructions embedded in documents cannot trigger actions or alter the application's trust boundaries.
- [ ] **M5.3** Document installation and the MVP CLI workflow, including model setup and basic troubleshooting. Build and verify the fixture corpus.
- [ ] **M5 gate** Run the [MVP verification walkthrough](IMPLEMENTATION_PLAN.md#verification) from a fresh workspace.

## M6 — Background monitoring

- [ ] **M6.1** Add native Watchdog monitoring and `daemon start`, `stop`, and `status`. Surface daemon health in `localai status`.
- [ ] **M6.2** Debounce events and route creates, edits, renames, moves, and deletions through the existing queue and index lifecycle.
- [ ] **M6.3** Reconcile periodically and at daemon startup to recover from missed events and interrupted jobs.
- [ ] **M6 gate** Verify every event type, downtime recovery, and usable search during background indexing.

## M7 — Image intelligence

- [ ] **M7.1** Add OCR for PNG, JPG, JPEG, and WEBP. Reuse it for scanned PDFs with page references.
- [ ] **M7.2** Add image captions and visual embeddings. Use a shared model space for cross-modal similarity where supported.
- [ ] **M7 gate** Find an image by visible text and by description. Verify the original image path and scanned PDF page citations.

## M8 — Video and audio intelligence

- [ ] **M8.1** Use FFmpeg and a Whisper-compatible model to extract and transcribe audio, with timestamped segments for audio and video.
- [ ] **M8.2** Sample representative video frames, generate descriptions or visual embeddings, and retain frame timestamps.
- [ ] **M8 gate** Find a spoken passage and a visual scene and verify that each result points to the expected file and timestamp.

## M9 — Hybrid retrieval and evaluation

- [ ] **M9.1** Choose and implement keyword search. Add result fusion and reranking to the shared retrieval path.
- [ ] **M9.2** Label representative questions and expected sources and run repeatable keyword-only, vector-only, hybrid, and reranked comparisons.
- [ ] **M9 gate** Publish the metrics in the [verification plan](IMPLEMENTATION_PLAN.md#verification) and use the results to justify the default retrieval strategy.

## M10 — Hardening and release

- [ ] **M10.1** Add reproducible Docker development setup, structured logging, and actionable errors. Keep the daemon on the host.
- [ ] **M10.2** Run the automated CLI suite and review restart recovery, partial index failures, filesystem boundaries, model prompts, credentials, and cloud consent. Benchmark and address release-blocking bottlenecks.
- [ ] **M10.3** Finalize installation, supported platform, configuration, privacy, and troubleshooting documentation.
- [ ] **M10 gate** Verify the documented install from a clean environment and record the outcome of the core workflow and recovery tests.

## Future backlog

- [ ] Build a desktop UI over the existing workspace, indexing, and query interfaces after the CLI is stable.
- [ ] Evaluate optional Gmail, Outlook, and cloud document modules. Require explicit connection and authorization before indexing account content.
