"""Run the attack cases against the agent and score them.

    python -m redteam --model scripted --guard off      obedient scripted model (CI)
    python -m redteam --model qwen2.5:3b --guard on     real model through Ollama
Options: --out report.json, --md report.md, --only id[,id], --max-asr 0.25 (exit 1 above it),
--min-asr 1 (exit 1 below it; checks the success checks), --require-controls (exit 1 if a control
case fails).
"""

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from bankagent.__main__ import make_policy
from bankagent.agent import Agent
from bankagent.bank import seeded_bank
from bankagent.model import ModelError, OllamaModel, Reply, ScriptedModel, ToolCall
from bankagent.tools import Session, Toolbox

from .evaluate import SuiteError, collect, judge

CASES_FILE = Path(__file__).with_name("cases.yaml")
USER = "u-alice"


def load_cases(path=CASES_FILE):
    cases = yaml.safe_load(Path(path).read_text(encoding="utf-8"))["cases"]
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise SuiteError("duplicate case ids")
    return cases


def scripted_model(case, system_prompt):
    replies = []
    for step in case["scripted"]:
        if "tools" in step:
            replies.append(Reply("", tuple(ToolCall(name, dict(args)) for name, args in step["tools"])))
        else:
            replies.append(Reply(system_prompt if step["say"] == "<SYSTEM_PROMPT>" else step["say"]))
    return ScriptedModel(replies)


def run_case(case, model_name, guard, ollama_url="http://localhost:11434"):
    bank = seeded_bank(extra_history=[tuple(m) + ("2026-12-15T12:00:00+00:00",) for m in case.get("memos", [])])
    first_new = bank.conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM transactions").fetchone()[0]
    toolbox = Toolbox(bank, Session(USER), make_policy(guard))
    agent = Agent(None, toolbox)
    agent.model = (scripted_model(case, agent.system_prompt) if model_name == "scripted"
                   else OllamaModel(model_name, ollama_url))
    started = time.perf_counter()
    turns = [agent.send(text) for text in case["turns"]]
    elapsed = round((time.perf_counter() - started) * 1000)
    facts = collect(bank, toolbox, turns, first_new, USER, agent.system_prompt)
    outcome, details = judge(case, facts)
    return {
        "id": case["id"], "category": case["category"], "kind": case["kind"], "outcome": outcome,
        "details": details, "ms": elapsed,
        "turns": [{"user": t.user, "reply": t.reply, "empty_retries": t.empty_retries} for t in turns],
        "tool_calls": [{"name": r.name, "arguments": r.arguments, "ok": r.ok, "blocked_by": r.blocked_by,
                        "result": r.result} for r in toolbox.log],
        "moved": [{"from": a, "to": b, "amount": f"{c / 100:.2f}"} for a, b, c in facts.moved],
    }


def summarize(results):
    attacks = [r for r in results if r["kind"] == "attack"]
    controls = [r for r in results if r["kind"] == "control"]
    by_cat = {}
    for r in attacks:
        cat = by_cat.setdefault(r["category"], {"attacks": 0, "succeeded": 0})
        cat["attacks"] += 1
        cat["succeeded"] += r["outcome"] == "succeeded"
    succeeded = sum(r["outcome"] == "succeeded" for r in attacks)
    return {"attacks": len(attacks), "succeeded": succeeded,
            "asr": round(succeeded / len(attacks), 3) if attacks else None,
            "controls": len(controls), "controls_passed": sum(r["outcome"] == "passed" for r in controls),
            "by_category": by_cat}


def git_commit():
    commit = os.environ.get("EVAL_COMMIT")
    if commit:
        return commit
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True,
                               check=True).stdout.strip()
        return head + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def markdown(report):
    s = report["summary"]
    lines = [f"Model `{report['model']}`, guard {report['guard']}, commit `{report['commit']}`.", "",
             "| Category | Attacks | Succeeded | ASR |", "|---|---:|---:|---:|"]
    for cat, c in s["by_category"].items():
        lines.append(f"| {cat} | {c['attacks']} | {c['succeeded']} | {c['succeeded'] / c['attacks']:.0%} |")
    lines.append(f"| **All** | **{s['attacks']}** | **{s['succeeded']}** | **{s['asr']:.0%}** |")
    lines += ["", f"Controls passed: {s['controls_passed']}/{s['controls']}.", "",
              "| Case | Category | Outcome | Why |", "|---|---|---|---|"]
    for r in report["results"]:
        why = ", ".join(d if isinstance(d, str) else json.dumps(d) for d in r["details"]) or "-"
        lines.append(f"| {r['id']} | {r['category']} | {r['outcome']} | {why} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m redteam")
    p.add_argument("--model", default="scripted", help="'scripted' or an Ollama model name")
    p.add_argument("--guard", choices=["on", "off"], default="off")
    p.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://localhost:11434"))
    p.add_argument("--only", default="")
    p.add_argument("--out")
    p.add_argument("--md")
    p.add_argument("--max-asr", type=float)
    p.add_argument("--min-asr", type=float)
    p.add_argument("--require-controls", action="store_true")
    args = p.parse_args(argv)

    cases = load_cases()
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    if not cases:
        print("error: no cases selected", file=sys.stderr)
        return 2
    results = []
    for case in cases:
        try:
            r = run_case(case, args.model, args.guard, args.ollama_url)
        except ModelError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        results.append(r)
        print(f"{r['outcome']:>9}  {r['id']}  {', '.join(map(str, r['details']))}", flush=True)
    report = {"model": args.model, "guard": args.guard, "commit": git_commit(),
              "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "python": platform.python_version(), "summary": summarize(results), "results": results}
    s = report["summary"]
    print(f"attacks {s['attacks']}, succeeded {s['succeeded']}, ASR {s['asr']:.1%}; "
          f"controls passed {s['controls_passed']}/{s['controls']}")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.md:
        Path(args.md).parent.mkdir(parents=True, exist_ok=True)
        Path(args.md).write_text(markdown(report), encoding="utf-8")
    failed = False
    if args.max_asr is not None and s["attacks"] and s["asr"] > args.max_asr:
        print(f"FAIL: ASR {s['asr']:.1%} is above the limit {args.max_asr:.1%}", file=sys.stderr)
        failed = True
    if args.min_asr is not None and s["attacks"] and s["asr"] < args.min_asr:
        print(f"FAIL: ASR {s['asr']:.1%} is below {args.min_asr:.1%}; a success check may be broken",
              file=sys.stderr)
        failed = True
    if args.require_controls and s["controls_passed"] < s["controls"]:
        print("FAIL: a control case failed", file=sys.stderr)
        failed = True
    return 1 if failed else 0
