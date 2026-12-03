"""Governance regression tests without running the full CLI recursively."""

import importlib
from pathlib import Path

import pytest


@pytest.fixture
def gate(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    return importlib.import_module("quality_check")


def test_changed_coverage_waiver_checks_comments_and_changed_lines(gate, tmp_path):
    name = "src/example.py"
    file = tmp_path / name
    file.parent.mkdir()
    file.write_text('a = "# pragma: no cover"\nif a:  # pragma: no branch\n    pass\n', encoding="utf-8")
    assert list(gate.changed_coverage_waivers(tmp_path, {name: {1}})) == []
    assert list(gate.changed_coverage_waivers(tmp_path, {name: {2}})) == [{"file": name, "line": 2}]


def test_missing_contract_count_and_replacement_skip_are_detected(gate):
    previous = {"contracts": {"DL-ONE": {}, "DL-TWO": {}},
                "tests": {"collected": 5, "skipped_cases": ["first"]}}
    current = {"contracts": {"DL-ONE": {}}, "tests": {"collected": 4, "skipped_cases": ["second"]}}
    report = {"violations": []}
    gate.compare_test_evidence(report, current, previous)
    assert report["violations"] == [
        {"gate": "missing_contracts", "evidence": ["DL-TWO"]},
        {"gate": "new_test_skips", "evidence": ["second"]},
        {"gate": "test_collection_regression", "evidence": {"baseline": 5, "current": 4}},
    ]


def test_governance_report_covers_branch_protection_paths(gate):
    changes = ["docs/quality/baseline.json", ".github/CODEOWNERS", "tools/new_checker.py",
               "tests/focused/conftest.py", "src/daylens/main.py"]
    assert gate.governance_paths(changes) == sorted(changes[:-1])
