"""Verified CI release-cut gate, annotated tag creator, and release dispatcher.

Uses only the Python standard library so it can run on stock CI runners
without installing third-party packages. Never overwrites existing tags or
releases and never touches live router hardware.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import check_dependency_pin  # noqa: E402
from package_release import PLATFORMS, VERSION as PACKAGE_VERSION  # noqa: E402

TRUSTED_REPOSITORY = "repparw/terraform-provider-tplink"
MAIN_BRANCH = "main"
MAIN_REF = "refs/heads/main"
RELEASE_WORKFLOW_FILE = "python-release.yml"
REQUIRED_MAIN_WORKFLOWS = (
    "python-ci.yml",
    "python-terraform-acceptance.yml",
    "python-package.yml",
)
PACKAGE_WORKFLOW_FILE = "python-package.yml"
TRUSTED_MAIN_EVENTS = frozenset({"push", "workflow_dispatch"})
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"

STRICT_SEMVER = re.compile(
    r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*)?$"
)
FULL_SHA = re.compile(r"[0-9a-f]{40}")
POSITIVE_INT = re.compile(r"[1-9][0-9]*")
NEXT_LINK = re.compile(r'<([^>]+)>;\s*rel="next"')


class ReleaseCutError(RuntimeError):
    """Raised when any release-cut safety or verification gate fails."""


class GitHubAPIError(ReleaseCutError):
    """HTTP error returned by the GitHub REST API."""

    def __init__(self, status: int, message: str, body: str = "") -> None:
        super().__init__(f"GitHub API HTTP {status}: {message}")
        self.status = status
        self.api_message = message
        self.body = body


class GitHubClient:
    """Minimal stdlib GitHub REST API client with pagination."""

    def __init__(
        self,
        token: str,
        api_url: str = "https://api.github.com",
        timeout: int = 30,
    ) -> None:
        if not token:
            raise ReleaseCutError("GH_TOKEN is required to query or mutate GitHub state")
        self._token = token
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout

    def request(
        self,
        method: str,
        path_or_url: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> tuple[int, Any, dict[str, str]]:
        if path_or_url.startswith(("http://", "https://")):
            url = path_or_url
        else:
            url = f"{self.api_url}/{path_or_url.lstrip('/')}"
        if params:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}{urlencode(params)}"

        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "terraform-provider-tplink-release-cut",
        }
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=self.timeout) as response:
                status = response.status
                raw = response.read().decode("utf-8")
                resp_headers = {k.lower(): v for k, v in response.headers.items()}
                parsed = json.loads(raw) if raw.strip() else None
                return status, parsed, resp_headers
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if allow_404 and exc.code == 404:
                return 404, None, {}
            message = body
            try:
                decoded = json.loads(body)
                if isinstance(decoded, dict) and decoded.get("message"):
                    message = str(decoded["message"])
            except json.JSONDecodeError:
                pass
            raise GitHubAPIError(exc.code, message, body) from None
        except URLError as exc:
            raise ReleaseCutError(f"GitHub API request failed: {exc.reason}") from None

    def get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> Any:
        status, data, _ = self.request("GET", path, params=params, allow_404=allow_404)
        if status == 404:
            return None
        return data

    def get_paginated(
        self,
        path: str,
        *,
        item_key: str | None = None,
        params: dict[str, Any] | None = None,
        max_pages: int = 20,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        next_url: str | None = path
        next_params = dict(params or {})
        pages = 0
        while next_url:
            pages += 1
            if pages > max_pages:
                raise ReleaseCutError(f"Exceeded pagination limit ({max_pages}) for {path}")
            _, data, headers = self.request("GET", next_url, params=next_params)
            next_params = {}
            if item_key is not None:
                items = data.get(item_key, []) if isinstance(data, dict) else []
            else:
                items = data if isinstance(data, list) else []
            results.extend(items)
            match = NEXT_LINK.search(headers.get("link", ""))
            next_url = match.group(1) if match else None
        return results

    def post_json(
        self,
        path: str,
        payload: dict[str, Any],
    ) -> tuple[int, Any]:
        status, data, _ = self.request("POST", path, payload=payload)
        return status, data


def validate_version(version: str) -> str:
    """Validate bare SemVer (no leading 'v', no build metadata) and return it."""
    if not isinstance(version, str) or not (
        STRICT_SEMVER.fullmatch(version) and PACKAGE_VERSION.fullmatch(version)
    ):
        raise ReleaseCutError(
            f"Expected bare SemVer such as 0.3.0 (no leading 'v'), got {version!r}"
        )
    return version


def validate_commit_sha(commit_sha: str) -> str:
    """Validate an exact 40-character lowercase hexadecimal Git commit SHA."""
    if not isinstance(commit_sha, str) or not FULL_SHA.fullmatch(commit_sha):
        raise ReleaseCutError(
            f"Expected full 40-character lowercase hex commit SHA, got {commit_sha!r}"
        )
    return commit_sha


def validate_alpha_confirmation(
    confirmed: bool | str,
    package_run_id: str,
) -> int:
    """Require explicit pre-tag Alpha read-only check confirmation and run ID."""
    if isinstance(confirmed, bool):
        ok = confirmed
    elif isinstance(confirmed, str):
        ok = confirmed == "true"
    else:
        ok = False
    if not ok:
        raise ReleaseCutError(
            "Explicit manual Alpha pre-tag read-only check confirmation "
            "(alpha_pre_tag_check_confirmed=true) is required before cutting a release"
        )
    if not isinstance(package_run_id, str) or not POSITIVE_INT.fullmatch(package_run_id):
        raise ReleaseCutError(
            "alpha_pre_tag_package_run_id must be the positive numeric GitHub Actions "
            f"run ID of the verified main {PACKAGE_WORKFLOW_FILE} run, got {package_run_id!r}"
        )
    return int(package_run_id)


def validate_cut_context(
    repository: str,
    event_name: str,
    ref: str,
    *,
    expected_repository: str = TRUSTED_REPOSITORY,
) -> None:
    """Reject release-cut execution outside manual dispatch on trusted main."""
    if repository != expected_repository:
        raise ReleaseCutError(
            f"Refusing release cut in untrusted repository {repository!r}; "
            f"expected {expected_repository!r}"
        )
    if event_name != "workflow_dispatch":
        raise ReleaseCutError(
            f"Refusing release cut on event {event_name!r}; only workflow_dispatch is allowed"
        )
    if ref != MAIN_REF:
        raise ReleaseCutError(
            f"Refusing release cut from untrusted ref {ref!r}; must run from {MAIN_REF}"
        )


def validate_release_tag_context(
    repository: str,
    ref_type: str,
    ref: str,
    ref_name: str,
    *,
    expected_repository: str = TRUSTED_REPOSITORY,
) -> str:
    """Validate tag execution context for python-release.yml; return bare version."""
    if repository != expected_repository:
        raise ReleaseCutError(
            f"Refusing release run in untrusted repository {repository!r}; "
            f"expected {expected_repository!r}"
        )
    if ref_type != "tag":
        raise ReleaseCutError(
            f"Refusing release run on ref_type={ref_type!r}; only tags are allowed"
        )
    expected_ref = f"refs/tags/{ref_name}"
    if ref != expected_ref or not ref_name.startswith("v"):
        raise ReleaseCutError(
            f"Expected v-prefixed tag ref, got ref={ref!r}, ref_name={ref_name!r}"
        )
    return validate_version(ref_name[1:])


def workflow_supports_dispatch(workflow_text: str) -> bool:
    """Check (stdlib-only) that a workflow file declares workflow_dispatch under on:."""
    in_on = False
    child_indent: int | None = None
    for raw_line in workflow_text.splitlines():
        stripped = raw_line.split("#", 1)[0].rstrip()
        if not stripped:
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        content = stripped.strip()
        if indent == 0:
            child_indent = None
            if content == "on:":
                in_on = True
                continue
            if content.startswith("on:"):
                rest = content[3:].strip()
                if "workflow_dispatch" in rest:
                    return True
                in_on = False
                continue
            in_on = False
            continue
        if in_on:
            if child_indent is None:
                child_indent = indent
            if indent == child_indent and (
                content == "workflow_dispatch:"
                or content.startswith("workflow_dispatch:")
                or content == "- workflow_dispatch"
            ):
                return True
    return False


def verify_main_commit(
    client: GitHubClient,
    repository: str,
    commit_sha: str,
    repo_root: Path,
) -> dict[str, Any]:
    """Verify commit_sha is on main's first-parent history and reachable from origin main."""
    branch = client.get_json(f"repos/{repository}/branches/{MAIN_BRANCH}")
    if not isinstance(branch, dict) or not branch.get("commit", {}).get("sha"):
        raise ReleaseCutError(f"Could not resolve {MAIN_BRANCH} branch HEAD for {repository}")
    main_head_sha = branch["commit"]["sha"]

    compare = client.get_json(
        f"repos/{repository}/compare/{commit_sha}...{main_head_sha}"
    )
    if not isinstance(compare, dict):
        raise ReleaseCutError(
            f"Could not compare {commit_sha} against {MAIN_BRANCH} ({main_head_sha})"
        )
    status = compare.get("status")
    behind_by = compare.get("behind_by")
    ahead_by = compare.get("ahead_by", 0)
    if status not in {"identical", "ahead"} or behind_by != 0:
        raise ReleaseCutError(
            f"Commit {commit_sha} is not an ancestor of {MAIN_BRANCH} ({main_head_sha}): "
            f"status={status!r}, behind_by={behind_by!r}"
        )

    try:
        proc = subprocess.run(
            ["git", "rev-list", "--first-parent", "HEAD"],
            cwd=repo_root,
            text=True,
            capture_output=True,
            check=True,
            timeout=60,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ReleaseCutError(
            f"Failed to inspect {MAIN_BRANCH} first-parent history: {exc}"
        ) from None
    first_parents = proc.stdout.splitlines()
    if commit_sha not in first_parents:
        raise ReleaseCutError(
            f"Commit {commit_sha} is not on {MAIN_BRANCH}'s first-parent history "
            "(refusing side-branch or un-fetched commit)"
        )

    return {
        "main_head_sha": main_head_sha,
        "status": status,
        "ahead_by": ahead_by,
    }


def _trusted_main_runs(
    runs: list[dict[str, Any]],
    *,
    repository: str,
    workflow_file: str,
    commit_sha: str,
) -> list[dict[str, Any]]:
    expected_path = f".github/workflows/{workflow_file}"
    matched: list[dict[str, Any]] = []
    for run in runs:
        if run.get("head_sha") != commit_sha:
            continue
        if run.get("head_branch") != MAIN_BRANCH:
            continue
        if run.get("event") not in TRUSTED_MAIN_EVENTS:
            continue
        path = run.get("path")
        if path is not None and path != expected_path:
            continue
        head_repo = run.get("head_repository")
        if isinstance(head_repo, dict) and head_repo.get("full_name") != repository:
            continue
        matched.append(run)
    matched.sort(
        key=lambda r: (str(r.get("created_at", "")), int(r["id"])),
        reverse=True,
    )
    return matched


def _verify_run_jobs_succeeded(
    client: GitHubClient,
    repository: str,
    workflow_file: str,
    run: dict[str, Any],
    *,
    require_platforms: set[str] | None = None,
) -> list[dict[str, Any]]:
    run_id = int(run["id"])
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        raise ReleaseCutError(
            f"Workflow {workflow_file} run {run_id} did not succeed "
            f"(status={run.get('status')!r}, conclusion={run.get('conclusion')!r})"
        )
    jobs = client.get_paginated(
        f"repos/{repository}/actions/runs/{run_id}/jobs",
        item_key="jobs",
        params={"per_page": 100},
    )
    if not jobs:
        raise ReleaseCutError(
            f"Workflow {workflow_file} run {run_id} reported zero jobs"
        )
    for job in jobs:
        if job.get("status") != "completed" or job.get("conclusion") != "success":
            raise ReleaseCutError(
                f"Workflow {workflow_file} run {run_id} job {job.get('name')!r} "
                f"did not succeed (status={job.get('status')!r}, "
                f"conclusion={job.get('conclusion')!r})"
            )
    if require_platforms:
        names = [str(job.get("name", "")) for job in jobs]
        missing = sorted(
            platform for platform in require_platforms
            if not any(platform in name for name in names)
        )
        if missing:
            raise ReleaseCutError(
                f"Workflow {workflow_file} run {run_id} is missing succeeded platform "
                f"jobs: {', '.join(missing)}"
            )
    return jobs


def verify_exact_main_ci(
    client: GitHubClient,
    repository: str,
    commit_sha: str,
    alpha_package_run_id: int,
) -> dict[str, dict[str, Any]]:
    """Require all mandatory main CI workflows to succeed on the exact commit_sha."""
    verified: dict[str, dict[str, Any]] = {}
    for workflow_file in REQUIRED_MAIN_WORKFLOWS:
        raw_runs = client.get_paginated(
            f"repos/{repository}/actions/workflows/{workflow_file}/runs",
            item_key="workflow_runs",
            params={
                "head_sha": commit_sha,
                "branch": MAIN_BRANCH,
                "per_page": 100,
            },
        )
        matched = _trusted_main_runs(
            raw_runs,
            repository=repository,
            workflow_file=workflow_file,
            commit_sha=commit_sha,
        )
        if not matched:
            raise ReleaseCutError(
                f"No trusted {MAIN_BRANCH} CI run found for {workflow_file} at {commit_sha}. "
                f"Wait for {MAIN_BRANCH} CI to complete on this exact commit before cutting a release."
            )
        latest = matched[0]
        platforms = set(PLATFORMS) if workflow_file == PACKAGE_WORKFLOW_FILE else None
        jobs = _verify_run_jobs_succeeded(
            client, repository, workflow_file, latest, require_platforms=platforms
        )
        verified[workflow_file] = {
            "id": int(latest["id"]),
            "html_url": latest.get("html_url", ""),
            "event": latest.get("event", ""),
            "job_count": len(jobs),
        }

        if workflow_file == PACKAGE_WORKFLOW_FILE:
            alpha_run = next(
                (run for run in matched if int(run["id"]) == alpha_package_run_id),
                None,
            )
            if alpha_run is None:
                raise ReleaseCutError(
                    f"alpha_pre_tag_package_run_id {alpha_package_run_id} does not match "
                    f"any trusted {MAIN_BRANCH} {PACKAGE_WORKFLOW_FILE} run for commit {commit_sha}"
                )
            if int(alpha_run["id"]) != int(latest["id"]):
                _verify_run_jobs_succeeded(
                    client,
                    repository,
                    workflow_file,
                    alpha_run,
                    require_platforms={"linux_amd64"},
                )
            verified["alpha_package_run"] = {
                "id": int(alpha_run["id"]),
                "html_url": alpha_run.get("html_url", ""),
            }
    return verified


def verify_commit_tree(
    repo_root: Path,
    commit_sha: str,
    *,
    remote_dependency_check: bool = True,
) -> dict[str, Any]:
    """Inspect the exact commit_sha tree via git archive without checking it out."""
    try:
        archive_bytes = subprocess.run(
            ["git", "archive", "--format=tar", commit_sha],
            cwd=repo_root,
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ReleaseCutError(
            f"Failed to read Git tree for commit {commit_sha}: {exc}"
        ) from None

    with tempfile.TemporaryDirectory(prefix="tplink-release-cut-") as tmp:
        extracted = Path(tmp)
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:") as tar:
            tar.extractall(extracted, filter="data")

        try:
            lock = check_dependency_pin.check(
                extracted, remote=remote_dependency_check
            )
        except (
            ValueError,
            RuntimeError,
            FileNotFoundError,
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
        ) as exc:
            raise ReleaseCutError(
                f"Dependency pin check failed at commit {commit_sha}: {exc}"
            ) from None

        release_wf = extracted / ".github" / "workflows" / RELEASE_WORKFLOW_FILE
        if not release_wf.is_file():
            raise ReleaseCutError(
                f"Target commit {commit_sha} is missing .github/workflows/{RELEASE_WORKFLOW_FILE}"
            )
        if not workflow_supports_dispatch(release_wf.read_text(encoding="utf-8")):
            raise ReleaseCutError(
                f"Target commit {commit_sha}'s .github/workflows/{RELEASE_WORKFLOW_FILE} "
                "does not declare workflow_dispatch; refusing to create a tag that cannot "
                "trigger the 4-platform release build"
            )
        return lock


def verify_tag_and_release_absent(
    client: GitHubClient,
    repository: str,
    tag: str,
) -> None:
    """Fail if the tag ref or any GitHub Release (published or draft) already exists."""
    existing_ref = client.get_json(
        f"repos/{repository}/git/ref/tags/{tag}", allow_404=True
    )
    if existing_ref is not None:
        raise ReleaseCutError(
            f"Tag {tag} already exists (never overwrite or move an existing release tag)"
        )

    existing_release = client.get_json(
        f"repos/{repository}/releases/tags/{tag}", allow_404=True
    )
    if existing_release is not None:
        raise ReleaseCutError(f"GitHub Release for tag {tag} already exists")

    releases = client.get_paginated(
        f"repos/{repository}/releases", params={"per_page": 100}
    )
    for release in releases:
        if release.get("tag_name") == tag:
            state = "draft" if release.get("draft") else "published"
            raise ReleaseCutError(
                f"A {state} GitHub Release with tag_name={tag!r} already exists"
            )


def create_annotated_tag(
    client: GitHubClient,
    repository: str,
    *,
    tag: str,
    commit_sha: str,
    alpha_package_run_id: int,
    now_iso: str | None = None,
) -> dict[str, str]:
    """Create a non-overwriting annotated Git tag via the GitHub Git Data API."""
    verify_tag_and_release_absent(client, repository, tag)

    timestamp = now_iso or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    message = (
        f"Release {tag}\n\n"
        f"Commit: {commit_sha}\n"
        f"Alpha pre-tag read-only check: confirmed "
        f"({PACKAGE_WORKFLOW_FILE} run {alpha_package_run_id})\n"
    )
    _, tag_obj = client.post_json(
        f"repos/{repository}/git/tags",
        {
            "tag": tag,
            "message": message,
            "object": commit_sha,
            "type": "commit",
            "tagger": {
                "name": BOT_NAME,
                "email": BOT_EMAIL,
                "date": timestamp,
            },
        },
    )
    tag_object_sha = tag_obj["sha"]

    try:
        client.post_json(
            f"repos/{repository}/git/refs",
            {
                "ref": f"refs/tags/{tag}",
                "sha": tag_object_sha,
            },
        )
    except GitHubAPIError as exc:
        if exc.status == 422:
            raise ReleaseCutError(
                f"Failed to create refs/tags/{tag} without overwriting: {exc.api_message}"
            ) from None
        raise

    # Read back to confirm the ref is an annotated tag pointing at exact commit_sha.
    created_ref = client.get_json(f"repos/{repository}/git/ref/tags/{tag}")
    ref_obj = (created_ref or {}).get("object", {})
    if ref_obj.get("type") != "tag" or ref_obj.get("sha") != tag_object_sha:
        raise ReleaseCutError(
            f"Tag read-back mismatch for {tag}: expected annotated tag {tag_object_sha}, "
            f"got {ref_obj!r}"
        )
    verified_tag = client.get_json(f"repos/{repository}/git/tags/{tag_object_sha}")
    target_obj = (verified_tag or {}).get("object", {})
    if target_obj.get("type") != "commit" or target_obj.get("sha") != commit_sha:
        raise ReleaseCutError(
            f"Annotated tag {tag} target mismatch: expected commit {commit_sha}, "
            f"got {target_obj!r}"
        )
    return {
        "tag": tag,
        "ref": f"refs/tags/{tag}",
        "tag_object_sha": tag_object_sha,
        "commit_sha": commit_sha,
    }


def dispatch_release_workflow(
    client: GitHubClient,
    repository: str,
    *,
    tag: str,
    commit_sha: str,
    max_attempts: int = 5,
    poll_attempts: int = 6,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Reliably dispatch python-release.yml on refs/tags/<tag> with bounded retry."""
    tag_ref = f"refs/tags/{tag}"
    existing_runs = client.get_paginated(
        f"repos/{repository}/actions/workflows/{RELEASE_WORKFLOW_FILE}/runs",
        item_key="workflow_runs",
        params={"event": "workflow_dispatch", "head_sha": commit_sha, "per_page": 20},
        max_pages=2,
    )
    previous_max_id = max((int(r["id"]) for r in existing_runs), default=0)

    dispatched = False
    last_error: GitHubAPIError | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            status, _ = client.post_json(
                f"repos/{repository}/actions/workflows/{RELEASE_WORKFLOW_FILE}/dispatches",
                {"ref": tag_ref},
            )
            if status in (200, 204):
                dispatched = True
                break
        except GitHubAPIError as exc:
            last_error = exc
            retryable = exc.status in {422, 500, 502, 503, 504}
            if not retryable or attempt == max_attempts:
                break
            sleep_fn(float(2 * attempt))

    if not dispatched:
        detail = str(last_error) if last_error else "unexpected status"
        raise ReleaseCutError(
            f"Tag {tag} was created at {commit_sha} (do NOT delete or move it), "
            f"but dispatching {RELEASE_WORKFLOW_FILE} on {tag_ref} failed ({detail}). "
            f"Trigger the 4-platform release build manually with: "
            f"gh workflow run {RELEASE_WORKFLOW_FILE} --ref {tag_ref}"
        )

    run_url = ""
    run_id: int | None = None
    for attempt in range(1, poll_attempts + 1):
        runs = client.get_paginated(
            f"repos/{repository}/actions/workflows/{RELEASE_WORKFLOW_FILE}/runs",
            item_key="workflow_runs",
            params={"event": "workflow_dispatch", "head_sha": commit_sha, "per_page": 20},
            max_pages=2,
        )
        newer = [
            r for r in runs
            if int(r["id"]) > previous_max_id and r.get("head_sha") == commit_sha
        ]
        if newer:
            newer.sort(key=lambda r: int(r["id"]), reverse=True)
            run_id = int(newer[0]["id"])
            run_url = str(newer[0].get("html_url", ""))
            break
        if attempt < poll_attempts:
            sleep_fn(3.0)

    return {
        "workflow": RELEASE_WORKFLOW_FILE,
        "ref": tag_ref,
        "run_id": run_id,
        "html_url": run_url,
    }


def verify_release_cut(
    client: GitHubClient,
    *,
    repository: str,
    event_name: str,
    ref: str,
    version: str,
    commit_sha: str,
    alpha_confirmed: bool | str,
    alpha_package_run_id: str,
    repo_root: Path,
    expected_repository: str = TRUSTED_REPOSITORY,
    remote_dependency_check: bool = True,
) -> dict[str, Any]:
    """Run all read-only verification gates before creating any tag."""
    validate_cut_context(
        repository, event_name, ref, expected_repository=expected_repository
    )
    clean_version = validate_version(version)
    clean_sha = validate_commit_sha(commit_sha)
    alpha_run_id = validate_alpha_confirmation(alpha_confirmed, alpha_package_run_id)
    tag = f"v{clean_version}"

    main_info = verify_main_commit(client, repository, clean_sha, repo_root)
    verify_tag_and_release_absent(client, repository, tag)
    ci_runs = verify_exact_main_ci(client, repository, clean_sha, alpha_run_id)
    dep_lock = verify_commit_tree(
        repo_root, clean_sha, remote_dependency_check=remote_dependency_check
    )

    return {
        "version": clean_version,
        "tag": tag,
        "commit_sha": clean_sha,
        "alpha_package_run_id": alpha_run_id,
        "main": main_info,
        "ci_runs": ci_runs,
        "dependency_lock": dep_lock,
    }


def _write_github_output(outputs: dict[str, str]) -> None:
    output_path = os.environ.get("GITHUB_OUTPUT")
    if not output_path:
        return
    with Path(output_path).open("a", encoding="utf-8") as handle:
        for key, value in outputs.items():
            handle.write(f"{key}={value}\n")


def _write_github_summary(markdown: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    with Path(summary_path).open("a", encoding="utf-8") as handle:
        handle.write(markdown)
        if not markdown.endswith("\n"):
            handle.write("\n")


def _cmd_verify(args: argparse.Namespace) -> int:
    client = GitHubClient(
        os.environ.get("GH_TOKEN", ""),
        api_url=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
    )
    result = verify_release_cut(
        client,
        repository=os.environ.get("GITHUB_REPOSITORY", ""),
        event_name=os.environ.get("GITHUB_EVENT_NAME", ""),
        ref=os.environ.get("GITHUB_REF", ""),
        version=args.version,
        commit_sha=args.commit_sha,
        alpha_confirmed=args.alpha_confirmed,
        alpha_package_run_id=args.alpha_package_run_id,
        repo_root=Path(args.repo_root).resolve(),
    )
    _write_github_output({
        "version": result["version"],
        "tag": result["tag"],
        "commit_sha": result["commit_sha"],
        "alpha_package_run_id": str(result["alpha_package_run_id"]),
    })
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def _cmd_cut(args: argparse.Namespace) -> int:
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    validate_cut_context(
        repository,
        os.environ.get("GITHUB_EVENT_NAME", ""),
        os.environ.get("GITHUB_REF", ""),
    )
    clean_version = validate_version(args.version)
    clean_sha = validate_commit_sha(args.commit_sha)
    alpha_run_id = validate_alpha_confirmation(
        args.alpha_confirmed, args.alpha_package_run_id
    )
    tag = f"v{clean_version}"

    client = GitHubClient(
        os.environ.get("GH_TOKEN", ""),
        api_url=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
    )
    created = create_annotated_tag(
        client,
        repository,
        tag=tag,
        commit_sha=clean_sha,
        alpha_package_run_id=alpha_run_id,
    )
    dispatched = dispatch_release_workflow(
        client,
        repository,
        tag=tag,
        commit_sha=clean_sha,
    )

    run_link = (
        f"[{dispatched['run_id']}]({dispatched['html_url']})"
        if dispatched.get("html_url")
        else f"`{RELEASE_WORKFLOW_FILE}` on `{dispatched['ref']}`"
    )
    summary = (
        f"## Release cut `{tag}`\n\n"
        f"- **Tag:** `{created['tag']}` (annotated tag object `{created['tag_object_sha']}`)\n"
        f"- **Commit:** `{created['commit_sha']}`\n"
        f"- **Confirmed pre-tag Alpha check run:** `{alpha_run_id}`\n"
        f"- **Triggered 4-platform release build:** {run_link}\n\n"
        "### Required post-tag steps before approving `publish`\n\n"
        "1. Wait for all four `release` matrix jobs (`linux_amd64`, `linux_arm64`, "
        "`darwin_arm64`, `windows_amd64`) to succeed.\n"
        "2. Download `release-linux_amd64` from that tag workflow run and repeat the "
        "read-only Alpha plan check against the exact tag artifact.\n"
        "3. Inspect the matching `tplink-provider-sources_*.zip` archives and "
        "`DEPENDENCIES.json`.\n"
        "4. Only then approve the protected `publish` environment job.\n"
    )
    _write_github_summary(summary)
    print(json.dumps({"created": created, "dispatched": dispatched}, indent=2, sort_keys=True))
    return 0


def _cmd_check_release_tag(_args: argparse.Namespace) -> int:
    version = validate_release_tag_context(
        os.environ.get("GITHUB_REPOSITORY", ""),
        os.environ.get("GITHUB_REF_TYPE", ""),
        os.environ.get("GITHUB_REF", ""),
        os.environ.get("GITHUB_REF_NAME", ""),
    )
    print(f"Verified release tag v{version}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CI release-cut verifier and tagger")
    sub = parser.add_subparsers(dest="command", required=True)

    p_verify = sub.add_parser("verify", help="Verify all pre-tag gates (read-only)")
    p_verify.add_argument("--version", required=True)
    p_verify.add_argument("--commit-sha", required=True)
    p_verify.add_argument("--alpha-confirmed", required=True)
    p_verify.add_argument("--alpha-package-run-id", required=True)
    p_verify.add_argument("--repo-root", default=str(SCRIPT_DIR.parent))
    p_verify.set_defaults(func=_cmd_verify)

    p_cut = sub.add_parser(
        "cut", help="Create annotated tag and trigger 4-platform release workflow"
    )
    p_cut.add_argument("--version", required=True)
    p_cut.add_argument("--commit-sha", required=True)
    p_cut.add_argument("--alpha-confirmed", required=True)
    p_cut.add_argument("--alpha-package-run-id", required=True)
    p_cut.set_defaults(func=_cmd_cut)

    p_tag = sub.add_parser(
        "check-release-tag",
        help="Validate tag execution context inside python-release.yml",
    )
    p_tag.set_defaults(func=_cmd_check_release_tag)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ReleaseCutError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
