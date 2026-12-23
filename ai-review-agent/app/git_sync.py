"""Clone a repository for one review job and extract the PR diff."""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from app.sanitizer import git_diff, sanitize_text
from app.settings import SECRET_FILE_NAMES, SECRET_FILE_SUFFIXES


def _clone_url(base_url: str, repo_key: str, provider: str, token: str) -> str:
    root = base_url.rstrip("/")
    if provider == "github":
        host = root.replace("https://", "").replace("http://", "")
        if host in {"github.com", "https://github.com"} or root.endswith("github.com"):
            url = f"https://github.com/{repo_key}.git"
        elif "github.com" in root:
            url = f"{root.rstrip('/')}/{repo_key}.git" if not root.endswith(".git") else root
            if not url.endswith(".git"):
                url = f"{root}/{repo_key}.git"
        else:
            url = f"{root}/{repo_key}.git"
        if "api.github.com" in root:
            url = f"https://github.com/{repo_key}.git"
    else:
        url = f"{root}/{repo_key}.git"
    parts = urlsplit(url)
    if token:
        user = "x-access-token" if provider == "github" else "oauth2"
        netloc = f"{quote(user, safe='')}:{quote(token, safe='')}@{parts.hostname}"
        if parts.port:
            netloc += f":{parts.port}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return url


def is_secret_path(path: str) -> bool:
    name = Path(path).name.lower()
    if name in SECRET_FILE_NAMES or name.startswith(".env"):
        return True
    return name.endswith(SECRET_FILE_SUFFIXES)


def run_git(args: list[str], cwd: Path | None = None) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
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
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = _clone_url(base_url, repo_key, provider, token)
    clone_source = url
    if cache_dir is not None:
        mirror = cache_dir / "repos" / repo_key.replace("/", "__")
        try:
            if not mirror.exists():
                mirror.parent.mkdir(parents=True, exist_ok=True)
                run_git(["clone", "--bare", "--filter=blob:none", url, str(mirror)])
            else:
                run_git(["fetch", "--filter=blob:none", "origin"], cwd=mirror)
            clone_source = str(mirror)
        except RuntimeError:
            logging.getLogger("ai_review_agent").warning("Repo cache update failed; cloning from remote")
            clone_source = url
    run_git(["clone", "--filter=blob:none", "--no-checkout", clone_source, str(dest)])
    if base_sha:
        try:
            run_git(["fetch", "--filter=blob:none", "origin", base_sha], cwd=dest)
        except RuntimeError:
            logging.getLogger("ai_review_agent").warning("Base SHA fetch failed; continuing with available objects")
    run_git(["fetch", "--filter=blob:none", "origin", head_sha], cwd=dest)
    run_git(["checkout", "--force", head_sha], cwd=dest)
    return dest


def changed_files(repo_dir: Path, base_sha: str, head_sha: str) -> list[str]:
    output = run_git(["diff", "--name-only", f"{base_sha}...{head_sha}"], cwd=repo_dir)
    return [line.strip() for line in output.splitlines() if line.strip()]


def write_sanitized_diff(repo_dir: Path, base_sha: str, head_sha: str, out_path: Path) -> str:
    diff = sanitize_text(git_diff(repo_dir, base_sha, head_sha))
    out_path.write_text(diff, encoding="utf-8")
    return diff


def cleanup_path(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
