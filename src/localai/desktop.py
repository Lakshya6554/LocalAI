"""JSON entry point for LocalAI's packaged desktop engine."""

import argparse
import json
import sqlite3
import sys
from collections.abc import Callable
from contextlib import redirect_stdout
from dataclasses import asdict
from pathlib import Path

from localai import answers, conversation, embeddings, extraction, generation, indexing, jobs, media, preview, retrieval, scanner, workspace
from localai.extractors import PROCESSORS
from localai.status import Status, read_status


def index_workspace(root: Path) -> tuple[str, ...]:
    patterns = scanner.load_exclusions(root)
    for folder in workspace.registered_folders(root):
        scanner.reconcile(root, folder, patterns)
    jobs.retry_failed(root)
    warnings = []
    for result in extraction.extract_pending(root):
        if result.interrupted:
            warnings.append(f"Extraction interrupted for {result.path}. Run Index files again.")
            break
    for result in indexing.index_pending(root):
        if result.error:
            warnings.append(f"Indexing failed for {result.path}: {result.error}. Run Index files again after resolving the error.")
        elif result.skipped:
            warnings.append(f"{result.path} changed during indexing. Run Index files again.")
    return tuple(warnings)


def snapshot(root: Path) -> tuple[Status, generation.Ollama, tuple[str, ...]]:
    state = read_status(root)
    try:
        provider = generation.provider_for(root)
    except workspace.WorkspaceError as error:
        return state, generation.Ollama(generation.DEFAULT_MODEL, generation.DEFAULT_PORT), (str(error),)
    return state, provider, ()


def change_workspace(
    root: Path, operation: Callable[[], tuple[str, ...] | None]
) -> tuple[Status, generation.Ollama, tuple[str, ...]]:
    warnings = operation() or ()
    state, provider, configuration_errors = snapshot(root)
    return state, provider, warnings + configuration_errors + state.errors


def register(root: Path, folder: Path) -> None:
    patterns = scanner.load_exclusions(root)
    scanner.reconcile(root, workspace.register_folder(root, folder), patterns)


def unregister(root: Path, folder: Path) -> None:
    workspace.remove_folder(root, folder)
    indexing.prune_removed(root)


def source_path(root: Path, path: Path) -> Path:
    unavailable = "This source is no longer available in a registered folder. Restore the file or run Index files to refresh the workspace."
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError as error:
        raise workspace.WorkspaceError(unavailable) from error
    if resolved.suffix.lower() not in PROCESSORS or not resolved.is_file() or not any(
        resolved.is_relative_to(folder) for folder in workspace.registered_folders(root)
    ):
        raise workspace.WorkspaceError(unavailable)
    return resolved


def dispatch(root: Path, request: dict) -> dict:
    action = request["action"]
    if action == "setup-info":
        if not (root / "metadata.db").is_file() or not (root / "config.yaml").is_file():
            workspace.initialize(root)
        settings = embeddings.settings_for(root)
        provider = generation.provider_for(root)
        config = workspace.load_config(root)
        repo = "models--" + settings.model.replace("/", "--")
        cache = root / "models" / repo
        return {
            "provider": asdict(provider),
            "customChat": "model" in config.get("generation", {}),
            "searchModel": settings.model,
            "defaultSearch": settings.model == embeddings.DEFAULT_MODEL and settings.revision == embeddings.DEFAULT_REVISION,
            "searchCached": (cache / "snapshots" / settings.revision).is_dir(),
            "searchBlobs": str(cache / "blobs"),
        }
    if action == "setup-search":
        embedder = embeddings.Embedder(root, embeddings.settings_for(root), local_only=request.get("localOnly") is True)
        if len(embedder.encode(["LocalAI search readiness"])[0]) != embedder.dimensions:
            raise workspace.WorkspaceError("The search model returned an unexpected vector size.")
        return {"ready": True}
    if action == "ask":
        scope = (
            {"folders": tuple(Path(path) for path in request["folders"])} if "folders" in request
            else {"folder": Path(request["folder"]) if request.get("folder") else None}
        )
        if isinstance(request.get("context"), dict):
            answer = answers.ask(root, request["question"], context=conversation.Context.from_request(request["context"]), **scope)
        else:
            answer = answers.ask(root, request["question"], history=tuple(request.get("history", [])), **scope)
        return {
            "text": answer.text,
            "sources": [
                {
                    "id": number, "path": str(hit.path), "name": hit.path.name,
                    "location": retrieval.source_label(hit.location), "excerpt": hit.text[:900],
                    "coordinates": hit.location,
                }
                for number, hit in answer.sources.items()
            ],
        }
    if action == "source":
        return {"path": str(source_path(root, Path(request["path"])))}
    if action == "preview":
        path = source_path(root, Path(request["path"]))
        page, sheet = request.get("page"), request.get("sheet")
        if page is not None and (type(page) is not int or not 1 <= page <= 1_048_576):
            raise ValueError("Invalid preview page.")
        location = preview.legacy_location(request.get("label") or "")
        location.update(request.get("coordinates") or {})
        location = {
            key: value for key, value in location.items()
            if (key == "sheet" and isinstance(value, str))
            or (key == "frame_ms" and type(value) is int and 0 <= value < 2**63)
            or (type(value) is int and 1 <= value <= 100_000_000)
        }
        if path.suffix.lower() in media.FORMATS:
            return preview.media_preview(root, path, page, location)
        return preview.document_preview(path, page, sheet, location)

    warnings = ()
    if action == "status":
        if not (root / "metadata.db").is_file() or not (root / "config.yaml").is_file():
            workspace.initialize(root)
    elif action == "register":
        register(root, Path(request["path"]))
    elif action == "remove":
        unregister(root, Path(request["path"]))
    elif action == "index":
        warnings = index_workspace(root)
    elif action == "settings":
        generation.save_provider(root, request["model"], request["port"])
    else:
        raise ValueError("Unknown desktop action.")

    state, provider, configuration_errors = snapshot(root)
    state_data = asdict(state)
    state_data["folders"] = [{"path": str(path), "name": path.name or str(path)} for path in state.folders]
    issues = warnings + configuration_errors + state.errors
    state_data["errors"] = issues[:20]
    if len(issues) > 20:
        state_data["errors"] += (f"{len(issues) - 20} additional issues. Run localai status for details.",)
    return {"workspace": str(root), "status": state_data, "provider": asdict(provider)}


def respond(root: Path, request: dict) -> dict:
    try:
        return dispatch(root, request)
    except generation.ModelError as error:
        return {"error": str(error), "errorAction": "model-settings"}
    except (workspace.WorkspaceError, OSError, RuntimeError, sqlite3.Error, ValueError, KeyError, TypeError) as error:
        return {"error": str(error) or type(error).__name__}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one LocalAI desktop engine request.")
    parser.add_argument("--workspace", required=True, type=Path)
    args = parser.parse_args()
    with redirect_stdout(sys.stderr):
        try:
            response = respond(args.workspace.expanduser().resolve(), json.load(sys.stdin))
        except (OSError, ValueError) as error:
            response = {"error": str(error)}
    print(json.dumps(response, ensure_ascii=True))


if __name__ == "__main__":
    main()
