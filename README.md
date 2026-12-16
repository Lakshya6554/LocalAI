# LocalAI

LocalAI is a planned command-line assistant for searching and asking questions about files on your computer. Register folders once, search their contents by meaning, and get answers that cite the original file and, where available, a page, heading, or spreadsheet row.

## Project status

The repository currently contains the product specification, implementation plan, and delivery tracker. CLI development starts with the Python package, Typer entry point, and local workspace setup. See the [delivery tracker](TRACKER.md) for current progress.

## Planned document MVP

- Index PDFs with extractable text, DOCX, TXT, Markdown, XLSX, and CSV files from registered folders.
- Use `search` to find relevant passages and `ask` to get answers grounded in those passages.
- Inspect indexing progress with `status` and pick up file changes with `reindex`.
- Keep original files in place and process content locally by default. Sending content to a cloud model requires opt-in.

### Example CLI workflow once implemented

```sh
localai init
localai add ~/Documents
localai status
localai search "deployment checklist"
localai ask "How do I roll back a deployment?"
localai reindex
```

Later milestones add automatic folder monitoring, image and recording search, and hybrid keyword and semantic retrieval.

## Project documents

- [Product requirements](PRD_Doc.md) covers the product goals, requirements, and proposed architecture.
- [Implementation plan](IMPLEMENTATION_PLAN.md) defines release scope, sequencing, and verification.
- [Delivery tracker](TRACKER.md) lists milestone tasks and acceptance criteria.
