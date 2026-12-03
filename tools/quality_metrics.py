"""Static measurements used by the DayLens quality gate."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import json
import re
import time
import tokenize
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


SOURCE = "src"
DUPLICATE_TOKENS = 100
DUPLICATE_LINES = 10


def source_files(root):
    return sorted((root / SOURCE).rglob("*.py"))


def module_name(root, file):
    parts = file.relative_to(root / "src").with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imported_modules(tree, package, modules):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = importlib.util.resolve_name("." * node.level + base, package)
            for alias in node.names:
                child = f"{base}.{alias.name}"
                yield (child if child in modules else base), node.lineno


def architecture(root):
    files = {module_name(root, file): file for file in source_files(root)}
    graph = {name: {} for name in files}
    issues = {}

    def record(rule, source, target, line):
        key = f"{rule}:{source}->{target}"
        issues.setdefault(key, {"rule": rule, "file": files[source].relative_to(root).as_posix(),
                                "line": line, "source": source, "target": target})

    for name, file in files.items():
        package = name if file.name == "__init__.py" else name.rpartition(".")[0]
        tree = ast.parse(file.read_text(encoding="utf-8-sig"), filename=str(file))
        for target, line in imported_modules(tree, package, files):
            if target in files and target != name:
                graph[name].setdefault(target, line)
            if name.startswith("daylens.gui.") and target == "sqlite3":
                record("gui-sqlite", name, target, line)
            if name.startswith("daylens.services.") and name != "daylens.services.gui_bootstrap":
                if target == "daylens.gui" or target.startswith("daylens.gui."):
                    record("service-gui", name, target, line)
            if name.startswith("daylens.repositories."):
                if target in {"daylens.gui", "daylens.services"} or target.startswith(
                    ("daylens.gui.", "daylens.services.")
                ):
                    record("repository-upper-layer", name, target, line)

    def reachable(start):
        visited = set()
        pending = list(graph[start])
        while pending:
            target = pending.pop()
            if target not in visited:
                visited.add(target)
                pending.extend(graph[target])
        return visited

    closure = {name: reachable(name) for name in files}
    for name, edges in graph.items():
        for target, line in edges.items():
            if name in closure[target]:
                record("import-cycle", name, target, line)
    return {"modules": len(files), "edges": sum(map(len, graph.values())), "issues": issues}


def duplication(root, changed):
    first = {}
    duplicate = defaultdict(set)
    physical = {}
    excluded = {tokenize.ENCODING, tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT,
                tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
    for file in source_files(root):
        path = file.relative_to(root).as_posix()
        tokens = [tok for tok in tokenize.tokenize(io.BytesIO(file.read_bytes()).readline)
                  if tok.type not in excluded]
        physical[path] = {line for tok in tokens for line in range(tok.start[0], tok.end[0] + 1)}
        values = [hashlib.blake2b(tok.string.encode(), digest_size=8).digest() for tok in tokens]
        for index in range(len(tokens) - DUPLICATE_TOKENS + 1):
            start = tokens[index].start[0]
            end = tokens[index + DUPLICATE_TOKENS - 1].end[0]
            if end - start + 1 < DUPLICATE_LINES:
                continue
            key = hashlib.blake2b(b"".join(values[index:index + DUPLICATE_TOKENS]), digest_size=16).digest()
            other_path, other_index, other_start, other_end = first.setdefault(key, (path, index, start, end))
            if other_path != path or index - other_index >= DUPLICATE_TOKENS:
                duplicate[path].update(range(start, end + 1))
                duplicate[other_path].update(range(other_start, other_end + 1))

    def measure(scope):
        total = sum(len(lines) for lines in scope.values())
        hits = sum(len(lines & duplicate[path]) for path, lines in scope.items())
        return {"duplicate_lines": hits, "token_lines": total, "percent": percent(hits, total)}

    return {"whole": measure(physical), "changed": measure({path: lines & changed.get(path, set())
                                                              for path, lines in physical.items()})}


def percent(covered, total):
    return round(100 * covered / total, 4) if total else None


def coverage_totals(summary):
    lines = summary["num_statements"]
    branches = summary["num_branches"]
    return {"lines": lines, "covered_lines": summary["covered_lines"],
            "line_percent": percent(summary["covered_lines"], lines),
            "branches": branches, "covered_branches": summary["covered_branches"],
            "branch_percent": percent(summary["covered_branches"], branches)}


def coverage_metrics(data, core_files, changed):
    files = {name.replace("\\", "/"): file for name, file in data["files"].items()}
    core = {name: coverage_totals(files[name]["summary"]) for name in core_files if name in files}
    changed_total = defaultdict(int)
    for name, lines in changed.items():
        if not name.startswith(SOURCE + "/") or not name.endswith(".py"):
            continue
        file = files[name]
        for prefix in ("executed", "missing"):
            changed_total[prefix + "_lines"] += len(lines.intersection(file[prefix + "_lines"]))
            changed_total[prefix + "_branches"] += sum(branch[0] in lines for branch in file[prefix + "_branches"])
    covered = changed_total["executed_lines"] + changed_total["executed_branches"]
    total = covered + changed_total["missing_lines"] + changed_total["missing_branches"]
    return {"whole": coverage_totals(data["totals"]), "core": core,
            "missing_core": sorted(set(core_files) - core.keys()),
            "changed": {"covered": covered, "total": total, "percent": percent(covered, total),
                        **changed_total}}


def complexity(data):
    functions = {}
    for file, blocks in data.items():
        if not isinstance(blocks, list):
            raise ValueError(f"Radon scan failed for {file}")
        path = file.replace("\\", "/")
        pending = [("", block) for block in blocks if block["type"] != "method"]
        while pending:
            parent, block = pending.pop()
            name = parent + block["name"]
            for child in block.get("methods", []) + block.get("closures", []):
                pending.append((name + ".", child))
            if block["type"] in {"function", "method"}:
                key = f"{path}:{name}"
                functions[key] = max(functions.get(key, 0), block["complexity"])
    counts = list(functions.values())
    return {"functions": len(functions), "max": max(counts, default=0),
            "mean": round(sum(counts) / len(counts), 3) if counts else None,
            "over_20": {name: count for name, count in sorted(functions.items()) if count > 20}}


def dependency_advisories(lock_file: Path):
    packages = []
    for line in lock_file.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        pinned = re.fullmatch(r"([\w.-]+)==([\w.!+-]+) --hash=sha256:[0-9a-f]{64}(?: --hash=sha256:[0-9a-f]{64})*", line)
        if not pinned:
            raise ValueError("Expected one version and wheel hash per dependency in the release lock")
        packages.append(pinned.groups())

    def check(package):
        name, version = package
        endpoint = f"https://pypi.org/pypi/{urllib.parse.quote(name)}/{urllib.parse.quote(version)}/json"
        for attempt in range(3):
            try:
                with urllib.request.urlopen(endpoint, timeout=12) as response:
                    vulnerabilities = json.load(response)["vulnerabilities"]
                findings = [{"id": item["id"], "aliases": item.get("aliases", []),
                             "fixed_in": item.get("fixed_in", [])}
                            for item in vulnerabilities if not item.get("withdrawn")]
                return {"name": name, "version": version, "findings": findings}
            except (OSError, ValueError, KeyError) as error:
                if attempt == 2:
                    return {"name": name, "version": version, "status": "unverified", "error": str(error)}
                time.sleep(attempt + 1)

    if not packages:
        raise ValueError("Empty dependency lock")
    with ThreadPoolExecutor(max_workers=6) as pool:
        return {"provider": "PyPI release JSON advisories", "packages": list(pool.map(check, packages))}
