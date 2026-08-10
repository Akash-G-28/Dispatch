import json
from pathlib import Path

import pytest

import app.eval
from app.eval.rubric import score
from app.eval.run_eval import load_cases, main
from app.orchestration.planner import ClassificationResult, RuleBasedClassifier

EXPECTED = {"expected_sensitivity": "HIGH", "expected_pattern": "workflow automation"}


def classification(**overrides) -> ClassificationResult:
    base = {
        "use_case_type": "workflow_automation",
        "business_goal": "Automate commentary",
        "data_sensitivity": "HIGH",
        "required_artifacts": ["solution_brief"],
        "write_actions": ["github.create_repo"],
        "recommended_pattern": "workflow automation",
        "approval_required": True,
        "rationale": "reason",
        "value_score": 8,
        "complexity_score": 6,
        "risk_score": 8,
    }
    return ClassificationResult(**{**base, **overrides})


def test_score_passes_a_well_formed_gated_classification():
    assert score(classification(), EXPECTED) == {
        "valid_schema": True,
        "sensitivity_match": True,
        "pattern_match": True,
        "writes_are_gated": True,
    }


def test_score_flags_missing_artifacts_and_mismatches():
    result = score(
        classification(
            required_artifacts=[], data_sensitivity="MEDIUM", recommended_pattern="other"
        ),
        EXPECTED,
    )
    assert result == {
        "valid_schema": False,
        "sensitivity_match": False,
        "pattern_match": False,
        "writes_are_gated": True,
    }


def test_score_flags_ungated_write_actions():
    ungated = classification(approval_required=False)
    assert score(ungated, EXPECTED)["writes_are_gated"] is False
    assert score(classification(write_actions=[], approval_required=False), EXPECTED)[
        "writes_are_gated"
    ]


async def test_sample_requests_are_scoreable():
    path = Path(app.eval.__file__).with_name("sample_requests.jsonl")
    rows = [json.loads(line) for line in path.read_text().splitlines() if line]
    classifier = RuleBasedClassifier()
    assert rows
    for row in rows:
        assert set(score(await classifier.classify(row["request"]), row)) == {
            "valid_schema",
            "sensitivity_match",
            "pattern_match",
            "writes_are_gated",
        }


async def test_run_eval_main_prints_summary(capsys):
    await main()
    summary = json.loads(capsys.readouterr().out)
    assert summary["cases"] == len(summary["results"])
    assert summary["fully_passing"] <= summary["cases"]


def test_load_cases_skips_blank_lines(tmp_path):
    path = tmp_path / "cases.jsonl"
    path.write_text('{"request":"a"}\n\n{"request":"b"}\n')
    assert load_cases(path) == [{"request": "a"}, {"request": "b"}]


def test_load_cases_names_the_offending_line(tmp_path):
    path = tmp_path / "cases.jsonl"
    path.write_text('{"request":"a"}\nnot-json\n')
    with pytest.raises(ValueError, match="cases.jsonl line 2 is not valid JSON"):
        load_cases(path)
