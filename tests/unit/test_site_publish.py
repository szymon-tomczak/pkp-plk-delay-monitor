"""Unit tests for the safe gh-pages static-site publisher."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from plk_monitor.site_publish import (
    ALLOWED_SITE_FILES,
    SitePublishError,
    main,
    publish_site,
    validate_site_dir,
)


def _create_valid_site_dir(target: Path, *, operating_date: str = "2026-12-17") -> Path:
    target.mkdir(parents=True, exist_ok=True)
    (target / "index.html").write_text("<!doctype html><html></html>\n", encoding="utf-8")
    (target / "styles.css").write_text("body { margin: 0; }\n", encoding="utf-8")
    (target / "app.js").write_text("(() => {})();\n", encoding="utf-8")
    (target / "stats.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "demo_mode": True,
                "generated_at_utc": "2026-12-17T22:20:00Z",
                "operating_date": operating_date,
                "summary": {},
                "routes": [],
                "history": [],
            }
        ),
        encoding="utf-8",
    )
    return target


def _git(cwd: Path, *args: str) -> str:
    git_bin = shutil.which("git")
    assert git_bin is not None
    res = subprocess.run(  # noqa: S603
        [git_bin, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def test_validate_site_dir_accepts_only_exact_four_files(tmp_path: Path) -> None:
    site_dir = _create_valid_site_dir(tmp_path / "site_dist")
    files, operating_date = validate_site_dir(site_dir)
    assert set(files) == ALLOWED_SITE_FILES
    assert operating_date == "2026-12-17"


@pytest.mark.parametrize(
    "extra_name",
    [".env", "monitor.db", "config.yaml", "app.log", "extra.txt", ".DS_Store"],
)
def test_validate_site_dir_blocks_unexpected_files(tmp_path: Path, extra_name: str) -> None:
    site_dir = _create_valid_site_dir(tmp_path / "site_dist")
    (site_dir / extra_name).write_text("secret-or-junk\n", encoding="utf-8")

    with pytest.raises(SitePublishError, match="unexpected entries"):
        validate_site_dir(site_dir)


def test_validate_site_dir_blocks_subdirectories(tmp_path: Path) -> None:
    site_dir = _create_valid_site_dir(tmp_path / "site_dist")
    (site_dir / "nested").mkdir()

    with pytest.raises(SitePublishError, match="unexpected entries"):
        validate_site_dir(site_dir)


def test_validate_site_dir_blocks_missing_required_file(tmp_path: Path) -> None:
    site_dir = _create_valid_site_dir(tmp_path / "site_dist")
    (site_dir / "styles.css").unlink()

    with pytest.raises(SitePublishError, match="missing required files"):
        validate_site_dir(site_dir)


def test_validate_site_dir_blocks_empty_file(tmp_path: Path) -> None:
    site_dir = _create_valid_site_dir(tmp_path / "site_dist")
    (site_dir / "app.js").write_text("", encoding="utf-8")

    with pytest.raises(SitePublishError, match="is empty"):
        validate_site_dir(site_dir)


def test_validate_site_dir_blocks_invalid_stats_json(tmp_path: Path) -> None:
    site_dir = _create_valid_site_dir(tmp_path / "site_dist")
    (site_dir / "stats.json").write_text("{not valid json", encoding="utf-8")

    with pytest.raises(SitePublishError, match="Invalid stats.json"):
        validate_site_dir(site_dir)


@pytest.mark.parametrize("bad_branch", ["main", "master", "../gh-pages", "-bad"])
def test_publish_site_blocks_protected_or_invalid_branch(tmp_path: Path, bad_branch: str) -> None:
    site_dir = _create_valid_site_dir(tmp_path / "site_dist")

    with pytest.raises(SitePublishError):
        publish_site(site_dir, branch=bad_branch, remote_url=str(tmp_path / "remote.git"))


def test_publish_site_pushes_only_four_files_without_touching_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import plk_monitor.site_publish as sp

    work_repo = tmp_path / "repo"
    work_repo.mkdir()
    _git(work_repo, "init")
    _git(work_repo, "checkout", "-B", "main")
    _git(work_repo, "config", "user.name", "Test User")
    _git(work_repo, "config", "user.email", "test@example.com")
    _git(work_repo, "remote", "add", "origin", "https://github.com/example/pkp-monitor.git")
    (work_repo / "README.md").write_text("main branch file\n", encoding="utf-8")
    (work_repo / ".env").write_text("PLK_API_KEY=do_not_publish\n", encoding="utf-8")
    _git(work_repo, "add", "README.md")
    _git(work_repo, "commit", "-m", "initial main commit")
    main_head_before = _git(work_repo, "rev-parse", "main")

    site_dir = _create_valid_site_dir(work_repo / "site_dist", operating_date="2026-12-17")

    captured_pushes: list[tuple[list[str], set[str], str]] = []
    real_run_git = sp._run_git

    def _intercept_push(git_bin: str, args: list[str] | tuple[str, ...], *, cwd: Path) -> str:
        if args and args[0] == "push":
            committed_files = set(
                real_run_git(git_bin, ["ls-tree", "-r", "--name-only", "HEAD"], cwd=cwd).split()
            )
            commit_count = real_run_git(git_bin, ["rev-list", "--count", "HEAD"], cwd=cwd)
            captured_pushes.append((list(args), committed_files, commit_count))
            return ""
        return real_run_git(git_bin, args, cwd=cwd)

    monkeypatch.setattr(sp, "_run_git", _intercept_push)

    result = publish_site(site_dir, repo_dir=work_repo)
    assert result.branch == "gh-pages"
    assert result.dry_run is False
    assert set(result.files) == ALLOWED_SITE_FILES

    # main branch is completely untouched
    assert _git(work_repo, "rev-parse", "main") == main_head_before
    assert _git(work_repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"

    # Push targets gh-pages with ONLY the 4 static files and 1 clean orphan commit
    assert len(captured_pushes) == 1
    push_args, committed_files, commit_count = captured_pushes[0]
    assert push_args == [
        "push",
        "--force",
        "https://github.com/example/pkp-monitor.git",
        "HEAD:refs/heads/gh-pages",
    ]
    assert committed_files == ALLOWED_SITE_FILES
    assert commit_count == "1"


def test_publish_site_dry_run_does_not_push(tmp_path: Path) -> None:
    bare_remote = tmp_path / "origin.git"
    bare_remote.mkdir()
    _git(bare_remote, "init", "--bare")

    site_dir = _create_valid_site_dir(tmp_path / "site_dist")
    result = publish_site(
        site_dir,
        remote_url=str(bare_remote),
        repo_dir=tmp_path,
        dry_run=True,
    )
    assert result.dry_run is True
    assert _git(bare_remote, "branch", "--list") == ""


def test_cli_blocks_extra_file_with_nonzero_exit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site_dir = _create_valid_site_dir(tmp_path / "site_dist")
    (site_dir / ".env").write_text("SECRET=1\n", encoding="utf-8")

    code = main(["--site-dir", str(site_dir), "--dry-run"])
    assert code == 1
    assert "unexpected entries" in capsys.readouterr().err


def test_validate_site_dir_blocks_unexpected_stats_top_level_keys(tmp_path: Path) -> None:
    site_dir = _create_valid_site_dir(tmp_path / "site_dist")
    payload = json.loads((site_dir / "stats.json").read_text(encoding="utf-8"))
    payload["plk_api_key"] = "should_never_be_published"
    (site_dir / "stats.json").write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(SitePublishError, match="unexpected top-level keys"):
        validate_site_dir(site_dir)


def test_publish_site_blocks_dash_prefixed_remote_url(tmp_path: Path) -> None:
    site_dir = _create_valid_site_dir(tmp_path / "site_dist")
    with pytest.raises(SitePublishError, match="must not start with '-'"):
        publish_site(site_dir, remote_url="--upload-pack=evil", repo_dir=tmp_path, dry_run=True)
