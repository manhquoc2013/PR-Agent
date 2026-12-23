"""Assemble a pruned blast-radius markdown document for one PR."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.git_sync import changed_files, is_secret_path
from app.sanitizer import git_diff, sanitize_text
from app.settings import (
    DEFAULT_CHANGED_FILE_MEDIUM,
    DEFAULT_IMPACT_TOKEN_MAX,
    HubSettings,
    load_settings,
)

_HUNK_RE = re.compile(r"^@@")
_SYMBOL_RE = re.compile(
    r"\b(?:def|class|func|function|fn|fun|interface|struct|enum)\s+([A-Za-z_][A-Za-z0-9_]*)"
)
_PUBLIC_API_RE = re.compile(r"^[-+]\s*(?:export\s+)?(?:async\s+)?(?:def|class|func|function|fn)\s+")


@dataclass
class CallerHit:
    file: str
    symbol: str
    snippet: str
    depth: int = 1


@dataclass
class ImpactSymbol:
    name: str
    file: str
    callers: list[CallerHit] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)
    contract_changed: bool = False
    untested: bool = False


@dataclass
class ImpactReport:
    markdown: str
    risk_level: str
    symbols: list[ImpactSymbol]
    tests: list[str]
    kodus_used: bool
    tree_sitter_used: bool
    ripgrep_used: bool


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def classify_risk(
    *,
    max_callers: int,
    kodus_risk: str | None,
    public_api_changed: bool,
    depth2_public: bool,
    test_gaps: bool,
    changed_file_count: int,
    caller_threshold: int,
    file_threshold: int = DEFAULT_CHANGED_FILE_MEDIUM,
) -> str:
    if max_callers > caller_threshold or (kodus_risk or "").upper() == "HIGH":
        return "HIGH"
    if public_api_changed or depth2_public or test_gaps or changed_file_count > file_threshold:
        return "MEDIUM"
    return "LOW"


def _run(cmd: list[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _cache_path(settings: HubSettings, repo_key: str, head_sha: str) -> Path:
    from app.guards import require_git_sha, require_repo_key

    safe_repo = require_repo_key(repo_key).replace("/", "__")
    folder = settings.cache_dir / "graphs" / safe_repo
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{require_git_sha(head_sha)}.graph.json"


def _cache_fresh(path: Path, ttl_seconds: int) -> bool:
    if not path.exists():
        return False
    return (time.time() - path.stat().st_mtime) <= ttl_seconds


def extract_symbols_from_diff(diff: str) -> list[tuple[str, str]]:
    current_file = ""
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:]
            continue
        if not current_file or is_secret_path(current_file):
            continue
        if line.startswith(("+", "-", " ")) and not line.startswith(("+++", "---")):
            match = _SYMBOL_RE.search(line[1:])
            if match:
                item = (current_file, match.group(1))
                if item not in seen:
                    seen.add(item)
                    found.append(item)
    return found


def public_api_changed(diff: str) -> bool:
    return any(_PUBLIC_API_RE.search(line) for line in diff.splitlines())


def _parse_kodus_prompt(text: str, symbols: list[ImpactSymbol]) -> tuple[str | None, bool, bool]:
    risk = None
    test_gaps = False
    depth2_public = False
    risk_match = re.search(r"risk\s+(LOW|MEDIUM|HIGH)", text, re.IGNORECASE)
    if risk_match:
        risk = risk_match.group(1).upper()
    if re.search(r"untested", text, re.IGNORECASE):
        test_gaps = True
    if re.search(r"depth\s*2", text, re.IGNORECASE):
        depth2_public = True
    by_name = {item.name: item for item in symbols}
    current: ImpactSymbol | None = None
    for line in text.splitlines():
        stripped = line.strip()
        for name, symbol in by_name.items():
            if stripped.startswith(name) or f" {name}(" in stripped:
                current = symbol
                break
        file_line = re.search(r"\[([^:\]]+):(\d+)", stripped)
        if current and (stripped.startswith("←") or "caller" in stripped.lower()):
            file_name = file_line.group(1) if file_line else ""
            current.callers.append(CallerHit(file=file_name or current.file, symbol=stripped[:80], snippet=stripped))
        if current and "test" in stripped.lower() and file_line:
            current.tests.append(file_line.group(1))
        if "←" in stripped and current is None and symbols:
            symbols[0].callers.append(CallerHit(file="", symbol=stripped[:80], snippet=stripped))
    return risk, test_gaps, depth2_public


def run_kodus(
    settings: HubSettings,
    repo_dir: Path,
    job_dir: Path,
    repo_key: str,
    head_sha: str,
    files: list[str],
    diff_path: Path,
) -> tuple[str, str | None]:
    cache = _cache_path(settings, repo_key, head_sha)
    graph_path = job_dir / "graph.json"
    if _cache_fresh(cache, settings.graph_cache_ttl_seconds):
        shutil.copy2(cache, graph_path)
    else:
        parse_cmd = [
            settings.kodus_graph_bin,
            "parse",
            "--all",
            "--repo-dir",
            str(repo_dir),
            "--out",
            str(graph_path),
            "--max-memory",
            "512",
        ]
        parsed = _run(parse_cmd, repo_dir, settings_timeout())
        if parsed.returncode != 0:
            parse_cmd = [part for part in parse_cmd if part not in {"--max-memory", "512"}]
            parsed = _run(parse_cmd, repo_dir, settings_timeout())
        if parsed.returncode != 0 or not graph_path.exists():
            return "", None
        shutil.copy2(graph_path, cache)
    analysis_path = job_dir / "analysis.json"
    _run(
        [
            settings.kodus_graph_bin,
            "analyze",
            "--files",
            *files,
            "--graph",
            str(graph_path),
            "--out",
            str(analysis_path),
        ],
        repo_dir,
        settings_timeout(),
    )
    context = _run(
        [
            settings.kodus_graph_bin,
            "context",
            "--files",
            *files,
            "--graph",
            str(graph_path),
            "--diff",
            str(diff_path),
            "--format",
            "prompt",
            "--max-depth",
            "2",
            "--out",
            "-",
        ],
        repo_dir,
        settings_timeout(),
    )
    if context.returncode != 0:
        context = _run(
            [
                settings.kodus_graph_bin,
                "context",
                "--files",
                *files,
                "--graph",
                str(graph_path),
                "--format",
                "prompt",
                "--out",
                "-",
            ],
            repo_dir,
            settings_timeout(),
        )
    if context.returncode != 0:
        return "", None
    return context.stdout, None


def settings_timeout() -> int:
    from app.settings import DEFAULT_KODUS_TIMEOUT_SECONDS

    return DEFAULT_KODUS_TIMEOUT_SECONDS


def run_tree_sitter(
    settings: HubSettings,
    repo_root: Path,
    repo_dir: Path,
    job_dir: Path,
    base_sha: str,
    head_sha: str,
    pr_number: int,
) -> str:
    script = repo_root / "scripts" / "review_context" / "graph_bundle_ts.py"
    grammar = settings.grammar_cache
    python_bin = settings.tree_sitter_python or os.environ.get("PYTHON", "python")
    if not script.exists() or not grammar:
        return ""
    out_dir = job_dir / "tree-sitter"
    out_dir.mkdir(parents=True, exist_ok=True)
    result = _run(
        [
            python_bin,
            str(script),
            "--repo",
            str(repo_dir),
            "--base",
            base_sha,
            "--head",
            head_sha,
            "--pr",
            str(pr_number),
            "--out-dir",
            str(out_dir),
            "--grammar-cache",
            grammar,
        ],
        repo_dir,
        120,
    )
    if result.returncode != 0:
        return ""
    bundles = list(out_dir.glob("*.md"))
    if not bundles:
        return ""
    return bundles[0].read_text(encoding="utf-8", errors="replace")


def fill_from_tree_sitter(bundle: str, symbols: list[ImpactSymbol], covered: set[str]) -> None:
    current: ImpactSymbol | None = None
    by_name = {item.name: item for item in symbols}
    in_caller = False
    for line in bundle.splitlines():
        if line.startswith("## "):
            in_caller = "caller" in line.lower()
            continue
        for name, symbol in by_name.items():
            if name in line and symbol.file not in covered:
                current = symbol
                break
        if in_caller and current and current.file not in covered:
            file_match = re.search(r"`([^`]+)`", line)
            if file_match and not is_secret_path(file_match.group(1)):
                current.callers.append(
                    CallerHit(file=file_match.group(1), symbol=current.name, snippet=line.strip()[:160])
                )


def ripgrep_callers(settings: HubSettings, repo_dir: Path, symbol: str) -> list[CallerHit]:
    if not symbol or len(symbol) > 80:
        return []
    result = _run(
        [settings.ripgrep_bin, "--fixed-strings", "--no-follow", "--line-number", "--glob", "!.git", symbol],
        repo_dir,
        30,
    )
    hits: list[CallerHit] = []
    if result.returncode not in {0, 1}:
        return hits
    for line in result.stdout.splitlines():
        path = line.split(":", 1)[0]
        if is_secret_path(path):
            continue
        hits.append(CallerHit(file=path, symbol=symbol, snippet=line[:160]))
    return hits


def prune_callers(callers: list[CallerHit], threshold: int) -> tuple[list[str], int]:
    unique: list[CallerHit] = []
    seen: set[tuple[str, str]] = set()
    for hit in callers:
        key = (hit.file, hit.snippet)
        if key in seen:
            continue
        seen.add(key)
        unique.append(hit)
    if len(unique) <= threshold:
        lines = [f"- `{hit.file}` {hit.symbol}: {hit.snippet}" for hit in unique]
        return lines, len(unique)
    files = sorted({hit.file for hit in unique if hit.file})
    lines = [f"- `{name}`" for name in files]
    return lines, len(unique)


def render_impact(
    *,
    risk_level: str,
    symbols: list[ImpactSymbol],
    tests: list[str],
    max_chars: int,
    caller_threshold: int,
) -> str:
    parts = [f"# Blast Radius\n\n**Risk Level:** {risk_level}\n", "## Changed Symbol → Affected Callers/Files\n"]
    for symbol in symbols:
        parts.append(f"### `{symbol.name}` in `{symbol.file}`\n")
        lines, count = prune_callers(symbol.callers, caller_threshold)
        if count > caller_threshold:
            parts.append(f"Callers exceed {caller_threshold}; listing modules only.\n")
        parts.extend(line + "\n" for line in lines or ["- none found\n"])
        if symbol.contract_changed:
            parts.append("- public signature changed\n")
        if symbol.tests:
            parts.append("Tests: " + ", ".join(f"`{item}`" for item in symbol.tests) + "\n")
    if tests:
        parts.append("## Tests to re-run\n")
        parts.extend(f"- `{item}`\n" for item in tests)
    text = "".join(parts)
    if len(text) <= max_chars and estimate_tokens(text) <= DEFAULT_IMPACT_TOKEN_MAX:
        return text
    # Trim by symbol blocks rather than cutting a file mid-line.
    kept = [f"# Blast Radius\n\n**Risk Level:** {risk_level}\n"]
    budget = max_chars - 80
    for symbol in symbols:
        block = f"### `{symbol.name}` in `{symbol.file}`\n"
        lines, _ = prune_callers(symbol.callers, caller_threshold)
        block += "".join(line + "\n" for line in lines[:caller_threshold])
        if sum(len(item) for item in kept) + len(block) > budget:
            break
        kept.append(block)
    kept.append("\n[impact truncated to token budget]\n")
    return "".join(kept)[:max_chars]


def assemble_impact(
    *,
    repo_dir: Path,
    job_dir: Path,
    repo_root: Path,
    repo_key: str,
    base_sha: str,
    head_sha: str,
    pr_number: int,
    max_callers: int | None = None,
    settings: HubSettings | None = None,
) -> ImpactReport:
    settings = settings or load_settings()
    threshold = max_callers if max_callers is not None else settings.max_impact_callers
    job_dir.mkdir(parents=True, exist_ok=True)
    files = [path for path in changed_files(repo_dir, base_sha, head_sha) if not is_secret_path(path)]
    diff = git_diff(repo_dir, base_sha, head_sha)
    diff_path = job_dir / "pr.diff"
    diff_path.write_text(diff, encoding="utf-8")
    extracted = extract_symbols_from_diff(diff)
    symbols = [ImpactSymbol(name=name, file=path) for path, name in extracted]
    if not symbols:
        symbols = [ImpactSymbol(name=Path(path).name, file=path) for path in files]
    kodus_text = ""
    kodus_used = False
    try:
        kodus_text, _ = run_kodus(settings, repo_dir, job_dir, repo_key, head_sha, files, diff_path)
        kodus_used = bool(kodus_text.strip())
    except (OSError, subprocess.TimeoutExpired, subprocess.SubprocessError):
        kodus_text = ""
    kodus_risk, test_gaps, depth2_public = (None, False, False)
    covered_files: set[str] = set()
    if kodus_used:
        kodus_risk, test_gaps, depth2_public = _parse_kodus_prompt(kodus_text, symbols)
        covered_files = {symbol.file for symbol in symbols if symbol.callers}
    tree_used = False
    missing_files = [path for path in files if path not in covered_files]
    if missing_files or not kodus_used:
        bundle = ""
        try:
            bundle = run_tree_sitter(settings, repo_root, repo_dir, job_dir, base_sha, head_sha, pr_number)
        except (OSError, subprocess.TimeoutExpired, subprocess.SubprocessError):
            bundle = ""
        if bundle:
            tree_used = True
            fill_from_tree_sitter(bundle, symbols, covered_files)
    rg_used = False
    for symbol in symbols:
        if symbol.callers:
            continue
        hits = ripgrep_callers(settings, repo_dir, symbol.name)
        if hits:
            rg_used = True
            symbol.callers.extend(hits)
        if not symbol.tests:
            symbol.untested = True
            test_gaps = True
    max_caller_count = max((len(symbol.callers) for symbol in symbols), default=0)
    contract = public_api_changed(diff)
    for symbol in symbols:
        symbol.contract_changed = contract and symbol.name != Path(symbol.file).name
    tests = sorted({test for symbol in symbols for test in symbol.tests})
    risk = classify_risk(
        max_callers=max_caller_count,
        kodus_risk=kodus_risk,
        public_api_changed=contract,
        depth2_public=depth2_public,
        test_gaps=test_gaps,
        changed_file_count=len(files),
        caller_threshold=threshold,
    )
    markdown = sanitize_text(
        render_impact(
            risk_level=risk,
            symbols=symbols,
            tests=tests,
            max_chars=settings.impact_max_chars,
            caller_threshold=threshold,
        )
    )
    if kodus_text:
        # Keep a short kodus header without dumping an unbounded prompt.
        header = sanitize_text("\n".join(kodus_text.splitlines()[:12]))
        markdown = sanitize_text(f"{header}\n\n{markdown}")
        if len(markdown) > settings.impact_max_chars:
            markdown = markdown[: settings.impact_max_chars]
    return ImpactReport(
        markdown=markdown,
        risk_level=risk,
        symbols=symbols,
        tests=tests,
        kodus_used=kodus_used,
        tree_sitter_used=tree_used,
        ripgrep_used=rg_used,
    )
