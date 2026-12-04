"""Selection rules for weekly branch cleanup.

The GitHub API is mocked. These tests must not open a network connection or
delete a real ref.
"""
from __future__ import annotations

import importlib.util
import io
import sys
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "branch_cleanup.py"
WORKFLOW = ROOT / ".github" / "workflows" / "branch-cleanup.yml"
CONTRIBUTING = ROOT / "CONTRIBUTING.md"

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
REPO = "rubyrayjuntos/hermes-memory"


def load():
    spec = importlib.util.spec_from_file_location("branch_cleanup", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def cleanup():
    return load()


class FakeGitHub:
    """Stand-in for the GitHub API client used by ``run``."""

    def __init__(self, *, default="main", branches, pulls=(), reachable=None):
        self._default = default
        self._branches = list(branches)
        self._pulls = list(pulls)
        self._reachable = dict(reachable or {})
        self.deleted: list[str] = []
        self.compared: list[str] = []

    def default_branch(self) -> str:
        return self._default

    def branches(self):
        return list(self._branches)

    def pull_requests(self):
        return list(self._pulls)

    def head_is_reachable_from_default(self, sha: str) -> bool:
        self.compared.append(sha)
        return self._reachable.get(sha, False)

    def delete_branch(self, name: str, *, default_branch: str) -> None:
        if (
            not name
            or name in {"main", default_branch}
            or name.startswith("refs/")
            or name.startswith("refs/tags/")
        ):
            raise AssertionError(f"delete refused for {name}")
        self.deleted.append(name)


def _branch(cleanup, name, sha, when, *, protected=False):
    if isinstance(when, str):
        when = datetime.fromisoformat(when.replace("Z", "+00:00"))
    return cleanup.Branch(name=name, sha=sha, committed_at=when, protected=protected)


def _pull(cleanup, number, head, sha, *, state, merged=False, same_repo=True):
    return cleanup.Pull(
        number=number,
        head_ref=head,
        head_sha=sha,
        state=state,
        merged=merged,
        same_repo=same_repo,
    )


def _run(cleanup, api, *, dry_run):
    return cleanup.run(api, dry_run=dry_run, now=NOW)


def test_squash_merged_branch_is_a_delete_candidate(cleanup):
    """A squash merge is not an ancestor of main. The merged PR head SHA is."""
    sha = "abc111"
    api = FakeGitHub(
        branches=[
            _branch(cleanup, "main", "mainsha", NOW, protected=True),
            _branch(cleanup, "feature/squash", sha, NOW - timedelta(days=14)),
        ],
        pulls=[
            _pull(
                cleanup, 41, "feature/squash", sha, state="closed", merged=True
            )
        ],
        reachable={sha: False},
    )
    report = _run(cleanup, api, dry_run=False)
    assert [(row.branch, row.merged_pr) for row in report.candidates] == [
        ("feature/squash", 41)
    ]
    assert api.deleted == ["feature/squash"]
    assert "main" not in api.deleted


def test_open_pull_request_is_skipped(cleanup):
    sha = "def222"
    api = FakeGitHub(
        branches=[_branch(cleanup, "feature/open", sha, NOW - timedelta(days=2))],
        pulls=[_pull(cleanup, 7, "feature/open", sha, state="open")],
        reachable={sha: True},
    )
    report = _run(cleanup, api, dry_run=False)
    assert report.candidates == []
    assert api.deleted == []
    assert all(row.branch != "feature/open" for row in report.skipped_protected)
    assert all(row.branch != "feature/open" for row in report.stale_unmerged)


def test_wip_branch_is_skipped(cleanup):
    sha = "wipsha"
    api = FakeGitHub(
        branches=[
            _branch(cleanup, "wip/scratch", sha, NOW - timedelta(days=40)),
        ],
        pulls=[_pull(cleanup, 9, "wip/scratch", sha, state="closed", merged=True)],
        reachable={sha: True},
    )
    report = _run(cleanup, api, dry_run=False)
    assert report.candidates == []
    assert report.stale_unmerged == []
    assert api.deleted == []
    skipped = [row for row in report.skipped_protected if row.branch == "wip/scratch"]
    assert len(skipped) == 1
    assert "wip/*" in skipped[0].reason


def test_main_is_skipped(cleanup):
    api = FakeGitHub(
        branches=[_branch(cleanup, "main", "mainsha", NOW, protected=False)],
        reachable={"mainsha": True},
    )
    report = _run(cleanup, api, dry_run=False)
    assert report.candidates == []
    assert api.deleted == []
    assert [row.branch for row in report.skipped_protected] == ["main"]
    assert "default" in report.skipped_protected[0].reason


def test_dry_run_does_not_delete(cleanup):
    sha = "donesha"
    api = FakeGitHub(
        branches=[
            _branch(cleanup, "main", "mainsha", NOW, protected=True),
            _branch(cleanup, "feature/done", sha, "2026-11-01T00:00:00Z"),
            _branch(cleanup, "idea/old", "oldsha", NOW - timedelta(days=40)),
            _branch(cleanup, "wip/hold", "wipsha", NOW - timedelta(days=3)),
        ],
        pulls=[
            _pull(cleanup, 3, "feature/done", sha, state="closed", merged=True),
        ],
        reachable={sha: True, "oldsha": False, "wipsha": True},
    )
    report = _run(cleanup, api, dry_run=True)
    assert [(row.branch, row.committed_on, row.merged_pr) for row in report.candidates] == [
        ("feature/done", "2026-11-01", 3)
    ]
    assert [row.branch for row in report.stale_unmerged] == ["idea/old"]
    assert "wip/hold" in [row.branch for row in report.skipped_protected]
    assert api.deleted == []
    text = cleanup.render_summary(report)
    assert "## Would delete" in text
    assert "## Deleted" not in text
    assert "## Stale but unmerged" in text
    assert "## Skipped as protected" in text
    assert "feature/done" in text
    assert "#3" in text
    assert "2026-11-01" in text
    assert "idea/old" in text
    assert "Report only" in text


def test_delete_mode_removes_only_the_merged_candidate(cleanup):
    sha = "donesha"
    api = FakeGitHub(
        branches=[
            _branch(cleanup, "feature/done", sha, NOW - timedelta(days=2)),
            _branch(cleanup, "idea/new", "newsha", NOW - timedelta(days=1)),
        ],
        pulls=[_pull(cleanup, 3, "feature/done", sha, state="closed", merged=True)],
        reachable={sha: True, "newsha": False},
    )
    report = _run(cleanup, api, dry_run=False)
    assert [row.branch for row in report.candidates] == ["feature/done"]
    assert api.deleted == ["feature/done"]
    text = cleanup.render_summary(report)
    assert "## Deleted" in text
    assert "## Would delete" not in text


def test_default_branch_is_skipped_when_it_is_not_main(cleanup):
    api = FakeGitHub(
        default="trunk",
        branches=[
            _branch(cleanup, "trunk", "tsha", NOW),
            _branch(cleanup, "main", "msha", NOW),
        ],
        reachable={"tsha": True, "msha": True},
    )
    report = _run(cleanup, api, dry_run=False)
    assert report.candidates == []
    assert api.deleted == []
    reasons = {row.branch: row.reason for row in report.skipped_protected}
    assert "default" in reasons["trunk"]
    assert "main" in reasons["main"]


@pytest.mark.parametrize(
    ("name", "pattern"),
    [
        ("wip/nested/task", "wip/*"),
        ("release/1.0.1", "release/*"),
        ("gh-pages", "gh-pages"),
    ],
)
def test_protected_pattern_skips_branch(cleanup, name, pattern):
    sha = "patsha"
    api = FakeGitHub(
        branches=[_branch(cleanup, name, sha, NOW - timedelta(days=2))],
        pulls=[_pull(cleanup, 11, name, sha, state="closed", merged=True)],
        reachable={sha: True},
    )
    report = _run(cleanup, api, dry_run=False)
    assert report.candidates == []
    assert api.deleted == []
    skipped = next(row for row in report.skipped_protected if row.branch == name)
    assert pattern in skipped.reason


def test_lookalike_names_are_not_protected_patterns(cleanup):
    sha = "looksha"
    api = FakeGitHub(
        branches=[
            _branch(cleanup, "wip-experiment", sha, NOW - timedelta(days=1)),
            _branch(cleanup, "gh-pages-old", "oldpages", NOW - timedelta(days=1)),
        ],
        reachable={sha: True, "oldpages": True},
    )
    report = _run(cleanup, api, dry_run=False)
    assert [row.branch for row in report.candidates] == ["gh-pages-old", "wip-experiment"]
    assert api.deleted == ["gh-pages-old", "wip-experiment"]


def test_github_protected_branch_is_skipped(cleanup):
    sha = "locksha"
    api = FakeGitHub(
        branches=[
            _branch(cleanup, "locked-archive", sha, NOW - timedelta(days=80), protected=True)
        ],
        pulls=[_pull(cleanup, 12, "locked-archive", sha, state="closed", merged=True)],
        reachable={sha: True},
    )
    report = _run(cleanup, api, dry_run=False)
    assert report.candidates == []
    assert report.stale_unmerged == []
    assert api.deleted == []
    assert report.skipped_protected[0].reason == "protected branch"


def test_stale_unmerged_branch_is_reported_and_not_deleted(cleanup):
    api = FakeGitHub(
        branches=[_branch(cleanup, "idea/old", "oldsha", NOW - timedelta(days=30))],
        reachable={"oldsha": False},
    )
    report = _run(cleanup, api, dry_run=False)
    assert [(row.branch, row.committed_on) for row in report.stale_unmerged] == [
        ("idea/old", "2026-11-04")
    ]
    assert report.candidates == []
    assert api.deleted == []


def test_recent_unmerged_branch_is_left_out_of_the_report(cleanup):
    api = FakeGitHub(
        branches=[
            _branch(
                cleanup,
                "idea/new",
                "newsha",
                NOW - timedelta(days=30) + timedelta(seconds=1),
            )
        ],
        reachable={"newsha": False},
    )
    report = _run(cleanup, api, dry_run=False)
    assert report.candidates == []
    assert report.stale_unmerged == []
    assert api.deleted == []


def test_open_pull_request_on_a_stale_branch_is_reported_not_deleted(cleanup):
    sha = "stalesha"
    api = FakeGitHub(
        branches=[_branch(cleanup, "idea/open-old", sha, NOW - timedelta(days=45))],
        pulls=[_pull(cleanup, 8, "idea/open-old", sha, state="open")],
        reachable={sha: False},
    )
    report = _run(cleanup, api, dry_run=False)
    assert [row.branch for row in report.stale_unmerged] == ["idea/open-old"]
    assert report.candidates == []
    assert api.deleted == []


def test_reachable_branch_without_a_pull_request_is_a_candidate(cleanup):
    sha = "ffsha"
    api = FakeGitHub(
        branches=[_branch(cleanup, "feature/ff", sha, "2026-12-01T15:04:05Z")],
        reachable={sha: True},
    )
    report = _run(cleanup, api, dry_run=False)
    assert [(row.branch, row.committed_on, row.merged_pr) for row in report.candidates] == [
        ("feature/ff", "2026-12-01", None)
    ]
    assert api.deleted == ["feature/ff"]


def test_branch_that_moved_after_merge_is_not_deleted(cleanup):
    api = FakeGitHub(
        branches=[_branch(cleanup, "feature/moved", "newsha", NOW - timedelta(days=1))],
        pulls=[
            _pull(cleanup, 5, "feature/moved", "oldsha", state="closed", merged=True)
        ],
        reachable={"newsha": False},
    )
    report = _run(cleanup, api, dry_run=False)
    assert report.candidates == []
    assert api.deleted == []


def test_closed_unmerged_pull_request_is_not_a_candidate(cleanup):
    sha = "nonesha"
    api = FakeGitHub(
        branches=[_branch(cleanup, "feature/closed", sha, NOW - timedelta(days=2))],
        pulls=[_pull(cleanup, 6, "feature/closed", sha, state="closed", merged=False)],
        reachable={sha: False},
    )
    report = _run(cleanup, api, dry_run=False)
    assert report.candidates == []
    assert api.deleted == []


def test_fork_pull_request_does_not_merge_or_protect_our_branch(cleanup):
    sha = "oursha"
    api = FakeGitHub(
        branches=[_branch(cleanup, "feature/same-name", sha, NOW - timedelta(days=2))],
        pulls=[
            _pull(
                cleanup,
                70,
                "feature/same-name",
                sha,
                state="closed",
                merged=True,
                same_repo=False,
            )
        ],
        reachable={sha: False},
    )
    report = _run(cleanup, api, dry_run=False)
    assert report.candidates == []
    assert api.deleted == []


def test_candidates_are_sorted_by_branch_name(cleanup):
    api = FakeGitHub(
        branches=[
            _branch(cleanup, "feature/b", "bsha", NOW - timedelta(days=2)),
            _branch(cleanup, "feature/a", "asha", NOW - timedelta(days=2)),
        ],
        reachable={"asha": True, "bsha": True},
    )
    report = _run(cleanup, api, dry_run=True)
    assert [row.branch for row in report.candidates] == ["feature/a", "feature/b"]
    assert api.deleted == []


def test_protected_patterns_are_one_tuple(cleanup):
    assert cleanup.PROTECTED_PATTERNS == ("wip/*", "release/*", "gh-pages")


@pytest.mark.parametrize(
    ("status", "reachable"),
    [("behind", True), ("identical", True), ("ahead", False), ("diverged", False)],
)
def test_compare_status_means_reachable_from_default(cleanup, status, reachable):
    assert cleanup.reachable_from_status(status) is reachable


def test_deletion_is_off_unless_dispatch_or_repo_variable_says_so(cleanup):
    schedule = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_NAME": "schedule",
        "BRANCH_CLEANUP_INPUT_DELETE": "",
        "BRANCH_CLEANUP_DELETE": "",
    }
    dispatch = {
        **schedule,
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "BRANCH_CLEANUP_INPUT_DELETE": "false",
    }
    assert cleanup.deletion_requested(cli_delete=False, cli_dry_run=False, env=schedule) is False
    assert cleanup.deletion_requested(cli_delete=False, cli_dry_run=False, env=dispatch) is False
    assert (
        cleanup.deletion_requested(
            cli_delete=False,
            cli_dry_run=False,
            env={**dispatch, "BRANCH_CLEANUP_INPUT_DELETE": "true"},
        )
        is True
    )
    assert (
        cleanup.deletion_requested(
            cli_delete=False,
            cli_dry_run=False,
            env={**schedule, "BRANCH_CLEANUP_DELETE": "true"},
        )
        is True
    )
    assert (
        cleanup.deletion_requested(
            cli_delete=False,
            cli_dry_run=False,
            env={"BRANCH_CLEANUP_DELETE": "true"},
        )
        is False
    )
    assert (
        cleanup.deletion_requested(
            cli_delete=True,
            cli_dry_run=True,
            env={**dispatch, "BRANCH_CLEANUP_INPUT_DELETE": "true"},
        )
        is False
    )


def test_schedule_main_does_not_delete(cleanup, tmp_path, capsys):
    sha = "donesha"
    api = FakeGitHub(
        branches=[_branch(cleanup, "feature/done", sha, NOW - timedelta(days=2))],
        pulls=[_pull(cleanup, 3, "feature/done", sha, state="closed", merged=True)],
        reachable={sha: True},
    )
    summary = tmp_path / "summary.md"
    code = cleanup.main(
        [],
        env={
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "schedule",
            "GITHUB_REPOSITORY": REPO,
            "BRANCH_CLEANUP_INPUT_DELETE": "",
            "BRANCH_CLEANUP_DELETE": "",
            "GITHUB_TOKEN": "super-secret-token",
            "GITHUB_STEP_SUMMARY": str(summary),
        },
        api=api,
        now=NOW,
    )
    captured = capsys.readouterr()
    assert code == 0
    assert api.deleted == []
    assert "feature/done" in summary.read_text()
    assert "Would delete" in summary.read_text()
    assert "super-secret-token" not in summary.read_text()
    assert "super-secret-token" not in captured.out
    assert "super-secret-token" not in captured.err


def test_main_deletes_only_when_the_variable_or_input_is_true(cleanup):
    sha = "donesha"

    def api():
        return FakeGitHub(
            branches=[_branch(cleanup, "feature/done", sha, NOW - timedelta(days=2))],
            pulls=[_pull(cleanup, 3, "feature/done", sha, state="closed", merged=True)],
            reachable={sha: True},
        )

    base = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_REPOSITORY": REPO,
        "GITHUB_TOKEN": "super-secret-token",
        "BRANCH_CLEANUP_INPUT_DELETE": "",
        "BRANCH_CLEANUP_DELETE": "",
    }
    scheduled = api()
    cleanup.main(
        [],
        env={**base, "GITHUB_EVENT_NAME": "schedule", "BRANCH_CLEANUP_DELETE": "true"},
        api=scheduled,
        now=NOW,
    )
    assert scheduled.deleted == ["feature/done"]

    manual = api()
    cleanup.main(
        [],
        env={
            **base,
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "BRANCH_CLEANUP_INPUT_DELETE": "true",
        },
        api=manual,
        now=NOW,
    )
    assert manual.deleted == ["feature/done"]

    default_manual = api()
    cleanup.main(
        [],
        env={
            **base,
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "BRANCH_CLEANUP_INPUT_DELETE": "false",
        },
        api=default_manual,
        now=NOW,
    )
    assert default_manual.deleted == []


def test_main_without_a_token_exits_before_any_request(cleanup, capsys):
    api = FakeGitHub(branches=[])
    code = cleanup.main(["--repo", REPO], env={}, api=None)
    captured = capsys.readouterr()
    assert code == 2
    assert api.deleted == []
    assert "token" in captured.err.lower()
    assert "GITHUB_TOKEN" not in captured.err
    assert "super-secret" not in captured.err


def test_paginate_follows_a_full_page(cleanup):
    calls = []

    def request(method, path):
        calls.append((method, path))
        if path.endswith("page=1"):
            return 200, [{"n": index} for index in range(100)]
        if path.endswith("page=2"):
            return 200, [{"n": 100}]
        raise AssertionError(path)

    client = cleanup.GitHubRest(REPO, token="super-secret-token")
    client._request = request
    rows = client._paginate("/repos/rubyrayjuntos/hermes-memory/branches")
    assert len(rows) == 101
    assert calls == [
        ("GET", "/repos/rubyrayjuntos/hermes-memory/branches?per_page=100&page=1"),
        ("GET", "/repos/rubyrayjuntos/hermes-memory/branches?per_page=100&page=2"),
    ]


def test_github_payload_selects_a_squash_merge_without_deleting(cleanup):
    sha = "abc111"
    main_sha = "mainsha"
    routes = {
        ("GET", "/repos/rubyrayjuntos/hermes-memory"): (
            200,
            {"default_branch": "main"},
        ),
        ("GET", "/repos/rubyrayjuntos/hermes-memory/branches?per_page=100&page=1"): (
            200,
            [
                {"name": "main", "protected": True, "commit": {"sha": main_sha}},
                {
                    "name": "feature/squash",
                    "protected": False,
                    "commit": {"sha": sha},
                },
            ],
        ),
        ("GET", f"/repos/rubyrayjuntos/hermes-memory/commits/{main_sha}"): (
            200,
            {"sha": main_sha, "commit": {"committer": {"date": "2026-12-04T00:00:00Z"}}},
        ),
        ("GET", f"/repos/rubyrayjuntos/hermes-memory/commits/{sha}"): (
            200,
            {"sha": sha, "commit": {"committer": {"date": "2026-11-20T00:00:00Z"}}},
        ),
        ("GET", "/repos/rubyrayjuntos/hermes-memory/pulls?state=all&per_page=100&page=1"): (
            200,
            [
                {
                    "number": 41,
                    "state": "closed",
                    "merged_at": "2026-11-21T00:00:00Z",
                    "head": {
                        "ref": "feature/squash",
                        "sha": sha,
                        "repo": {"full_name": REPO},
                    },
                }
            ],
        ),
        ("GET", f"/repos/rubyrayjuntos/hermes-memory/compare/main...{sha}"): (
            200,
            {"status": "diverged", "ahead_by": 2, "behind_by": 1},
        ),
    }
    calls = []

    def request(method, path):
        calls.append((method, path))
        assert "super-secret-token" not in path
        if (method, path) not in routes:
            raise AssertionError(f"unexpected {method} {path}")
        return routes[(method, path)]

    client = cleanup.GitHubRest(REPO, token="super-secret-token")
    client._request = request
    report = cleanup.run(client, dry_run=True, now=NOW)
    assert [(row.branch, row.committed_on, row.merged_pr) for row in report.candidates] == [
        ("feature/squash", "2026-11-20", 41)
    ]
    assert [row.branch for row in report.skipped_protected] == ["main"]
    assert all(method != "DELETE" for method, _path in calls)


def test_rest_delete_refuses_tags_main_and_patterns(cleanup):
    calls = []
    client = cleanup.GitHubRest(REPO, token="super-secret-token")

    def request(method, path):
        calls.append((method, path))
        raise AssertionError(f"should not request {method} {path}")

    client._request = request
    for name in ("main", "refs/tags/v1.0.1", "refs/heads/main", "wip/x", "release/1", "gh-pages"):
        with pytest.raises(cleanup.RefusedDelete):
            client.delete_branch(name, default_branch="main")
    with pytest.raises(cleanup.RefusedDelete):
        client.delete_branch("trunk", default_branch="trunk")
    assert calls == []


def test_rest_delete_targets_heads_only(cleanup):
    calls = []
    client = cleanup.GitHubRest(REPO, token="super-secret-token")

    def request(method, path):
        calls.append((method, path))
        return 204, None

    client._request = request
    client.delete_branch("feature/done", default_branch="main")
    assert calls == [
        ("DELETE", "/repos/rubyrayjuntos/hermes-memory/git/refs/heads/feature/done")
    ]
    assert all("refs/tags" not in path for _method, path in calls)


def test_request_puts_the_token_in_the_header_and_hides_it_from_errors(cleanup, monkeypatch):
    seen = {}

    class Response:
        status = 200

        def read(self):
            return b'{"default_branch":"main"}'

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fake_urlopen(req, timeout=30):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        return Response()

    monkeypatch.setattr(cleanup.urllib.request, "urlopen", fake_urlopen)
    client = cleanup.GitHubRest(REPO, token="super-secret-token")
    status, body = client._request("GET", "/repos/rubyrayjuntos/hermes-memory")
    assert status == 200
    assert body["default_branch"] == "main"
    assert seen["url"] == "https://api.github.com/repos/rubyrayjuntos/hermes-memory"
    assert seen["auth"] == "Bearer super-secret-token"
    assert "super-secret-token" not in seen["url"]

    def fail(req, timeout=30):
        raise urllib.error.HTTPError(
            req.full_url,
            401,
            "unauthorized super-secret-token",
            hdrs=None,
            fp=io.BytesIO(b'{"message":"bad credentials super-secret-token"}'),
        )

    monkeypatch.setattr(cleanup.urllib.request, "urlopen", fail)
    with pytest.raises(cleanup.GitHubError) as caught:
        client._request("GET", "/repos/rubyrayjuntos/hermes-memory")
    assert "super-secret-token" not in str(caught.value)


def test_workflow_is_weekly_dry_run_with_least_privilege():
    text = WORKFLOW.read_text()
    assert 'cron: "0 9 * * 1"' in text
    assert "workflow_dispatch:" in text
    assert "delete:" in text
    assert "type: boolean" in text
    assert "default: false" in text
    assert "contents: write" in text
    assert "pull-requests: read" in text
    assert "BRANCH_CLEANUP_INPUT_DELETE: ${{ inputs.delete }}" in text
    assert "BRANCH_CLEANUP_DELETE: ${{ vars.BRANCH_CLEANUP_DELETE }}" in text
    assert "GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}" in text
    assert "python scripts/branch_cleanup.py" in text
    assert "--delete" not in text
    for forbidden in ("issues:", "id-token:", "packages:", "actions:"):
        assert forbidden not in text


def test_contributing_notes_auto_clean_and_wip_exemption():
    text = CONTRIBUTING.read_text()
    assert "wip/*" in text
    assert "branch-cleanup" in text
    assert "Automatically delete head branches" in text
    assert "BRANCH_CLEANUP_DELETE" in text
