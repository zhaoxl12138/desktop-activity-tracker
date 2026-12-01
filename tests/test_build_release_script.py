from __future__ import annotations

from pathlib import Path
import importlib.util
import pytest


ROOT = Path(__file__).resolve().parents[1]


def _load_build_release_module():
    path = ROOT / "tools" / "build_release.py"
    spec = importlib.util.spec_from_file_location("daylens_build_release", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_build_release_script_defines_release_as_publish_target():
    script = (ROOT / "tools" / "build_release.py").read_text(encoding="utf-8")

    assert "DayLens.spec" in script
    assert "release" in script
    assert "DayLens.exe" in script


def test_build_release_script_publishes_from_staging_and_keeps_rollback():
    script = (ROOT / "tools" / "build_release.py").read_text(encoding="utf-8")

    assert "release_staging" in script
    assert "release_previous" in script
    assert "os.replace" in script
    assert "DAYLENS_QT_SMOKE" in script
    assert "request_exit_and_wait" in script
    assert "taskkill" not in script


def test_build_environment_removes_codex_runtime_dependency_paths():
    module = _load_build_release_module()
    contaminated = (
        r"C:\Windows\System32;"
        r"C:\Users\Administrator\.cache\codex-runtimes\codex-primary-runtime"
        r"\dependencies\native\libheif\libheif\bin;"
        r"C:\Tools\bin"
    )

    result = module._sanitized_build_environment({"PATH": contaminated})

    assert "codex-runtimes" not in result["PATH"].casefold()
    assert r"C:\Windows\System32" in result["PATH"]
    assert r"C:\Tools\bin" in result["PATH"]


def test_runtime_validation_rejects_app_local_ucrt(tmp_path, monkeypatch):
    module = _load_build_release_module()
    internal = tmp_path / "_internal"
    internal.mkdir()
    (internal / "ucrtbase.dll").write_bytes(b"contaminated")
    monkeypatch.setattr(module, "DIST_APP_DIR", tmp_path)

    try:
        module._validate_dist_runtime()
    except RuntimeError as exc:
        assert "ucrtbase.dll" in str(exc)
    else:
        raise AssertionError("app-local UCRT contamination was accepted")


def test_deploy_preserves_existing_backups_and_restarts_old_app_on_failed_candidate(tmp_path, monkeypatch):
    module = _load_build_release_module()
    live, stage, older = (tmp_path / name for name in ("release", "release_staging", "release_previous"))
    for directory, content in ((live, b"old"), (stage, b"new"), (older, b"older")):
        directory.mkdir()
        (directory / "DayLens.exe").write_bytes(content)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "RELEASE_DIR", live)
    monkeypatch.setattr(module, "RELEASE_STAGING_DIR", stage)
    monkeypatch.setattr(module, "RELEASE_PREVIOUS_DIR", older)
    monkeypatch.setattr(module, "RELEASE_EXE", live / "DayLens.exe")
    monkeypatch.setattr(module, "_active_runtime_paths", lambda: "active-data")
    actions = []
    pids = [42]
    monkeypatch.setattr(module, "_running_daylens_pids", lambda: pids)
    monkeypatch.setattr(module, "_backup_runtime", lambda paths, _: actions.append(("backup", paths)))

    def stop(paths):
        actions.append(("stop", paths))
        pids.clear()

    def start():
        actions.append(("start", module.RELEASE_EXE.read_bytes()))
        pids.append(43)

    monkeypatch.setattr(module, "_stop_running_gracefully", stop)
    monkeypatch.setattr(module, "_start_release", start)
    monkeypatch.setattr(module, "_wait_for_recording", lambda *_: False)
    with pytest.raises(RuntimeError, match="新版未确认采样成功"):
        module._deploy_staging()
    assert actions == [("backup", "active-data"), ("stop", "active-data"),
                       ("start", b"new"), ("stop", "active-data"), ("start", b"old")]
    assert (older / "DayLens.exe").read_bytes() == b"older"

