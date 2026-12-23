"""Clone a repository for one review job and extract the PR diff."""

from __future__ import annotations

import base64
import logging
import shutil
import subprocess
from pathlib import Path

from app.guards import require_git_sha, require_http_url, require_repo_key
from app.sanitizer import git_diff, sanitize_text
from app.settings import SECRET_FILE_NAMES, SECRET_FILE_SUFFIXES


def _clone_url(base_url: str, repo_key: str, provider: str) -> str:
    root = require_http_url(base_url)
    repo_key = require_repo_key(repo_key)
    if provider == "github":
        host = root.replace("https://", "").replace("http://", "")
        if host in {"github.com", "https://github.com"} or root.endswith("github.com"):
            return f"https://github.com/{repo_key}.git"
        if "api.github.com" in root:
            return f"https://github.com/{repo_key}.git"
        return f"{root}/{repo_key}.git"
    return f"{root}/{repo_key}.git"


def _auth_header(provider: str, token: str) -> str | None:
    if not token:
        return None
    user = "x-access-token" if provider == "github" else "oauth2"
    encoded = base64.b64encode(f"{user}:{token}".encode()).decode("ascii")
    return f"Authorization: Basic {encoded}"


def is_secret_path(path: str) -> bool:
    name = Path(path).name.lower()
    if name in SECRET_FILE_NAMES or name.startswith(".env"):
        return True
    return name.endswith(SECRET_FILE_SUFFIXES)


def run_git(
    args: list[str],
    cwd: Path | None = None,
    *,
    provider: str = "github",
    token: str = "",
) -> str:
    command = ["git"]
    header = _auth_header(provider, token)
    if header:
        command.extend(["-c", f"http.extraHeader={header}"])
    command.extend(args)
    result = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    if result.returncode != 0:
        raise RuntimeError(sanitize_text(result.stderr.strip() or "git command failed"))
    return result.stdout


def clone_for_job(
    dest: Path,
    *,
    provider: str,
    base_url: str,
    repo_key: str,
    token: str,
    head_sha: str,
    base_sha: str,
    cache_dir: Path | None = None,
) -> Path:
    head_sha = require_git_sha(head_sha)
    if base_sha:
        base_sha = require_git_sha(base_sha)
    repo_key = require_repo_key(repo_key)
    if dest.exists():
        cleanup_path(dest, dest.parent)
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = _clone_url(base_url, repo_key, provider)
    clone_source = url
    git_kwargs = {"provider": provider, "token": token}
    if cache_dir is not None:
        mirror = cache_dir / "repos" / repo_key.replace("/", "__")
        try:
            if not mirror.exists():
                mirror.parent.mkdir(parents=True, exist_ok=True)
                run_git(["clone", "--bare", "--filter=blob:none", "--", url, str(mirror)], **git_kwargs)
            else:
                run_git(["fetch", "--filter=blob:none", "origin"], cwd=mirror, **git_kwargs)
            clone_source = str(mirror)
        except RuntimeError:
            logging.getLogger("ai_review_agent").warning("Repo cache update failed; cloning from remote")
            clone_source = url
    run_git(["clone", "--filter=blob:none", "--no-checkout", "--", clone_source, str(dest)], **git_kwargs)
    if base_sha:
        try:
            run_git(["fetch", "--filter=blob:none", "origin", "--", base_sha], cwd=dest, **git_kwargs)
        except RuntimeError:
            logging.getLogger("ai_review_agent").warning("Base SHA fetch failed; continuing with available objects")
    run_git(["fetch", "--filter=blob:none", "origin", "--", head_sha], cwd=dest, **git_kwargs)
    run_git(["checkout", "--force", "--", head_sha], cwd=dest)
    return dest


def changed_files(repo_dir: Path, base_sha: str, head_sha: str) -> list[str]:
    base_sha = require_git_sha(base_sha)
    head_sha = require_git_sha(head_sha)
    output = run_git(["diff", "--name-only", f"{base_sha}...{head_sha}"], cwd=repo_dir)
    return [line.strip() for line in output.splitlines() if line.strip()]


def write_sanitized_diff(repo_dir: Path, base_sha: str, head_sha: str, out_path: Path) -> str:
    diff = sanitize_text(git_diff(repo_dir, require_git_sha(base_sha), require_git_sha(head_sha)))
    out_path.write_text(diff, encoding="utf-8")
    return diff


def cleanup_path(path: Path, allowed_root: Path) -> None:
    logger = logging.getLogger("ai_review_agent")
    if not path.exists() and not path.is_symlink():
        return
    try:
        resolved = path.resolve()
        root = allowed_root.resolve()
        if resolved == root or not resolved.is_relative_to(root):
            logger.warning("Refusing cleanup outside allowed root")
            return
        if len(resolved.relative_to(root).parts) < 1:
            logger.warning("Refusing cleanup of allowed root")
            return
        if path.is_symlink():
            path.unlink()
            return
        if resolved.is_dir():
            shutil.rmtree(resolved, ignore_errors=True)
        else:
            resolved.unlink(missing_ok=True)
    except OSError:
        logger.warning("Refusing unsafe cleanup path")
