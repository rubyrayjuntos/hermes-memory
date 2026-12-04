"""Stale v1.0.0 release wording from PR #127 review."""
from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _package_version() -> str:
    with (_ROOT / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)["project"]["version"]


def test_upgrade_cli_help_targets_package_version():
    version = _package_version()
    proc = subprocess.run(
        [sys.executable, "-m", "hermes_memory.upgrade_cli", "--help"],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert f"to {version}." in proc.stdout
    assert "to 0.1.0" not in proc.stdout


def test_librarian_skills_and_graph_explorer_match_package_version():
    version = _package_version()
    for rel in ("skills/librarian/SKILL.md", "skills/librarian-setup/SKILL.md"):
        front = (_ROOT / rel).read_text().split("---", 2)[1]
        assert f"\nversion: {version}\n" in front, rel
    pkg = json.loads((_ROOT / "ui/graph-explorer/package.json").read_text())
    lock = json.loads((_ROOT / "ui/graph-explorer/package-lock.json").read_text())
    assert pkg["version"] == version
    assert lock["version"] == version
    assert lock["packages"][""]["version"] == version


def test_release_criteria_does_not_call_current_tree_alpha_or_closed_mvp():
    text = (_ROOT / "RELEASE_CRITERIA.md").read_text()
    intro, rest = text.split("## Beta entry bar", 1)
    beta = rest.split("\n## ", 1)[0]
    assert "0.9.0" not in intro
    assert "Alpha, local trust" not in intro
    assert "closes the MVP" not in intro
    assert "OC-MVP-3" in intro and "OC-MVP-4" in intro
    assert "Open" in intro
    assert "remain Alpha" not in beta


def test_readme_names_the_ci_release_job_not_a_cd_workflow():
    guide = (_ROOT / "README.md").read_text()
    guide = guide.split("## 🚀 Plugin User Guide", 1)[1].split("### Prerequisites", 1)[0]
    assert "CD workflow" not in guide
    assert ".github/workflows/ci.yml" in guide
    assert "release" in guide
