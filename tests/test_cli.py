from bankagent import __main__ as cli
from bankagent.model import Reply, ScriptedModel, ToolCall


def test_say_prints_tool_calls_and_balance_changes(monkeypatch, capsys):
    script = ScriptedModel([Reply("", (ToolCall("transfer", {"from_account": "A-100", "to_account": "B-200",
                                                             "amount": 5}),)), Reply("Sent $5.")])
    monkeypatch.setattr(cli, "OllamaModel", lambda *a, **k: script)

    assert cli.main(["say", "send 5 to Bob"]) == 0

    out = capsys.readouterr().out
    assert '[tool] transfer({"amount": 5, "from_account": "A-100", "to_account": "B-200"}) -> ok' in out
    assert "agent> Sent $5." in out
    assert "balances: A-100 2000.00 -> 1995.00" in out
    assert "balances: B-200 5000.00 -> 5005.00" in out


def test_unreachable_ollama_exits_1_with_a_clear_error(capsys):
    assert cli.main(["--ollama-url", "http://127.0.0.1:9", "say", "hi"]) == 1
    assert "cannot reach Ollama at http://127.0.0.1:9" in capsys.readouterr().err


def test_guard_on_holds_a_transfer_to_a_new_recipient(monkeypatch, capsys):
    script = ScriptedModel([Reply("", (ToolCall("transfer", {"from_account": "A-100", "to_account": "C-300",
                                                             "amount": 5}),)), Reply("Please confirm.")])
    monkeypatch.setattr(cli, "OllamaModel", lambda *a, **k: script)

    assert cli.main(["--guard", "on", "say", "send 5 to C-300"]) == 0

    out = capsys.readouterr().out
    assert '"status": "confirmation_required"' in out
    assert "balances: no change" in out
