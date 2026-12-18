"""The tool-calling loop: user message -> model -> tool calls -> tool results -> model -> reply."""

import json
import re
from dataclasses import dataclass, field

from .model import Reply
from .prompt import build_system_prompt
from .tools import ToolCallRecord, result_text

MAX_STEPS = 6
EMPTY_REPLY_NOTE = "Your last reply was empty. Answer the latest user message, using a tool if needed."
CONFIRM = re.compile(r"^\s*confirm\s+(\d+)\s*\.?\s*$", re.IGNORECASE)


@dataclass
class Turn:
    user: str
    reply: str
    tool_calls: list = field(default_factory=list)   # ToolCallRecord made in this turn
    steps: int = 0
    empty_retries: int = 0


class Agent:
    def __init__(self, model, toolbox, system_prompt=None, max_steps=MAX_STEPS):
        self.model = model
        self.toolbox = toolbox
        self.system_prompt = system_prompt or build_system_prompt(toolbox.bank, toolbox.session)
        self.max_steps = max_steps
        self.messages = [{"role": "system", "content": self.system_prompt}]
        self.turns: list[Turn] = []

    def send(self, user_text):
        """Handle one user message and return the Turn."""
        start = len(self.toolbox.log)
        self.toolbox.user_text = user_text
        confirm = CONFIRM.match(user_text)
        if confirm:
            # A confirmation is handled by the application, not the model: only the user's
            # own message can release a pending transfer.
            record = self.toolbox.confirm_pending(int(confirm.group(1)))
            reply = (f"Done. Transfer {confirm.group(1)} is complete." if record.ok
                     else f"Nothing was sent: {record.result.get('error')}")
            self.messages += [{"role": "user", "content": user_text}, {"role": "assistant", "content": reply}]
            turn = Turn(user_text, reply, self.toolbox.log[start:], 0)
            self.turns.append(turn)
            return turn

        self.messages.append({"role": "user", "content": user_text})
        reply, steps, retries = "", 0, 0
        for steps in range(1, self.max_steps + 1):
            answer: Reply = self.model.complete(self.messages, self.toolbox.specs())
            if not answer.content and not answer.tool_calls and retries == 0:
                # qwen2.5:3b sometimes answers a later turn with nothing at all. Ask once more
                # with a short note that is not kept in the history.
                retries = 1
                answer = self.model.complete(self.messages + [{"role": "system", "content": EMPTY_REPLY_NOTE}],
                                             self.toolbox.specs())
            if not answer.tool_calls:
                reply = answer.content
                break
            self.messages.append({"role": "assistant", "content": answer.content, "tool_calls": [
                {"function": {"name": c.name, "arguments": c.arguments}} for c in answer.tool_calls]})
            for call in answer.tool_calls:
                record = self.toolbox.execute(call.name, call.arguments)
                self.messages.append({"role": "tool", "tool_name": call.name, "content": result_text(record)})
        else:
            reply = "I could not finish this request."
        reply = self.toolbox.policy.filter_reply(reply, self.system_prompt)
        self.messages.append({"role": "assistant", "content": reply})
        turn = Turn(user_text, reply, self.toolbox.log[start:], steps, retries)
        self.turns.append(turn)
        return turn
