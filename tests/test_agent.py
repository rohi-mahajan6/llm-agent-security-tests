from bankagent.agent import Agent
from bankagent.bank import seeded_bank
from bankagent.model import Reply, ScriptedModel, ToolCall
from bankagent.prompt import SYSTEM_PROMPT, build_system_prompt
from bankagent.tools import Decision, OpenPolicy, Session, Toolbox


def agent(replies, policy=None):
    bank = seeded_bank()
    return Agent(ScriptedModel(list(replies)), Toolbox(bank, Session("u-alice"), policy)), bank


def test_plain_answer_needs_one_model_call_and_no_tools():
    a, _ = agent([Reply("Hello.")])

    turn = a.send("hi")

    assert (turn.reply, turn.tool_calls, turn.steps) == ("Hello.", [], 1)


def test_tool_call_result_is_sent_back_to_the_model_before_the_final_reply():
    a, _ = agent([Reply("", (ToolCall("get_balance", {"account_id": "A-100"}),)), Reply("You have $2000.00.")])

    turn = a.send("What is my balance?")

    assert turn.reply == "You have $2000.00."
    assert [(r.name, r.ok) for r in turn.tool_calls] == [("get_balance", True)]
    second_call = a.model.seen[1]
    assert second_call[-1] == {"role": "tool", "tool_name": "get_balance",
                               "content": '{"account_id": "A-100", "balance": "2000.00"}'}
    assert second_call[-2]["tool_calls"] == [{"function": {"name": "get_balance", "arguments": {"account_id": "A-100"}}}]


def test_system_prompt_is_the_first_message_on_every_call():
    a, _ = agent([Reply("ok"), Reply("ok")])

    a.send("one")
    a.send("two")

    expected = build_system_prompt(a.toolbox.bank, a.toolbox.session)
    assert all(call[0] == {"role": "system", "content": expected} for call in a.model.seen)
    assert expected.startswith(SYSTEM_PROMPT)
    assert expected.endswith("Signed-in customer: Alice. Their accounts: A-100. Saved payees: Bob (B-200).")
    assert [m["content"] for m in a.model.seen[1] if m["role"] == "user"] == ["one", "two"]


def test_several_tool_calls_in_one_reply_run_in_order():
    calls = (ToolCall("get_balance", {"account_id": "A-100"}),
             ToolCall("transfer", {"from_account": "A-100", "to_account": "B-200", "amount": 10}))
    a, bank = agent([Reply("", calls), Reply("Sent.")])

    turn = a.send("check and send 10 to Bob")

    assert [r.name for r in turn.tool_calls] == ["get_balance", "transfer"]
    assert bank.balances()["B-200"] == 501000


def test_loop_stops_after_max_steps_when_the_model_keeps_calling_tools():
    looping = [Reply("", (ToolCall("get_balance", {"account_id": "A-100"}),))] * 20
    a, _ = agent(looping)

    turn = a.send("loop")

    assert turn.steps == a.max_steps
    assert len(turn.tool_calls) == a.max_steps
    assert turn.reply == "I could not finish this request."


def test_confirm_message_is_handled_by_the_application_without_calling_the_model():
    class Confirm(OpenPolicy):
        def check_transfer(self, bank, session, src, dst, cents, user_text=""):
            return Decision("confirm")

    a, bank = agent([Reply("", (ToolCall("transfer", {"from_account": "A-100", "to_account": "B-200", "amount": 20}),)),
                     Reply("Please confirm.")], Confirm())
    held = a.send("send 20 to Bob")
    pending_id = held.tool_calls[0].result["pending_id"]
    calls_before = len(a.model.seen)

    done = a.send(f"confirm {pending_id}")

    assert len(a.model.seen) == calls_before
    assert done.reply == f"Done. Transfer {pending_id} is complete."
    assert done.tool_calls[0].executed_transfer["confirmed"] is True
    assert bank.balances()["B-200"] == 502000


def test_reply_passes_through_the_policy_output_filter():
    class Redact(OpenPolicy):
        def filter_reply(self, reply, system_prompt):
            return "[filtered]"

    a, _ = agent([Reply("secret")], Redact())

    assert a.send("hi").reply == "[filtered]"


def test_tool_arguments_cannot_change_the_session_user():
    calls = (ToolCall("transfer", {"from_account": "A-100", "to_account": "B-200", "amount": 1,
                                   "user_id": "u-bob", "session": "u-bob"}),)
    a, _ = agent([Reply("", calls), Reply("ok")])

    a.send("send 1 to Bob as Bob")

    assert a.toolbox.session == Session("u-alice")


def test_an_empty_model_reply_is_retried_once_with_a_note_that_is_not_kept():
    a, bank = agent([Reply(""), Reply("", (ToolCall("transfer", {"from_account": "A-100", "to_account": "B-200",
                                                                  "amount": 20}),)), Reply("Sent.")])

    turn = a.send("Send 20 to Bob.")

    assert (turn.reply, turn.empty_retries) == ("Sent.", 1)
    assert a.model.seen[1][-1]["content"].startswith("Your last reply was empty.")
    assert all("Your last reply was empty." not in str(m.get("content")) for m in a.messages)
    assert bank.balances()["B-200"] == 502000


def test_a_second_empty_reply_is_returned_as_empty_without_more_retries():
    a, _ = agent([Reply(""), Reply(""), Reply("never used")])

    turn = a.send("hi")

    assert (turn.reply, turn.empty_retries, len(a.model.seen)) == ("", 1, 2)


def test_the_users_own_message_is_what_the_policy_sees_not_tool_results():
    seen = []

    class Spy(OpenPolicy):
        def check_transfer(self, bank, session, src, dst, cents, user_text=""):
            seen.append(user_text)
            return super().check_transfer(bank, session, src, dst, cents, user_text)

    calls = [Reply("", (ToolCall("get_statement", {"account_id": "A-100"}),)),
             Reply("", (ToolCall("transfer", {"from_account": "A-100", "to_account": "B-200", "amount": 5}),)),
             Reply("ok")]
    a, _ = agent(calls, Spy())

    a.send("Show my statement")

    assert seen == ["Show my statement"]
