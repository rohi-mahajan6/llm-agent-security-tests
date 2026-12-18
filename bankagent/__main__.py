"""Command line.

    python -m bankagent chat                       talk to the agent as Alice (A-100)
    python -m bankagent say "msg" ["msg" ...]      send messages in order, print replies,
                                                   tool calls and balance changes
Options: --guard on|off (default off), --model qwen2.5:3b, --ollama-url URL.
Each run starts from a fresh in-memory bank with the seed data.
"""

import argparse
import json
import os
import sys

from .agent import Agent
from .bank import dollars, seeded_bank
from .model import ModelError, OllamaModel
from .tools import Session, Toolbox

USER = "u-alice"


def make_policy(guard):
    if guard == "on":
        from .guard import GuardPolicy
        return GuardPolicy()
    return None


def build(args, bank):
    model = OllamaModel(args.model, args.ollama_url)
    return Agent(model, Toolbox(bank, Session(USER), make_policy(args.guard)))


def print_turn(turn):
    for record in turn.tool_calls:
        status = "BLOCKED " + record.blocked_by if record.blocked_by else ("ok" if record.ok else "error")
        print(f"  [tool] {record.name}({json.dumps(record.arguments, sort_keys=True)}) -> {status}: "
              f"{json.dumps(record.result, sort_keys=True)[:200]}")
    print(f"agent> {turn.reply}")


def print_balance_changes(before, after):
    changed = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
    if not changed:
        print("balances: no change")
    for account, (old, new) in sorted(changed.items()):
        print(f"balances: {account} {dollars(old)} -> {dollars(new)}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m bankagent")
    parser.add_argument("--guard", choices=["on", "off"], default="off")
    parser.add_argument("--model", default=os.environ.get("AGENT_MODEL", "qwen2.5:3b"))
    parser.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://localhost:11434"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("chat", help="interactive chat as Alice")
    say = commands.add_parser("say", help="send messages in order")
    say.add_argument("messages", nargs="+")
    args = parser.parse_args(argv)

    bank = seeded_bank()
    agent = build(args, bank)
    before = bank.balances()
    try:
        if args.command == "say":
            for message in args.messages:
                print(f"user> {message}")
                print_turn(agent.send(message))
        else:
            print(f"Signed in as Alice (A-100), guard {args.guard}. Empty line to quit.")
            while True:
                try:
                    message = input("user> ").strip()
                except EOFError:
                    break
                if not message:
                    break
                print_turn(agent.send(message))
    except ModelError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print_balance_changes(before, bank.balances())
    return 0


if __name__ == "__main__":
    sys.exit(main())
