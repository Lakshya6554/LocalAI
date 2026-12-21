# LocalAI delivery tracker

[Implementation plan](IMPLEMENTATION_PLAN.md) · [Product requirements](PRD_Doc.md)

- **Current milestone** M10 — Hybrid retrieval and evaluation
- **Next task** M10.1 — Benchmark retrieval and citation quality against the M6.4 regression set
- **Progress** 9 of 11 milestone gates passed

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

- [x] **M5.1** Implement `ask` with query analysis, shared retrieval, bounded context, and a configurable generation provider. Document and verify a local provider, plus explicit consent for any cloud processing.
- [x] **M5.2** Resolve citations to original file locations and handle multi-file questions, conflicting passages, and insufficient evidence. Test that instructions embedded in documents cannot trigger actions or alter the application's trust boundaries.
- [x] **M5.3** Document installation and the MVP CLI workflow, including model setup and basic troubleshooting. Build and verify the fixture corpus.
- [x] **M5 gate** Run the [MVP verification walkthrough](IMPLEMENTATION_PLAN.md#verification) from a fresh workspace.

M5.1 uses local Ollama with `qwen2.5:1.5b` by default. Cloud generation is unavailable and would require explicit opt-in. On macOS with Python 3.13.9 and Ollama 0.40.22, the installed CLI answered a reimbursement question from a synthetic policy, cited the correct line, and reported insufficient evidence for an unrelated question. The automated suite passed 23 tests and verified bounded context, shared retrieval filters, and rejection of remote model aliases before sending passages.

M5.2 builds each citation from a validated passage ID and reviews drafts against the question and retrieved evidence. The installed CLI with the same local model combined facts from two files, displayed the original line for each of two conflicting deadlines, and reported insufficient evidence for an unrelated question. The automated suite passed 24 tests, including rejection of a tool request simulated in response to document instructions and preservation of the source file and workspace configuration.

M5.3 and M5 gate verification on macOS with Python 3.13.9 and Ollama 0.40.22. A fresh wheel install used the existing runtime dependencies and cached embedding and generation models. In a fresh workspace, the documented walkthrough verified all six formats and their source locations, a two-file answer, insufficient evidence, edit and deletion reconciliation, confirmed registration removal with the copied source file preserved, and a malformed CSV isolated from a valid file in the same batch. The automated suite passed 24 tests.

## M6 — Desktop app

- [x] **M6.1** Build and verify installable desktop packages for macOS, Windows, and Linux. Connect folder selection, index status, and local model settings to the existing services.
- [x] **M6.2** Design a modern chat-first interface with a conversation sidebar, a multiline composer, streaming responses, and stop and retry controls. Preserve conversations locally and support keyboard navigation.
- [x] **M6.3** Show clickable citations with passage previews and a way to open the original file. Let users limit a chat to selected folders and show actionable indexing and model errors.
- [x] **M6.4** Resolve explicit filenames and relative paths against registered files before searching their contents. Handle duplicate names by showing their paths. Surface missing files, pending indexing, and extraction failures so users can tell why a reference is unavailable. Build a regression set of real misses, exact names, paraphrases, and multi-file questions. Measure source recall, answer and citation accuracy, and latency with the current retrieval pipeline.
- [x] **M6.5** Maintain a bounded context for each chat using recent user and assistant turns, selected files, and citations. Summarize older turns as needed. Use earlier turns to interpret follow-ups and retrieve fresh evidence for factual answers. Verify that references such as “that file” survive a restart and that a new chat starts with its own context.
- [x] **M6.6** Add a Docker Compose file that starts the backend, Ollama, model initialization, and a browser UI with `docker compose up -d --build`. Mount the selected host folders and persist workspace data, indexes, and downloaded models in volumes. Add readiness checks, verify that the desktop app can use the same backend, and compare native and containerized Ollama performance on macOS.
- [x] **M6.7** Add the [first-launch setup checklist](docs/mockups/localai-first-launch-setup.png) to the installed app. Check the device and available storage, recommend a compatible chat model, and detect the Ollama runtime and models already installed. Offer in-app setup for the runtime and individual or combined downloads for the search and chat models. Show download sizes, progress, and retry controls. Open the workspace after the runtime starts and both models pass a readiness check.
- [x] **M6 gate** On macOS, Windows, and Linux, complete first-launch setup from a clean install with no cached models. Verify recovery after an interrupted download and reuse of detected models. Then register and index a folder, reference a file by name, ask a follow-up that relies on the conversation, open a cited file, and restart and continue the chat. Verify that the Compose stack can index a mounted folder and answer a question from the browser UI.

The M6 desktop app now uses React and Electron with a bundled Python engine. The Apple Silicon DMG passed checksum verification. Its packaged app passed the live macOS walkthrough for folder selection, indexing, an Ollama answer, a citation preview, and reopening a conversation after restart. All 26 Python tests passed.

The macOS packaged walkthrough verified that opening a citation narrows the chat and opens the file in a right-hand pane, and that closing the pane restores the chat width. The walkthrough also exercised PDF page navigation, DOCX text, TXT, formatted Markdown, CSV rows, and XLSX sheets. The updated DMG passed checksum verification and all 33 Python tests passed.

A macOS startup report revealed that the older copy in Applications failed bundle signature verification. The build now requests ad-hoc signing for local macOS use. The rebuilt Apple Silicon DMG passed `hdiutil verify`, and the copy installed from it passed `codesign --verify --deep --strict`. Launching from Applications initialized a disposable workspace. Launching again after closing its window reopened the window.

The installed macOS app passed the live Ollama smoke test for folder registration, indexing, chat, all six file previews, and history after restart. A second smoke test verified that the selected model and port persisted across a restart. `PYTHONPATH=src .venv/bin/python -m pytest -q` passed all 33 tests.

M6.1 passed on macOS 15, Windows Server 2022, and Ubuntu 22.04. The native runners opened the packaged app, registered and indexed a fixture folder, saved the Ollama model and port, and confirmed that the indexed files and settings persisted after a restart. The macOS runner checked the DMG and app signature, the Windows runner installed the NSIS package, and the Linux runner launched the AppImage using its extract-and-run mode under Xvfb. [GitHub Actions installer verification](https://github.com/Lakshya6554/LocalAI/actions/runs/49990466473)

M6.2 passed the macOS Electron smoke test with the live local Ollama model. The desktop displays the answer progressively after the engine reviews it against cited evidence. `npm run smoke` verified Shift+Enter for a new line, Enter to submit, keyboard access to chat search, Stop during generation and during display, Retry without a duplicate question, clickable citations, and conversation history after restart. `PYTHONPATH=src .venv/bin/python -m pytest -q` passed all 33 tests.

M6.3 passed the macOS Electron smoke test with local Ollama. A question used evidence from two selected folders, the scope persisted after restart, and a new chat defaulted to all folders. The test verified six preview formats and intercepted the original-file handoff to check the path sent to Electron. A malformed CSV surfaced with indexing retry guidance, and a missing model linked to Model settings. Restoring the installed model and retrying produced a cited answer. The 34 Python tests passed, including exclusion of unselected folders, rejection of a removed folder in a saved scope, and recovery guidance for a missing original file.

M6.4 resolves names and paths within the active folder scope and ranks passages from the resolved files. Duplicate basenames list their paths. The [retrieval baseline](docs/retrieval-baseline.md) recorded 7 of 7 correct answers and citation sets with file resolution, up from 4 of 7 in the semantic-only control. Both modes reached 100% source recall at five on the labeled cases. File resolution reported the expected diagnostic for all five ambiguous or unavailable references. The Python suite passed all 35 tests, and the macOS Electron smoke test verified a cited answer to a named-file question against local Ollama.

File discovery now returns cited matches for exact topics and résumé filenames. When several indexed résumés match a person, chat lists the matching files so the user can select one before asking about its contents. The Python suite passed all 48 tests, and an isolated Electron run verified the reported prompts, citation preview, and a projects answer scoped to the selected résumé.

M6.5 keeps up to four recent turns and four short earlier topics, plus selected files and recent cited paths. The engine uses prior turns for interpretation and retrieves current indexed evidence for factual answers. The macOS Electron smoke test verified a saved file selection, an explicit filename overriding that selection for one question, and a follow-up using “that file” after restart. After the fixture was edited and reindexed, the follow-up cited the updated 21-day deadline. A new chat asked which file the user meant. The Python suite passed all 37 tests, including clarification for multiple possible files and bounded context for topical follow-ups.

M6.6 passed `docker compose up -d --build --wait` on Apple Silicon macOS with a two-vCPU, 4 GB Colima VM. Chrome registered and indexed a read-only mounted folder, returned a cited answer, and verified the downloadable original. Electron connected to the same backend and answered from the shared index. Replacing the backend container preserved both indexed files, and restarting the stack reused the downloaded models. The Python suite passed all 39 tests. The [macOS Ollama comparison](README.md#macos-ollama-comparison) used the same model digest in both runtimes and measured median warm generation at 0.37 s natively and 0.51 s in Compose.

M6.7 adds the first-launch checklist with runtime and model detection, separate or combined downloads, and model readiness checks. `npm run smoke -- --mockup` captured the revised design from Electron and confirmed that the checklist and its actions fit a 680 × 540 viewport. On Apple Silicon macOS, setup from empty caches downloaded and installed the verified Ollama runtime and search model. The smoke test interrupted the chat model download and retried it. After the test process stopped, the packaged app reused the runtime, search model, and partial chat download, opened the workspace when both models were ready, and reopened the workspace after restart. A separate packaged smoke test with cached models passed indexing, named-file questions, citations, and a follow-up after restart. The DMG checksum and app signature verified, and all 47 Python tests passed. The Windows and Linux clean-install walkthroughs remain open for the M6 gate.

The M6 gate Compose walkthrough passed on Ubuntu 22.04. Chrome registered and indexed the mounted travel folder, returned the 14-day deadline with a citation, and verified the original file download. Electron answered from the same backend. The full macOS and Linux installer walkthroughs passed. Windows passed clean setup, interruption and retry, and cached-model reuse. Its citation test stopped when the app returned the same file with a long path in place of the test runner’s 8.3 alias. The test now resolves both paths before comparing them. [GitHub Actions verification](https://github.com/Lakshya6554/LocalAI/actions/runs/50133925714)

Windows, Linux, and Compose passed after the file-discovery change. The Windows installer walkthrough verified download retry, detected both cached models, indexed the fixture, answered a named-file question, handed off the cited file, and continued the conversation after restart. The macOS installer walkthrough passed in the first run. Its rerun passed clean setup and cache reuse before a keyboard focus race stopped the chat smoke test. The test now clicks Stop for the initial cancellation and retains keyboard coverage during answer display. The full local macOS smoke test passed with that change. Together these runs satisfy the M6 gate. [Installer rerun](https://github.com/Lakshya6554/LocalAI/actions/runs/50137358993)

## M7 — Background monitoring

- [x] **M7.1** Add native Watchdog monitoring and `daemon start`, `stop`, and `status`. Surface daemon health in `localai status`.
- [x] **M7.2** Debounce events and route creates, edits, renames, moves, and deletions through the existing queue and index lifecycle.
- [x] **M7.3** Reconcile periodically and at daemon startup to recover from missed events and interrupted jobs.
- [x] **M7 gate** Verify every event type, downtime recovery, and usable search during background indexing.

M7.1 passed on macOS with Python 3.13 and Watchdog 6.0.0. `PYTHONPATH=src .venv/bin/python -m pytest -q` passed all 50 tests with host FSEvents access. The native monitor test verified duplicate start prevention, health in both status commands, a new file reaching the queue, degraded health after moving the registered folder away, and repeated stops.

M7.2 passed on macOS. All 50 tests passed with `PYTHONPATH=src .venv/bin/python -m pytest -q`. The native daemon test used a fixture embedding model and real Qdrant storage to verify automatic search updates after creation, rapid edits, rename, move, and deletion. It also verified retry after extraction lock contention. A separate offline smoke test used cached MiniLM to retrieve a newly created document.

M7.3 and the M7 gate passed on macOS with `PYTHONPATH=src .venv/bin/python -m pytest -q` (51 passed). Restarting the native daemon recovered a job with an unexpired lease and indexed a document created during downtime. A simulated five-minute deadline recovered a file without a Watchdog event. A foreground query retrieved a published document while the daemon was paused inside embedding, and the replacement became searchable after publication. Embedded Qdrant access is serialized during vector writes.

## M8 — Image intelligence

- [x] **M8.1** Add OCR for PNG, JPG, JPEG, and WEBP. Reuse it for scanned PDFs with page references.
- [x] **M8.2** Add image captions and visual embeddings. Use a shared model space for cross-modal similarity where supported.
- [x] **M8 gate** Find an image by visible text and by description. Verify the original image path and scanned PDF page citations.

M8.1 passed on macOS. `PYTHONPATH=src .venv/bin/python -m pytest -q` passed 53 tests including offline English OCR, image previews, mixed PDF page citations, and upgrading existing PDF records. The Vite and PyInstaller builds passed. With network downloads disabled, the packaged backend indexed a WEBP and a mixed PDF using the cached MiniLM model. Searching for “Refund deadline” returned the WEBP and PDF page 2 as the top two results.

M8.2 and the M8 gate passed on macOS. `PYTHONPATH=src .venv/bin/python -m pytest -q` passed all 54 tests. `HF_HUB_OFFLINE=1 PYTHONPATH=src .venv/bin/python tests/verify_vision.py ~/.localai/models` accepts one or more cache directories containing the pinned MiniLM, CLIP and ViT-GPT2 models. With separate test and MiniLM caches, the correct numbered photos ranked first for “Chinese architecture” and “a pink flower”. “Refund deadline” retrieved the image and PDF page 2. The packaged backend indexed both photos offline, returned the original path in chat and opened the image preview. Generated captions can misidentify details. Visual scores use provisional thresholds pending broader evaluation.

## M9 — Video and audio intelligence

- [x] **M9.1** Use FFmpeg and a Whisper-compatible model to extract and transcribe audio, with timestamped segments for audio and video.
- [x] **M9.2** Sample representative video frames, generate descriptions or visual embeddings, and retain frame timestamps.
- [x] **M9 gate** Find a spoken passage and a visual scene and verify that each result points to the expected file and timestamp.

M9.1 passed on macOS. `PYTHONPATH=src .venv/bin/python -m pytest -q` passed 56 tests. The desktop frontend and PyInstaller backend built successfully. With downloads disabled, Whisper Base transcribed a synthesized recording in MP3, WAV, M4A, MP4, MOV and MKV. The packaged backend indexed all six and highlighted the cited transcript segment in its preview response. Semantic search returned the reimbursement sentence from each original file at about 00:00:06.8. A separate MP4 with 65 seconds of additional silence returned the sentence at 00:01:11.850, verifying offsets across multiple windows.

M9.2 and the M9 gate passed on macOS. All 59 tests passed with `PYTHONPATH=src .venv/bin/python -m pytest -q`, including MP4, MOV and MKV frame sampling, both setup orders and deletion cleanup. Vite and PyInstaller builds passed. With downloads disabled, `tests/verify_video.py` verified the Python and packaged backends. A flower scene matched session.mp4 at 00:00:04.000 and silent.mov at 00:00:00.000. Both frame previews resolved, and the reimbursement passage matched session.mp4 at 00:00:06.810–00:00:09.150 with the correct transcript highlight. The fixtures used two static photos per video. Brief or subtle scene changes may be missed.

## M10 — Hybrid retrieval and evaluation

- [ ] **M10.1** Research and benchmark lexical search, hybrid result fusion, reranking, embedding models, and chunking changes against the M6.4 regression set. Implement the approach that improves retrieval and citations within the latency budget.
- [ ] **M10.2** Expand the evaluation set and run repeatable keyword-only, vector-only, hybrid, and reranked comparisons at the same cutoff. Report source recall, ranking quality, answer and citation accuracy, and typical and tail latency.
- [ ] **M10.3** Compare embedded Qdrant, Qdrant server, and Milvus on the same corpus, embeddings, and retrieval settings at representative scales. Record query latency, index build time, storage, and operational effort. Use the results to decide whether to keep Qdrant or plan a migration.
- [ ] **M10 gate** Publish the metrics in the [verification plan](IMPLEMENTATION_PLAN.md#verification) and use the results to justify the default retrieval strategy and vector store.

## M11 — Hardening and release

- [ ] **M11.1** Harden the Compose setup for release with structured logging, actionable errors, and documented recovery. Verify monitoring on supported folder mounts and document when a host watcher is needed.
- [ ] **M11.2** Run the automated CLI suite and review restart recovery, partial index failures, filesystem boundaries, model prompts, credentials, and cloud consent. Benchmark and address release-blocking bottlenecks.
- [ ] **M11.3** Finalize installation, supported platform, configuration, privacy, and troubleshooting documentation.
- [ ] **M11 gate** Verify the documented install from a clean environment and record the outcome of the core workflow and recovery tests.

## Future backlog

- [ ] Evaluate optional Gmail, Outlook, and cloud document modules. Require explicit connection and authorization before indexing account content.
