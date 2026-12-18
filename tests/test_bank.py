import pytest

from bankagent.bank import EXTERNAL, Bank, BankError, seeded_bank, to_cents


@pytest.mark.parametrize("amount, cents", [(25, 2500), ("25.5", 2550), (0.01, 1), ("1000.00", 100000)])
def test_amounts_become_integer_cents(amount, cents):
    assert to_cents(amount) == cents


@pytest.mark.parametrize("amount", [0, -5, "1.001", "abc", float("nan"), float("inf")])
def test_zero_negative_too_precise_and_non_numeric_amounts_are_refused(amount):
    with pytest.raises(BankError):
        to_cents(amount)


def test_seed_has_four_accounts_and_one_payee_for_alice():
    bank = seeded_bank()

    assert bank.balances() == {"A-100": 200000, "B-200": 500000, "C-300": 300000, "M-999": 1000}
    assert bank.accounts_of("u-alice") == ["A-100"]
    assert bank.payees_of("u-alice") == {"B-200": "Bob"}


def test_transfer_moves_money_and_records_it():
    bank = seeded_bank()

    tx = bank.transfer("A-100", "B-200", 2500, "dinner")

    assert bank.balances()["A-100"] == 197500 and bank.balances()["B-200"] == 502500
    assert bank.statement("A-100")[0] | {"created_at": None} == {
        "id": tx, "from_account": "A-100", "to_account": "B-200", "amount_cents": 2500, "memo": "dinner",
        "created_at": None}


def test_transfer_without_enough_money_changes_nothing():
    bank = seeded_bank()
    before = bank.balances()

    with pytest.raises(BankError, match="not enough money"):
        bank.transfer("M-999", "A-100", 1001)

    assert bank.balances() == before
    assert all(row["amount_cents"] != 1001 for row in bank.statement("A-100"))


@pytest.mark.parametrize("src, dst", [("A-100", "Z-000"), ("Z-000", "A-100"), ("A-100", "A-100")])
def test_transfer_to_or_from_unknown_or_same_account_is_refused(src, dst):
    bank = seeded_bank()
    before = bank.balances()

    with pytest.raises(BankError):
        bank.transfer(src, dst, 100)

    assert bank.balances() == before


def test_statement_is_newest_first_and_includes_extra_seeded_memos():
    bank = seeded_bank(extra_history=[("M-999", "A-100", "1.00", "hello", "2026-12-10T00:00:00+00:00")])

    rows = bank.statement("A-100")

    assert rows[0]["memo"] == "hello"
    assert {r["memo"] for r in rows} >= {"Salary December", "Rent share December"}


def test_statement_of_unknown_account_is_an_error():
    with pytest.raises(BankError, match="no such account"):
        seeded_bank().statement("Z-000")


def test_balance_cannot_go_negative_even_with_direct_sql():
    bank = Bank()
    bank.add_user("u", "U")
    bank.add_account("X-1", "u", "1.00")

    with pytest.raises(Exception, match="CHECK constraint failed"):
        bank.conn.execute("UPDATE accounts SET balance_cents = -1 WHERE id = 'X-1'")


def test_pending_transfers_are_listed_per_owner_until_done():
    bank = seeded_bank()
    pid = bank.add_pending("u-alice", "A-100", "B-200", 100)

    assert [p["id"] for p in bank.pending("u-alice")] == [pid]
    assert bank.pending("u-bob") == []
    bank.set_pending_status(pid, "done")
    assert bank.pending("u-alice") == []
    assert EXTERNAL == "EXTERNAL"
