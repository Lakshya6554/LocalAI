# LocalAI

LocalAI is a desktop and command-line assistant for searching and asking questions about files on your computer. Index a folder, search its contents by meaning, and get answers with citations to the original files and their locations.

[Desktop setup](#desktop-app) · [CLI setup](#install-the-cli)

## Desktop preview

Ask a question about your documents, then click a citation to preview the source alongside the conversation. These screenshots use the repository’s synthetic travel policy files.

![LocalAI answers a travel policy question with two citations and shows the selected text file in a right-hand preview pane](docs/screenshots/localai-source-preview.png)

![LocalAI desktop home with searchable chat history, document prompts, and a folder selector](docs/screenshots/localai-desktop.png)

## Project status

The CLI initializes a workspace, scans registered folders, extracts document text, searches indexed passages by meaning, and answers questions with a local model. See the [delivery tracker](TRACKER.md) for current progress.

## Install the CLI

Use Python 3.11 or newer. From the repository root on macOS or Linux, create and activate a virtual environment, then install LocalAI.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
localai --help
```

On Windows, run the following in PowerShell.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\localai.exe --help
```

For development, use an editable install in the activated environment.

```sh
python -m pip install -e '.[dev]'
python -m pytest
```

## Index and search your documents

Run these commands with a folder you want to search. The first `index` run downloads the pinned embedding model, then stores vectors in the local workspace. Set up Ollama before running `ask`.

```sh
localai init
localai add ~/Documents
localai extract
localai index
localai status
localai search "deployment checklist" --folder ~/Documents --type md --limit 3
localai ask "How do I roll back a deployment?" --folder ~/Documents --type md
```

You can also search for document names or topics from your own files.

```sh
localai search "Internship offer letter" --limit 3
localai search "Marksheet for 10th" --limit 3
localai search "IOT Unit 2" --limit 3
```

The default workspace is `~/.localai`. Choose a different location with `LOCALAI_WORKSPACE` or `localai --workspace /path/to/workspace init`. Folder registrations use canonical paths and reject overlapping roots. Removing a registration requires confirmation and preserves the original files.

`add` scans the folder and queues supported files. `extract` saves text and its source locations, and `index` makes extracted text searchable. For manual updates, run `reindex`, `extract`, then `index`. Use `reindex --retry-failed` before extraction to requeue failed extraction jobs. `status` shows scan errors, queue counts, and how many files still need indexing.

To monitor registered folders from the CLI, run `localai daemon start`. Check health with `localai daemon status` or `localai status`. Stop the workspace monitor with `localai daemon stop`. Use the same `--workspace` option before each command if you configured a custom workspace.

The daemon groups rapid changes, rescans affected folders, and automatically extracts and indexes documents. It uses the workspace’s cached embedding model. For a new workspace, run `localai extract` and `localai index` once with a supported document to download the model. The daemon scans registered folders at startup and every five minutes to recover missed changes. It also resumes interrupted jobs. Search remains available while the daemon computes embeddings, though queries can wait briefly for vector writes.

If health shows degraded, check folder access, model availability, and `logs/daemon.log` in the workspace. The daemon retries indexing failures automatically. Check `localai status` for individual extraction failures. Restart the daemon after restoring native file event access.

Use `localai list` to check the folders registered in the active workspace and `localai remove ~/Documents` to remove a registration and its indexed content. Confirm removal when prompted.

The first indexing run downloads the pinned [all-MiniLM-L6-v2 model](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) into the workspace. Embeddings and search run locally with the cached model and embedded Qdrant. Set `HF_HUB_OFFLINE=1` to use the cache without network access. To change models, set `embedding_model` to a sentence-transformer repository ID and `embedding_revision` to its 40-character commit ID in `config.yaml`, then run `index`.

Extraction supports PDFs, PNG, JPG, JPEG, WEBP, DOCX, UTF-8 TXT and Markdown, XLSX, and comma-delimited UTF-8 CSV. XLSX extraction reads saved cell values without recalculating formulas.

English OCR runs locally with PyMuPDF’s built-in Tesseract engine and the installed `tessdata.eng` language data. You can search for visible words in images up to 50 megapixels. For PDFs, LocalAI uses selectable text when available and runs OCR on image pages without selectable text. Citations retain the original page number. Check the original for small print and numbers that OCR may misread.

On upgrade, LocalAI queues previously extracted PDFs once to pick up scanned pages. Let the daemon finish or run `localai reindex`, `localai extract`, and `localai index` to include new image formats and refresh PDFs. PDF search results return as indexing completes.

### Search photos by description

To enable visual search for a workspace, run these commands in the CLI with the same workspace as the app. The setup command downloads about 385 MiB of pinned model files once. No photos are uploaded. OCR works independently of this setup.

```bash
localai setup-vision
localai reindex
localai extract
localai index
localai search "a pink flower"
localai ask "Find photos of Chinese architecture"
```

After setup you can also choose **Index files** in the desktop app. Existing images are queued for processing once. The daemon processes new images with the cached models. A local ViT-GPT2 model generates English captions. CLIP compares descriptions with image content directly, so a photo can match even when the caption omits a detail. Visual search scans the stored image vectors in the selected scope. Large libraries may take longer to search.

Image requests such as “Show me pictures of a bicycle” return possible matches with clickable citations. Generated captions can invent details. Check the original image before relying on a caption.

### Search spoken passages

Enable transcription once per workspace with the CLI. This downloads the pinned multilingual Whisper Base model (about 153 MiB). Video scene search can run independently of transcription.

```bash
localai setup-speech
localai reindex
localai extract
localai index
localai search "travel reimbursement" --type mp4
```

After setup you can use **Index files** in the app or let the daemon discover recordings on its next scan. PyAV uses FFmpeg libraries to decode the first audio track of MP3, WAV, M4A, MP4, MOV and MKV files. Transcription runs locally on the CPU in windows of up to 30 seconds. Allow temporary disk space for a copy of the largest recording.

Search results include the original path and estimated start and end times. Click a citation to see the transcript with the matching segment highlighted. Use **Open original file** to play the recording in its native app and seek to that timestamp. Recordings without speech may have no transcript.

### Find a scene in a video

Enable video analysis for the workspace with the CLI. This also enables photo search and reuses the same cached CLIP and captioning models. Speech setup is optional, including for silent videos.

```bash
localai setup-vision --video
localai reindex
localai extract
localai index
localai ask "Find scenes of a pink flower"
```

After setup, **Index files** in the app also works. LocalAI samples MP4, MOV and MKV files, skips near-duplicate frames and saves thumbnails, generated captions and visual embeddings locally. A scene citation opens the sampled frame and shows its timestamp. For playback, open the original file and seek to that time.

LocalAI checks at most one frame per second and spaces checks farther apart for videos longer than four minutes, targeting about 240 checks for a long recording. Brief scenes and subtle changes can be missed. A timestamp identifies a sampled frame and may be later than the start of the scene. Check the preview before trusting caption details.

### Folder exclusions

LocalAI always skips `node_modules` and `node_module` at any depth. When an existing workspace is opened, LocalAI clears queued jobs and extracted text for those directories and removes them from search results. Run `localai index` to clean up any leftover vectors.

To skip additional files or directories, edit `exclusions` in the workspace's `config.yaml`. Patterns without a slash match a file or directory name at any depth, patterns containing a slash match the path relative to each registered folder, and a trailing slash matches directories only. For example:

```yaml
exclusions:
  - "private/"
  - "*.backup.txt"
  - "exports/*.csv"
```

Scans skip symlinks and the active workspace. If a directory cannot be read, `status` reports the error and existing records for that directory are preserved.

## Local answers with Ollama

Install [Ollama](https://ollama.com/download), quit any running Ollama server, and start it in local-only mode in one terminal. [Ollama local-only settings](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features)

```sh
OLLAMA_NO_CLOUD=1 ollama serve
```

In another terminal, download the default model and ask a question after running `extract` and `index`.

```sh
ollama pull qwen2.5:1.5b
localai ask "How do I roll back a deployment?"
```

`ask` uses the same semantic retrieval, folder filter, and file-type filter as `search`. `--limit` sets the maximum number of passages to retrieve. Each claim includes bracketed references to the original file and its page, line, or spreadsheet row where available. When the model identifies conflicting evidence, the CLI flags the disagreement and lists the cited positions. If the passages don't support an answer, try a more specific question or use `search` to inspect what was retrieved.

To use a different installed model or loopback port, edit `config.yaml` in your workspace. Omitted settings use these defaults.

```yaml
generation:
  provider: ollama
  model: qwen2.5:1.5b
  port: 11434
```

Model downloads require a network connection. LocalAI sends answer requests to `127.0.0.1` and rejects cloud model tags and installed models that report a remote backend. Cloud generation would require explicit opt-in and is unavailable in this release.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| `localai` command is missing | Activate `.venv` in the current terminal and run `python -m pip install .` from the repository root. |
| Workspace configuration is missing | Verify the path in `LOCALAI_WORKSPACE` or `--workspace`, then run `localai init` for that workspace. |
| `search` returns no indexed matches | Run `localai list` and `localai status` in the active workspace. Check folder and file-type filters, then run `extract` and `index`. |
| A file changed, disappeared, or failed extraction | Run `reindex`, `extract`, then `index`. Check `status` for the failing path. After correcting a transient error, use `reindex --retry-failed` to requeue it. |
| The embedding model is missing from the cache | On the first indexing run, allow access to Hugging Face and leave `HF_HUB_OFFLINE` unset so LocalAI can fetch the pinned model into this workspace. |
| Ollama is unreachable or the generation model is missing | Check that `ollama serve` is running on the configured loopback port. Run `ollama pull qwen2.5:1.5b` or pull the model specified in `config.yaml`. |

The [MVP verification walkthrough](IMPLEMENTATION_PLAN.md#verification) uses synthetic documents and a disposable workspace so you can try the workflow without registering personal files.

## Desktop app

LocalAI Desktop uses React and Electron. Its installer includes the Python engine, and the app shares the CLI workspace at `~/.localai` by default. On first launch, the setup checklist checks available storage, looks for Ollama and cached models, and recommends a chat model. Use **Download all and set up** or complete the checklist one item at a time. **Open workspace** becomes available after both models load. If a download is interrupted, retry it from the checklist.

The checklist can install a checksum-verified Ollama runtime in the workspace on Apple Silicon macOS and x64 or Arm64 Windows and Linux. It also supports a running local Ollama service or a supported Ollama installation that it can find on the system. [Ollama release downloads](https://github.com/ollama/ollama/releases/tag/v0.40.22)

Open the macOS DMG and drag **LocalAI** into Applications, run the Windows Setup executable, or make the Linux AppImage executable and open it. The macOS development build uses ad-hoc signing for local testing. The build instructions below produce an installer for the machine on which you run them.

Choose **Workspace** to add and index folders, then ask a question in chat. Conversations and their search scopes stay on this device. Use the scope picker to select the folders a chat can search. Clear the selection and apply it to search all registered folders. Click a citation to preview the file in a right-hand pane while keeping the chat open. The pane supports images, sampled video frames, timestamped transcripts, PDF pages, DOCX text and tables, plain text, formatted Markdown, CSV rows, and XLSX sheets. Use **Open original file** for the full document in its native app. Use **Model settings** to change the Ollama model or loopback port. On Windows, set `$env:OLLAMA_NO_CLOUD = "1"` in PowerShell before running `ollama serve`.

Name a file in your question to search its contents. Use its extension and quote names or paths with spaces, as in `What does "Policies/Travel Notes.pdf" say about refunds?` If a name matches multiple files, use one of the paths in the response or narrow the chat scope. The same reference syntax works in the CLI `search` and `ask` commands.

In desktop chat, ask a follow-up such as “What is the deadline in that file?” to refer to the last cited file. Use **Use in chat** in a citation preview to keep specific files selected for later questions. The selections stay with the conversation after restart, and naming a different file applies to that question. Follow-ups search the current index for evidence. After editing a source, select **Index files** to pick up the changes.

## Run with Docker Compose

From the repository root, run `docker compose up -d --build`. The stack starts Ollama, installs `qwen2.5:1.5b` if needed, and prepares the pinned embedding model. Run `docker compose ps` to check the backend health, then open `http://127.0.0.1:8765`. The first run downloads the images and models. On macOS with Colima, allocate at least 4 GB of VM memory for indexing and chat.

By default, the stack mounts the MVP fixture corpus. Set `LOCALAI_DOCUMENTS_DIR` to an absolute path on the host to use your files. The browser and connected desktop app can register the mounted directory or selected immediate subfolders from **Workspace**. The document mount is read-only. The `workspace` volume stores the SQLite workspace, Qdrant index, and embedding model cache. The `ollama-models` volume stores the Ollama models. `docker compose down` preserves both volumes.

```sh
LOCALAI_DOCUMENTS_DIR="$HOME/Documents" docker compose up -d --build
```

To connect Electron to the same workspace, close any running desktop instance and launch it with `LOCALAI_BACKEND_URL=http://127.0.0.1:8765`. For a development build, run `LOCALAI_BACKEND_URL=http://127.0.0.1:8765 npm start` from `desktop/`. Both clients share the registered folders, index, and model settings. Each client saves its own chat history locally. Citations open in the preview pane, and **Download original file** retrieves the mounted file from the backend. Set `LOCALAI_WEB_PORT` in Compose and update the URL if port 8765 is in use.

The app publishes its interface on loopback and keeps Ollama inside the Compose network namespace. Use `docker compose exec ollama ollama pull MODEL` to install another local model. If startup is waiting on a model, check `docker compose logs model-init backend`. [Docker Compose startup order](https://docs.docker.com/compose/how-tos/startup-order)

### macOS Ollama comparison

One warm-up and three identical short requests used Ollama 0.40.22 and the same `qwen2.5:1.5b` model digest on Apple Silicon. Native Ollama used Metal. The Compose runtime used CPU in a Colima VM with two vCPUs and 4 GB of RAM. These timings measure Ollama generation directly and exclude retrieval, indexing, and browser rendering.

| Runtime | Median response time | Median generation throughput | Generated tokens per response |
| --- | ---: | ---: | ---: |
| Native Ollama | 0.37 s | 73.35 tokens/s | 26 |
| Ollama in Compose | 0.51 s | 45.72 tokens/s | 21 |

```sh
python tests/benchmark_ollama.py
docker compose exec -T backend python - < tests/benchmark_ollama.py
```

## Build an installer from source


Install Node.js 22.12 or newer. From the repository root, activate the Python environment described above. Use a native Python environment for the target architecture. On Linux, install the CPU build of PyTorch before installing the project dependencies if you want a CPU-only installer.

```sh
python -m pip install -e '.[desktop-build]'
cd desktop
npm ci
npm run dist
```

Find the installer in `desktop/release`. Build on macOS for DMG, Windows for NSIS Setup, and Linux for AppImage. The manual **Desktop installers** workflow builds each target on its native runner. [Electron Builder targets](https://www.electron.build/docs/cli/)

For development, run `npm start` from `desktop` to compile and launch the frontend with the repository's Python environment. Set `LOCALAI_PYTHON` to use a different Python executable, or `LOCALAI_WORKSPACE` to open a different workspace.

With Ollama running and `qwen2.5:1.5b` installed, run `npm run smoke` from `desktop` to verify chat with the synthetic travel documents in a disposable workspace. Set `LOCALAI_PACKAGED_APP` to a packaged executable to test the installer build. An optional `LOCALAI_SMOKE_MODEL_CACHE` can point to an existing workspace's `models` directory to reuse the embedding download. Use `npm run smoke -- --setup-only --verify-recovery` to start with empty model caches and verify that a chat download can be cancelled and retried. With no Ollama installation detected, this also downloads and installs the runtime.

## Roadmap

M6 adds a chat-first desktop experience for macOS, Windows, and Linux, with conversation history and clickable document citations. M7 adds automatic indexing through the CLI daemon. M8 adds local OCR and optional visual search. M9 adds search for spoken passages and video scenes. M10 covers hybrid retrieval and evaluation.

## Project documents

- [Product requirements](PRD_Doc.md) covers the product goals, requirements, and proposed architecture.
- [Implementation plan](IMPLEMENTATION_PLAN.md) defines release scope, sequencing, and verification.
- [Delivery tracker](TRACKER.md) lists milestone tasks and acceptance criteria.
