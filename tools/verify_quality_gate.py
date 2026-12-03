"""Run controlled failing quality checks in a disposable Git checkout."""

from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import subprocess
import sys
import tempfile


GATE = Path(__file__).with_name("quality_check.py").resolve()
TEST = "tests/test_intelligence_client.py"
CASE = "test_missing_key_never_reserves_or_calls_network"


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], encoding="utf-8").strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=GATE.parents[1])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    source = git(root, "rev-parse", "HEAD")
    source_status = git(root, "status", "--porcelain=v1", "--untracked-files=all")
    with tempfile.TemporaryDirectory(prefix="daylens-quality-acceptance-") as temp:
        scratch = Path(temp) / "checkout"
        git(root, "clone", "--quiet", "--shared", "--no-checkout", str(root), str(scratch))
        git(scratch, "checkout", "--quiet", "--detach", source)
        evidence = []

        def run_probe(name, mode, expected):
            output = Path(temp) / (name + ".json")
            cmd = [sys.executable, str(GATE), mode, "--root", str(scratch), "--output", str(output)]
            if mode == "diff":
                cmd.extend(("--base", source))
            result = subprocess.run(cmd, timeout=1200, check=False)
            report = json.loads(output.read_text(encoding="utf-8"))
            findings = sorted({item["gate"] for item in report["violations"]})
            code = 1 if expected else 0
            if result.returncode != code or set(findings) != set(expected) or report["unverified"]:
                raise RuntimeError(f"Unexpected {name} result: exit {result.returncode}, {report['violations']}, {report['unverified']}")
            evidence.append({"probe": name, "mode": mode, "exit_code": code, "expected_gates": expected,
                             "observed_gates": findings, "violations": report["violations"]})

        run_probe("clean_before", "quick", [])
        test = scratch / TEST
        original = test.read_bytes()
        code = original.decode("utf-8")
        function = next(node for node in ast.parse(code).body if isinstance(node, ast.FunctionDef) and node.name == CASE)
        lines = code.splitlines(keepends=True)
        lines.insert(function.body[0].lineno - 1, '    raise AssertionError("quality gate acceptance probe")\n')
        try:
            test.write_bytes("".join(lines).encode("utf-8"))
            run_probe("test_failure", "quick", ["pytest", "contract"])
        finally:
            test.write_bytes(original)

        architecture = scratch / "src/daylens/repositories/quality_gate_probe.py"
        with architecture.open("x", encoding="utf-8") as file:
            file.write("from daylens.services import backup_service\n")
        try:
            run_probe("architecture_violation", "quick", ["architecture"])
        finally:
            architecture.unlink()

        coverage = scratch / "src/daylens/quality_gate_probe.py"
        with coverage.open("x", encoding="utf-8") as file:
            file.write("def untested_branch(flag):\n    if flag:\n        return 1\n    return 0\n")
        try:
            run_probe("coverage_regression", "diff", ["changed_coverage"])
        finally:
            coverage.unlink()

        baseline = scratch / "docs/quality/baseline.json"
        baseline_bytes = baseline.read_bytes()
        try:
            baseline.write_bytes(baseline_bytes + b"\n")
            run_probe("baseline_modification", "diff", ["baseline_modified"])
        finally:
            baseline.write_bytes(baseline_bytes)

        if git(scratch, "status", "--porcelain=v1", "--untracked-files=all"):
            raise RuntimeError("Acceptance checkout still has changes")
        run_probe("clean_after", "diff", [])
    if source_status != git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise RuntimeError("Original checkout changed during acceptance")
    summary = json.dumps({"commit": source, "checkout_restored": True, "probes": evidence}, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(summary + "\n", encoding="utf-8")
    else:
        print(summary)


if __name__ == "__main__":
    main()
