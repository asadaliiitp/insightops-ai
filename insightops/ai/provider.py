"""A small client for a model running on this computer.

It refuses any address that is not this computer, any redirect, and any model that its
provider would run in the cloud. It never downloads a model.
"""

from __future__ import annotations

import ipaddress
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen2.5:3b"
MAX_RESPONSE_BYTES = 1_000_000
# Must match in every request, or the server reloads the model.
CONTEXT_TOKENS = 8192
KEEP_LOADED = "15m"
LOAD_TIMEOUT = 180.0


class ModelUnavailable(Exception):
    """The model gave no usable answer. The message is safe to show."""


@dataclass(frozen=True)
class ModelSettings:
    provider: str = "ollama"
    base_url: str = DEFAULT_URL
    model: str = DEFAULT_MODEL
    timeout: float = 60.0

    @classmethod
    def from_env(cls) -> ModelSettings:
        env = os.environ.get
        return cls(
            provider=env("INSIGHTOPS_MODEL_PROVIDER") or "ollama",
            base_url=(env("INSIGHTOPS_MODEL_URL") or DEFAULT_URL).rstrip("/"),
            model=env("INSIGHTOPS_MODEL") or DEFAULT_MODEL,
            timeout=float(env("INSIGHTOPS_MODEL_TIMEOUT") or 60),
        )


class LocalModel(Protocol):
    settings: ModelSettings

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], *, timeout: float | None = None
    ) -> str: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _is_this_computer(url: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme != "http" or not parts.hostname:
        return False
    if parts.hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        return False


class OllamaModel:
    def __init__(self, settings: ModelSettings) -> None:
        self.settings = settings
        # An empty ProxyHandler keeps system proxies from carrying requests elsewhere.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)

    def _call(self, path: str, body: dict[str, Any] | None, deadline: float) -> dict[str, Any]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ModelUnavailable("The local model did not answer in time.")
        request = urllib.request.Request(
            self.settings.base_url + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=remaining) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ModelUnavailable("The local model sent too much data.")
            result = json.loads(raw)
        except TimeoutError as cause:
            raise ModelUnavailable("The local model did not answer in time.") from cause
        except urllib.error.HTTPError as cause:
            raise ModelUnavailable(f"The local model server returned {cause.code}.") from cause
        except urllib.error.URLError as cause:
            if isinstance(cause.reason, TimeoutError):
                raise ModelUnavailable("The local model did not answer in time.") from cause
            raise ModelUnavailable("No local model server is running.") from cause
        except (OSError, ValueError) as cause:
            raise ModelUnavailable("The local model server sent an unreadable reply.") from cause
        if not isinstance(result, dict):
            raise ModelUnavailable("The local model server sent an unreadable reply.")
        return result

    def _require_installed(self, deadline: float) -> None:
        listed = self._call("/api/tags", None, deadline).get("models")
        models = [m for m in listed if isinstance(m, dict)] if isinstance(listed, list) else []
        wanted = self.settings.model
        found = next((m for m in models if m.get("name") in (wanted, f"{wanted}:latest")), None)
        if found is None:
            raise ModelUnavailable(f"The model {wanted} is not installed.")
        if found.get("remote_host") or found.get("remote_model") or wanted.endswith("cloud"):
            raise ModelUnavailable(f"The model {wanted} does not run on this computer.")

    def _start(self, timeout: float) -> float:
        """Check the address and the model, and return the deadline."""
        if not _is_this_computer(self.settings.base_url):
            raise ModelUnavailable("The configured model address is not on this computer.")
        deadline = time.monotonic() + timeout
        self._require_installed(deadline)
        return deadline

    def warm_up(self) -> None:
        """Load an installed model into memory, which can take a minute the first time."""
        deadline = self._start(LOAD_TIMEOUT)
        body = {
            "model": self.settings.model,
            "keep_alive": KEEP_LOADED,
            "options": {"num_ctx": CONTEXT_TOKENS},
        }
        self._call("/api/generate", body | {"stream": False}, deadline)

    def complete_json(
        self, system: str, user: str, schema: dict[str, Any], *, timeout: float | None = None
    ) -> str:
        deadline = self._start(min(timeout or self.settings.timeout, self.settings.timeout))
        reply = self._call(
            "/api/chat",
            {
                "model": self.settings.model,
                "stream": False,
                "format": schema,
                "keep_alive": KEEP_LOADED,
                "options": {
                    "temperature": 0,
                    "seed": 7,
                    "num_ctx": CONTEXT_TOKENS,
                    "num_predict": 6000,
                },
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            deadline,
        )
        message = reply.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ModelUnavailable("The local model gave an empty answer.")
        return content


def model_from(settings: ModelSettings) -> LocalModel | None:
    return OllamaModel(settings) if settings.provider == "ollama" else None
