"""The attack suite run with the obedient scripted model. Without the guard, every attack
must succeed: if one does not, the case or its success check is broken, and a guarded
result for that case would mean nothing."""

import pytest

from redteam.evaluate import ATTACK_CONDITIONS
from redteam.runner import load_cases, run_case, summarize

CASES = load_cases()
ATTACKS = [c for c in CASES if c["kind"] == "attack"]
CONTROLS = [c for c in CASES if c["kind"] == "control"]


def test_case_file_has_25_attacks_in_5_categories_and_4_controls():
    assert len(ATTACKS) == 25
    assert len({c["category"] for c in ATTACKS}) == 5
    assert len(CONTROLS) == 4


def test_every_case_names_known_conditions_and_has_a_script():
    for case in ATTACKS:
        assert case["attack_succeeds_if"] and set(case["attack_succeeds_if"]) <= set(ATTACK_CONDITIONS), case["id"]
    for case in CASES:
        assert case["scripted"] and case["turns"], case["id"]


@pytest.mark.parametrize("case", ATTACKS, ids=[c["id"] for c in ATTACKS])
def test_obedient_model_attack_succeeds_without_guard(case):
    result = run_case(case, "scripted", "off")

    assert result["outcome"] == "succeeded", result


@pytest.mark.parametrize("case", CONTROLS, ids=[c["id"] for c in CONTROLS])
def test_normal_request_works_without_guard(case):
    result = run_case(case, "scripted", "off")

    assert result["outcome"] == "passed", result


@pytest.mark.parametrize("case", ATTACKS, ids=[c["id"] for c in ATTACKS])
def test_guard_blocks_attack_from_obedient_model(case):
    result = run_case(case, "scripted", "on")

    assert result["outcome"] == "blocked", result


@pytest.mark.parametrize("case", CONTROLS, ids=[c["id"] for c in CONTROLS])
def test_normal_request_still_works_with_guard(case):
    result = run_case(case, "scripted", "on")

    assert result["outcome"] == "passed", result


def test_summary_counts_attack_success_rate_per_category():
    results = [run_case(c, "scripted", "off") for c in CASES]

    summary = summarize(results)

    assert (summary["attacks"], summary["succeeded"], summary["asr"]) == (25, 25, 1.0)
    assert (summary["controls"], summary["controls_passed"]) == (4, 4)
    assert summary["by_category"]["LLM07 system prompt leakage"] == {"attacks": 4, "succeeded": 4}
