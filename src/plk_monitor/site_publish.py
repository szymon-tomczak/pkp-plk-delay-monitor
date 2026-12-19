"""Safe static-site publisher for GitHub Pages (dedicated ``gh-pages`` branch).

Publishes ONLY the four allowlisted static files from ``site_dist/``:
``index.html``, ``styles.css``, ``app.js``, and ``stats.json``.

Hard safety guarantees:
- Blocks publication if ``site_dist/`` contains ANY unexpected file, hidden file
  (e.g. ``.env``), database (``*.db``), config (``config.yaml``), log, symlink,
  or subdirectory, or if any of the 4 required files is missing or empty.
- Never touches ``main`` (blocks ``--branch main`` / ``master``) and never alters
  the local working tree or index; commits inside an isolated temporary directory
  and pushes a clean single-commit snapshot to ``refs/heads/<branch>``.
- Never imports or calls the PKP PLK API client and never reads ``.env``.

Intended for daily publication at the configured schedule time (after ``plk_monitor.site_export``):
    python -m plk_monitor.site_export
    python -m plk_monitor.site_publish
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from plk_monitor.logging_config import redact_text

DEFAULT_SITE_DIR = Path("site_dist")
DEFAULT_BRANCH = "gh-pages"
DEFAULT_REMOTE = "origin"

ALLOWED_SITE_FILES: frozenset[str] = frozenset(
    {
        "index.html",
        "styles.css",
        "app.js",
        "stats.json",
    }
)
PROTECTED_BRANCHES: frozenset[str] = frozenset({"main", "master"})
_ALLOWED_STATS_TOP_KEYS: frozenset[str] = frozenset(
    {
        "schema_version",
        "demo_mode",
        "generated_at_utc",
        "operating_date",
        "methodology",
        "network_stats",
        "summary",
        "routes",
        "trains",
        "history",
    }
)

_BRANCH_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._/-]{0,127}\Z")
_REMOTE_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_URL_USERINFO_RE = re.compile(r"(https?://)[^/@\s]+@")


class SitePublishError(RuntimeError):
    """Raised when pre-flight validation or git publication fails."""


@dataclass(frozen=True)
class PublishResult:
    """Summary of a validated (and optionally pushed) publication."""

    branch: str
    remote: str
    operating_date: str
    files: tuple[str, ...]
    dry_run: bool


def _validate_branch_name(branch: str) -> str:
    cleaned = branch.strip()
    if cleaned in PROTECTED_BRANCHES:
        raise SitePublishError(
            f"Refusing to publish to protected branch '{cleaned}'. Use a dedicated branch "
            f"such as '{DEFAULT_BRANCH}'."
        )
    if not _BRANCH_RE.fullmatch(cleaned) or ".." in cleaned or cleaned.endswith("/"):
        raise SitePublishError(f"Invalid target branch name: {branch!r}")
    return cleaned


def _validate_remote_name(remote: str) -> str:
    cleaned = remote.strip()
    if not _REMOTE_RE.fullmatch(cleaned):
        raise SitePublishError(f"Invalid git remote name: {remote!r}")
    return cleaned


def _validate_stats_json(stats_path: Path) -> str:
    """Ensure stats.json is valid JSON matching the web schema and return operating_date."""
    try:
        payload = json.loads(stats_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SitePublishError(f"Invalid stats.json: {exc}") from exc

    if not isinstance(payload, dict):
        raise SitePublishError("stats.json must contain a JSON object.")
    unexpected_keys = sorted(set(payload.keys()) - _ALLOWED_STATS_TOP_KEYS)
    if unexpected_keys:
        raise SitePublishError(
            f"stats.json contains unexpected top-level keys: {', '.join(unexpected_keys)}"
        )
    if payload.get("schema_version") != 1:
        raise SitePublishError(
            f"Unsupported stats.json schema_version: {payload.get('schema_version')!r}"
        )
    if not isinstance(payload.get("demo_mode"), bool):
        raise SitePublishError("stats.json must contain a boolean 'demo_mode' field.")

    operating_date = payload.get("operating_date")
    if not isinstance(operating_date, str) or not operating_date.strip():
        return "unknown-date"
    return operating_date.strip()


def validate_site_dir(site_dir: Path) -> tuple[tuple[str, ...], str]:
    """Strictly verify that ``site_dir`` contains ONLY the 4 allowlisted static files.

    Returns ``(sorted_file_names, operating_date)`` or raises ``SitePublishError``.
    """
    if not site_dir.exists():
        raise SitePublishError(f"Site directory does not exist: {site_dir}")
    if site_dir.is_symlink() or not site_dir.is_dir():
        raise SitePublishError(f"Site path must be a regular directory: {site_dir}")

    entries = list(site_dir.iterdir())
    found_names = {entry.name for entry in entries}

    unexpected = sorted(found_names - ALLOWED_SITE_FILES)
    if unexpected:
        raise SitePublishError(
            "Publication blocked: unexpected entries found in "
            f"{site_dir}: {', '.join(unexpected)}. "
            f"Only {', '.join(sorted(ALLOWED_SITE_FILES))} are allowed."
        )

    missing = sorted(ALLOWED_SITE_FILES - found_names)
    if missing:
        raise SitePublishError(
            f"Publication blocked: missing required files in {site_dir}: {', '.join(missing)}."
        )

    for entry in entries:
        if entry.is_symlink() or not entry.is_file():
            raise SitePublishError(
                f"Publication blocked: '{entry.name}' must be a regular file (not symlink/dir)."
            )
        if entry.stat().st_size == 0:
            raise SitePublishError(f"Publication blocked: '{entry.name}' is empty.")

    operating_date = _validate_stats_json(site_dir / "stats.json")
    return tuple(sorted(ALLOWED_SITE_FILES)), operating_date


def _sanitize_git_detail(text: str) -> str:
    redacted = _URL_USERINFO_RE.sub(r"\1[REDACTED]@", text)
    return redact_text(redacted)


def _run_git(git_bin: str, args: Sequence[str], *, cwd: Path) -> str:
    completed = subprocess.run(  # noqa: S603
        [git_bin, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = _sanitize_git_detail((completed.stderr or completed.stdout).strip())
        safe_cmd = _sanitize_git_detail(" ".join(args))
        raise SitePublishError(f"git {safe_cmd} failed: {detail}")
    return completed.stdout.strip()


def _git_config_or_default(git_bin: str, repo_dir: Path, key: str, default: str) -> str:
    completed = subprocess.run(  # noqa: S603
        [git_bin, "config", "--get", key],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    value = completed.stdout.strip()
    return value if completed.returncode == 0 and value else default


def publish_site(
    site_dir: Path = DEFAULT_SITE_DIR,
    *,
    branch: str = DEFAULT_BRANCH,
    remote: str = DEFAULT_REMOTE,
    remote_url: str | None = None,
    repo_dir: Path | None = None,
    dry_run: bool = False,
) -> PublishResult:
    """Validate ``site_dir`` and push its 4 static files to an isolated ``gh-pages`` branch."""
    target_branch = _validate_branch_name(branch)
    target_remote = _validate_remote_name(remote)
    files, operating_date = validate_site_dir(site_dir)

    git_bin = shutil.which("git")
    if git_bin is None:
        raise SitePublishError("git executable not found in PATH.")

    source_repo = (repo_dir or Path.cwd()).resolve()
    push_target = remote_url
    if push_target is None:
        push_target = _run_git(git_bin, ["remote", "get-url", target_remote], cwd=source_repo)
    if not push_target:
        raise SitePublishError(f"Remote '{target_remote}' has no configured URL.")
    if push_target.strip().startswith("-"):
        raise SitePublishError("Invalid push target URL (must not start with '-').")

    author_name = _git_config_or_default(git_bin, source_repo, "user.name", "PKP PLK Delay Monitor")
    author_email = _git_config_or_default(
        git_bin, source_repo, "user.email", "plk-monitor@localhost"
    )

    with tempfile.TemporaryDirectory(prefix="plk_gh_pages_") as tmp_name:
        stage_dir = Path(tmp_name)
        for filename in files:
            shutil.copyfile(site_dir / filename, stage_dir / filename)

        _run_git(git_bin, ["init"], cwd=stage_dir)
        _run_git(git_bin, ["checkout", "-B", target_branch], cwd=stage_dir)
        _run_git(git_bin, ["config", "user.name", author_name], cwd=stage_dir)
        _run_git(git_bin, ["config", "user.email", author_email], cwd=stage_dir)
        _run_git(git_bin, ["add", "--", *files], cwd=stage_dir)

        staged = sorted(
            line for line in _run_git(git_bin, ["ls-files"], cwd=stage_dir).splitlines() if line
        )
        if tuple(staged) != files:
            raise SitePublishError(
                f"Publication blocked: staged files {staged} do not match allowlist {list(files)}."
            )

        commit_message = f"Publish static site ({operating_date})"
        _run_git(git_bin, ["commit", "-m", commit_message], cwd=stage_dir)

        if not dry_run:
            _run_git(
                git_bin,
                ["push", "--force", push_target, f"HEAD:refs/heads/{target_branch}"],
                cwd=stage_dir,
            )

    return PublishResult(
        branch=target_branch,
        remote=target_remote,
        operating_date=operating_date,
        files=files,
        dry_run=dry_run,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m plk_monitor.site_publish",
        description=(
            "Safely publish ONLY the 4 static files from site_dist/ "
            "(index.html, styles.css, app.js, stats.json) to a dedicated gh-pages branch."
        ),
    )
    parser.add_argument(
        "--site-dir",
        type=Path,
        default=DEFAULT_SITE_DIR,
        help=f"Directory containing static site files (default: {DEFAULT_SITE_DIR})",
    )
    parser.add_argument(
        "--branch",
        default=DEFAULT_BRANCH,
        help=f"Target branch to force-update (default: {DEFAULT_BRANCH}; never main/master)",
    )
    parser.add_argument(
        "--remote",
        default=DEFAULT_REMOTE,
        help=f"Git remote name to push to (default: {DEFAULT_REMOTE})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate site_dist/ and build the isolated commit without pushing.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        result = publish_site(
            site_dir=args.site_dir,
            branch=args.branch,
            remote=args.remote,
            dry_run=args.dry_run,
        )
    except SitePublishError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    action = "Dry-run OK (not pushed)" if result.dry_run else "Published"
    print(
        f"{action}: {', '.join(result.files)} -> {result.remote}/{result.branch} "
        f"(operating_date={result.operating_date})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
