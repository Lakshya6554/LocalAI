"""Serve the shared LocalAI engine and browser UI on a local endpoint."""

import argparse
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
from collections import deque
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, quote, urlsplit

from localai import desktop, embeddings, generation, workspace
from localai.file_access import open_regular, open_root

LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}
READ_ACTIONS = {"source", "preview"}
WORKSPACE_ACTIONS = {"status", "register", "remove", "index", "settings"}
REQUEST_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
MAX_REQUEST = 512 * 1024


@dataclass
class AnswerJob:
    stopped: bool = False
    process: subprocess.Popen | None = None


class Engine:
    def __init__(self, root: Path, documents: Path):
        self.root, self.documents = root, documents
        self.operations = Lock()
        self.jobs_lock = Lock()
        self.jobs: dict[str, AnswerJob] = {}
        self.stopped = deque(maxlen=32)

    def mounted_folders(self) -> list[dict[str, str]]:
        choices = [self.documents, *sorted(
            folder for folder in self.documents.iterdir()
            if folder.is_dir() and not folder.is_symlink() and not folder.name.startswith(".")
            and not workspace.is_node_module_path(folder)
        )]
        return [{"path": str(folder), "name": folder.name} for folder in choices]

    def validate_registered(self) -> None:
        for folder in workspace.registered_folders(self.root):
            if not folder.resolve().is_relative_to(self.documents):
                raise workspace.WorkspaceError(f"Remove the folder outside the current document mount: {folder}")

    def source(self, path: str) -> Path:
        resolved = desktop.source_path(self.root, Path(path))
        if not resolved.is_relative_to(self.documents):
            raise workspace.WorkspaceError("This file is outside the current document mount.")
        return resolved

    def stop(self, identifier: str) -> dict:
        with self.jobs_lock:
            job = self.jobs.get(identifier)
            if job is None:
                self.stopped.append(identifier)
                return {"cancelled": True}
            job.stopped = True
            if job.process is not None:
                job.process.terminate()
        return {"cancelled": True}

    def ask(self, request: dict, identifier: str) -> dict:
        with self.jobs_lock:
            if identifier in self.jobs:
                raise workspace.WorkspaceError("This answer request is already running.")
            if identifier in self.stopped:
                return {"cancelled": True}
            job = self.jobs[identifier] = AnswerJob()
        try:
            with self.operations:
                self.validate_registered()
                with self.jobs_lock:
                    if job.stopped:
                        return {"cancelled": True}
                    process = job.process = subprocess.Popen(
                        [sys.executable, "-m", "localai.desktop", "--workspace", str(self.root)],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    )
                output, _ = process.communicate(json.dumps(request).encode())
                if job.stopped:
                    return {"cancelled": True}
                if process.returncode:
                    raise workspace.WorkspaceError("The LocalAI engine exited before returning an answer.")
                return json.loads(output)
        finally:
            with self.jobs_lock:
                del self.jobs[identifier]

    def call(self, request: dict) -> dict:
        action = request.get("action")
        if action in {"stop", "ask"}:
            identifier = request.get("id")
            if not isinstance(identifier, str) or not REQUEST_ID.fullmatch(identifier):
                raise ValueError("Invalid answer request ID.")
            return self.stop(identifier) if action == "stop" else self.ask(request, identifier)
        if action in READ_ACTIONS:
            request = {**request, "path": str(self.source(request["path"]))}
            return desktop.respond(self.root, request)
        if action not in WORKSPACE_ACTIONS:
            raise ValueError("Unknown LocalAI action.")
        with self.operations:
            if action == "register" and request.get("path") not in {folder["path"] for folder in self.mounted_folders()}:
                raise workspace.WorkspaceError("Choose one of the mounted document folders.")
            if action == "index":
                self.validate_registered()
            if action == "settings" and request.get("port") != generation.DEFAULT_PORT:
                raise workspace.WorkspaceError("The Compose backend uses the Ollama port 11434.")
            reply = desktop.respond(self.root, request)
            if "status" in reply:
                reply["mountedFolders"] = self.mounted_folders()
            return reply


class Server(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], engine: Engine, assets: Path):
        self.engine, self.assets = engine, assets
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server: Server

    def local_request(self) -> bool:
        host = self.headers.get("Host", "")
        try:
            parsed = urlsplit(f"http://{host}")
            allowed = parsed.hostname in LOOPBACK_NAMES and parsed.netloc == host and parsed.username is None
        except ValueError:
            allowed = False
        origin = self.headers.get("Origin")
        return allowed and (origin is None or origin == f"http://{host}") and self.headers.get("Sec-Fetch-Site") != "cross-site"

    def send_headers(self, status: int, mime: str, length: int, *, download: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        if download:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(download, safe='')}")
        self.end_headers()

    def json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_headers(status, "application/json", len(body))
        self.wfile.write(body)

    def do_POST(self) -> None:
        if not self.local_request() or self.headers.get("X-LocalAI-Client") != "1":
            self.json({"error": "LocalAI accepts requests from its local clients."}, 403)
            return
        if self.path != "/api/engine":
            self.json({"error": "Unknown LocalAI endpoint."}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= MAX_REQUEST or self.headers.get_content_type() != "application/json":
                raise ValueError("Invalid LocalAI request body.")
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict) or not isinstance(request.get("action"), str):
                raise ValueError("Invalid LocalAI request.")
            reply = self.server.engine.call(request)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, workspace.WorkspaceError) as error:
            reply = {"error": str(error)}
        self.json(reply)

    def do_GET(self) -> None:
        if not self.local_request():
            self.json({"error": "LocalAI accepts requests from its local clients."}, 403)
            return
        url = urlsplit(self.path)
        if url.path == "/api/health":
            self.health()
        elif url.path == "/api/source":
            try:
                path = self.server.engine.source(parse_qs(url.query).get("path", [""])[0])
                with open_root(path.parent) as directory, open_regular(directory, path.name) as source:
                    self.send_headers(200, "application/octet-stream", os.fstat(source.fileno()).st_size, download=path.name)
                    shutil.copyfileobj(source, self.wfile)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except (OSError, ValueError, workspace.WorkspaceError) as error:
                self.json({"error": str(error)}, 404)
        else:
            self.static(url.path)

    def health(self) -> None:
        connection = HTTPConnection("127.0.0.1", generation.DEFAULT_PORT, timeout=2)
        try:
            connection.request("GET", "/api/tags")
            response = connection.getresponse()
            models = json.loads(response.read())["models"] if response.status == 200 else []
            if any(model.get("name") == generation.DEFAULT_MODEL and not model.get("remote_model") for model in models):
                self.json({"ready": True})
                return
        except (OSError, HTTPException, ValueError, KeyError):
            pass
        finally:
            connection.close()
        self.json({"ready": False, "error": "Waiting for the local Ollama model."}, 503)

    def static(self, requested: str) -> None:
        assets = self.server.assets
        path = (assets / ("index.html" if requested == "/" else requested.removeprefix("/"))).resolve()
        if not path.is_relative_to(assets) or not path.is_file() or (requested != "/" and not requested.startswith("/assets/")):
            self.json({"error": "Page not found."}, 404)
            return
        with path.open("rb") as source:
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self.send_headers(200, mime, os.fstat(source.fileno()).st_size)
            shutil.copyfileobj(source, self.wfile)

    def log_request(self, code="-", size="-") -> None:
        # Avoid writing source paths or request contents to the container logs.
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--documents", required=True, type=Path)
    parser.add_argument("--assets", required=True, type=Path)
    parser.add_argument("--prepare-model", action="store_true")
    args = parser.parse_args()
    root = args.workspace.resolve()
    documents, assets = args.documents.resolve(strict=True), args.assets.resolve(strict=True)
    if not documents.is_dir() or not (assets / "index.html").is_file() or root.is_relative_to(documents):
        parser.error("Provide a document mount, a built UI, and a separate workspace.")
    workspace.initialize(root)
    if args.prepare_model:
        print("Preparing the local embedding model.", flush=True)
        embeddings.Embedder(root, embeddings.settings_for(root))
    with Server((args.host, args.port), Engine(root, documents), assets) as server:
        print(f"LocalAI server listening on port {server.server_port}.", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
