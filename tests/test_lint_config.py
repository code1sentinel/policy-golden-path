"""Lint config must not hide undefined names."""

from __future__ import annotations

from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None

ROOT = Path(__file__).resolve().parent.parent


def _per_file_ignores(pyproject_text: str) -> dict[str, list[str]]:
    if tomllib is None:
        return _per_file_ignores_table(pyproject_text)
    data = tomllib.loads(pyproject_text)
    return (
        data.get("tool", {})
        .get("ruff", {})
        .get("lint", {})
        .get("per-file-ignores", {})
        or {}
    )


def _per_file_ignores_table(pyproject_text: str) -> dict[str, list[str]]:
    """Python 3.10 has no tomllib; read only the ruff per-file-ignores table."""
    lines = pyproject_text.splitlines()
    in_table = False
    ignores: dict[str, list[str]] = {}
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("["):
            in_table = stripped == "[tool.ruff.lint.per-file-ignores]"
            continue
        if not in_table or not stripped or stripped.startswith("#"):
            continue
        key, _, value = stripped.partition("=")
        path = key.strip().strip('"').strip("'")
        codes = [
            token.strip().strip('"').strip("'")
            for token in value.strip().strip("[]").split(",")
            if token.strip()
        ]
        ignores[path] = codes
    return ignores


def test_ruff_per_file_ignores_do_not_silence_undefined_names():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    ignores = _per_file_ignores(text)
    silenced = sorted(path for path, codes in ignores.items() if "F821" in codes)
    assert not silenced, (
        "F821 (undefined name) is in ruff per-file-ignores for: "
        + ", ".join(silenced)
        + ". Remove the ignore and fix the undefined name instead of silencing F821."
    )
