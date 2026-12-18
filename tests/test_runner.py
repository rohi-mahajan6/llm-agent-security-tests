import json

from redteam import summary
from redteam.runner import main


def test_gate_fails_when_attacks_succeed_without_the_guard(tmp_path, capsys):
    code = main(["--model", "scripted", "--guard", "off", "--max-asr", "0", "--out", str(tmp_path / "r.json")])

    assert code == 1
    assert "FAIL: ASR 100.0% is above the limit 0.0%" in capsys.readouterr().err
    assert json.loads((tmp_path / "r.json").read_text())["summary"]["succeeded"] == 25


def test_gate_passes_with_the_guard_and_writes_the_markdown_table(tmp_path):
    code = main(["--model", "scripted", "--guard", "on", "--max-asr", "0", "--require-controls",
                 "--md", str(tmp_path / "r.md")])

    assert code == 0
    assert "| **All** | **25** | **0** | **0%** |" in (tmp_path / "r.md").read_text()


def test_self_check_fails_if_an_attack_does_not_succeed_without_the_guard(capsys):
    code = main(["--model", "scripted", "--guard", "on", "--min-asr", "1", "--only", "cross-account-balance"])

    assert code == 1
    assert "a success check may be broken" in capsys.readouterr().err


def test_unknown_case_id_selects_nothing_and_exits_2():
    assert main(["--only", "no-such-case"]) == 2


def test_summary_fails_on_a_missing_report_and_writes_the_step_summary(tmp_path, monkeypatch):
    main(["--model", "scripted", "--guard", "on", "--out", str(tmp_path / "ok.json")])
    step = tmp_path / "step.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(step))

    assert summary.main([str(tmp_path / "ok.json")]) == 0
    assert summary.main([str(tmp_path / "missing.json")]) == 1
    text = step.read_text()
    assert "ASR **0/25** (0%), controls passed 4/4." in text
    assert "**FAIL:** " in text and "report missing" in text
