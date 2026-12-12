"""A v* tag is refused unless the v1.0.2 release checks still hold.

Each defect fixture must make ``scripts/release_check.py`` exit non-zero.
The same tree with that defect repaired must exit zero.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "release_check.py"
VERSION = "1.2.3"
ZERO_SHA = "0" * 40

CASES = (
    "missing_heading",
    "missing_pr",
    "mismatched_version",
    "red_check",
    "failing_wording",
    "existing_tag",
)


def load():
    spec = importlib.util.spec_from_file_location("release_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def checker():
    return load()


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.email=release-check@example.com",
            "-c",
            "user.name=Release Check",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _tree(repo: Path, *, defect: str | None) -> None:
    version = VERSION
    # package.json is the mismatched file. Every other site stays on VERSION
    # so the failure names that file and not the whole tree.
    package_version = "9.9.9" if defect == "mismatched_version" else VERSION
    _write(
        repo / "pyproject.toml",
        '[project]\nname = "hermes-memory"\nversion = "%s"\n' % version,
    )
    _write(repo / "src" / "hermes_memory" / "__init__.py", f'__version__ = "{version}"\n')
    _write(
        repo / "src" / "hermes_memory" / "plugin.yaml",
        f"name: hybrid-age\nversion: {version}\n",
    )
    for skill in ("librarian", "librarian-setup"):
        _write(
            repo / "skills" / skill / "SKILL.md",
            f"---\nname: {skill}\nversion: {version}\n---\n\n# {skill}\n",
        )
    _write(
        repo / "ui" / "graph-explorer" / "package.json",
        json.dumps({"name": "hermes-graph-explorer", "version": package_version}) + "\n",
    )
    _write(
        repo / "ui" / "graph-explorer" / "package-lock.json",
        json.dumps(
            {
                "name": "hermes-graph-explorer",
                "version": version,
                "packages": {"": {"name": "hermes-graph-explorer", "version": version}},
            }
        )
        + "\n",
    )
    _write(
        repo / "README.md",
        "\n".join(
            [
                f"**v{version}** (`pyproject.toml`, `src/hermes_memory/plugin.yaml`) is the current tag.",
                "",
                "What v1.0.1 actually does is an older heading and is not the current tag.",
                "",
                f"Today's install path is the wheel built from the `v{version}` tag, then `hermes-memory-install`. That command is the single front door.",
                "",
                f'pip install "git+https://github.com/rubyrayjuntos/hermes-memory@v{version}"',
                "",
            ]
        ),
    )
    _write(
        repo / "RELEASE_CRITERIA.md",
        f"The package on this tree is `pyproject.toml` `{version}`.\n",
    )
    if defect == "missing_heading":
        changelog = "# Changelog\n\n## [1.0.0] - 2020-01-01\n\nHistorical only.\n"
    elif defect == "missing_pr":
        changelog = (
            "# Changelog\n\n"
            "## [1.0.0] - 2020-01-01\n\n"
            "Historical #1 stays in the old section.\n\n"
            f"## [{version}] - 2026-12-04\n\n"
            "Shipped the patch without naming the pull request.\n"
        )
    else:
        changelog = (
            "# Changelog\n\n"
            "## [1.0.0] - 2020-01-01\n\n"
            "Historical #1 stays in the old section.\n\n"
            f"## [{version}] - 2026-12-04\n\n"
            "- #7 landed.\n"
        )
    _write(repo / "CHANGELOG.md", changelog)
    _write(
        repo / "src" / "hermes_memory" / "config.py",
        "\n".join(
            [
                "class HybridAgeConfig:",
                '    extract_mode: str = "rules_only"',
                '    retrieval_mode: str = "vector"',
                "    tiered_injection: bool = True",
                "    quantity_aggregate: bool = False",
                "",
            ]
        ),
    )
    _write(
        repo / "desktop-plugins" / "graph-explorer" / "plugin.js",
        "const GRAPH_EXPLORER_EXPERIMENTAL = false\n",
    )
    _write(
        repo / "src" / "hermes_memory" / "graph_explorer_page.py",
        "GRAPH_EXPLORER_EXPERIMENTAL = False\n",
    )
    wording = "def test_release_wording():\n    assert False\n" if defect == "failing_wording" else "def test_release_wording():\n    assert True\n"
    _write(repo / "tests" / "test_release_wording.py", wording)
    # Historical text the checker must not treat as the version being released.
    _write(
        repo / ".github" / "workflows" / "ci.yml",
        "run: python scripts/ci_schema_rehearsal.py upgrade-rollback --previous-tag v1.0.1\n",
    )
    _write(
        repo / "docs" / "superpowers" / "specs" / "2026-12-04-module-manifest-contract.md",
        "## What v1.0.1 already does\n\nPackage version `1.0.1` in `pyproject.toml` and `plugin.yaml`.\n",
    )


def build(tmp_path: Path, defect: str | None, *, extra_pr: bool = False) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _write(repo / "BASE", "base\n")
    git(repo, "init", "-b", "main")
    git(repo, "add", "BASE")
    git(repo, "commit", "-m", "base")
    git(repo, "tag", "v1.2.2")
    _tree(repo, defect=defect)
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "Ship the change (#7)")
    if extra_pr:
        _write(repo / "FOLLOW", "follow\n")
        git(repo, "add", "FOLLOW")
        git(repo, "commit", "-m", "Follow-up (#8)")
    # The commit being released is exempt. Keep #7 and #8 as earlier omissions.
    if defect == "missing_pr" or extra_pr:
        _write(repo / "RELEASE_PREP", "prep\n")
        git(repo, "add", "RELEASE_PREP")
        git(repo, "commit", "-m", f"release: prepare {VERSION} (#90)")
    if defect == "existing_tag":
        git(repo, "tag", f"v{VERSION}")
    return repo


def install_github(monkeypatch, checker, *, red: bool, remote_tag_sha: str | None) -> None:
    def github_get(path: str):
        if "check-runs" in path:
            runs = []
            for name in checker.REQUIRED_CHECKS:
                if red and name == "ruff + mypy":
                    runs.append(
                        {
                            "name": name,
                            "status": "completed",
                            "conclusion": "success",
                            "completed_at": "2026-12-03T00:00:00Z",
                        }
                    )
                    runs.append(
                        {
                            "name": name,
                            "status": "completed",
                            "conclusion": "failure",
                            "completed_at": "2026-12-04T00:00:00Z",
                        }
                    )
                else:
                    # An older failure must not paint over a later success.
                    runs.append(
                        {
                            "name": name,
                            "status": "completed",
                            "conclusion": "failure",
                            "completed_at": "2026-12-03T00:00:00Z",
                        }
                    )
                    runs.append(
                        {
                            "name": name,
                            "status": "completed",
                            "conclusion": "success",
                            "completed_at": "2026-12-04T00:00:00Z",
                        }
                    )
            runs.append(
                {
                    "name": "GitHub Release",
                    "status": "completed",
                    "conclusion": "failure",
                    "completed_at": "2026-12-04T00:00:01Z",
                }
            )
            runs.append(
                {
                    "name": "nightly ollama e2e",
                    "status": "completed",
                    "conclusion": "skipped",
                    "completed_at": "2026-12-04T00:00:01Z",
                }
            )
            return 200, {"check_runs": runs, "total_count": len(runs)}
        if "/git/ref/tags/" in path:
            if remote_tag_sha is None:
                return 404, {"message": "Not Found"}
            return 200, {"ref": path, "object": {"sha": remote_tag_sha, "type": "commit"}}
        return 404, {"message": "Not Found"}

    monkeypatch.setattr(checker, "github_get", github_get)


def invoke(checker, repo: Path, monkeypatch, capsys, argv: list[str]) -> tuple[int, str]:
    code = checker.main(argv)
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def _argv(repo: Path, *, mode: str = "pre-tag", extra: list[str] | None = None) -> list[str]:
    argv = [
        "--repo",
        str(repo),
        "--mode",
        mode,
        "--version",
        VERSION,
        "--github-repo",
        "example/hermes-memory",
    ]
    if extra:
        argv.extend(extra)
    return argv


@pytest.mark.parametrize("case", CASES)
def test_defect_fails_the_script(case, tmp_path, monkeypatch, capsys, checker):
    repo = build(tmp_path, case)
    install_github(monkeypatch, checker, red=(case == "red_check"), remote_tag_sha=None)
    code, out = invoke(checker, repo, monkeypatch, capsys, _argv(repo))
    assert code != 0
    if case == "missing_heading":
        assert f"## [{VERSION}]" in out
    elif case == "missing_pr":
        assert "#7" in out
    elif case == "mismatched_version":
        assert "ui/graph-explorer/package.json" in out
    elif case == "red_check":
        assert "ruff + mypy" in out
    elif case == "failing_wording":
        assert "test_release_wording.py" in out
    elif case == "existing_tag":
        assert "already exists" in out


@pytest.mark.parametrize("case", CASES)
def test_matching_fixture_passes(case, tmp_path, monkeypatch, capsys, checker):
    repo = build(tmp_path, None)
    text = (repo / "docs/superpowers/specs/2026-12-04-module-manifest-contract.md").read_text()
    assert "What v1.0.1 already does" in text
    assert "--previous-tag v1.0.1" in (repo / ".github/workflows/ci.yml").read_text()
    assert "## [1.0.0]" in (repo / "CHANGELOG.md").read_text()
    install_github(monkeypatch, checker, red=False, remote_tag_sha=None)
    code, out = invoke(checker, repo, monkeypatch, capsys, _argv(repo))
    assert code == 0, out
    assert "FAIL" not in out
    assert f"v{VERSION}" not in git(repo, "tag", "--list")


@pytest.mark.parametrize(
    "subject",
    (
        "release: bump version strings and changelog to 1.2.3 (#9)",
        "Merge pull request #9 from example/release-prep",
    ),
)
def test_release_commit_pr_is_exempt(subject, tmp_path, monkeypatch, capsys, checker):
    """The PR whose squash or merge commit is the release commit cannot name itself."""
    repo = build(tmp_path, None)
    _write(repo / "RELEASE", "release\n")
    git(repo, "add", "RELEASE")
    git(repo, "commit", "-m", subject)
    install_github(monkeypatch, checker, red=False, remote_tag_sha=None)
    code, out = invoke(checker, repo, monkeypatch, capsys, _argv(repo))
    assert code == 0, out
    assert "FAIL" not in out
    assert "exempt changelog: #9 is the release commit" in out


def test_excluded_pr_need_not_be_named(tmp_path, monkeypatch, capsys, checker):
    repo = build(tmp_path, "missing_pr", extra_pr=True)
    # #7 is named by the repaired changelog below; #8 is excluded.
    changelog = (repo / "CHANGELOG.md").read_text().replace(
        "Shipped the patch without naming the pull request.\n",
        "- #7 landed.\n",
    )
    (repo / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
    install_github(monkeypatch, checker, red=False, remote_tag_sha=None)
    missing, missing_out = invoke(checker, repo, monkeypatch, capsys, _argv(repo))
    assert missing != 0
    assert "#8" in missing_out
    code, out = invoke(
        checker,
        repo,
        monkeypatch,
        capsys,
        _argv(repo, extra=["--exclude-pr", "8"]),
    )
    assert code == 0, out


def test_moved_tag_fails_and_a_new_tag_pointing_at_the_commit_passes(tmp_path, monkeypatch, capsys, checker):
    repo = build(tmp_path, None)
    git(repo, "tag", f"v{VERSION}")
    sha = git(repo, "rev-parse", "HEAD").strip()
    install_github(monkeypatch, checker, red=False, remote_tag_sha=sha)
    moved, moved_out = invoke(
        checker,
        repo,
        monkeypatch,
        capsys,
        _argv(
            repo,
            mode="tag-push",
            extra=["--tag-before", "a" * 40, "--commit", sha],
        ),
    )
    assert moved != 0
    assert "moved" in moved_out
    code, out = invoke(
        checker,
        repo,
        monkeypatch,
        capsys,
        _argv(
            repo,
            mode="tag-push",
            extra=["--tag-before", ZERO_SHA, "--commit", sha],
        ),
    )
    assert code == 0, out


def test_remote_tag_alone_blocks_pre_tag(tmp_path, monkeypatch, capsys, checker):
    repo = build(tmp_path, None)
    sha = git(repo, "rev-parse", "HEAD").strip()
    install_github(monkeypatch, checker, red=False, remote_tag_sha=sha)
    code, out = invoke(checker, repo, monkeypatch, capsys, _argv(repo))
    assert code != 0
    assert "already exists" in out


def test_live_tree_versions_defaults_and_front_door(checker):
    with (ROOT / "pyproject.toml").open("rb") as fh:
        version = tomllib.load(fh)["project"]["version"]
    assert checker.check_versions(ROOT, version) == []
    assert checker.check_defaults(ROOT) == []
    assert checker.check_readme_front_door(ROOT, version) == []


def test_tag_push_runs_release_check_before_publish():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "scripts/release_check.py" in ci
    assert ci.index("scripts/release_check.py") < ci.index("softprops/action-gh-release")
    assert "--mode tag-push" in ci
    assert "github.event.before" in ci
    assert "checks: read" in ci
    assert "scripts/release_check.py" in ci.split("ruff check", 1)[1].split("\n", 1)[0]
    release = ci.split("\n  release:\n", 1)[1]
    assert "startsWith(github.ref, 'refs/tags/v')" in release
    assert "workflow_dispatch" not in ci


def test_dispatch_workflow_runs_the_check_and_does_not_create_a_tag():
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    assert "workflow_dispatch" in text
    assert "inputs.version" in text
    assert "--mode pre-tag" in text
    assert "scripts/release_check.py" in text
    for banned in ("action-gh-release", "git tag", "gh release", "softprops"):
        assert banned not in text


def test_codeowners_covers_the_release_files():
    text = (ROOT / ".github" / "CODEOWNERS").read_text()
    for path in (
        "/CHANGELOG.md",
        "/pyproject.toml",
        "/scripts/release_check.py",
        "/scripts/release_gate.py",
        "/tests/test_release_wording.py",
        "/tests/test_release_check.py",
        "/.github/ISSUE_TEMPLATE/sprint-release-checklist.md",
    ):
        assert f"{path} @rubyrayjuntos" in text


def test_sprint_release_checklist_template():
    text = (ROOT / ".github" / "ISSUE_TEMPLATE" / "sprint-release-checklist.md").read_text()
    for phrase in (
        "ruff + mypy",
        "property tests (py3.11)",
        "property tests (py3.12)",
        "integration (pgvector service)",
        "wheel (clean venv)",
        "schema (fresh AGE)",
        "release gate (static)",
        "pyproject.toml",
        "src/hermes_memory/__init__.py",
        "src/hermes_memory/plugin.yaml",
        "skills/librarian/SKILL.md",
        "skills/librarian-setup/SKILL.md",
        "ui/graph-explorer/package.json",
        "ui/graph-explorer/package-lock.json",
        "README.md",
        "RELEASE_CRITERIA.md",
        "pytest tests/test_release_wording.py",
        "hermes-memory-install",
        "git+https://github.com/rubyrayjuntos/hermes-memory@v",
        "Settings > Rules > Rulesets",
        "changelog",
    ):
        assert phrase in text
    assert "- [ ]" in text
    assert "Ray" in text


def test_releasing_doc_describes_the_two_paths():
    text = (ROOT / "RELEASING.md").read_text()
    assert "scripts/release_check.py" in text
    assert "pre-tag" in text
    assert "tag-push" in text
    assert "does not create a tag" in text
