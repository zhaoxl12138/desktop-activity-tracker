"""Run DayLens quality checks on isolated inputs and emit a JSON report."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import io
import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tokenize
from datetime import datetime, timezone
from pathlib import Path
from collections import Counter

from quality_metrics import SOURCE, architecture, complexity, coverage_metrics, dependency_advisories, duplication
from quality_test_runner import ISOLATION_HOOK


PROJECT = Path(__file__).resolve().parents[1]
BASELINE = Path("docs/quality/baseline.json")
BOOTSTRAP_BASELINE_SHA256 = "9725a3d119ea227a86939aa62422597e48ed0b31e36b3fdfc462939f158456b6"
GOVERNANCE_PATHS = (".github/", ".agents/", ".claude/", "docs/quality/", "docs/audit/", "tools/",
                    "requirements", "pyproject.toml",
                    "DayLens.spec", "AGENTS.md", "CONTRACTS.md", "STANDARD.md", "QUALITY_GATE.md",
                    ".gitignore", ".gitattributes", ".editorconfig", "config/config.yaml", "config/config.example.yaml")
LOCK = "requirements-release-win312.txt"
QUALITY_LOCK = "requirements-quality-win312.txt"
RUFF_RULES = "E9,F63,F7,F82,S102,S201,S301,S307,S324,S501,S502,S506,S601,S602,S608"
INPUT_SUFFIXES = {"src": {".py"}, "tests": {".py"}, "tools": {".py", ".ps1"},
                  "scripts": {".py", ".ps1"}, "docs": {".md"}, "assets": {".png", ".ico"}}
ROOT_INPUTS = (".editorconfig", ".gitignore", "DayLens.spec", "README.md", "CHANGELOG.md",
               "TODO.md", "pyproject.toml", "requirements.txt", LOCK, "run.bat", "config/config.example.yaml")


def git(root, *args):
    result = subprocess.run(["git", "-C", str(root), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding="utf-8", timeout=45)
    if result.returncode:
        raise ValueError(f"Git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def revision(root):
    try:
        top = Path(git(root, "rev-parse", "--show-toplevel").strip()).resolve()
        if top != root:
            raise ValueError("Quality root is not the Git checkout root")
        status = git(root, "status", "--porcelain=v1", "--untracked-files=normal")
        commit, tree = git(root, "rev-parse", "HEAD", "HEAD^{tree}").splitlines()
        return {"commit": commit, "tree": tree, "dirty": bool(status)}
    except (ValueError, FileNotFoundError):
        return {"commit": None, "tree": None, "dirty": None}


def changed_lines(root, base):
    paths = git(root, "diff", "--name-only", "--no-renames", "-z", base, "--").split("\0")
    untracked = git(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0")
    changes = {path: set() for path in paths + untracked if path}
    source_changes = [path for path in changes if path.startswith(SOURCE + "/") and path.endswith(".py")]
    for path in source_changes:
        if path in untracked:
            changes[path] = set(range(1, len((root / path).read_bytes().splitlines()) + 1))
            continue
        patch = git(root, "diff", "--no-renames", "--no-ext-diff", "--no-textconv", "--unified=0", base, "--", path)
        for first, count in re.findall(r"^@@ .*? \+(\d+)(?:,(\d+))? @@", patch, re.MULTILINE):
            first = int(first)
            changes[path].update(range(first, first + (int(count) if count else 1)))
    return changes


def governance_paths(changes):
    return sorted(path for path in changes if path.startswith(GOVERNANCE_PATHS)
                  or path.rsplit("/", 1)[-1] in {"conftest.py", "pytest.ini", ".coveragerc", "ruff.toml", ".ruff.toml"})


def changed_coverage_waivers(root, changes):
    for name, lines in changes.items():
        if not lines or not name.startswith(SOURCE + "/") or not name.endswith(".py"):
            continue
        tokens = tokenize.tokenize(io.BytesIO((root / name).read_bytes()).readline)
        for token in tokens:
            if token.type == tokenize.COMMENT and token.start[0] in lines:
                if re.search(r"pragma\s*:\s*no\s+(?:cover|branch)\b", token.string, re.IGNORECASE):
                    yield {"file": name, "line": token.start[0]}


def contracts_from(path, root):
    contracts = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| DL-"):
            continue
        key, description, source, tests, risk, status = [text.strip() for text in line.strip("|").split("|")]
        sources, selectors = (re.findall(r"`([^`]+)`", item) for item in (source, tests))
        if key in contracts or not description or not sources or not selectors or risk not in {"P0", "P1", "P2"}:
            raise ValueError(f"Malformed or duplicate contract: {key}")
        if status not in {"隔离验证", "部分验证", "未验证"}:
            raise ValueError(f"Unknown verification status: {key}")
        for name in sources + [selector.split("::", 1)[0] for selector in selectors]:
            file = (root / name).resolve()
            if not file.is_relative_to(root) or not file.is_file():
                raise ValueError(f"Missing contract evidence: {key} {name}")
        contracts[key] = {"description": description, "sources": sources, "tests": selectors,
                          "risk": risk, "declared_status": status}
    if not contracts:
        raise ValueError("No valid contracts were found")
    return contracts


def copy_inputs(root, target, commit):
    files = [root / name for name in ROOT_INPUTS]
    if (root / QUALITY_LOCK).exists():
        files.append(root / QUALITY_LOCK)
    for name, suffixes in INPUT_SUFFIXES.items():
        files.extend(file for file in (root / name).rglob("*")
                     if file.is_file() and file.suffix in suffixes and "__pycache__" not in file.parts)
    digest = hashlib.sha256()
    for file in sorted(files, key=lambda file: file.relative_to(root).as_posix()):
        rel = file.relative_to(root)
        if not file.resolve().is_relative_to(root) or file.is_symlink():
            raise ValueError(f"Unsafe input path: {rel.as_posix()}")
        data = file.read_bytes()
        if file.suffix not in {".png", ".ico"}:
            data = data.replace(b"\r\n", b"\n")
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        digest.update(rel.as_posix().encode() + b"\0" + hashlib.sha256(data).digest())
    if commit:
        import yaml

        factory = git(root, "show", f"{commit}:config/config.yaml").encode("utf-8")
        values = yaml.safe_load(factory)
        if values.get("db_path") != "data/usage.db" or values.get("obsidian_output_path"):
            raise ValueError("The committed factory configuration must use sandbox-local data paths")
        (target / "config/config.yaml").write_bytes(factory)
        config_origin = "committed factory configuration"
    else:
        config_file = target / "config/config.example.yaml"
        factory = config_file.read_bytes()
        shutil.copyfile(config_file, target / "config/config.yaml")
        config_origin = "example configuration"
    locks = {name: hashlib.sha256((target / name).read_bytes()).hexdigest() for name in (LOCK, QUALITY_LOCK)
             if (target / name).is_file()}
    return {"files": len(files), "sha256": digest.hexdigest(), "normalized_text": "LF", "locks": locks,
            "factory_config": {"origin": config_origin, "sha256": hashlib.sha256(factory).hexdigest()}}


def isolated_env(target):
    names = {"path", "systemroot", "windir", "comspec", "pathext", "systemdrive", "processor_architecture",
             "number_of_processors", "programfiles", "programfiles(x86)", "commonprogramfiles"}
    env = {key: value for key, value in os.environ.items() if key.lower() in names}
    for name in ("TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "XDG_CONFIG_HOME",
                 "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        directory = target / "profile" / name.lower()
        directory.mkdir(parents=True, exist_ok=True)
        env[name] = str(directory)
    # Local dependency overlays are supplied explicitly by the quality operator.
    dependencies = os.environ.get("DAYLENS_QUALITY_TOOL_PATH")
    if dependencies and not Path(dependencies).is_absolute():
        raise ValueError("DAYLENS_QUALITY_TOOL_PATH must be an absolute dependency directory")
    env.update(PYTHONPATH=os.pathsep.join(filter(None, (str(target / "guards"), dependencies))),
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
               PYTHONUTF8="1", QT_QPA_PLATFORM="offscreen", DAYLENS_QUALITY_SANDBOX=str(target))
    (target / "guards").mkdir()
    (target / "guards/sitecustomize.py").write_text(ISOLATION_HOOK, encoding="utf-8")
    return env


def command(target, env, *args, timeout=300):
    result = subprocess.run([sys.executable, *args], cwd=target, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, encoding="utf-8", errors="replace", timeout=timeout)
    log = (result.stdout + "\n" + result.stderr).strip().replace(str(target), "<sandbox>")
    return result, log[-5000:]


def contract_results(contracts, cases):
    results = {}
    for key, contract in contracts.items():
        selectors = {}
        for test in contract["tests"]:
            matched = {node: status for node, status in cases.items()
                       if node == test or node.startswith((test + "[", test + "::"))}
            selectors[test] = {"cases": len(matched), "passed": sum(value == "passed" for value in matched.values())}
        status = "passed" if all(s["cases"] == s["passed"] > 0 for s in selectors.values()) else "failed"
        results[key] = {"status": status, "tests": selectors, "risk": contract["risk"]}
    return results


def run_tests(target, env, contracts, quick, report):
    evidence = target / "test-evidence"
    runner = ("-X", "faulthandler", str(PROJECT / "tools/quality_test_runner.py"))

    def run(name, flags, paths):
        directory = evidence / name
        result, log = command(target, env, *runner, "--evidence", str(directory), *flags, *paths, timeout=600)
        source = directory / "test-result.json"
        data = json.loads(source.read_bytes()) if source.is_file() else {}
        if result.returncode or not data:
            fail(report, "pytest", {"group": name, "exit_code": result.returncode, "log": log})
        return result.returncode, data

    if quick:
        paths = sorted({test for entry in contracts.values() for test in entry["tests"]}
                       | {"tests/test_database_architecture.py", "tests/test_main_architecture.py"})
        status, data = run("quick", (), paths)
        if data:
            data["exit_code"] = status
        return data, None

    status, inventory = run("collection", ("--collect",), ("tests",))
    if status or not inventory or not inventory["node_ids"]:
        return {}, None
    nodes = inventory["node_ids"]
    modules = Counter(node.split("::", 1)[0] for node in nodes)
    groups = [[] for _ in range(min(10, len(modules)))]
    sizes = [0] * len(groups)
    for path in sorted(modules, key=lambda name: (-modules[name], name)):
        index = sizes.index(min(sizes))
        groups[index].append(path)
        sizes[index] += modules[path]

    cases, collection_errors, shard_status = {}, [], {}
    observed = Counter()
    for index, paths in enumerate(groups):
        name = f"shard-{index:02}"
        status, data = run(name, ("--coverage",), sorted(paths))
        shard_status[name] = {"exit_code": status, "collected": len(data.get("node_ids", []))}
        observed.update(data.get("node_ids", []))
        cases.update(data.get("cases", {}))
        collection_errors.extend(data.get("collection_errors", []))
        if not (evidence / name / ".coverage").is_file():
            block_unverified(report, "coverage_shard", name)
    if observed != Counter(nodes) or set(cases) != set(nodes):
        fail(report, "test_inventory_mismatch", {"initial": len(nodes), "shard_items": sum(observed.values()),
                                                "evaluated": len(cases)})
    counts = Counter(cases.values())
    summary = {"collected": len(nodes), "not_run": len(set(nodes) - cases.keys()), "passed": counts["passed"],
               "failed": counts["failed"], "errors": counts["error"], "skipped": counts["skipped"],
               "cases": cases, "collection_errors": collection_errors, "shards": shard_status,
               "exit_code": next((item["exit_code"] for item in shard_status.values() if item["exit_code"]), 0)}
    result, log = command(target, env, *runner, "--evidence", str(evidence), "--combine", timeout=120)
    if result.returncode:
        block_unverified(report, "combined_coverage", log)
    return summary, evidence / "coverage-result.json"


def static_checks(root, env):
    paths = [SOURCE, "tests", "tools", "scripts"]
    result, log = command(root, env, "-m", "ruff", "check", "--isolated", "--no-cache", "--ignore-noqa", "--output-format=json",
                          "--select", RUFF_RULES, *paths)
    if result.returncode not in (0, 1):
        raise ValueError(f"Ruff failed ({result.returncode}): {log}")
    findings = {}
    for item in json.loads(result.stdout):
        path = Path(item["filename"]).relative_to(root).as_posix()
        code = item["code"]
        message = item["message"]
        key = f"{path}:{code}:{message}"
        group = findings.setdefault(key, {"file": path, "code": code, "message": message, "lines": []})
        group["lines"].append(item["location"]["row"])
    result, log = command(root, env, "-m", "radon", "cc", "--json", "--show-complexity", SOURCE)
    if result.returncode != 0:
        raise ValueError(f"Radon failed ({result.returncode}): {log}")
    return {"ruff": findings, "complexity": complexity(json.loads(result.stdout))}


def fail(report, gate, evidence):
    report["violations"].append({"gate": gate, "evidence": evidence})


def block_unverified(report, check, reason):
    report["unverified"].append({"check": check, "reason": reason, "blocking": True})


def advisory_ids(security):
    return {f"{package['name']}:{item['id']}" for package in security["packages"] + security.get("quality_packages", [])
            for item in package.get("findings", [])}


def compare_test_evidence(report, current, previous):
    missing = sorted(set(previous["contracts"]) - current["contracts"].keys())
    if missing:
        fail(report, "missing_contracts", missing)
    newly_skipped = sorted(set(current["tests"]["skipped_cases"]) - set(previous["tests"]["skipped_cases"]))
    if newly_skipped:
        fail(report, "new_test_skips", newly_skipped)
    if current["tests"]["collected"] < previous["tests"]["collected"]:
        fail(report, "test_collection_regression", {"baseline": previous["tests"]["collected"],
                                                    "current": current["tests"]["collected"]})


def compare(report, baseline):
    current = report["checks"]
    previous = baseline["checks"]
    comparison = report["comparison"] = {"commit": baseline["git"]["commit"]}
    compare_test_evidence(report, current, previous)
    for gate, findings, old_findings in (
        ("architecture", current["architecture"]["issues"], previous["architecture"]["issues"]),
        ("dependency_advisories", advisory_ids(current["security"]), advisory_ids(previous["security"])),
    ):
        additions = sorted(set(findings) - set(old_findings))
        comparison["new_" + gate] = additions
        for key in additions:
            fail(report, gate, findings[key] if isinstance(findings, dict) else key)
    old_ruff = previous["static"]["ruff"]
    for key, item in current["static"]["ruff"].items():
        if len(item["lines"]) > len(old_ruff.get(key, {}).get("lines", [])):
            fail(report, "static", item)
    old_complexity = previous["static"]["complexity"]["over_20"]
    for key, score in current["static"]["complexity"]["over_20"].items():
        if score > old_complexity.get(key, 20):
            fail(report, "complexity", {"symbol": key, "current": score, "limit": old_complexity.get(key, 20)})
    current_coverage = current["coverage"]
    old_coverage = previous["coverage"]
    comparison["coverage_delta_pp"] = {}
    for scope, coverage, old, tolerance in [
        ("whole", current_coverage["whole"], old_coverage["whole"], 0.5),
        *((name, entry, old_coverage["core"].get(name, {}), 2.0)
          for name, entry in current_coverage["core"].items()),
    ]:
        for metric in ("line_percent", "branch_percent"):
            if coverage[metric] is None or old.get(metric) is None:
                continue
            delta = round(coverage[metric] - old[metric], 4)
            comparison["coverage_delta_pp"].setdefault(scope, {})[metric] = delta
            if delta < -tolerance:
                fail(report, "coverage_regression", {"scope": scope, "metric": metric, "delta_pp": delta})
    old_duplication = previous["duplication"]["whole"]["percent"]
    new_duplication = current["duplication"]["whole"]["percent"]
    comparison["duplication_delta_pp"] = round(new_duplication - old_duplication, 4)
    if comparison["duplication_delta_pp"] > 0.1:
        fail(report, "duplication_regression", comparison["duplication_delta_pp"])
    changed_coverage = current_coverage["changed"]
    changed_duplicate = current["duplication"]["changed"]
    if changed_coverage["percent"] is not None and changed_coverage["percent"] < 80.0:
        fail(report, "changed_coverage", changed_coverage)
    if changed_duplicate["percent"] is not None and changed_duplicate["percent"] > 3.0:
        fail(report, "changed_duplication", changed_duplicate)


def read_baseline(root, base):
    content = git(root, "show", f"{base}:{BASELINE.as_posix()}") if base else (root / BASELINE).read_text(encoding="utf-8")
    baseline = json.loads(content)
    revision_id = baseline["git"]["commit"]
    if (baseline["schema_version"] != 1 or not re.fullmatch(r"[0-9a-f]{40}", revision_id or "")
            or baseline["status"] != "measured" or baseline["git"]["dirty"] is not False
            or baseline["violations"] or baseline["unverified"]):
        raise ValueError("Invalid quality baseline")
    if base:
        git(root, "merge-base", "--is-ancestor", revision_id, base)
        if git(root, "rev-parse", f"{revision_id}^{{tree}}").strip() != baseline["git"]["tree"]:
            raise ValueError("Baseline tree does not match its Git commit")
    return baseline


def stage_inventory(target):
    stage = target / "release_staging"
    inventory = json.loads((stage / "release-inventory.json").read_text(encoding="utf-8"))
    manifest = inventory["files_sha256"]
    files = {file.relative_to(stage).as_posix(): file for file in stage.rglob("*") if file.is_file()}
    if files.keys() - {"release-inventory.json"} != manifest.keys() or "DayLens.exe" not in manifest:
        raise ValueError("Staging files differ from the release inventory")
    for name, expected in manifest.items():
        with files[name].open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                raise ValueError(f"Staging checksum mismatch: {name}")
    bom = json.loads((stage / "bom.cdx.json").read_text(encoding="utf-8"))
    return {"verified_files": len(manifest), "bom_components": len(bom["components"]),
            "manifest_sha256": hashlib.sha256(files["release-inventory.json"].read_bytes()).hexdigest()}


def run(args, report):
    root = args.root
    checks = report["checks"]
    contract_path = root / "CONTRACTS.md"
    if args.measure and not contract_path.exists():
        contract_path = PROJECT / "CONTRACTS.md"
    contracts = contracts_from(contract_path, root)
    git_info = report["git"] = revision(root)
    if args.measure and (not git_info["commit"] or git_info["dirty"]):
        raise ValueError("Baseline measurement requires a clean checkout of the exact Git commit")
    if args.mode != "quick" and not git_info["commit"]:
        raise ValueError(f"{args.mode} requires a Git checkout")
    base = None
    if args.base:
        ref = git(root, "rev-parse", "--verify", "--end-of-options", args.base + "^{commit}").strip()
        base = git(root, "merge-base", ref, "HEAD").strip()
    elif args.mode == "diff":
        raise ValueError("diff requires --base with the target branch or its commit")
    if args.mode == "release" and git_info["dirty"]:
        raise ValueError("Release acceptance requires a clean Git checkout")
    changes = changed_lines(root, base) if base else {}
    report["change"] = {"base": base, "paths": sorted(changes), "governance_paths": governance_paths(changes)}
    report["impacted_contracts"] = [key for key, c in contracts.items() if set(c["sources"]) & changes.keys()
                                     or any(test.split("::", 1)[0] in changes for test in c["tests"])]
    baseline = None
    if args.mode == "quick" and (root / BASELINE).is_file():
        baseline = read_baseline(root, None)
    if not args.measure and args.mode != "quick":
        try:
            baseline = read_baseline(root, base or "HEAD")
        except (ValueError, FileNotFoundError):
            if not base or git(root, "ls-tree", "--name-only", base, "--", BASELINE.as_posix()).strip():
                raise
            # Initial introduction of the baseline. Its source must be the target commit.
            baseline_bytes = (root / BASELINE).read_bytes().replace(b"\r\n", b"\n")
            if hashlib.sha256(baseline_bytes).hexdigest() != BOOTSTRAP_BASELINE_SHA256:
                raise ValueError("Initial baseline digest differs from the independently reviewed baseline")
            baseline = read_baseline(root, None)
            if baseline["git"]["commit"] != base:
                raise ValueError("Initial baseline must match the comparison base commit")
            if git(root, "rev-parse", f"{base}^{{tree}}").strip() != baseline["git"]["tree"]:
                raise ValueError("Initial baseline tree does not match the comparison base commit")
        else:
            if base and BASELINE.as_posix() in changes:
                fail(report, "baseline_modified", "A reviewed baseline update is handled separately from a feature PR")

    with tempfile.TemporaryDirectory(prefix="daylens-quality-") as temp:
        target = Path(temp).resolve()
        report["inputs"] = copy_inputs(root, target, git_info["commit"])
        env = isolated_env(target)
        checks["architecture"] = architecture(target)
        checks["static"] = static_checks(target, env)
        for waiver in changed_coverage_waivers(target, changes):
            fail(report, "changed_coverage_waiver", waiver)
        if args.mode == "quick":
            old_architecture = baseline["checks"]["architecture"]["issues"] if baseline else {}
            old_ruff = baseline["checks"]["static"]["ruff"] if baseline else {}
            for key, issue in checks["architecture"]["issues"].items():
                if key not in old_architecture:
                    fail(report, "architecture", issue)
            for key, item in checks["static"]["ruff"].items():
                critical = item["code"] in {"invalid-syntax", "F821", "F822", "F823"} or item["code"].startswith("E9")
                if (baseline or critical) and len(item["lines"]) > len(old_ruff.get(key, {}).get("lines", [])):
                    fail(report, "static", item)

        tests_data, coverage_path = run_tests(target, env, contracts, args.mode == "quick", report)
        if not tests_data:
            block_unverified(report, "pytest_result", "Missing collection or execution evidence")
            return
        cases = tests_data.pop("cases")
        tests_data.pop("node_ids", None)
        tests_data["skipped_cases"] = [node for node, value in cases.items() if value == "skipped"]
        checks["tests"] = tests_data
        if tests_data["not_run"]:
            fail(report, "pytest", {"not_run": tests_data["not_run"]})
        checks["contracts"] = contract_results(contracts, cases)
        for key, evidence in checks["contracts"].items():
            if evidence["status"] != "passed":
                fail(report, "contract", {"id": key, **evidence})
        if args.mode == "quick":
            return

        core = sorted({name for contract in contracts.values() for name in contract["sources"] if name.startswith(SOURCE + "/")})
        if coverage_path is None or not coverage_path.is_file():
            block_unverified(report, "coverage", "Missing combined coverage evidence")
            return
        data = json.loads(coverage_path.read_bytes())
        checks["coverage"] = coverage_metrics(data, core, {path: lines for path, lines in changes.items() if lines})
        if checks["coverage"]["missing_core"]:
            block_unverified(report, "core_coverage", str(checks["coverage"]["missing_core"]))
        checks["duplication"] = duplication(target, changes)
        checks["security"] = dependency_advisories(target / LOCK)
        if (target / QUALITY_LOCK).exists():
            checks["security"]["quality_packages"] = dependency_advisories(target / QUALITY_LOCK)["packages"]
        for package in checks["security"]["packages"] + checks["security"].get("quality_packages", []):
            if package.get("status") == "unverified":
                block_unverified(report, "dependency_advisories", {"name": package["name"], "error": package["error"]})
        if baseline:
            compare(report, baseline)
        if args.mode in {"full", "release"}:
            result, log = command(target, env, "tools/check_reports_v2_performance.py")
            metrics = re.search(r"10000 sessions: snapshot=([\d.]+)s render=([\d.]+)s cold-preview=([\d.]+)s "
                                r"warm-preview=([\d.]+)s; bytes=(\d+); GUI heartbeat=(\d+); source total=(\d+) seconds", log)
            if result.returncode or not metrics:
                fail(report, "synthetic_performance", {"exit_code": result.returncode, "log": log})
            else:
                checks["performance"] = dict(zip(("snapshot_s", "render_s", "cold_preview_s", "warm_preview_s", "bytes",
                                                  "gui_heartbeat", "source_seconds"), map(float, metrics.groups())))
                checks["performance"]["synthetic_sessions"] = 10000
        if args.mode == "release" and not report["violations"] and not report["unverified"]:
            result, log = command(target, env, "tools/build_release.py", "--stage-only", timeout=1200)
            checks["stage_build"] = {"exit_code": result.returncode, "log": log}
            if result.returncode:
                fail(report, "stage_build", checks["stage_build"])
            else:
                try:
                    checks["stage_build"].update(stage_inventory(target))
                except (ValueError, OSError, KeyError) as error:
                    fail(report, "stage_inventory", str(error))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("quick", "diff", "full", "release"))
    parser.add_argument("--root", type=Path, default=PROJECT)
    parser.add_argument("--base", help="Git target ref or commit for changed-lines comparison")
    parser.add_argument("--output", type=Path, help="Write machine-readable evidence here")
    parser.add_argument("--measure", action="store_true", help="Measure a clean full baseline candidate without comparisons")
    args = parser.parse_args()
    args.root = args.root.resolve()
    if args.measure and (args.mode != "full" or args.base):
        parser.error("--measure requires full without --base")
    baseline_paths = {(args.root / BASELINE).resolve(), (PROJECT / BASELINE).resolve()}
    if args.output and args.output.resolve() in baseline_paths:
        parser.error("Write a separate report. The baseline requires explicit human review and publication.")

    tools = {}
    tool_path = os.environ.get("DAYLENS_QUALITY_TOOL_PATH")
    if tool_path:
        distributions = importlib.metadata.distributions(path=[tool_path])
        tools.update({distribution.metadata["Name"].lower(): distribution.version for distribution in distributions})
    for name in ("pytest", "coverage", "ruff", "radon", "PySide6-Essentials"):
        if name.lower() not in tools:
            try:
                tools[name.lower()] = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                tools[name.lower()] = None
    report = {"schema_version": 1, "mode": args.mode, "measurement_only": args.measure,
              "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
              "environment": {"os": platform.system(), "version": platform.version(), "arch": platform.machine(),
                              "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                              "qt_platform": "offscreen", "tools": tools},
              "checks": {}, "violations": [], "unverified": []}
    try:
        run(args, report)
    except (OSError, ValueError, SyntaxError, KeyError, ImportError, subprocess.TimeoutExpired) as error:
        block_unverified(report, "quality_tool", str(error))
    status = 1 if report["violations"] else 2 if report["unverified"] else 0
    report.update(status={0: "measured" if args.measure else "passed", 1: "failed", 2: "unverified"}[status], exit_code=status)
    evidence = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(evidence, encoding="utf-8")
        print(f"{args.mode}: {report['status']} ({len(report['violations'])} violations, {len(report['unverified'])} unverified)")
    else:
        print(evidence, end="")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
