"""scripts/check_wheel_ui.py rejects wheels built without the web console."""

from __future__ import annotations

import importlib.util
import zipfile
from pathlib import Path
from types import ModuleType

from helpers import REPO_ROOT

SCRIPT = REPO_ROOT / "scripts" / "check_wheel_ui.py"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_wheel_ui", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_wheel(path: Path, names: list[str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(name, "x")
    return path


def test_a_complete_wheel_passes(tmp_path: Path) -> None:
    check = load_script()
    wheel = make_wheel(
        tmp_path / "ok.whl",
        [
            "rag_engine/__init__.py",
            "rag_engine/api/ui_static/index.html",
            "rag_engine/api/ui_static/assets/index-abc.js",
        ],
    )
    assert check.missing_ui(wheel) == []
    assert check.main([str(wheel)]) == 0


def test_a_wheel_without_the_console_fails(tmp_path: Path) -> None:
    check = load_script()
    wheel = make_wheel(tmp_path / "bad.whl", ["rag_engine/__init__.py"])
    problems = check.missing_ui(wheel)
    assert len(problems) == 2
    assert check.main([str(wheel)]) == 1


def test_no_arguments_is_a_usage_error() -> None:
    assert load_script().main([]) == 2
