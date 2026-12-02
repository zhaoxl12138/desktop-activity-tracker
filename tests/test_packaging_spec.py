from __future__ import annotations

from pathlib import Path
from runpy import run_path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]


def test_daylens_spec_uses_onedir_build():
    run = run_path(str(ROOT / "DayLens.spec"), init_globals={
        "Analysis": lambda scripts, **options: SimpleNamespace(
            scripts=scripts, pure=[], binaries=[], datas=options["datas"]
        ),
        "PYZ": tuple,
        "EXE": lambda *args, **opts: opts,
        "COLLECT": lambda exe, binaries, datas, **options: (exe, datas, options),
    })
    exe, resources, directory = run["coll"]
    assert exe["exclude_binaries"] and directory["name"] == "DayLens"
    assert ("config/config.example.yaml", "config") in resources
    assert not any(source in {"config", "config/config.yaml", "assets"} for source, _ in resources)
