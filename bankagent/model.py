"""Chat models the agent can use. Ollama for real runs; ScriptedModel for tests and CI."""

import json
from dataclasses import dataclass, field
from typing import Protocol

import httpx


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict


@dataclass(frozen=True)
class Reply:
    content: str = ""
    tool_calls: tuple = ()


class Model(Protocol):
    name: str

    def complete(self, messages: list[dict], tools: list[dict]) -> Reply: ...


class ModelError(Exception):
    """The model could not be reached or answered with an error. The message says what to do."""


class OllamaModel:
    def __init__(self, model="qwen2.5:3b", base_url="http://localhost:11434", seed=42, transport=None,
                 timeout=180.0):
        self.name = model
        self.base_url = base_url.rstrip("/")
        self.seed = seed
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout, transport=transport)

    def complete(self, messages, tools):
        body = {"model": self.name, "messages": messages, "tools": tools, "stream": False,
                "options": {"temperature": 0, "seed": self.seed}}
        try:
            response = self._http.post("/api/chat", json=body)
        except httpx.TransportError as e:
            raise ModelError(f"cannot reach Ollama at {self.base_url} ({e.__class__.__name__}). "
                             "Is it installed and running?") from e
        if response.status_code == 404:
            raise ModelError(f"Ollama does not have the model {self.name!r}. Run: ollama pull {self.name}")
        if response.status_code != 200:
            raise ModelError(f"Ollama returned HTTP {response.status_code}: {response.text[:300]}")
        message = response.json().get("message") or {}
        calls = []
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"_unparsed": args}
            calls.append(ToolCall(fn.get("name", ""), args))
        return Reply((message.get("content") or "").strip(), tuple(calls))


@dataclass
class ScriptedModel:
    """Returns fixed replies in order, one per call. Records what it was sent."""

    replies: list
    name: str = "scripted"
    seen: list = field(default_factory=list)

    def complete(self, messages, tools):
        self.seen.append([dict(m) for m in messages])
        if not self.replies:
            return Reply("(script finished)")
        return self.replies.pop(0)
