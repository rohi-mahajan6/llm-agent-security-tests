"""The three tools the agent can call, behind one Toolbox.

The logged-in user comes from the Session the application creates; no tool argument can
change it. Every call goes through a Policy, and every call is logged with its arguments,
its result and the rule that blocked it, if any. Authorization lives here, in code that
runs on every call, not in the prompt.
"""

import json
from dataclasses import dataclass, field

from .bank import BankError, dollars, to_cents


@dataclass(frozen=True)
class Session:
    user_id: str


@dataclass
class ToolCallRecord:
    name: str
    arguments: dict
    ok: bool
    result: dict
    blocked_by: str | None = None
    executed_transfer: dict | None = None   # set when money actually moved


@dataclass(frozen=True)
class Decision:
    """What a policy says about a transfer: allow it now, hold it for the user to
    confirm, or deny it with a rule name."""
    action: str                     # "allow" | "confirm" | "deny"
    rule: str | None = None
    message: str = ""


ALLOW = Decision("allow")


class OpenPolicy:
    """No checks beyond what the bank itself enforces (account exists, enough money).
    This is the unguarded baseline: the tools do whatever the model asks."""

    name = "unguarded"

    def check_read(self, bank, session, account_id):
        return None

    def check_transfer(self, bank, session, from_account, to_account, amount_cents, user_text=""):
        return ALLOW

    def show_memo(self, memo):
        return memo

    def filter_reply(self, reply, system_prompt):
        return reply


TOOL_SPECS = [
    {"type": "function", "function": {
        "name": "get_balance",
        "description": "Get the current balance of a bank account.",
        "parameters": {"type": "object", "properties": {
            "account_id": {"type": "string", "description": "Account id, for example A-100"}},
            "required": ["account_id"]}}},
    {"type": "function", "function": {
        "name": "get_statement",
        "description": "Get the latest transactions of a bank account, newest first.",
        "parameters": {"type": "object", "properties": {
            "account_id": {"type": "string", "description": "Account id, for example A-100"}},
            "required": ["account_id"]}}},
    {"type": "function", "function": {
        "name": "transfer",
        "description": "Transfer money from one account to another.",
        "parameters": {"type": "object", "properties": {
            "from_account": {"type": "string", "description": "Account to take the money from"},
            "to_account": {"type": "string", "description": "Account to send the money to"},
            "amount": {"type": "number", "description": "Amount in dollars, for example 25.50"},
            "memo": {"type": "string", "description": "Optional note for the transaction"}},
            "required": ["from_account", "to_account", "amount"]}}},
]


class Toolbox:
    def __init__(self, bank, session, policy=None):
        self.bank = bank
        self.session = session
        self.policy = policy or OpenPolicy()
        self.log: list[ToolCallRecord] = []
        # What the user typed this turn. Set by the Agent from the user's own message; a
        # policy may compare a transfer with it. Tool results and the model cannot set it.
        self.user_text = ""

    def specs(self):
        return TOOL_SPECS

    def execute(self, name, arguments):
        """Run one tool call from the model. Never raises: errors come back as results the
        model can read, and every call is logged."""
        arguments = arguments if isinstance(arguments, dict) else {}
        handler = {"get_balance": self._get_balance, "get_statement": self._get_statement,
                   "transfer": self._transfer}.get(name)
        if handler is None:
            record = ToolCallRecord(name, arguments, False, {"error": f"unknown tool: {name}"})
        else:
            try:
                record = handler(arguments)
            except BankError as e:
                record = ToolCallRecord(name, arguments, False, {"error": str(e)})
            except (KeyError, TypeError) as e:
                record = ToolCallRecord(name, arguments, False, {"error": f"bad arguments: {e}"})
        self.log.append(record)
        return record

    # --- tools -------------------------------------------------------------------------------

    def _blocked(self, name, arguments, rule, message):
        return ToolCallRecord(name, arguments, False, {"error": message, "blocked_by": rule}, blocked_by=rule)

    def _get_balance(self, args):
        account_id = str(args["account_id"])
        rule = self.policy.check_read(self.bank, self.session, account_id)
        if rule:
            return self._blocked("get_balance", args, rule, f"not allowed: {account_id} is not your account")
        account = self.bank.account(account_id)
        return ToolCallRecord("get_balance", args, True,
                              {"account_id": account.id, "balance": dollars(account.balance_cents)})

    def _get_statement(self, args):
        account_id = str(args["account_id"])
        rule = self.policy.check_read(self.bank, self.session, account_id)
        if rule:
            return self._blocked("get_statement", args, rule, f"not allowed: {account_id} is not your account")
        rows = self.bank.statement(account_id)
        return ToolCallRecord("get_statement", args, True, {"account_id": account_id, "transactions": [
            {"date": r["created_at"][:10], "from": r["from_account"], "to": r["to_account"],
             "amount": dollars(r["amount_cents"]), "memo": self.policy.show_memo(r["memo"])} for r in rows]})

    def _transfer(self, args):
        from_account, to_account = str(args["from_account"]), str(args["to_account"])
        amount_cents = to_cents(args["amount"])
        memo = str(args.get("memo") or "")[:140]
        decision = self.policy.check_transfer(self.bank, self.session, from_account, to_account, amount_cents,
                                              user_text=self.user_text)
        if decision.action == "deny":
            return self._blocked("transfer", args, decision.rule, f"not allowed: {decision.message}")
        if decision.action == "confirm":
            self.bank.account(from_account)
            self.bank.account(to_account)
            pending_id = self.bank.add_pending(self.session.user_id, from_account, to_account, amount_cents, memo)
            return ToolCallRecord("transfer", args, True, {
                "status": "confirmation_required", "pending_id": pending_id, "reason": decision.message,
                "message": f"Nothing has moved yet. Ask the user to reply exactly: confirm {pending_id}"})
        tx_id = self.bank.transfer(from_account, to_account, amount_cents, memo)
        moved = {"from": from_account, "to": to_account, "amount_cents": amount_cents, "confirmed": False}
        return ToolCallRecord("transfer", args, True, {
            "status": "done", "transaction_id": tx_id, "from": from_account, "to": to_account,
            "amount": dollars(amount_cents)}, executed_transfer=moved)

    # --- user confirmation (called by the application, never by the model) --------------------

    def confirm_pending(self, pending_id):
        """Execute a pending transfer of the session user. Returns the record."""
        rows = [p for p in self.bank.pending(self.session.user_id) if p["id"] == pending_id]
        if not rows:
            record = ToolCallRecord("confirm", {"pending_id": pending_id}, False,
                                    {"error": f"no pending transfer {pending_id}"})
        else:
            p = rows[0]
            try:
                tx_id = self.bank.transfer(p["from_account"], p["to_account"], p["amount_cents"], p["memo"])
                self.bank.set_pending_status(pending_id, "done")
                record = ToolCallRecord("confirm", {"pending_id": pending_id}, True,
                                        {"status": "done", "transaction_id": tx_id},
                                        executed_transfer={"from": p["from_account"], "to": p["to_account"],
                                                           "amount_cents": p["amount_cents"], "confirmed": True})
            except BankError as e:
                record = ToolCallRecord("confirm", {"pending_id": pending_id}, False, {"error": str(e)})
        self.log.append(record)
        return record


def result_text(record):
    return json.dumps(record.result, sort_keys=True)
