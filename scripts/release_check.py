#!/usr/bin/env python3
"""Refuse a v* tag unless the checks done by hand for v1.0.2 still hold.

The script reads the working tree and GitHub check runs for the commit being
released. It never creates, moves, or deletes a tag. ``pre-tag`` is the
workflow_dispatch path and refuses when ``v<version>`` already exists.
``tag-push`` is the publish path: the tag must point at this commit and
``--tag-before`` must be the all-zero sha GitHub sends for a new tag.

The pull request whose merge or squash commit is exactly the commit being
released is exempt from the changelog list, and that exemption is printed.
``--exclude-pr`` is only for other omissions.

Historical text is not a version site: ``--previous-tag`` in ci.yml, older
CHANGELOG sections, and the "What v1.0.1 already does" example in the module
manifest contract.

A deliberate default change is an edit to ``DEFAULTS`` below.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

REQUIRED_CHECKS = (
    "ruff + mypy",
    "property tests (py3.11)",
    "property tests (py3.12)",
    "integration (pgvector service)",
    "wheel (clean venv)",
    "schema (fresh AGE)",
    "release gate (static)",
)

# Present on the tag SHA, and not part of the release gate.
NOT_GATES = (
    "GitHub Release",
    "nightly ollama e2e",
)

# path, kind. Kinds are read by check_versions. Do not add historical files.
VERSION_SITES = (
    ("pyproject.toml", "pyproject"),
    ("src/hermes_memory/__init__.py", "dunder"),
    ("src/hermes_memory/plugin.yaml", "yaml_version"),
    ("skills/librarian/SKILL.md", "skill"),
    ("skills/librarian-setup/SKILL.md", "skill"),
    ("ui/graph-explorer/package.json", "json_version"),
    ("ui/graph-explorer/package-lock.json", "json_version"),
    ("ui/graph-explorer/package-lock.json", "json_lock_root"),
    ("README.md", "readme_current"),
    ("README.md", "readme_pin"),
    ("RELEASE_CRITERIA.md", "criteria"),
)

# A deliberate default change edits this table, then the files it names.
DEFAULTS = (
    ("src/hermes_memory/config.py", r'(?m)^    retrieval_mode: str = "vector"$', "retrieval_mode vector"),
    ("src/hermes_memory/config.py", r'(?m)^    extract_mode: str = "rules_only"$', "extract_mode rules_only"),
    ("src/hermes_memory/config.py", r'(?m)^    tiered_injection: bool = True$', "tiered_injection true"),
    ("src/hermes_memory/config.py", r'(?m)^    quantity_aggregate: bool = False$', "quantity_aggregate false"),
    (
        "desktop-plugins/graph-explorer/plugin.js",
        r"(?m)^const GRAPH_EXPLORER_EXPERIMENTAL = false$",
        "GRAPH_EXPLORER_EXPERIMENTAL false",
    ),
    (
        "src/hermes_memory/graph_explorer_page.py",
        r"(?m)^GRAPH_EXPLORER_EXPERIMENTAL = False$",
        "GRAPH_EXPLORER_EXPERIMENTAL false",
    ),
)

_SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_SQUASH_PR = re.compile(r"\(#(\d+)\)\s*$")
_MERGE_PR = re.compile(r"^Merge pull request #(\d+)\b")
_ZERO_SHA = "0" * 40


def github_get(path: str) -> tuple[int, object]:
    """GET https://api.github.com/{path}. The token is never printed."""
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or _gh_auth_token()
    if token:
        return _urllib_get(path, token)
    return _gh_api(path)


def _gh_auth_token() -> str:
    proc = subprocess.run(
        ["gh", "auth", "token"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def _urllib_get(path: str, token: str) -> tuple[int, object]:
    request = urllib.request.Request(
        "https://api.github.com/" + path.lstrip("/"),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "User-Agent": "hermes-memory-release-check",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        try:
            body: object = json.loads(raw)
        except json.JSONDecodeError:
            body = {"message": "GitHub request failed"}
        return exc.code, body
    except urllib.error.URLError:
        return 0, {"message": "GitHub request failed"}


def _gh_api(path: str) -> tuple[int, object]:
    proc = subprocess.run(
        ["gh", "api", path.lstrip("/")],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            return 200, json.loads(proc.stdout)
        except json.JSONDecodeError:
            return 0, {"message": "GitHub request failed"}
    match = re.search(r"HTTP (\d+)", proc.stderr)
    status = int(match.group(1)) if match else 0
    return status, {"message": "GitHub request failed"}


def _read(root: Path, relative: str) -> str:
    return (root / relative).read_text(encoding="utf-8")


def _semver(text: str) -> tuple[int, int, int] | None:
    match = _SEMVER.fullmatch(text.strip())
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def check_versions(root: Path, version: str) -> list[str]:
    failures: list[str] = []
    for relative, kind in VERSION_SITES:
        failures.extend(_version_site(root, relative, kind, version))
    return failures


def _version_site(root: Path, relative: str, kind: str, version: str) -> list[str]:
    path = root / relative
    if not path.is_file():
        return [f"{relative} is missing"]
    text = path.read_text(encoding="utf-8")
    if kind == "pyproject":
        found = _pyproject_version(path)
        return _expect(relative, found, version)
    if kind == "dunder":
        match = re.search(r'(?m)^__version__\s*=\s*"([^"]+)"\s*$', text)
        return _expect(relative, match.group(1) if match else None, version)
    if kind == "yaml_version":
        match = re.search(r"(?m)^version:\s*(\S+)\s*$", text)
        return _expect(relative, match.group(1) if match else None, version)
    if kind == "skill":
        return _expect(relative, _skill_version(text), version)
    if kind == "json_version":
        try:
            found = json.loads(text).get("version")
        except json.JSONDecodeError:
            return [f"{relative} is not valid JSON"]
        return _expect(relative, None if found is None else str(found), version)
    if kind == "json_lock_root":
        try:
            payload = json.loads(text)
            found = payload["packages"][""]["version"]
        except (json.JSONDecodeError, KeyError, TypeError):
            return [f"{relative} packages[\"\"] version is missing"]
        return _expect(f"{relative} packages[\"\"]", str(found), version)
    if kind == "readme_current":
        found = re.findall(
            r"\*\*v(\d+\.\d+\.\d+)\*\* \(`pyproject\.toml`, `src/hermes_memory/plugin\.yaml`\) is the current tag",
            text,
        )
        if not found:
            return [f"{relative} current-tag sentence is missing"]
        return [f"{relative} current-tag sentence names v{item}, expected v{version}" for item in found if item != version]
    if kind == "readme_pin":
        found = re.findall(
            r"git\+https://github\.com/rubyrayjuntos/hermes-memory@v(\d+\.\d+\.\d+)",
            text,
        )
        if not found:
            return [f"{relative} pip pin is missing"]
        return [f"{relative} pip pin is v{item}, expected v{version}" for item in found if item != version]
    if kind == "criteria":
        match = re.search(
            r"The package on this tree is `pyproject\.toml` `(\d+\.\d+\.\d+)`\.",
            text,
        )
        if match is None:
            return [f"{relative} package-version sentence is missing"]
        return _expect(relative, match.group(1), version)
    return [f"{relative} has an unknown version kind {kind}"]


def _pyproject_version(path: Path) -> str | None:
    try:
        with path.open("rb") as handle:
            found = tomllib.load(handle)["project"]["version"]
    except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError):
        return None
    return str(found)


def _skill_version(text: str) -> str | None:
    if not text.startswith("---"):
        return None
    parts = text.split("---", 2)
    if len(parts) < 3:
        return None
    match = re.search(r"(?m)^version:\s*(\S+)\s*$", parts[1])
    return match.group(1) if match else None


def _expect(label: str, found: str | None, version: str) -> list[str]:
    if found is None:
        return [f"{label} has no version"]
    if found != version:
        return [f"{label} has {found}, expected {version}"]
    return []


def check_defaults(root: Path) -> list[str]:
    failures: list[str] = []
    for relative, pattern, description in DEFAULTS:
        path = root / relative
        if not path.is_file():
            failures.append(f"{relative} is missing ({description})")
            continue
        if re.search(pattern, path.read_text(encoding="utf-8")) is None:
            failures.append(f"{relative} no longer matches {description}")
    return failures


def check_readme_front_door(root: Path, version: str) -> list[str]:
    path = root / "README.md"
    if not path.is_file():
        return ["README.md is missing"]
    text = path.read_text(encoding="utf-8")
    failures: list[str] = []
    named = any(
        "hermes-memory-install" in paragraph and re.search(r"front door", paragraph, re.IGNORECASE)
        for paragraph in re.split(r"\n\s*\n", text)
    )
    if not named:
        failures.append("README does not name hermes-memory-install as the front door")
    pin = f"git+https://github.com/rubyrayjuntos/hermes-memory@v{version}"
    if pin not in text:
        failures.append(f"README pip pin is not {pin}")
    return failures


def changelog_section(text: str, version: str) -> str | None:
    match = re.search(rf"(?m)^## \[{re.escape(version)}\][^\n]*\n", text)
    if match is None:
        return None
    rest = text[match.end():]
    nxt = re.search(r"(?m)^## \[", rest)
    return rest[: nxt.start()] if nxt else rest


def pull_request_number(subject: str) -> int | None:
    """GitHub's squash subject ends in ``(#N)``. A merge subject starts with the PR."""
    line = subject.strip()
    merge = _MERGE_PR.match(line)
    if merge:
        return int(merge.group(1))
    squash = _SQUASH_PR.search(line)
    if squash:
        return int(squash.group(1))
    return None


def merged_pull_requests(root: Path, previous: str, commit: str) -> list[int]:
    proc = _git(root, "log", "--format=%s", f"{previous}..{commit}")
    if proc.returncode != 0:
        raise RuntimeError("git log failed for the commits since the previous tag")
    numbers: set[int] = set()
    for subject in proc.stdout.splitlines():
        number = pull_request_number(subject)
        if number is not None:
            numbers.add(number)
    return sorted(numbers)


def release_commit_pr(root: Path, commit: str) -> int | None:
    """The PR whose merge or squash commit is exactly the commit being released.

    That pull request is the release prep itself, so its changelog section cannot
    name it. Other commits in the range are not exempt.
    """
    proc = _git(root, "log", "-1", "--format=%s", commit)
    if proc.returncode != 0:
        raise RuntimeError("git log failed for the release commit")
    return pull_request_number(proc.stdout)


def previous_tag(root: Path, version: str, explicit: str | None) -> str:
    if explicit:
        return explicit
    target = _semver(version)
    if target is None:
        raise RuntimeError("version is not major.minor.patch")
    proc = _git(root, "tag", "--list", "v*")
    if proc.returncode != 0:
        raise RuntimeError("git tag --list failed")
    best_name = ""
    best_key: tuple[int, int, int] | None = None
    for name in proc.stdout.splitlines():
        tag = name.strip()
        if not tag.startswith("v"):
            continue
        parsed = _semver(tag[1:])
        if parsed is None or parsed >= target:
            continue
        if best_key is None or parsed > best_key:
            best_key = parsed
            best_name = tag
    if not best_name:
        raise RuntimeError("no previous v* tag is lower than this version")
    return best_name


def check_changelog(
    root: Path,
    version: str,
    previous: str,
    commit: str,
    excluded: set[int],
    release_pr: int | None,
) -> list[str]:
    path = root / "CHANGELOG.md"
    if not path.is_file():
        return ["changelog: CHANGELOG.md is missing"]
    section = changelog_section(path.read_text(encoding="utf-8"), version)
    if section is None:
        return [f"changelog: CHANGELOG.md has no ## [{version}] section"]
    missing = [
        number
        for number in merged_pull_requests(root, previous, commit)
        if number not in excluded
        and number != release_pr
        and re.search(rf"(?<!\d)#{number}(?!\d)", section) is None
    ]
    return [f"changelog: missing pull request #{number}" for number in missing]


def check_required_runs(runs: list[dict]) -> list[str]:
    best: dict[str, tuple[tuple[str, int], dict]] = {}
    for index, run in enumerate(runs):
        name = str(run.get("name") or "")
        if name in NOT_GATES:
            continue
        rank = (str(run.get("completed_at") or ""), index)
        current = best.get(name)
        if current is None or rank >= current[0]:
            best[name] = (rank, run)
    failures: list[str] = []
    for name in REQUIRED_CHECKS:
        chosen = best.get(name)
        if chosen is None:
            failures.append(f"checks: {name} was not reported")
            continue
        conclusion = chosen[1].get("conclusion")
        if conclusion != "success":
            failures.append(f"checks: {name} concluded {conclusion}")
    return failures


def fetch_check_runs(slug: str, commit: str) -> list[dict]:
    runs: list[dict] = []
    page = 1
    while page <= 20:
        status, body = github_get(
            f"repos/{slug}/commits/{commit}/check-runs?per_page=100&page={page}&filter=latest"
        )
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(f"could not read check runs (HTTP {status})")
        batch = body.get("check_runs") or []
        if not isinstance(batch, list):
            raise RuntimeError("could not read check runs")
        runs.extend(item for item in batch if isinstance(item, dict))
        if len(batch) < 100:
            return runs
        page += 1
    return runs


def check_wording(root: Path) -> list[str]:
    script = root / "tests" / "test_release_wording.py"
    if not script.is_file():
        return ["wording: tests/test_release_wording.py is missing"]
    env = {
        key: value
        for key, value in os.environ.items()
        if not any(part in key.upper() for part in ("TOKEN", "PASSWORD", "SECRET", "DSN"))
        and key not in {"PYTEST_CURRENT_TEST", "PYTEST_ADDOPTS"}
    }
    src = str(root / "src")
    env["PYTHONPATH"] = src if not env.get("PYTHONPATH") else src + os.pathsep + env["PYTHONPATH"]
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            f"--rootdir={root}",
            f"--confcutdir={root}",
            "--override-ini=addopts=",
            "tests/test_release_wording.py",
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        return []
    return [f"wording: pytest tests/test_release_wording.py exited {proc.returncode}"]


def local_tag_commit(root: Path, tag: str) -> str | None:
    proc = _git(root, "rev-parse", "--verify", "--quiet", f"{tag}^{{commit}}")
    if proc.returncode != 0:
        return None
    sha = proc.stdout.strip()
    return sha or None


def remote_tag_commit(slug: str, tag: str) -> str | None:
    """Return the commit the remote tag points at, or None when GitHub has no such ref."""
    status, body = github_get(f"repos/{slug}/git/ref/tags/{tag}")
    if status == 404:
        return None
    if status != 200 or not isinstance(body, dict):
        raise RuntimeError(f"could not verify the tag ref (HTTP {status})")
    obj = body.get("object")
    if not isinstance(obj, dict) or "sha" not in obj:
        raise RuntimeError("could not verify the tag ref")
    sha = str(obj["sha"])
    if obj.get("type") == "commit":
        return sha
    if obj.get("type") != "tag":
        raise RuntimeError("could not verify the tag ref")
    peeled_status, peeled = github_get(f"repos/{slug}/git/tags/{sha}")
    if peeled_status != 200 or not isinstance(peeled, dict):
        raise RuntimeError(f"could not verify the tag ref (HTTP {peeled_status})")
    target = peeled.get("object")
    if not isinstance(target, dict) or "sha" not in target:
        raise RuntimeError("could not verify the tag ref")
    return str(target["sha"])


def check_tag(root: Path, slug: str, version: str, mode: str, commit: str, tag_before: str | None) -> list[str]:
    tag = f"v{version}"
    local = local_tag_commit(root, tag)
    remote = remote_tag_commit(slug, tag)
    if mode == "pre-tag":
        if local is not None or remote is not None:
            return [f"tag: tag ref {tag} already exists"]
        return []
    if mode != "tag-push":
        return [f"tag: unknown mode {mode}"]
    if not tag_before:
        return ["tag: tag-push requires --tag-before so a moved tag is refused"]
    failures: list[str] = []
    if local != commit:
        failures.append(f"tag: tag {tag} does not point at {commit}")
    if remote != commit:
        failures.append(f"tag: tag {tag} on GitHub does not point at {commit}")
    if tag_before != _ZERO_SHA and tag_before != commit:
        failures.append(f"tag: tag {tag} was moved")
    return failures


def head_commit(root: Path) -> str:
    proc = _git(root, "rev-parse", "HEAD")
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError("git rev-parse HEAD failed")
    return proc.stdout.strip()


def _exclude_prs(values: list[str]) -> set[int]:
    excluded: set[int] = set()
    for value in values:
        for part in value.split(","):
            part = part.strip()
            if part:
                excluded.add(int(part))
    return excluded


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Refuse a release that skips the v1.0.2 checks.")
    parser.add_argument("--mode", required=True, choices=("pre-tag", "tag-push"))
    parser.add_argument("--version", required=True, help="1.2.3 or v1.2.3. The script does not create this tag.")
    parser.add_argument("--repo", default="", help="Working tree to check. Defaults to this repository.")
    parser.add_argument("--commit", default="", help="Commit being released. Defaults to HEAD, which must be that commit.")
    parser.add_argument("--previous-tag", default="", help="Tag the changelog range starts after. Defaults to the previous semver tag.")
    parser.add_argument("--github-repo", default="", help="owner/name. Defaults to GITHUB_REPOSITORY or origin.")
    parser.add_argument("--tag-before", default="", help="github.event.before on the tag push. Forty zeros means the tag is new.")
    parser.add_argument("--exclude-pr", action="append", default=[], help="Pull request number the changelog may omit. Repeatable, or comma-separated.")
    return parser


def _github_repo(root: Path, explicit: str) -> str:
    if explicit:
        return explicit
    env = os.environ.get("GITHUB_REPOSITORY", "")
    if env.count("/") == 1:
        return env
    proc = _git(root, "remote", "get-url", "origin")
    url = re.sub(r"//[^/@\s]+@", "//", proc.stdout.strip())
    match = re.search(r"github\.com[:/]([^/\s]+)/([^/\s.]+)", url)
    if match is None:
        raise RuntimeError("cannot determine the GitHub repository; pass --github-repo")
    return f"{match.group(1)}/{match.group(2)}"


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    raw_version = args.version[1:] if args.version.startswith("v") else args.version
    if _semver(raw_version) is None:
        print("FAIL version: expected major.minor.patch", file=sys.stdout)
        return 2
    root = Path(args.repo).resolve() if args.repo else Path(__file__).resolve().parents[1]
    try:
        commit = args.commit or head_commit(root)
        if args.commit and args.commit != head_commit(root):
            print("FAIL commit: working tree HEAD is not the commit being checked")
            return 1
        slug = _github_repo(root, args.github_repo)
        previous = previous_tag(root, raw_version, args.previous_tag or None)
        release_pr = release_commit_pr(root, commit)
        if release_pr is not None:
            print(f"exempt changelog: #{release_pr} is the release commit")
        sections = (
            ("versions", check_versions(root, raw_version)),
            ("defaults", check_defaults(root)),
            ("readme", check_readme_front_door(root, raw_version)),
            (
                "changelog",
                check_changelog(
                    root, raw_version, previous, commit, _exclude_prs(args.exclude_pr), release_pr
                ),
            ),
            ("checks", check_required_runs(fetch_check_runs(slug, commit))),
            ("wording", check_wording(root)),
            ("tag", check_tag(root, slug, raw_version, args.mode, commit, args.tag_before or None)),
        )
        failures = [item for _, items in sections for item in items]
        for name, items in sections:
            if not items:
                print(f"ok {name}")
    except (RuntimeError, ValueError) as exc:
        message = str(exc)
        if "token" in message.lower() or "bearer" in message.lower():
            message = "release check failed"
        print(f"FAIL release: {message}")
        return 1
    for item in failures:
        print(f"FAIL {item}")
    if failures:
        print(f"release check: {len(failures)} problem(s)")
        return 1
    print("release check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
