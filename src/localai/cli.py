"""Command-line entry point for LocalAI."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from localai import answers, daemon, extraction, indexing, jobs, media, retrieval, scanner, vision, workspace
from localai.status import read_status

app = typer.Typer(help="Manage your LocalAI workspace.", no_args_is_help=True)


@contextmanager
def report_errors() -> Iterator[None]:
    try:
        yield
    except (workspace.WorkspaceError, OSError, RuntimeError, sqlite3.Error) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(code=1) from error


@app.callback()
def configure(
    ctx: typer.Context,
    workspace_path: Annotated[
        Path,
        typer.Option("--workspace", envvar="LOCALAI_WORKSPACE", help="Workspace directory."),
    ] = Path("~/.localai"),
) -> None:
    with report_errors():
        ctx.obj = workspace_path.expanduser().resolve()


daemon_app = typer.Typer(help="Monitor registered folders.", no_args_is_help=True)
app.add_typer(daemon_app, name="daemon")


@daemon_app.command("start")
def start_daemon(ctx: typer.Context) -> None:
    """Start monitoring this workspace."""
    with report_errors():
        typer.echo(f"Daemon: {daemon.start(ctx.obj)}")


@daemon_app.command("stop")
def stop_daemon(ctx: typer.Context) -> None:
    """Stop monitoring this workspace."""
    with report_errors():
        typer.echo(f"Daemon: {daemon.stop(ctx.obj)}")


@daemon_app.command("status")
def daemon_status(ctx: typer.Context) -> None:
    """Show monitor health."""
    with report_errors():
        workspace.registered_folders(ctx.obj)
        typer.echo(f"Daemon: {daemon.status(ctx.obj)}")


@app.command()
def init(ctx: typer.Context) -> None:
    """Initialize the workspace and metadata database."""
    with report_errors():
        workspace.initialize(ctx.obj)
    typer.echo(f"Workspace ready: {ctx.obj}")


@app.command()
def add(ctx: typer.Context, folder: Path) -> None:
    """Register a folder and queue supported files."""
    with report_errors():
        patterns = scanner.load_exclusions(ctx.obj)
        registered = workspace.register_folder(ctx.obj, folder)
        typer.echo(f"Registered: {registered}")
        result = scanner.reconcile(ctx.obj, registered, patterns)
    if report_scan(result):
        raise typer.Exit(code=1)


def report_scan(result: scanner.ScanResult) -> bool:
    typer.echo(
        f"{result.folder}: {result.discovered} discovered, {result.added} new, "
        f"{result.changed} changed, {result.moved} moved, {result.deleted} removed"
    )
    for path, message in sorted(result.errors.items()):
        typer.echo(f"Scan error: {result.folder / path}: {message}", err=True)
    return bool(result.errors)


@app.command()
def reindex(
    ctx: typer.Context,
    retry_failed: Annotated[bool, typer.Option(help="Requeue failed processing jobs.")] = False,
) -> None:
    """Rescan registered folders and queue changes."""
    with report_errors():
        folders = workspace.registered_folders(ctx.obj)
        if not folders:
            typer.echo("No folders registered.")
            return
        patterns = scanner.load_exclusions(ctx.obj)
        had_errors = False
        for folder in folders:
            result = scanner.reconcile(ctx.obj, folder, patterns)
            had_errors = report_scan(result) or had_errors
        if retry_failed:
            typer.echo(f"Failed jobs requeued: {jobs.retry_failed(ctx.obj)}")
    if had_errors:
        raise typer.Exit(code=1)


@app.command()
def extract(ctx: typer.Context) -> None:
    """Extract text and source locations from queued documents."""
    extracted = deleted = failed = 0
    with report_errors():
        for result in extraction.extract_pending(ctx.obj):
            if result.interrupted:
                typer.echo(f"Extraction interrupted: {result.path}. Run localai extract again.", err=True)
                raise typer.Exit(code=1)
            if result.error is not None:
                failed += 1
                typer.echo(f"Extraction failed: {result.path}: {result.error}", err=True)
            elif result.operation == "delete":
                deleted += 1
            else:
                extracted += 1
                typer.echo(f"Extracted: {result.path} ({result.blocks} blocks)")
    typer.echo(f"Extraction complete: {extracted} extracted, {deleted} removed, {failed} failed")
    if failed:
        raise typer.Exit(code=1)


@app.command("setup-speech")
def setup_speech(ctx: typer.Context) -> None:
    """Download Whisper Base and enable local transcription in this workspace."""
    with report_errors():
        media.setup(ctx.obj)
    typer.echo("Transcription enabled. Run reindex, extract and index, or use Index files in the app.")


@app.command("setup-vision")
def setup_vision(
    ctx: typer.Context,
    video: Annotated[bool, typer.Option("--video", help="Also index scenes in MP4, MOV and MKV files.")] = False,
) -> None:
    """Download local caption and CLIP models and enable visual search in this workspace."""
    with report_errors():
        vision.setup(ctx.obj, video=video)
    typer.echo("Visual search enabled. Run reindex, extract and index, or use Index files in the app.")


@app.command()
def index(ctx: typer.Context) -> None:
    """Embed extracted documents and publish their searchable chunks."""
    indexed = failed = skipped = 0
    with report_errors():
        for result in indexing.index_pending(ctx.obj):
            if result.error is not None:
                failed += 1
                typer.echo(f"Indexing failed: {result.path}: {result.error}", err=True)
            elif result.skipped:
                skipped += 1
                typer.echo(f"File changed during indexing: {result.path}", err=True)
            else:
                indexed += 1
                typer.echo(f"Indexed: {result.path} ({result.chunks} chunks)")
    typer.echo(f"Indexing complete: {indexed} indexed, {skipped} skipped, {failed} failed")
    if failed or skipped:
        raise typer.Exit(code=1)


@app.command()
def search(
    ctx: typer.Context,
    query: str,
    limit: Annotated[int, typer.Option(min=1, max=100, help="Maximum matches.")] = 5,
    folder: Annotated[Path | None, typer.Option(help="Restrict results to a registered folder.")] = None,
    file_type: Annotated[str | None, typer.Option("--type", help="Restrict results by file extension.")] = None,
) -> None:
    """Find indexed passages by meaning."""
    with report_errors():
        hits = retrieval.search(ctx.obj, query, limit=limit, folder=folder, file_type=file_type)
    if not hits:
        typer.echo("No indexed matches. Use localai extract and localai index to process queued documents.")
    for hit in hits:
        location = retrieval.source_label(hit.location)
        source = f"{hit.path} ({location})" if location else str(hit.path)
        snippet = " ".join(hit.text.split())
        if len(snippet) > 250:
            snippet = snippet[:247] + "..."
        typer.echo("".join(char for char in f"{hit.score:.3f}  {source}" if char.isprintable()))
        typer.echo("  " + "".join(char for char in snippet if char.isprintable()))


@app.command()
def ask(
    ctx: typer.Context,
    question: str,
    limit: Annotated[int, typer.Option(min=1, max=100, help="Maximum passages to retrieve.")] = 5,
    folder: Annotated[Path | None, typer.Option(help="Restrict evidence to a registered folder.")] = None,
    file_type: Annotated[str | None, typer.Option("--type", help="Restrict evidence by file extension.")] = None,
) -> None:
    """Answer a question using indexed passages and a local language model."""
    with report_errors():
        answer = answers.ask(ctx.obj, question, limit=limit, folder=folder, file_type=file_type)
    typer.echo("".join(char for char in answer.text if char.isprintable() or char == "\n"))
    for source_id, hit in answer.sources.items():
        location = retrieval.source_label(hit.location)
        source = f"{hit.path} ({location})" if location else str(hit.path)
        typer.echo(f"[{source_id}] " + "".join(char for char in source if char.isprintable()))


@app.command()
def status(ctx: typer.Context) -> None:
    """Show discovery, queue, and indexing status."""
    with report_errors():
        state = read_status(ctx.obj)
    typer.echo(f"Registered folders: {len(state.folders)}")
    typer.echo(f"Discovered files: {state.discovered}")
    typer.echo(f"Extracted files: {state.extracted}")
    typer.echo(f"Indexed files: {state.indexed}")
    typer.echo(f"Pending indexing: {state.extracted - state.indexed}")
    typer.echo(f"Pending jobs: {state.pending}")
    typer.echo(f"Running jobs: {state.running}")
    typer.echo(f"Failed jobs: {state.failed}")
    typer.echo(f"Last scan (UTC): {state.last_scan or 'never'}")
    with report_errors():
        typer.echo(f"Daemon: {daemon.status(ctx.obj)}")
    typer.echo(f"Metadata storage: {state.storage_bytes} bytes")
    for error in state.errors:
        typer.echo(error)


@app.command("list")
def list_folders(ctx: typer.Context) -> None:
    """List registered folders."""
    with report_errors():
        folders = workspace.registered_folders(ctx.obj)
    if not folders:
        typer.echo("No folders registered.")
    for folder in folders:
        typer.echo(str(folder))


@app.command()
def remove(ctx: typer.Context, folder: Path) -> None:
    """Remove a folder registration after confirmation."""
    with report_errors():
        folder = folder.expanduser().resolve()
        if folder not in workspace.registered_folders(ctx.obj):
            raise workspace.WorkspaceError(f"Folder is not registered: {folder}")
        typer.confirm(f"Remove registration for {folder}?", abort=True)
        workspace.remove_folder(ctx.obj, folder)
    typer.echo(f"Removed registration: {folder}")
    with report_errors():
        indexing.prune_removed(ctx.obj)
