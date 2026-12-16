"""Command-line entry point for LocalAI."""

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from localai import extraction, jobs, scanner, workspace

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


@app.command()
def status(ctx: typer.Context) -> None:
    """Show discovery, queue, and indexing status."""
    with report_errors(), workspace.connect(ctx.obj) as connection:
        connection.execute("BEGIN")
        folders, last_scan = connection.execute(
            "SELECT COUNT(*), MAX(last_scan_at) FROM folders"
        ).fetchone()
        discovered, extracted, indexed = connection.execute(
            """
            SELECT COUNT(*), COUNT(CASE WHEN extracted_revision = revision THEN 1 END), COUNT(indexed_at)
            FROM files WHERE present = 1
            """
        ).fetchone()
        counts = dict(connection.execute(
            """
            SELECT CASE WHEN status = 'running' AND lease_until <= ? THEN 'pending' ELSE status END
                   AS effective_status, COUNT(*)
            FROM processing_jobs GROUP BY effective_status
            """,
            (time.time(),),
        ).fetchall())
        typer.echo(f"Registered folders: {folders}")
        typer.echo(f"Discovered files: {discovered}")
        typer.echo(f"Extracted files: {extracted}")
        typer.echo(f"Indexed files: {indexed}")
        typer.echo(f"Pending jobs: {counts.get('pending', 0)}")
        typer.echo(f"Running jobs: {counts.get('running', 0)}")
        typer.echo(f"Failed jobs: {counts.get('failed', 0)}")
        typer.echo(f"Last scan (UTC): {last_scan or 'never'}")
        typer.echo("Daemon: planned")
        typer.echo(f"Metadata storage: {(ctx.obj / 'metadata.db').stat().st_size} bytes")
        for error in connection.execute(
            """
            SELECT folders.path AS folder, scan_errors.path, scan_errors.message
            FROM scan_errors JOIN folders ON folders.id = scan_errors.folder_id
            ORDER BY folder, scan_errors.path
            """
        ):
            typer.echo(f"Scan error: {Path(error['folder']) / error['path']}: {error['message']}")
        for job in connection.execute(
            """
            SELECT j.id, j.last_error, folders.path AS folder, files.path
            FROM processing_jobs AS j
            JOIN files ON files.id = j.file_id
            JOIN folders ON folders.id = files.folder_id
            WHERE j.status = 'failed' ORDER BY j.id
            """
        ):
            typer.echo(f"Failed job {job['id']}: {Path(job['folder']) / job['path']}: {job['last_error']}")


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
