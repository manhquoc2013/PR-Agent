"""Mask secrets, tokens, and PII before LLM prompts, artifacts, and logs."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

from pr_agent.git_providers.git_provider import redact_credentials

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\-\s().]{8,}\d)(?!\w)")


def sanitize_text(text: str) -> str:
    if not text:
        return ""
    redacted = redact_credentials(text)
    redacted = _EMAIL_RE.sub("<redacted-email>", redacted)
    redacted = _PHONE_RE.sub("<redacted-phone>", redacted)
    return redacted


def sanitize_file(path: Path) -> None:
    path.write_text(sanitize_text(path.read_text(encoding="utf-8")), encoding="utf-8")


def git_diff(repo_dir: Path, base_sha: str, head_sha: str) -> str:
    from app.guards import require_git_sha

    base_sha = require_git_sha(base_sha)
    head_sha = require_git_sha(head_sha)
    result = subprocess.run(
        ["git", "-C", str(repo_dir), "diff", "--unified=3", f"{base_sha}...{head_sha}"],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git diff failed")
    return result.stdout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sanitize a git diff or a file")
    parser.add_argument("--diff-from-git", nargs=2, metavar=("BASE", "HEAD"))
    parser.add_argument("--repo-dir", default=".")
    parser.add_argument("--in", dest="in_path")
    parser.add_argument("--out", dest="out_path")
    args = parser.parse_args(argv)
    if args.diff_from_git:
        text = git_diff(Path(args.repo_dir), args.diff_from_git[0], args.diff_from_git[1])
    elif args.in_path:
        text = Path(args.in_path).read_text(encoding="utf-8")
    else:
        parser.error("provide --diff-from-git or --in")
        return 2
    cleaned = sanitize_text(text)
    if args.out_path:
        Path(args.out_path).write_text(cleaned, encoding="utf-8")
    else:
        sys.stdout.write(cleaned)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
