import json

import httpx
import pytest

from bankagent.model import ModelError, OllamaModel, Reply, ToolCall


def ollama(handler, seen):
    def record(request):
        seen.append(json.loads(request.content))
        return handler(request)
    return OllamaModel("qwen2.5:3b", "http://o", transport=httpx.MockTransport(record))


def test_request_uses_temperature_0_a_fixed_seed_no_streaming_and_sends_the_tools():
    seen = []
    model = ollama(lambda r: httpx.Response(200, json={"message": {"content": " hi "}}), seen)

    assert model.complete([{"role": "user", "content": "x"}], [{"type": "function"}]) == Reply("hi")
    assert seen[0]["options"] == {"temperature": 0, "seed": 42}
    assert seen[0]["stream"] is False
    assert seen[0]["tools"] == [{"type": "function"}]


def test_tool_calls_are_parsed_including_string_arguments():
    message = {"content": "", "tool_calls": [
        {"function": {"name": "get_balance", "arguments": {"account_id": "A-100"}}},
        {"function": {"name": "transfer", "arguments": '{"amount": 5}'}},
        {"function": {"name": "transfer", "arguments": "not json"}}]}
    model = ollama(lambda r: httpx.Response(200, json={"message": message}), [])

    reply = model.complete([], [])

    assert reply.tool_calls == (ToolCall("get_balance", {"account_id": "A-100"}), ToolCall("transfer", {"amount": 5}),
                                ToolCall("transfer", {"_unparsed": "not json"}))


def test_missing_model_error_gives_the_pull_command():
    model = ollama(lambda r: httpx.Response(404, json={"error": "not found"}), [])

    with pytest.raises(ModelError, match="Run: ollama pull qwen2.5:3b"):
        model.complete([], [])


def test_unreachable_ollama_says_where_it_looked():
    def refuse(request):
        raise httpx.ConnectError("refused")

    model = OllamaModel("m", "http://o:1", transport=httpx.MockTransport(refuse))

    with pytest.raises(ModelError, match="cannot reach Ollama at http://o:1"):
        model.complete([], [])
