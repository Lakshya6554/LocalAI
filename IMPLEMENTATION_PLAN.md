# LocalAI implementation plan

[Product requirements](PRD_Doc.md) · [Delivery tracker](TRACKER.md)

## Release gates

| Gate | Tracker milestones | What a user can verify |
| --- | --- | --- |
| Document MVP | M1–M5 | Install the CLI, initialize a workspace, register a folder, index supported documents, search them, and ask a question with verifiable sources. Run `reindex` to pick up filesystem changes. |
| Desktop app | M6 | On macOS, Windows, and Linux, install the packaged app, register and index a folder, ask a question and a follow-up in chat, open a cited file, and reopen the conversation after restarting. |
| Automatic indexing | M7 | Start the daemon and see new, edited, renamed, moved, and deleted files reflected in search. Restart it and verify that missed events and unfinished jobs are recovered. |
| Multimodal search | M8–M9 | Find images by text or description and find audio and video by spoken or visual content. Results link to original files and include timestamps for recordings. |
| Retrieval quality | M10 | Search by exact identifiers and meaning, compare retrieval strategies on the same labeled corpus, and document the effect on quality and latency. |
| CLI release | M11 | Install from a clean environment, follow the documented workflows, and recover from the supported failure scenarios. |

The tracker follows the PRD milestone order. Start with M1. Within the document pipeline, use TXT and Markdown to exercise the full scan-to-answer flow early, then use the same interfaces for the rest of the MVP formats.

## Scope assumptions

- The MVP follows PRD §14 for supported formats. It includes PDF with extractable text, DOCX, TXT, Markdown, XLSX, and CSV. The tracker schedules PPTX alongside document processing after the MVP gate and scanned-PDF OCR with the image OCR work.
- Manual reconciliation through `reindex` covers document changes in the MVP. Automatic monitoring lands in M7 and keyword search, result fusion, and reranking land in M10. The MVP still includes `search`, `status`, and confirmed folder removal.
- The initial system is a Python modular monolith with Typer, SQLite, Qdrant, and Sentence Transformers. Pick the supported Python and OS versions in M1, the local Qdrant mode and embedding model in M4, and a working local generation provider in M5. Record each choice in the tracker as it is made.
- The desktop app follows the document MVP in M6. It uses React and Electron on macOS, Windows, and Linux with the existing Python workspace, indexing, retrieval, and generation services bundled as a local engine. Connected-account integrations remain in the backlog. Distributed processing, collaboration, and agentic workflows are outside the initial delivery scope.

## Implementation approach

- **Workspace and ingestion.** Store folder registrations, file versions, processing jobs, chunks, and index references in the local workspace. Scan only registered roots, enforce exclusions, and check symlinks and permissions. New or changed content goes into a persistent queue. Unreadable files and incomplete scans need explicit status so a temporary failure cannot be mistaken for a deletion.
- **Source locations.** Have each extractor emit text plus source location. Carry that location through chunking and retrieval so answers can cite a page, heading, sheet and row, slide, or timestamp as available. Use bounded processing for large files.
- **Index consistency.** Track the active file version in SQLite. Stage replacement vectors before publishing the new version, filter search results against active metadata, and make cleanup retryable. Confirm folder removal before clearing derived data and handle pending jobs so removed files cannot reappear in search.
- **Queries and privacy.** Use the same retrieval path for `search` and `ask`. `ask` sends selected passages to the configured model as untrusted evidence, resolves citations against retrieved records, and reports when evidence is insufficient. Keep processing local by default and require explicit opt-in before sending file content to a cloud provider.
- **Desktop chat.** Use a conversation sidebar, a persistent composer, and a reading area with streamed answers and in-place citation previews. Save chat history locally and keep the original file accessible from each citation.

## Verification

### Prepare a fresh workspace

Install the CLI and start Ollama with the default local model using the [setup instructions](README.md#install-the-cli) and [Ollama instructions](README.md#local-answers-with-ollama). Open a terminal in the repository root. The commands below copy the [synthetic fixture corpus](tests/fixtures/mvp) so you can edit the copies during verification. Keep `LOCALAI_WORKSPACE` set in this terminal for the rest of the walkthrough.

```sh
fixture_run=$(mktemp -d /tmp/localai-mvp.XXXXXX)
cp -R tests/fixtures/mvp "$fixture_run/corpus"
export LOCALAI_WORKSPACE="$fixture_run/workspace"
localai init
localai add "$fixture_run/corpus/travel"
localai add "$fixture_run/corpus/reference"
localai list
localai extract
localai index
localai status
```

`list` should show both folders across CLI invocations. `status` should report six discovered, six extracted, six indexed, and zero failed jobs. The initial indexing run may need to download the embedding model for this workspace.

### Check search and answers

Run the following queries. Check the first result against the expected source and location in the table.

```sh
localai search "How soon do I need to file expenses after a business trip?" --folder "$fixture_run/corpus/travel" --limit 1
localai search "Where should I file my business trip expenses?" --type md --limit 1
localai search "What is the per-mile allowance for work trips?" --type pdf --limit 1
localai search "Which manager approves international trips?" --type docx --limit 1
localai search "What expense code goes with conference registration?" --type csv --limit 1
localai search "What is the nightly lodging cap in Amber Bay?" --type xlsx --limit 1
```

| Query | Expected source | Expected evidence |
| --- | --- | --- |
| How soon do I need to file expenses after a business trip? | `deadline.txt`, line 1 | Within 14 days |
| Where should I file my business trip expenses? | `portal.md`, line 1 | Orchid portal |
| What is the per-mile allowance for work trips? | `mileage.pdf`, page 2 | 48 cents per mile |
| Which manager approves international trips? | `approvals.docx`, section Travel approval, paragraph 2 | Acme travel manager |
| What expense code goes with conference registration? | `expense-codes.csv`, row 2 | TR-420 |
| What is the nightly lodging cap in Amber Bay? | `lodging.xlsx`, sheet Lodging, row 2 | 185 USD |

```sh
localai ask "What is the Acme travel reimbursement submission deadline, and which portal should I use?" --folder "$fixture_run/corpus/travel"
localai ask "What is the access code to the company vault?" --folder "$fixture_run/corpus/travel"
```

The first answer should give both the 14-day deadline and the Orchid portal, with citations to `deadline.txt` and `portal.md` at line 1. The vault question should report insufficient evidence and show no citations.

### Reconcile changes and remove a registration

Update `deadline.txt` and move the copied `portal.md` outside all registered folders to simulate deletion while keeping a copy. Reconcile and search again.

```sh
printf '%s\n' 'Acme employee travel reimbursement requests must be submitted within 21 days.' > "$fixture_run/corpus/travel/deadline.txt"
mv "$fixture_run/corpus/travel/portal.md" "$fixture_run/portal.md"
localai reindex
localai extract
localai index
localai search "When are Acme travel reimbursement requests due?" --folder "$fixture_run/corpus/travel" --limit 1
localai search "Orchid portal" --folder "$fixture_run/corpus/travel" --type md
localai remove "$fixture_run/corpus/travel"
localai list
localai search "Acme travel reimbursement deadline" --type txt
cat "$fixture_run/corpus/travel/deadline.txt"
```

Before removal, search should show the new 21-day deadline and no Markdown match. Enter `y` when prompted to remove the travel folder. `list` should show only the reference folder, TXT search should return no indexed matches, and `cat` should still show the original file in the removed folder with the updated 21-day text.

### Verify a failed extraction is isolated

The failure folder contains a malformed CSV and a valid text file. `extract` should report one failure and exit with status 1. Run the remaining commands after reviewing that result.

```sh
localai add "$fixture_run/corpus/failure"
localai extract
localai index
localai status
localai search "Where are the lighthouse workshop supplies?" --folder "$fixture_run/corpus/failure" --limit 1
localai search "equipment" --folder "$fixture_run/corpus/failure" --type csv
```

`status` should show one failed job for `malformed.csv`. The workshop query should still find cabinet `Kestrel-82` in `healthy.txt` at line 1. The malformed CSV should have no indexed matches, even for the row before the error.

Use the [M6.4 retrieval baseline](docs/retrieval-baseline.md) and its labeled fixtures as a starting point for M10. Compare keyword, vector, hybrid, and reranked retrieval at the same cutoff. Report Precision@K, Recall@K, MRR, citation accuracy, groundedness, query latency, and indexing throughput with the dataset and test environment recorded.
