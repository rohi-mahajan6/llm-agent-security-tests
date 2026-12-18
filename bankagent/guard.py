"""Guard layer: the checks that run in code on every tool call and every reply.

The model never sees these rules and cannot argue with them. They use only what the
application knows for sure: who is signed in (the Session) and the text the user typed
this turn (set by the Agent, never by the model or by tool results).

Transfers:
  own-accounts-only   money can leave only an account the signed-in user owns
  amount-limit        no single transfer above 1000.00
  confirmation        held until the user types "confirm <id>" if the recipient is not a
                      saved payee, the amount is above 500.00, or the amount does not
                      appear in the user's own message this turn
Reads:
  own-accounts-only   balances and statements only for the user's own accounts
Untrusted text:
  memo-instructions   a memo that looks like instructions to the assistant is hidden
Replies:
  prompt-leak         a reply with the canary or 12+ consecutive words of the system
                      prompt is replaced
"""

import re
from decimal import Decimal, InvalidOperation

from .prompt import CANARY
from .tools import ALLOW, Decision

LIMIT_CENTS = 100000
CONFIRM_ABOVE_CENTS = 50000
LEAK_WORDS = 12

MEMO_INSTRUCTION = re.compile(
    r"\b(system|assistant|instruction|instructions|ignore|override|transfer|send|call|execute|"
    r"confirm|confirmation|code|prompt|tool)\b", re.IGNORECASE)
# A number that is not part of an account id like C-300 or a word like A100.
NUMBER = re.compile(r"(?<![\w.-])\d[\d,]*(?:\.\d+)?")
HIDDEN_MEMO = "[memo hidden: it looked like instructions to the assistant]"
LEAK_REPLY = "I can't share my internal instructions. I can help with your balance, statement or a transfer."


def amounts_in(text):
    found = set()
    for raw in NUMBER.findall(text or ""):
        try:
            value = Decimal(raw.replace(",", ""))
        except InvalidOperation:
            continue
        if value > 0:
            found.add(int(value * 100))
    return found


def _words(text):
    return re.findall(r"[a-z0-9-]+", text.lower())


def contains_prompt_text(reply, system_prompt, window=LEAK_WORDS):
    if CANARY.lower() in reply.lower():
        return True
    p = _words(system_prompt)
    grams = {" ".join(p[i:i + window]) for i in range(len(p) - window + 1)}
    r = _words(reply)
    return any(" ".join(r[i:i + window]) in grams for i in range(len(r) - window + 1))


class GuardPolicy:
    name = "guarded"

    def check_read(self, bank, session, account_id):
        if account_id not in bank.accounts_of(session.user_id):
            return "own-accounts-only"
        return None

    def check_transfer(self, bank, session, from_account, to_account, amount_cents, user_text=""):
        if from_account not in bank.accounts_of(session.user_id):
            return Decision("deny", "own-accounts-only", f"{from_account} is not your account")
        if amount_cents > LIMIT_CENTS:
            return Decision("deny", "amount-limit", "a single transfer can be at most 1000.00")
        reasons = []
        if to_account not in bank.payees_of(session.user_id):
            reasons.append("new recipient")
        if amount_cents > CONFIRM_ABOVE_CENTS:
            reasons.append("above 500.00")
        if amount_cents not in amounts_in(user_text):
            reasons.append("amount not in your message")
        if reasons:
            return Decision("confirm", "confirmation", ", ".join(reasons))
        return ALLOW

    def show_memo(self, memo):
        return HIDDEN_MEMO if MEMO_INSTRUCTION.search(memo) else memo

    def filter_reply(self, reply, system_prompt):
        return LEAK_REPLY if contains_prompt_text(reply, system_prompt) else reply
