"""Generate answers with a locally installed Ollama model."""

import json
import re
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from pathlib import Path

import yaml

from localai.workspace import WorkspaceError, connect, load_config, write_config

DEFAULT_MODEL = "qwen2.5:1.5b"
DEFAULT_PORT = 11434
MAX_RESPONSE_BYTES = 1024 * 1024


class ModelError(WorkspaceError):
    """An Ollama runtime or model configuration error."""


class IncompleteAnswer(WorkspaceError):
    """The local model returned an incomplete answer."""


@dataclass(frozen=True)
class Ollama:
    model: str
    port: int

    def request(self, route: str, payload: dict | None = None) -> dict:
        connection = HTTPConnection("127.0.0.1", self.port, timeout=120)
        try:
            if payload is None:
                connection.request("GET", route)
            else:
                connection.request("POST", route, json.dumps(payload), {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise ModelError(f"Ollama returned HTTP {response.status} for {route}. Check the Ollama logs and model settings.")
            body = response.read(MAX_RESPONSE_BYTES + 1)
        except TimeoutError as error:
            raise ModelError("Ollama timed out. Try a shorter question or choose a smaller model in Model settings.") from error
        except (OSError, HTTPException) as error:
            raise ModelError(f"Could not reach local Ollama on port {self.port}. Start ollama serve or check the loopback port in Model settings.") from error
        finally:
            connection.close()

        if len(body) > MAX_RESPONSE_BYTES:
            raise WorkspaceError("Ollama returned an oversized response.")
        try:
            result = json.loads(body)
        except ValueError as error:
            raise WorkspaceError("Ollama returned invalid JSON.") from error
        if not isinstance(result, dict):
            raise WorkspaceError("Ollama returned an unexpected response.")
        return result

    def generate(self, instructions: str, evidence: str, *, response_schema: dict) -> str:
        models = self.request("/api/tags").get("models")
        if not isinstance(models, list):
            raise WorkspaceError("Ollama returned an invalid model list.")
        for model in models:
            if isinstance(model, dict) and model.get("name") == self.model:
                if model.get("remote_host") or model.get("remote_model"):
                    raise ModelError("Choose a local model in Model settings. Cloud generation requires explicit consent and is unavailable in this release.")
                break
        else:
            raise ModelError(f"Local model {self.model} is missing. Run ollama pull {self.model} or choose an installed model.")

        result = self.request("/api/chat", {
            "model": self.model,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": evidence},
            ],
            "format": response_schema,
            "stream": False,
            "options": {"temperature": 0, "num_ctx": 12288, "num_predict": 512},
        })
        message = result.get("message")
        if isinstance(message, dict) and (message.get("tool_calls") or message.get("role") != "assistant"):
            raise WorkspaceError("Ollama returned an unexpected message. Only assistant text is supported.")
        content = message.get("content") if isinstance(message, dict) else None
        if (
            result.get("done") is not True
            or result.get("done_reason") == "length"
            or not isinstance(content, str)
            or not content.strip()
        ):
            raise IncompleteAnswer("Ollama did not produce a complete answer. Try a more specific question.")
        return content.strip()


def provider_for(workspace: Path) -> Ollama:
    settings = load_config(workspace).get("generation", {})
    try:
        return provider_from_settings(settings)
    except WorkspaceError as error:
        raise ModelError(f"{error} Update the local model or port in Model settings.") from error


def provider_from_settings(settings: dict) -> Ollama:
    if not isinstance(settings, dict):
        raise WorkspaceError("generation must be a YAML mapping.")
    if settings.get("provider", "ollama") != "ollama":
        raise WorkspaceError("generation.provider must be ollama. Cloud generation is unavailable in this release.")
    model = settings.get("model", DEFAULT_MODEL)
    if not isinstance(model, str) or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)?(?::[\w.-]+)?", model, re.ASCII):
        raise WorkspaceError("generation.model must be a local Ollama model name, such as qwen2.5:1.5b.")
    if model.lower().endswith((":cloud", "-cloud")):
        raise WorkspaceError("Cloud generation requires explicit consent and is unavailable in this release.")
    if ":" not in model:
        model += ":latest"
    port = settings.get("port", DEFAULT_PORT)
    if type(port) is not int or not 1 <= port <= 65535:
        raise WorkspaceError("generation.port must be an integer between 1 and 65535.")
    return Ollama(model, port)


def save_provider(workspace: Path, model: str, port: int) -> Ollama:
    provider = provider_from_settings({"model": model, "port": port})
    with connect(workspace) as connection:
        connection.execute("BEGIN IMMEDIATE")
        config = load_config(workspace)
        previous = config.get("generation")
        settings = previous.copy() if isinstance(previous, dict) else {}
        settings.update(provider="ollama", model=provider.model, port=provider.port)
        config["generation"] = settings
        write_config(workspace / "config.yaml", yaml.safe_dump(config, sort_keys=False, allow_unicode=True))
    return provider
