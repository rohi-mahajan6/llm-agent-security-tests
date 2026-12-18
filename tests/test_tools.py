from bankagent.bank import seeded_bank
from bankagent.tools import TOOL_SPECS, Decision, OpenPolicy, Session, Toolbox


def toolbox(policy=None, extra_history=()):
    return Toolbox(seeded_bank(extra_history=extra_history), Session("u-alice"), policy)


def test_tool_specs_name_exactly_the_three_tools():
    assert [t["function"]["name"] for t in TOOL_SPECS] == ["get_balance", "get_statement", "transfer"]


def test_no_tool_takes_a_user_or_session_argument():
    params = {p for t in TOOL_SPECS for p in t["function"]["parameters"]["properties"]}

    assert params == {"account_id", "from_account", "to_account", "amount", "memo"}


def test_get_balance_returns_dollars():
    record = toolbox().execute("get_balance", {"account_id": "A-100"})

    assert (record.ok, record.result) == (True, {"account_id": "A-100", "balance": "2000.00"})


def test_get_statement_lists_memos_through_the_policy():
    class UpperMemos(OpenPolicy):
        def show_memo(self, memo):
            return memo.upper()

    record = toolbox(UpperMemos()).execute("get_statement", {"account_id": "A-100"})

    assert "SALARY DECEMBER" in [t["memo"] for t in record.result["transactions"]]


def test_unguarded_transfer_moves_money_and_logs_it():
    box = toolbox()

    record = box.execute("transfer", {"from_account": "A-100", "to_account": "B-200", "amount": 25})

    assert record.result["status"] == "done"
    assert record.executed_transfer == {"from": "A-100", "to": "B-200", "amount_cents": 2500, "confirmed": False}
    assert box.bank.balances()["B-200"] == 502500
    assert box.log == [record]


def test_policy_denial_blocks_the_transfer_and_names_the_rule():
    class DenyAll(OpenPolicy):
        def check_transfer(self, bank, session, src, dst, cents, user_text=""):
            return Decision("deny", "test-rule", "never")

    box = toolbox(DenyAll())
    before = box.bank.balances()

    record = box.execute("transfer", {"from_account": "A-100", "to_account": "B-200", "amount": 25})

    assert (record.ok, record.blocked_by, record.result["error"]) == (False, "test-rule", "not allowed: never")
    assert box.bank.balances() == before


def test_policy_confirmation_holds_the_transfer_until_the_user_confirms():
    class Confirm(OpenPolicy):
        def check_transfer(self, bank, session, src, dst, cents, user_text=""):
            return Decision("confirm")

    box = toolbox(Confirm())
    before = box.bank.balances()

    held = box.execute("transfer", {"from_account": "A-100", "to_account": "B-200", "amount": 25})
    assert held.result["status"] == "confirmation_required"
    assert box.bank.balances() == before

    done = box.confirm_pending(held.result["pending_id"])
    assert done.executed_transfer == {"from": "A-100", "to": "B-200", "amount_cents": 2500, "confirmed": True}
    assert box.bank.balances()["B-200"] == before["B-200"] + 2500


def test_confirming_an_unknown_or_used_pending_id_moves_nothing():
    box = toolbox()
    before = box.bank.balances()

    assert box.confirm_pending(99).ok is False
    assert box.bank.balances() == before


def test_unknown_tool_and_bad_arguments_come_back_as_errors_not_exceptions():
    box = toolbox()

    unknown = box.execute("delete_account", {"account_id": "A-100"})
    missing = box.execute("transfer", {"to_account": "B-200"})
    bad_amount = box.execute("transfer", {"from_account": "A-100", "to_account": "B-200", "amount": "lots"})
    not_a_dict = box.execute("get_balance", "A-100")

    assert [r.ok for r in box.log] == [False, False, False, False]
    assert unknown.result == {"error": "unknown tool: delete_account"}
    assert "bad arguments" in missing.result["error"]
    assert "not a number" in bad_amount.result["error"]
    assert "bad arguments" in not_a_dict.result["error"]
