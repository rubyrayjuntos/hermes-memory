#!/usr/bin/env python3
"""Report or delete remote branches that are already merged.

Dry-run is the default. A scheduled run, and a manual run with ``delete`` left
off, only print a summary. Deletion runs when someone passes ``--delete``, or
when this process is inside GitHub Actions and either the workflow input
``delete`` is true or the repository variable ``BRANCH_CLEANUP_DELETE`` is
``true``. That variable starts unset.

Edit ``PROTECTED_PATTERNS`` to change which names are never deleted.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

# Names matching any of these are reported under "Skipped as protected" and
# are never deleted. This is the only pattern list.
PROTECTED_PATTERNS = (
    "wip/*",
    "release/*",
    "gh-pages",
)

STALE_DAYS = 30
API_ROOT = "https://api.github.com"


class GitHubError(Exception):
    """A GitHub API failure whose message must not contain the token."""


class RefusedDelete(Exception):
    """A ref this tool will not delete."""

    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(f"refusing to delete {name}")


@dataclass(frozen=True)
class Branch:
    name: str
    sha: str
    committed_at: datetime
    protected: bool = False


@dataclass(frozen=True)
class Pull:
    number: int
    head_ref: str
    head_sha: str
    state: str
    merged: bool
    same_repo: bool = True


@dataclass(frozen=True)
class Candidate:
    branch: str
    committed_on: str
    merged_pr: int | None


@dataclass(frozen=True)
class Stale:
    branch: str
    committed_on: str


@dataclass(frozen=True)
class Skipped:
    branch: str
    reason: str


@dataclass
class Report:
    dry_run: bool
    candidates: list[Candidate]
    stale_unmerged: list[Stale]
    skipped_protected: list[Skipped]


def reachable_from_status(status: str) -> bool:
    """True when ``status`` means the branch head is contained in the base.

    GitHub's compare API reports ``behind`` or ``identical`` in that case.
    ``ahead`` and ``diverged`` are not ancestors, which is what a squash
    merge looks like.
    """
    return status in {"behind", "identical"}


def is_protected_name(name: str) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in PROTECTED_PATTERNS)


def protected_reason(branch: Branch, default_branch: str) -> str | None:
    if branch.name == default_branch:
        return "default branch"
    if branch.name == "main":
        return "main"
    for pattern in PROTECTED_PATTERNS:
        if fnmatch.fnmatch(branch.name, pattern):
            return f"matches {pattern}"
    if branch.protected:
        return "protected branch"
    return None


def _guard_delete(name: str, default_branch: str) -> None:
    if (
        not name
        or name == "main"
        or name == default_branch
        or name.startswith("refs/")
        or is_protected_name(name)
    ):
        raise RefusedDelete(name or "<empty>")


def _committed_on(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).date().isoformat()


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def run(api, *, dry_run: bool, now: datetime | None = None) -> Report:
    """Classify remote branches. Delete candidates only when ``dry_run`` is false."""
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    default = api.default_branch()
    open_refs: set[str] = set()
    merged_by_ref: dict[str, list[Pull]] = {}
    for pull in api.pull_requests():
        if not pull.same_repo or not pull.head_ref:
            continue
        if pull.state == "open":
            open_refs.add(pull.head_ref)
        elif pull.merged:
            merged_by_ref.setdefault(pull.head_ref, []).append(pull)

    candidates: list[Candidate] = []
    stale_unmerged: list[Stale] = []
    skipped: list[Skipped] = []
    stale_after = timedelta(days=STALE_DAYS)
    for branch in sorted(api.branches(), key=lambda item: item.name):
        reason = protected_reason(branch, default)
        if reason:
            skipped.append(Skipped(branch.name, reason))
            continue
        reachable = api.head_is_reachable_from_default(branch.sha)
        matched = [
            pull
            for pull in merged_by_ref.get(branch.name, [])
            if pull.head_sha == branch.sha
        ]
        has_open = branch.name in open_refs
        if not has_open and (reachable or matched):
            merged_pr = max(matched, key=lambda pull: pull.number).number if matched else None
            candidates.append(
                Candidate(branch.name, _committed_on(branch.committed_at), merged_pr)
            )
            continue
        unmerged = not reachable and not matched
        if unmerged and now - branch.committed_at >= stale_after:
            stale_unmerged.append(Stale(branch.name, _committed_on(branch.committed_at)))

    if not dry_run:
        for row in candidates:
            _guard_delete(row.branch, default)
            api.delete_branch(row.branch, default_branch=default)
    return Report(
        dry_run=dry_run,
        candidates=candidates,
        stale_unmerged=stale_unmerged,
        skipped_protected=skipped,
    )


def render_summary(report: Report) -> str:
    heading = "Would delete" if report.dry_run else "Deleted"
    lines = [
        "# Branch cleanup",
        "",
        f"Mode: {'dry-run' if report.dry_run else 'delete'}",
        "",
        f"## {heading}",
        "",
        "| Branch | Last commit | Merged PR |",
        "| --- | --- | --- |",
    ]
    if report.candidates:
        for row in report.candidates:
            pr = f"#{row.merged_pr}" if row.merged_pr is not None else ""
            lines.append(f"| {row.branch} | {row.committed_on} | {pr} |")
    else:
        lines.append("| _None_ | | |")
    lines.extend(
        [
            "",
            "## Stale but unmerged",
            "",
            "No commit in 30+ days. Report only; these branches are not deleted.",
            "",
            "| Branch | Last commit |",
            "| --- | --- |",
        ]
    )
    if report.stale_unmerged:
        for row in report.stale_unmerged:
            lines.append(f"| {row.branch} | {row.committed_on} |")
    else:
        lines.append("| _None_ | |")
    lines.extend(
        [
            "",
            "## Skipped as protected",
            "",
            "| Branch | Reason |",
            "| --- | --- |",
        ]
    )
    if report.skipped_protected:
        for row in report.skipped_protected:
            lines.append(f"| {row.branch} | {row.reason} |")
    else:
        lines.append("| _None_ | |")
    lines.append("")
    return "\n".join(lines)


def deletion_requested(*, cli_delete: bool, cli_dry_run: bool, env: Mapping[str, str]) -> bool:
    """True only for an explicit delete request.

    Outside GitHub Actions, only ``--delete`` enables deletion, and
    ``--dry-run`` wins if both flags are set. Inside Actions, the manual
    ``delete`` input or the ``BRANCH_CLEANUP_DELETE`` variable must be the
    string ``true``.
    """
    if cli_dry_run:
        return False
    if cli_delete:
        return True
    if env.get("GITHUB_ACTIONS") != "true":
        return False
    manual = (
        env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
        and env.get("BRANCH_CLEANUP_INPUT_DELETE", "").strip().lower() == "true"
    )
    variable = env.get("BRANCH_CLEANUP_DELETE", "").strip().lower() == "true"
    return manual or variable


class GitHubRest:
    """Small read/delete client for the branch-cleanup workflow."""

    def __init__(self, repo: str, token: str) -> None:
        if "/" not in repo:
            raise GitHubError("repository must be owner/name")
        self.owner, self.name = repo.split("/", 1)
        self._token = token
        self._base = f"/repos/{self.owner}/{self.name}"
        self._default: str | None = None

    def _request(self, method: str, path: str):
        token_in_path = bool(self._token) and self._token in path
        if not path.startswith("/") or token_in_path:
            raise GitHubError("refused GitHub request")
        url = API_ROOT + path
        request = urllib.request.Request(
            url,
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self._token}",
                "User-Agent": "hermes-memory-branch-cleanup",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
                status = getattr(response, "status", 200)
        except urllib.error.HTTPError as exc:
            if method == "DELETE" and exc.code == 404:
                return 404, None
            raise GitHubError(
                f"GitHub API {method} {path} failed with HTTP {exc.code}"
            ) from None
        if not raw:
            return status, None
        return status, json.loads(raw.decode())

    def _paginate(self, path: str, query: str = "") -> list:
        rows: list = []
        page = 1
        while True:
            suffix = f"?{query}&per_page=100&page={page}" if query else f"?per_page=100&page={page}"
            _status, body = self._request("GET", path + suffix)
            if not body:
                break
            rows.extend(body)
            if len(body) < 100:
                break
            page += 1
        return rows

    def default_branch(self) -> str:
        if self._default is None:
            _status, body = self._request("GET", self._base)
            self._default = body["default_branch"]
        return self._default

    def branches(self) -> list[Branch]:
        found: list[Branch] = []
        for item in self._paginate(f"{self._base}/branches"):
            sha = item["commit"]["sha"]
            _status, commit = self._request("GET", f"{self._base}/commits/{quote(sha, safe='')}")
            found.append(
                Branch(
                    name=item["name"],
                    sha=sha,
                    committed_at=_parse_time(commit["commit"]["committer"]["date"]),
                    protected=bool(item.get("protected", False)),
                )
            )
        return found

    def pull_requests(self) -> list[Pull]:
        found: list[Pull] = []
        for item in self._paginate(f"{self._base}/pulls", "state=all"):
            head = item.get("head") or {}
            repo = head.get("repo") or {}
            found.append(
                Pull(
                    number=int(item["number"]),
                    head_ref=head.get("ref") or "",
                    head_sha=head.get("sha") or "",
                    state=item.get("state") or "",
                    merged=bool(item.get("merged_at")),
                    same_repo=repo.get("full_name") == f"{self.owner}/{self.name}",
                )
            )
        return found

    def head_is_reachable_from_default(self, sha: str) -> bool:
        base = quote(self.default_branch(), safe="")
        head = quote(sha, safe="")
        _status, body = self._request("GET", f"{self._base}/compare/{base}...{head}")
        return reachable_from_status(str(body.get("status", "")))

    def delete_branch(self, name: str, *, default_branch: str) -> None:
        _guard_delete(name, default_branch)
        encoded = quote(name, safe="/")
        self._request("DELETE", f"{self._base}/git/refs/heads/{encoded}")


def _redact(message: str, env: Mapping[str, str]) -> str:
    for key in ("GITHUB_TOKEN", "GH_TOKEN"):
        secret = env.get(key) or ""
        if secret:
            message = message.replace(secret, "[redacted]")
    return message


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    api=None,
    now: datetime | None = None,
) -> int:
    environ: Mapping[str, str] = os.environ if env is None else env
    parser = argparse.ArgumentParser(
        description="Report merged remote branches. Pass --delete to remove them."
    )
    parser.add_argument("--repo", default=environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument(
        "--delete",
        action="store_true",
        help="Delete candidates. Omit for a dry-run, which is the default.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report only, even if --delete or BRANCH_CLEANUP_DELETE is set.",
    )
    args = parser.parse_args(argv)
    if api is None:
        token = environ.get("GITHUB_TOKEN") or environ.get("GH_TOKEN") or ""
        if not token or not args.repo:
            print("A GitHub token is not set.", file=sys.stderr)
            return 2
        api = GitHubRest(args.repo, token=token)
    delete = deletion_requested(
        cli_delete=args.delete,
        cli_dry_run=args.dry_run,
        env=environ,
    )
    try:
        report = run(api, dry_run=not delete, now=now)
    except (GitHubError, RefusedDelete) as exc:
        print(_redact(str(exc), environ), file=sys.stderr)
        return 1
    text = render_summary(report)
    sys.stdout.write(text)
    summary_path = environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
