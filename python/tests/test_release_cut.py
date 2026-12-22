"""Offline tests for CI release-cut verification, tagging, and workflow contracts."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release_cut  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
TRUSTED_REPO = release_cut.TRUSTED_REPOSITORY
VALID_COMMIT = "a" * 40
VALID_PIN = "becf727f533430bac348ad1a1e7cc7404b980c34"


class FakeGitHubClient:
    """In-memory fake matching GitHubClient's interface for offline testing."""

    def __init__(self) -> None:
        self.get_responses: dict[str, Any] = {}
        self.paginated_responses: dict[str, list[dict[str, Any]]] = {}
        self.post_handlers: dict[str, list[Any]] = {}
        self.calls: list[tuple[str, str, Any]] = []

    def get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> Any:
        self.calls.append(("GET", path, params))
        if path not in self.get_responses:
            if allow_404:
                return None
            raise release_cut.GitHubAPIError(404, f"Not Found: {path}")
        value = self.get_responses[path]
        if isinstance(value, list) and value and callable(value[0]):
            return value.pop(0)()
        if isinstance(value, Exception):
            raise value
        return value

    def get_paginated(
        self,
        path: str,
        *,
        item_key: str | None = None,
        params: dict[str, Any] | None = None,
        max_pages: int = 20,
    ) -> list[dict[str, Any]]:
        self.calls.append(("GET_ALL", path, params))
        value = self.paginated_responses.get(path, [])
        if callable(value):
            return value(params)
        return list(value)

    def post_json(
        self,
        path: str,
        payload: dict[str, Any],
    ) -> tuple[int, Any]:
        self.calls.append(("POST", path, payload))
        handlers = self.post_handlers.get(path)
        if not handlers:
            raise AssertionError(f"Unexpected POST {path} with {payload!r}")
        outcome = handlers.pop(0)
        if callable(outcome):
            return outcome(payload)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _git(repo: Path, *args: str) -> str:
    env = {
        "PATH": subprocess.os.environ.get("PATH", ""),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    return proc.stdout.strip()


def _write_tree_files(
    repo: Path,
    *,
    pin_sha: str = VALID_PIN,
    pyproject_sha: str | None = None,
    include_dispatch: bool = True,
) -> None:
    pyproject_sha = pyproject_sha or pin_sha
    (repo / "python").mkdir(parents=True, exist_ok=True)
    (repo / "python" / "dependency-lock.json").write_text(
        json.dumps(
            {
                "repository": "repparw/TP-Link-Archer-C6U",
                "ref": "refs/heads/pinned",
                "commit": pin_sha,
            }
        ),
        encoding="utf-8",
    )
    (repo / "python" / "pyproject.toml").write_text(
        "[project]\n"
        'dependencies = [\n'
        f'  "tplinkrouterc6u @ git+https://github.com/repparw/TP-Link-Archer-C6U.git@{pyproject_sha}",\n'
        "]\n",
        encoding="utf-8",
    )
    wf_dir = repo / ".github" / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    dispatch_line = "  workflow_dispatch: {}\n" if include_dispatch else ""
    (wf_dir / "python-release.yml").write_text(
        "name: Release Python provider\n"
        "on:\n"
        "  push:\n"
        "    tags: ['v[0-9]*']\n"
        f"{dispatch_line}",
        encoding="utf-8",
    )


def _make_git_repo(tmp_path: Path) -> tuple[Path, str, str, str]:
    """Create a local repo with main commit1 -> merge(side) -> main commit2."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _write_tree_files(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "main base")
    commit1 = _git(repo, "rev-parse", "HEAD")

    _git(repo, "checkout", "-b", "feature")
    (repo / "feature.txt").write_text("side\n", encoding="utf-8")
    _git(repo, "add", "feature.txt")
    _git(repo, "commit", "-m", "side branch commit")
    side_commit = _git(repo, "rev-parse", "HEAD")

    _git(repo, "checkout", "main")
    _git(repo, "merge", "--no-ff", "feature", "-m", "merge feature")
    head_commit = _git(repo, "rev-parse", "HEAD")
    return repo, commit1, side_commit, head_commit


def _make_run(
    run_id: int,
    workflow_file: str,
    sha: str,
    *,
    branch: str = "main",
    event: str = "push",
    status: str = "completed",
    conclusion: str = "success",
    created_at: str = "2026-12-22T12:00:00Z",
    repo: str = TRUSTED_REPO,
) -> dict[str, Any]:
    return {
        "id": run_id,
        "head_sha": sha,
        "head_branch": branch,
        "event": event,
        "status": status,
        "conclusion": conclusion,
        "created_at": created_at,
        "path": f".github/workflows/{workflow_file}",
        "head_repository": {"full_name": repo},
        "html_url": f"https://github.com/{repo}/actions/runs/{run_id}",
    }


def _populate_passing_ci(client: FakeGitHubClient, sha: str) -> None:
    runs = {
        "python-ci.yml": (101, ["adapter", "schema-smoke", "upstream-discovery"]),
        "python-terraform-acceptance.yml": (102, ["lifecycle (terraform)", "lifecycle (tofu)"]),
        "python-package.yml": (
            103,
            [
                "bundle (ubuntu-latest, linux_amd64)",
                "bundle (ubuntu-24.04-arm, linux_arm64)",
                "bundle (macos-latest, darwin_arm64)",
                "bundle (windows-latest, windows_amd64)",
            ],
        ),
    }
    for wf, (run_id, job_names) in runs.items():
        client.paginated_responses[
            f"repos/{TRUSTED_REPO}/actions/workflows/{wf}/runs"
        ] = [_make_run(run_id, wf, sha)]
        client.paginated_responses[
            f"repos/{TRUSTED_REPO}/actions/runs/{run_id}/jobs"
        ] = [
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in job_names
        ]


@pytest.mark.parametrize("version", ["0.1.0", "0.3.0", "1.2.3-rc.1", "2.0.0-alpha.0"])
def test_validate_version_accepts_bare_semver(version: str) -> None:
    assert release_cut.validate_version(version) == version


@pytest.mark.parametrize(
    "version",
    [
        "v0.3.0",
        "pyprovider-v0.3.0",
        "0.3",
        "01.2.3",
        "1.2.3+build.1",
        "1.2.3-",
        "1.2.3-.1",
        "1.2.3-rc..1",
        "1.2.3-01",
        "../0.3.0",
        "0.3.0 ",
    ],
)
def test_validate_version_rejects_malformed(version: str) -> None:
    with pytest.raises(release_cut.ReleaseCutError):
        release_cut.validate_version(version)


@pytest.mark.parametrize("sha", ["abc123", "A" * 40, "main", "HEAD", "z" * 40, ""])
def test_validate_commit_sha_rejects_non_40_hex(sha: str) -> None:
    with pytest.raises(release_cut.ReleaseCutError):
        release_cut.validate_commit_sha(sha)


def test_validate_alpha_confirmation_requires_true_and_numeric_run_id() -> None:
    assert release_cut.validate_alpha_confirmation("true", "103") == 103
    assert release_cut.validate_alpha_confirmation(True, "103") == 103
    for bad in ("false", "True", "1", "", False):
        with pytest.raises(release_cut.ReleaseCutError, match="Alpha"):
            release_cut.validate_alpha_confirmation(bad, "103")
    for bad_id in ("", "0", "-5", "abc", "103/extra"):
        with pytest.raises(release_cut.ReleaseCutError, match="alpha_pre_tag_package_run_id"):
            release_cut.validate_alpha_confirmation("true", bad_id)


def test_validate_cut_context_rejects_untrusted_repo_event_or_ref() -> None:
    release_cut.validate_cut_context(TRUSTED_REPO, "workflow_dispatch", "refs/heads/main")
    with pytest.raises(release_cut.ReleaseCutError, match="untrusted repository"):
        release_cut.validate_cut_context("other/fork", "workflow_dispatch", "refs/heads/main")
    with pytest.raises(release_cut.ReleaseCutError, match="workflow_dispatch"):
        release_cut.validate_cut_context(TRUSTED_REPO, "push", "refs/heads/main")
    with pytest.raises(release_cut.ReleaseCutError, match="untrusted ref"):
        release_cut.validate_cut_context(TRUSTED_REPO, "workflow_dispatch", "refs/heads/feat/x")
    with pytest.raises(release_cut.ReleaseCutError, match="untrusted ref"):
        release_cut.validate_cut_context(TRUSTED_REPO, "workflow_dispatch", "refs/tags/v0.3.0")


def test_validate_release_tag_context_rejects_branches_and_bad_tags() -> None:
    assert (
        release_cut.validate_release_tag_context(
            TRUSTED_REPO, "tag", "refs/tags/v0.3.0", "v0.3.0"
        )
        == "0.3.0"
    )
    with pytest.raises(release_cut.ReleaseCutError, match="only tags"):
        release_cut.validate_release_tag_context(
            TRUSTED_REPO, "branch", "refs/heads/main", "main"
        )
    with pytest.raises(release_cut.ReleaseCutError):
        release_cut.validate_release_tag_context(
            TRUSTED_REPO, "tag", "refs/tags/vbad", "vbad"
        )
    with pytest.raises(release_cut.ReleaseCutError, match="untrusted repository"):
        release_cut.validate_release_tag_context(
            "attacker/fork", "tag", "refs/tags/v0.3.0", "v0.3.0"
        )


def test_verify_release_cut_passes_for_verified_main_commit(tmp_path: Path) -> None:
    repo, commit1, _side, head = _make_git_repo(tmp_path)
    client = FakeGitHubClient()
    client.get_responses[f"repos/{TRUSTED_REPO}/branches/main"] = {"commit": {"sha": head}}
    client.get_responses[f"repos/{TRUSTED_REPO}/compare/{commit1}...{head}"] = {
        "status": "ahead",
        "ahead_by": 1,
        "behind_by": 0,
    }
    _populate_passing_ci(client, commit1)

    result = release_cut.verify_release_cut(
        client,
        repository=TRUSTED_REPO,
        event_name="workflow_dispatch",
        ref="refs/heads/main",
        version="0.3.0",
        commit_sha=commit1,
        alpha_confirmed="true",
        alpha_package_run_id="103",
        repo_root=repo,
        remote_dependency_check=False,
    )
    assert result["tag"] == "v0.3.0"
    assert result["commit_sha"] == commit1
    assert result["alpha_package_run_id"] == 103
    assert result["dependency_lock"]["commit"] == VALID_PIN


def test_verify_main_commit_rejects_side_branch_and_diverged_commits(tmp_path: Path) -> None:
    repo, _commit1, side_commit, head = _make_git_repo(tmp_path)
    client = FakeGitHubClient()
    client.get_responses[f"repos/{TRUSTED_REPO}/branches/main"] = {"commit": {"sha": head}}
    client.get_responses[f"repos/{TRUSTED_REPO}/compare/{side_commit}...{head}"] = {
        "status": "ahead",
        "ahead_by": 1,
        "behind_by": 0,
    }
    with pytest.raises(release_cut.ReleaseCutError, match="first-parent"):
        release_cut.verify_main_commit(client, TRUSTED_REPO, side_commit, repo)

    client.get_responses[f"repos/{TRUSTED_REPO}/compare/{VALID_COMMIT}...{head}"] = {
        "status": "diverged",
        "ahead_by": 1,
        "behind_by": 2,
    }
    with pytest.raises(release_cut.ReleaseCutError, match="not an ancestor"):
        release_cut.verify_main_commit(client, TRUSTED_REPO, VALID_COMMIT, repo)


def test_verify_exact_main_ci_enforces_latest_success_and_alpha_run() -> None:
    client = FakeGitHubClient()
    _populate_passing_ci(client, VALID_COMMIT)

    # 1. Newer failed run on python-ci.yml must block even if older run succeeded.
    client.paginated_responses[
        f"repos/{TRUSTED_REPO}/actions/workflows/python-ci.yml/runs"
    ].append(
        _make_run(
            201,
            "python-ci.yml",
            VALID_COMMIT,
            conclusion="failure",
            created_at="2026-12-22T13:00:00Z",
        )
    )
    with pytest.raises(release_cut.ReleaseCutError, match="did not succeed"):
        release_cut.verify_exact_main_ci(client, TRUSTED_REPO, VALID_COMMIT, 103)

    # 2. PR event runs must be ignored and never satisfy main CI.
    client = FakeGitHubClient()
    _populate_passing_ci(client, VALID_COMMIT)
    client.paginated_responses[
        f"repos/{TRUSTED_REPO}/actions/workflows/python-terraform-acceptance.yml/runs"
    ] = [_make_run(102, "python-terraform-acceptance.yml", VALID_COMMIT, event="pull_request")]
    with pytest.raises(release_cut.ReleaseCutError, match="No trusted main CI run"):
        release_cut.verify_exact_main_ci(client, TRUSTED_REPO, VALID_COMMIT, 103)

    # 3. Missing platform job in python-package.yml must fail.
    client = FakeGitHubClient()
    _populate_passing_ci(client, VALID_COMMIT)
    client.paginated_responses[f"repos/{TRUSTED_REPO}/actions/runs/103/jobs"] = [
        {"name": "bundle (ubuntu-latest, linux_amd64)", "status": "completed", "conclusion": "success"},
    ]
    with pytest.raises(release_cut.ReleaseCutError, match="missing succeeded platform"):
        release_cut.verify_exact_main_ci(client, TRUSTED_REPO, VALID_COMMIT, 103)

    # 4. Skipped job in python-ci.yml must fail.
    client = FakeGitHubClient()
    _populate_passing_ci(client, VALID_COMMIT)
    client.paginated_responses[f"repos/{TRUSTED_REPO}/actions/runs/101/jobs"] = [
        {"name": "adapter", "status": "completed", "conclusion": "skipped"},
    ]
    with pytest.raises(release_cut.ReleaseCutError, match="did not succeed"):
        release_cut.verify_exact_main_ci(client, TRUSTED_REPO, VALID_COMMIT, 103)

    # 5. Mismatched Alpha package run ID must fail.
    client = FakeGitHubClient()
    _populate_passing_ci(client, VALID_COMMIT)
    with pytest.raises(release_cut.ReleaseCutError, match="alpha_pre_tag_package_run_id"):
        release_cut.verify_exact_main_ci(client, TRUSTED_REPO, VALID_COMMIT, 999999)


def test_verify_commit_tree_checks_target_commit_not_head(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    # Commit 1 has drifted dependency pin; Commit 2 (HEAD) fixes it.
    _write_tree_files(repo, pin_sha=VALID_PIN, pyproject_sha="0" * 40, include_dispatch=True)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "bad pin")
    bad_pin_commit = _git(repo, "rev-parse", "HEAD")

    # Commit 2 has good pin, missing workflow_dispatch.
    _write_tree_files(repo, pin_sha=VALID_PIN, include_dispatch=False)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "no dispatch")
    no_dispatch_commit = _git(repo, "rev-parse", "HEAD")

    # Commit 3 (HEAD) has both valid.
    _write_tree_files(repo, pin_sha=VALID_PIN, include_dispatch=True)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "valid head")
    valid_head = _git(repo, "rev-parse", "HEAD")

    with pytest.raises(release_cut.ReleaseCutError, match="Dependency pin check failed"):
        release_cut.verify_commit_tree(repo, bad_pin_commit, remote_dependency_check=False)

    with pytest.raises(release_cut.ReleaseCutError, match="workflow_dispatch"):
        release_cut.verify_commit_tree(repo, no_dispatch_commit, remote_dependency_check=False)

    lock = release_cut.verify_commit_tree(repo, valid_head, remote_dependency_check=False)
    assert lock["commit"] == VALID_PIN


def test_verify_tag_and_release_absent_rejects_existing_tag_or_draft_release() -> None:
    client = FakeGitHubClient()
    client.get_responses[f"repos/{TRUSTED_REPO}/git/ref/tags/v0.3.0"] = {"ref": "refs/tags/v0.3.0"}
    with pytest.raises(release_cut.ReleaseCutError, match="already exists"):
        release_cut.verify_tag_and_release_absent(client, TRUSTED_REPO, "v0.3.0")

    client = FakeGitHubClient()
    client.paginated_responses[f"repos/{TRUSTED_REPO}/releases"] = [
        {"tag_name": "v0.3.0", "draft": True}
    ]
    with pytest.raises(release_cut.ReleaseCutError, match="draft GitHub Release"):
        release_cut.verify_tag_and_release_absent(client, TRUSTED_REPO, "v0.3.0")


def test_create_annotated_tag_creates_non_overwriting_tag_and_verifies_readback() -> None:
    tag_obj_sha = "b" * 40
    client = FakeGitHubClient()
    client.post_handlers[f"repos/{TRUSTED_REPO}/git/tags"] = [
        (201, {"sha": tag_obj_sha, "tag": "v0.3.0"})
    ]

    def handle_create_ref(payload: dict[str, Any]) -> tuple[int, Any]:
        assert payload == {"ref": "refs/tags/v0.3.0", "sha": tag_obj_sha}
        client.get_responses[f"repos/{TRUSTED_REPO}/git/ref/tags/v0.3.0"] = {
            "ref": "refs/tags/v0.3.0",
            "object": {"type": "tag", "sha": tag_obj_sha},
        }
        client.get_responses[f"repos/{TRUSTED_REPO}/git/tags/{tag_obj_sha}"] = {
            "sha": tag_obj_sha,
            "object": {"type": "commit", "sha": VALID_COMMIT},
        }
        return 201, {"ref": "refs/tags/v0.3.0"}

    client.post_handlers[f"repos/{TRUSTED_REPO}/git/refs"] = [handle_create_ref]

    created = release_cut.create_annotated_tag(
        client,
        TRUSTED_REPO,
        tag="v0.3.0",
        commit_sha=VALID_COMMIT,
        alpha_package_run_id=103,
        now_iso="2026-12-22T14:00:00Z",
    )
    assert created == {
        "tag": "v0.3.0",
        "ref": "refs/tags/v0.3.0",
        "tag_object_sha": tag_obj_sha,
        "commit_sha": VALID_COMMIT,
    }
    post_tag_payload = next(
        p for m, path, p in client.calls if m == "POST" and path.endswith("/git/tags")
    )
    assert post_tag_payload["type"] == "commit"
    assert post_tag_payload["object"] == VALID_COMMIT
    assert "run 103" in post_tag_payload["message"]


def test_create_annotated_tag_refuses_overwrite_on_race_422() -> None:
    tag_obj_sha = "b" * 40
    client = FakeGitHubClient()
    client.post_handlers[f"repos/{TRUSTED_REPO}/git/tags"] = [
        (201, {"sha": tag_obj_sha})
    ]
    client.post_handlers[f"repos/{TRUSTED_REPO}/git/refs"] = [
        release_cut.GitHubAPIError(422, "Reference already exists")
    ]
    with pytest.raises(release_cut.ReleaseCutError, match="without overwriting"):
        release_cut.create_annotated_tag(
            client,
            TRUSTED_REPO,
            tag="v0.3.0",
            commit_sha=VALID_COMMIT,
            alpha_package_run_id=103,
        )


def test_dispatch_release_workflow_retries_transient_422_and_finds_run() -> None:
    client = FakeGitHubClient()
    poll_state = {"count": 0}

    def runs_handler(_params: Any) -> list[dict[str, Any]]:
        poll_state["count"] += 1
        if poll_state["count"] == 1:
            return [{"id": 500, "head_sha": VALID_COMMIT}]
        return [
            {
                "id": 501,
                "head_sha": VALID_COMMIT,
                "html_url": f"https://github.com/{TRUSTED_REPO}/actions/runs/501",
            },
            {"id": 500, "head_sha": VALID_COMMIT},
        ]

    client.paginated_responses[
        f"repos/{TRUSTED_REPO}/actions/workflows/python-release.yml/runs"
    ] = runs_handler
    client.post_handlers[
        f"repos/{TRUSTED_REPO}/actions/workflows/python-release.yml/dispatches"
    ] = [
        release_cut.GitHubAPIError(422, "No ref found for: refs/tags/v0.3.0"),
        (204, None),
    ]
    sleeps: list[float] = []
    dispatched = release_cut.dispatch_release_workflow(
        client,
        TRUSTED_REPO,
        tag="v0.3.0",
        commit_sha=VALID_COMMIT,
        sleep_fn=sleeps.append,
    )
    assert dispatched["ref"] == "refs/tags/v0.3.0"
    assert dispatched["run_id"] == 501
    assert dispatched["html_url"].endswith("/runs/501")
    assert sleeps == [2.0]


def test_dispatch_release_workflow_reports_recovery_command_on_403() -> None:
    client = FakeGitHubClient()
    client.post_handlers[
        f"repos/{TRUSTED_REPO}/actions/workflows/python-release.yml/dispatches"
    ] = [release_cut.GitHubAPIError(403, "Resource not accessible by integration")]
    sleeps: list[float] = []
    with pytest.raises(
        release_cut.ReleaseCutError,
        match=r"gh workflow run python-release\.yml --ref refs/tags/v0\.3\.0",
    ):
        release_cut.dispatch_release_workflow(
            client,
            TRUSTED_REPO,
            tag="v0.3.0",
            commit_sha=VALID_COMMIT,
            sleep_fn=sleeps.append,
        )
    # Non-retryable 403 must fail immediately without sleeping.
    assert sleeps == []


def test_repository_workflows_preserve_safety_contracts() -> None:
    wf_dir = REPO_ROOT / ".github" / "workflows"

    # 1. Release-cut workflow enforces main-only manual dispatch and zero custom secrets.
    cut_text = (wf_dir / "python-release-cut.yml").read_text(encoding="utf-8")
    assert release_cut.workflow_supports_dispatch(cut_text)
    assert "github.ref == 'refs/heads/main'" in cut_text
    assert "github.event_name == 'workflow_dispatch'" in cut_text
    assert "alpha_pre_tag_check_confirmed:" in cut_text
    assert "alpha_pre_tag_package_run_id:" in cut_text
    assert "GPG_PRIVATE_KEY" not in cut_text
    assert "PASSPHRASE" not in cut_text
    assert "persist-credentials: false" in cut_text

    # 2. Release workflow supports tag push + dispatch, guards both jobs to v* tags,
    #    and preserves 4-platform matrix and protected publish approval.
    release_text = (wf_dir / "python-release.yml").read_text(encoding="utf-8")
    assert release_cut.workflow_supports_dispatch(release_text)
    assert "tags: ['v[0-9]*']" in release_text
    assert release_text.count("github.ref_type == 'tag'") >= 2
    assert release_text.count("startsWith(github.ref, 'refs/tags/v')") >= 2
    assert "environment: publish" in release_text
    assert "--verify-tag" in release_text
    for platform in release_cut.PLATFORMS:
        assert f"platform: {platform}" in release_text

    # 3. All required main CI workflows trigger on push to main (no path filter on push).
    for wf in release_cut.REQUIRED_MAIN_WORKFLOWS:
        text = (wf_dir / wf).read_text(encoding="utf-8")
        assert "  push:\n    branches: [main]\n" in text, wf
        assert release_cut.workflow_supports_dispatch(text), wf
        assert "GPG_PRIVATE_KEY" not in text, wf
        assert "PASSPHRASE" not in text, wf
