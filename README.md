# LocalAI

LocalAI is a planned command-line assistant for searching and asking questions about files on your computer. Register folders once, search their contents by meaning, and get answers that cite the original file and, where available, a page, heading, or spreadsheet row.

## Project status

The CLI initializes a workspace, scans registered folders, and extracts document text with source locations into SQLite. Vector indexing and search are planned. See the [delivery tracker](TRACKER.md) for current progress.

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
localai list
localai status
localai reindex
localai remove ~/Documents
```

The default workspace is `~/.localai`. Choose a different location with `LOCALAI_WORKSPACE` or `localai --workspace /path/to/workspace init`. Folder registrations use canonical paths and reject overlapping roots. Removing a registration requires confirmation and preserves the original files.

`add` scans the folder and queues supported files. Run `extract` to process those jobs and save text with page, section, line, or row references. After filesystem changes, run `reindex` followed by `extract`. To retry failed jobs, run `reindex --retry-failed` followed by `extract`. `status` shows scan errors, extraction progress, and queue counts.

Extraction supports PDFs with selectable text, DOCX, UTF-8 TXT and Markdown, XLSX, and comma-delimited UTF-8 CSV. XLSX extraction reads saved cell values without recalculating formulas.

To skip files or directories, edit `exclusions` in the workspace's `config.yaml`. Patterns without a slash match a file or directory name at any depth, patterns containing a slash match the path relative to each registered folder, and a trailing slash matches directories only. For example:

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
