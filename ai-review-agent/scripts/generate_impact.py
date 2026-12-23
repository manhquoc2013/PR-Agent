#!/usr/bin/env python3
"""CLI to generate impact_context.md for CI or local runs."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
sys.path.insert(0, str(ROOT))

from app.impact_graph import assemble_impact  # noqa: E402
from app.sanitizer import sanitize_text  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-dir", required=True)
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--pr", type=int, default=0)
    parser.add_argument("--repo-key", default="local/repo")
    args = parser.parse_args()
    repo_dir = Path(args.repo_dir).resolve()
    out_path = Path(args.out)
    job_dir = out_path.parent / ".impact-job"
    job_dir.mkdir(parents=True, exist_ok=True)
    report = assemble_impact(
        repo_dir=repo_dir,
        job_dir=job_dir,
        repo_root=REPO_ROOT,
        repo_key=args.repo_key,
        base_sha=args.base_sha,
        head_sha=args.head_sha,
        pr_number=args.pr,
    )
    out_path.write_text(sanitize_text(report.markdown), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
