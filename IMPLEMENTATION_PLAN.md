# LocalAI implementation plan

[Product requirements](PRD_Doc.md) · [Delivery tracker](TRACKER.md)

## Release gates

| Gate | Tracker milestones | What a user can verify |
| --- | --- | --- |
| Document MVP | M1–M5 | Install the CLI, initialize a workspace, register a folder, index supported documents, search them, and ask a question with verifiable sources. Run `reindex` to pick up filesystem changes. |
| Automatic indexing | M6 | Start the daemon and see new, edited, renamed, moved, and deleted files reflected in search. Restart it and verify that missed events and unfinished jobs are recovered. |
| Multimodal search | M7–M8 | Find images by text or description and find audio and video by spoken or visual content. Results link to original files and include timestamps for recordings. |
| Retrieval quality | M9 | Search by exact identifiers and meaning, compare retrieval strategies on the same labeled corpus, and document the effect on quality and latency. |
| CLI release | M10 | Install from a clean environment, follow the documented workflows, and recover from the supported failure scenarios. |

The tracker follows the PRD milestone order. Start with M1. Within the document pipeline, use TXT and Markdown to exercise the full scan-to-answer flow early, then use the same interfaces for the rest of the MVP formats.

## Scope assumptions

- The MVP follows PRD §14 for supported formats. It includes PDF with extractable text, DOCX, TXT, Markdown, XLSX, and CSV. The tracker schedules PPTX alongside document processing after the MVP gate and scanned-PDF OCR with the image OCR work.
- Manual reconciliation through `reindex` covers document changes in the MVP. Automatic monitoring lands in M6 and keyword search, result fusion, and reranking land in M9. The MVP still includes `search`, `status`, and confirmed folder removal.
- The initial system is a Python modular monolith with Typer, SQLite, Qdrant, and Sentence Transformers. Pick the supported Python and OS versions in M1, the local Qdrant mode and embedding model in M4, and a working local generation provider in M5. Record each choice in the tracker as it is made.
- Desktop and connected-account integrations are future work. Distributed processing, collaboration, and agentic workflows are outside the initial delivery scope.

## Implementation approach

- **Workspace and ingestion.** Store folder registrations, file versions, processing jobs, chunks, and index references in the local workspace. Scan only registered roots, enforce exclusions, and check symlinks and permissions. New or changed content goes into a persistent queue. Unreadable files and incomplete scans need explicit status so a temporary failure cannot be mistaken for a deletion.
- **Source locations.** Have each extractor emit text plus source location. Carry that location through chunking and retrieval so answers can cite a page, heading, sheet and row, slide, or timestamp as available. Use bounded processing for large files.
- **Index consistency.** Track the active file version in SQLite. Stage replacement vectors before publishing the new version, filter search results against active metadata, and make cleanup retryable. Confirm folder removal before clearing derived data and handle pending jobs so removed files cannot reappear in search.
- **Queries and privacy.** Use the same retrieval path for `search` and `ask`. `ask` sends selected passages to the configured model as untrusted evidence, resolves citations against retrieved records, and reports when evidence is insufficient. Keep processing local by default and require explicit opt-in before sending file content to a cloud provider.

## Verification

The MVP gate uses a small checked-in fixture corpus with at least one example of each supported format. From a fresh workspace, verify that registration persists across CLI invocations, a paraphrased query retrieves the expected source, a multi-file answer cites the right locations, and an unanswerable query reports insufficient evidence. Verify that manual reindexing reflects edits and deletions, a failed file does not stop unrelated jobs, and confirmed folder removal clears results while preserving source files.

Keep the fixture corpus and labeled questions as a starting point for M9. Compare keyword, vector, hybrid, and reranked retrieval at the same cutoff. Report Precision@K, Recall@K, MRR, citation accuracy, groundedness, query latency, and indexing throughput with the dataset and test environment recorded.
