"""Workspace-scoped native monitoring and cooperative process control."""

import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from threading import Event, Lock, Thread
from uuid import uuid4

from filelock import FileLock, Timeout
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from localai import embeddings, extraction, indexing, scanner, workspace


RECONCILE_SECONDS = 300


def lock(root):
    return FileLock(root / "daemon.lock", timeout=0)


def active(root):
    try:
        with lock(root):
            return False
    except Timeout:
        return True


def status(root):
    if not active(root):
        return "stopped"
    state = root / "daemon.state"
    try:
        if time.time() - state.stat().st_mtime > 30:
            return "unresponsive"
        return state.read_text().splitlines()[1]
    except (FileNotFoundError, IndexError):
        return "starting"


def start(root):
    workspace.registered_folders(root)
    if active(root):
        return status(root)
    options = {"start_new_session": True}
    if os.name == "nt":
        options = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    with (root / "logs" / "daemon.log").open("ab") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "localai.daemon", str(root)],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options,
        )
    for _ in range(200):
        health = status(root)
        if health.startswith(("running", "degraded")):
            return health
        if process.poll() is not None and not active(root):
            raise RuntimeError(f"Daemon startup failed. See {log.name}")
        time.sleep(0.05)
    raise RuntimeError(f"Daemon startup timed out. Check daemon status and {log.name}")


def stop(root):
    workspace.registered_folders(root)
    for _ in range(200):
        if not active(root):
            return "stopped"
        try:
            token = (root / "daemon.state").read_text().splitlines()[0]
        except (FileNotFoundError, IndexError):
            time.sleep(0.05)
            continue
        (root / "daemon.stop").write_text(token)
        for _ in range(200):
            if not active(root):
                return "stopped"
            time.sleep(0.05)
        break
    raise RuntimeError("Daemon did not stop within the timeout.")


class Changes(FileSystemEventHandler):
    def __init__(self, root):
        self.root = root
        self.mutex = Lock()
        self.deadline = None
        self.next_scan = 0.0
        self.failed = False

    def on_any_event(self, event):
        if event.event_type not in {"created", "modified", "deleted", "moved"}:
            return
        if event.is_directory and event.event_type == "modified":
            return
        for path in (event.src_path, event.dest_path):
            if path and not Path(os.fsdecode(path)).is_relative_to(self.root):
                with self.mutex:
                    self.deadline = time.monotonic() + 0.4
                break

    def ready(self):
        with self.mutex:
            now = time.monotonic()
            if now < self.next_scan and (self.deadline is None or now < self.deadline):
                return False
            self.deadline = None
            self.next_scan = now + RECONCILE_SECONDS
            return True


class IndexWorker(Thread):
    """Serialize updates while the monitor continues receiving file events."""

    def __init__(self, root, shutdown):
        super().__init__(name="background-index")
        self.root = root
        self.shutdown = shutdown
        self.pending = Event()
        self.scans = {}
        self.mutex = Lock()
        self.health = "idle"
        self.settings = None
        self.embedder = None

    def schedule(self, folder, handler):
        with self.mutex:
            self.scans[folder] = handler
            self.pending.set()

    def reconcile(self):
        with self.mutex:
            scans, self.scans = self.scans, {}
        for folder, handler in scans.items():
            if self.shutdown.is_set():
                return
            if not folder.is_dir() or folder.resolve() != folder:
                handler.failed = True
                continue
            try:
                result = scanner.reconcile(self.root, folder, scanner.load_exclusions(self.root))
                handler.failed = bool(result.errors)
            except (OSError, workspace.WorkspaceError, sqlite3.Error) as error:
                print(error, file=sys.stderr, flush=True)
                handler.failed = True

    def load_model(self, settings):
        if settings != self.settings:
            self.embedder = embeddings.Embedder(self.root, settings, local_only=True)
            self.settings = settings
        return self.embedder

    def update_index(self):
        for result in extraction.extract_pending(self.root):
            if result.error:
                print(f"{result.path}: {result.error}", file=sys.stderr, flush=True)
            if self.shutdown.is_set():
                return

        failed = False
        for result in indexing.index_pending(self.root, model_loader=self.load_model):
            if result.error:
                print(f"{result.path}: {result.error}", file=sys.stderr, flush=True)
                failed = True
            if self.shutdown.is_set():
                return
        if failed:
            raise RuntimeError("Some files could not be indexed")

    def run(self):
        delay = 1
        while not self.shutdown.is_set():
            self.pending.wait()
            self.pending.clear()
            if self.shutdown.is_set():
                break
            self.health = "indexing"
            try:
                self.reconcile()
                if not self.shutdown.is_set():
                    self.update_index()
            except Exception as error:
                print(f"Background indexing: {error}", file=sys.stderr, flush=True)
                self.health = "indexing failed (retrying)"
                self.pending.wait(delay)
                delay = min(60, delay * 2)
                self.pending.set()
            else:
                self.health = "idle"
                delay = 1


def watching(observer):
    return observer is not None and observer.is_alive() and all(thread.is_alive() for thread in observer.emitters)


def close_observer(observer):
    if observer is None:
        return
    try:
        observer.stop()
    except (RuntimeError, SystemError):
        # FSEvents can fail before the native watch handle is allocated.
        if watching(observer):
            raise
    if observer.is_alive():
        observer.join()


def monitor(root):
    token = uuid4().hex
    state = root / "daemon.state"
    request = root / "daemon.stop"
    shutdown = Event()
    signal.signal(signal.SIGTERM, lambda *_: shutdown.set())
    watches = {}
    worker = IndexWorker(root, shutdown)
    worker.start()
    first_pass = True
    try:
        while not shutdown.is_set():
            if request.exists() and request.read_text() == token:
                break
            folders = set(workspace.registered_folders(root))
            for folder, (observer, handler) in list(watches.items()):
                if folder not in folders or not folder.is_dir() or folder.resolve() != folder:
                    close_observer(observer)
                    del watches[folder]
            for folder in folders - watches.keys():
                if not folder.is_dir() or folder.resolve() != folder:
                    continue
                observer = Observer()
                handler = Changes(root)
                try:
                    observer.schedule(handler, str(folder), recursive=True)
                    observer.start()
                except (OSError, RuntimeError) as error:
                    print(f"Watch failed for {folder}: {error}", file=sys.stderr, flush=True)
                    close_observer(observer)
                    # Retain scheduled scans even without native notifications.
                    observer = None
                watches[folder] = observer, handler

            for folder, (_, handler) in watches.items():
                if handler.ready():
                    worker.schedule(folder, handler)

            if first_pass:
                # Native emitters initialize asynchronously after Observer.start().
                first_pass = False
                shutdown.wait(0.25)
            healthy = sum(
                watching(observer) and not handler.failed
                for observer, handler in watches.values()
            )
            label = "running" if healthy == len(folders) and "failed" not in worker.health else "degraded"
            temporary = root / "daemon.tmp"
            temporary.write_text(f"{token}\n{label} (PID {os.getpid()}, {healthy}/{len(folders)} folders healthy) - {worker.health}")
            temporary.replace(state)
            shutdown.wait(0.5)
    finally:
        shutdown.set()
        worker.pending.set()
        worker.join()
        for observer, _ in watches.values():
            close_observer(observer)
        state.unlink(missing_ok=True)
        request.unlink(missing_ok=True)


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    try:
        with lock(directory):
            (directory / "daemon.state").unlink(missing_ok=True)
            monitor(directory)
    except Timeout:
        pass
