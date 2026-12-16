# LocalAI

LocalAI is a planned command-line assistant for searching and asking questions about files on your computer. Register folders once, search their contents by meaning, and get answers that cite the original file and, where available, a page, heading, or spreadsheet row.

## Project status

The CLI initializes a workspace, scans registered folders, extracts document text, and searches indexed passages by meaning. Results include source locations. See the [delivery tracker](TRACKER.md) for current progress.

## Development setup

The initial platform is macOS with Python 3.11 or newer. From the project directory, run the following commands.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pytest
```

## Available commands

```sh
localai init
localai add ~/Documents
localai extract
localai index
localai search "deployment checklist" --folder ~/Documents --type md --limit 3
localai list
localai status
localai reindex
localai remove ~/Documents
```


localai search "Internship offer letter" --limit 3
localai search "Marksheet for 10th" --limit 3
localai search "IOT Unit 2" --limit 3

The default workspace is `~/.localai`. Choose a different location with `LOCALAI_WORKSPACE` or `localai --workspace /path/to/workspace init`. Folder registrations use canonical paths and reject overlapping roots. Removing a registration requires confirmation and preserves the original files.

`add` scans the folder and queues supported files. `extract` saves text and its source locations, and `index` makes extracted text searchable. After filesystem changes, run `reindex`, `extract`, then `index`. Use `reindex --retry-failed` before extraction to requeue failed extraction jobs. `status` shows scan errors, queue counts, and how many files still need indexing.

The first indexing run downloads the pinned [all-MiniLM-L6-v2 model](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) into the workspace. Embeddings and search run locally with the cached model and embedded Qdrant. Set `HF_HUB_OFFLINE=1` to use the cache without network access. To change models, set `embedding_model` to a sentence-transformer repository ID and `embedding_revision` to its 40-character commit ID in `config.yaml`, then run `index`.

Extraction supports PDFs with selectable text, DOCX, UTF-8 TXT and Markdown, XLSX, and comma-delimited UTF-8 CSV. XLSX extraction reads saved cell values without recalculating formulas.

LocalAI always skips `node_modules` and `node_module` at any depth. When an existing workspace is opened, LocalAI clears queued jobs and extracted text for those directories and removes them from search results. Run `localai index` to clean up any leftover vectors.

To skip additional files or directories, edit `exclusions` in the workspace's `config.yaml`. Patterns without a slash match a file or directory name at any depth, patterns containing a slash match the path relative to each registered folder, and a trailing slash matches directories only. For example:

```yaml
exclusions:
  - "private/"
  - "*.backup.txt"
  - "exports/*.csv"
```

Scans skip symlinks and the active workspace. If a directory cannot be read, `status` reports the error and existing records for that directory are preserved.

## Planned document MVP

- Index PDFs with extractable text, DOCX, TXT, Markdown, XLSX, and CSV files from registered folders.
- Use `search` to find relevant passages and `ask` to get answers grounded in those passages.
- Inspect indexing progress with `status` and pick up file changes with `reindex`.
- Keep original files in place and process content locally by default. Sending content to a cloud model requires opt-in.

### Example CLI workflow once implemented

```sh
localai init
localai add ~/Documents
localai extract
localai index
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
