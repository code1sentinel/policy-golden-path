"""Workflow and pin contracts that PR CI would otherwise miss.

pages.yml runs only on push to main, so a pull request never executes it.
These tests parse the workflow files and the Playwright pin so a pages.yml
edit, an EOL Node pin, a loosened Playwright range, a skipped Chromium
install, or a Playwright version hardcoded outside `pyproject.toml` fails
`pytest`.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
CI_YML = WORKFLOWS / "ci.yml"
PAGES_YML = WORKFLOWS / "pages.yml"
PYPROJECT = ROOT / "pyproject.toml"

# Node 20 reached EOL on 2026-04-30. Keep CI on a currently supported LTS line.
SUPPORTED_NODE_LTS = frozenset({"22", "24", "26"})
SITE_BUILD = "python scripts/build_site.py --pyodide package --out site"
PYODIDE_PACK = 'npm pack "pyodide@${PYODIDE_VERSION}"'
PLAYWRIGHT_PIN = re.compile(r'"playwright==(\d+\.\d+\.\d+)"')
PLAYWRIGHT_VERSION = re.compile(r"\d+\.\d+\.\d+")
PLAYWRIGHT_INSTALL = re.compile(r"python -m playwright install\b.*\bchromium\b")
E2E_EXTRA_INSTALL = 'pip install -e ".[e2e]"'
ACTION_USES = re.compile(r"uses:\s+(actions/[\w-]+)@(v\d+)")
CACHE_USES = re.compile(r"^(actions/cache(?:/restore|/save)?@)")


def _load_workflow(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{path.name} must parse as a mapping"
    return data


def _workflow_on(data: dict):
    # PyYAML 1.1 treats the key `on` as boolean True.
    if "on" in data:
        return data["on"]
    return data[True]


def _uses_majors(text: str) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for action, major in ACTION_USES.findall(text):
        found.setdefault(action, set()).add(major)
    return found


def test_workflow_yaml_files_parse():
    files = sorted(WORKFLOWS.glob("*.yml")) + sorted(WORKFLOWS.glob("*.yaml"))
    assert files, "expected GitHub workflow files"
    for path in files:
        _load_workflow(path)


def test_pages_workflow_does_not_run_on_pull_requests():
    trigger = _workflow_on(_load_workflow(PAGES_YML))
    assert "pull_request" not in trigger
    assert trigger.get("push", {}).get("branches") == ["main"]
    assert "workflow_dispatch" in trigger


def test_pages_and_ci_share_the_site_build_and_pyodide_version():
    ci = _load_workflow(CI_YML)
    pages = _load_workflow(PAGES_YML)
    assert ci["env"]["PYODIDE_VERSION"] == pages["env"]["PYODIDE_VERSION"]

    ci_text = CI_YML.read_text(encoding="utf-8")
    pages_text = PAGES_YML.read_text(encoding="utf-8")
    for text, name in ((ci_text, "ci.yml"), (pages_text, "pages.yml")):
        assert PYODIDE_PACK in text, f"{name} must fetch the pinned Pyodide package"
        assert SITE_BUILD in text, f"{name} must build the site with the shared script"

    upload = next(
        step
        for step in pages["jobs"]["build"]["steps"]
        if str(step.get("uses", "")).startswith("actions/upload-pages-artifact@")
    )
    assert upload["with"]["include-hidden-files"] is True
    assert upload["with"]["path"] == "site"


def test_setup_actions_match_across_workflows_and_use_supported_node():
    ci_text = CI_YML.read_text(encoding="utf-8")
    pages_text = PAGES_YML.read_text(encoding="utf-8")
    ci_uses = _uses_majors(ci_text)
    pages_uses = _uses_majors(pages_text)

    for action in ("actions/checkout", "actions/setup-python"):
        assert ci_uses.get(action), f"ci.yml must use {action}"
        assert pages_uses.get(action), f"pages.yml must use {action}"
        assert ci_uses[action] == pages_uses[action], (
            f"{action} major must match in ci.yml and pages.yml so a Pages-only "
            "bump cannot land without the pull-request CI seeing the same major"
        )
        assert len(ci_uses[action]) == 1, f"{action} must use one major tag, got {ci_uses[action]}"

    assert ci_uses.get("actions/setup-node"), "oscal-schema must use actions/setup-node"
    assert len(ci_uses["actions/setup-node"]) == 1

    node_versions = re.findall(r'node-version:\s*"(\d+)"', ci_text)
    assert node_versions, "oscal-schema must pin node-version"
    for version in node_versions:
        assert version in SUPPORTED_NODE_LTS, (
            f"node-version {version} is not a supported LTS "
            f"(allowed: {', '.join(sorted(SUPPORTED_NODE_LTS, key=int))})"
        )


def _playwright_pin() -> str:
    text = PYPROJECT.read_text(encoding="utf-8")
    match = PLAYWRIGHT_PIN.search(text)
    assert match, (
        "playwright must stay an exact == pin: each release needs matching "
        "Chromium binaries from `python -m playwright install chromium`"
    )
    return match.group(1)


def _job_run_commands(job: dict) -> list[str]:
    commands: list[str] = []
    for step in job.get("steps", []):
        run = step.get("run")
        if isinstance(run, str):
            commands.append(run)
    return commands


def _workflow_files() -> list[Path]:
    return sorted(WORKFLOWS.glob("*.yml")) + sorted(WORKFLOWS.glob("*.yaml"))


def test_playwright_is_an_exact_pin_for_matching_chromium_binaries():
    text = PYPROJECT.read_text(encoding="utf-8")
    _playwright_pin()
    assert "playwright>=" not in text
    # The pin is deliberate; the comment next to it is what reviewers read.
    e2e_line = next(line for line in text.splitlines() if "playwright==" in line)
    assert "exact pin" in e2e_line.lower()
    assert "chromium" in e2e_line.lower()


def test_ci_e2e_installs_chromium_after_the_pyproject_playwright_pin():
    """CI must install the browser that belongs to the pyproject pin.

    `pip install -e ".[e2e]"` is what selects Playwright. The next Chromium
    install then downloads the matching revision. A cache key or any other
    workflow line that hardcodes a Playwright version can drift from that pin.
    """
    pin = _playwright_pin()
    ci = _load_workflow(CI_YML)
    e2e = ci["jobs"]["e2e"]
    runs = _job_run_commands(e2e)
    extra_idx = next((i for i, run in enumerate(runs) if E2E_EXTRA_INSTALL in run), None)
    chromium_idx = next((i for i, run in enumerate(runs) if PLAYWRIGHT_INSTALL.search(run)), None)
    assert extra_idx is not None, 'e2e job must run pip install -e ".[e2e]" so the pin is what pip installs'
    assert chromium_idx is not None, (
        "e2e job must run `python -m playwright install ... chromium` after the pin is installed"
    )
    assert chromium_idx > extra_idx, "Chromium must be installed after the Playwright pin is installed"

    for path in _workflow_files():
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            lowered = line.lower()
            if "playwright" not in lowered and "chromium" not in lowered and "ms-playwright" not in lowered:
                continue
            versions = PLAYWRIGHT_VERSION.findall(line)
            assert not versions, (
                f"{path.name} hardcodes Playwright/Chromium version {versions} on {line.strip()!r}; "
                "derive the browser from the pyproject.toml pin"
            )

        data = _load_workflow(path)
        for job in data.get("jobs", {}).values():
            if not isinstance(job, dict):
                continue
            for step in job.get("steps", []):
                uses = str(step.get("uses", ""))
                if not CACHE_USES.match(uses):
                    continue
                cache_with = step.get("with") or {}
                blob = " ".join(str(value) for value in cache_with.values()).lower()
                if "playwright" not in blob and "chromium" not in blob and "ms-playwright" not in blob:
                    continue
                key = str(cache_with.get("key", ""))
                assert "pyproject.toml" in key, (
                    f"{path.name} Playwright browser cache key must hash pyproject.toml, got {key!r}"
                )
                assert pin not in key, (
                    f"{path.name} Playwright browser cache key hardcodes {pin}; hash pyproject.toml instead"
                )
