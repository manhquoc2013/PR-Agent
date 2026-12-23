"""Embed PR-Agent in-process: load keys, inject impact artifact, run review."""

from __future__ import annotations

import asyncio
import copy
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.db import Database
from app.sanitizer import sanitize_text
from app.security import SecretBox
from app.settings import MIN_FINDING_CONFIDENCE, HubSettings, load_settings

PROMPT_PATH = Path(__file__).resolve().parents[1] / "config" / "prompts" / "impact_review_prompt.md"


@dataclass
class ReviewOutcome:
    ok: bool
    markdown: str
    findings: list[dict[str, Any]] = field(default_factory=list)
    merge_recommendation: str | None = None
    model_risk_level: str | None = None
    incremental: bool = False
    unreviewed_files: int = 0
    failed_chunks: int = 0
    degraded: bool = False
    files_not_reviewed: list[str] = field(default_factory=list)


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.lower() in {"1", "true", "yes", "on"}
    return bool(value)


def github_api_base(base_url: str) -> str:
    root = (base_url or "").rstrip("/")
    if not root or "api.github.com" in root:
        return "https://api.github.com"
    host = root.replace("https://", "").replace("http://", "").split("/")[0]
    if host in {"github.com", "www.github.com"}:
        return "https://api.github.com"
    if root.endswith("/api/v3"):
        return root
    return f"{root}/api/v3"


def apply_app_credentials(
    settings: HubSettings,
    db: Database,
    llm_profile: str,
    git_token: str,
    provider: str,
    base_url: str = "",
) -> None:
    from pr_agent.config_loader import get_settings

    dyn = get_settings()
    profile = db.get_llm_profile(llm_profile) if llm_profile else None
    box = SecretBox(settings.token_enc_key)
    model = settings.pr_agent_model
    if profile:
        from app.llm_catalog import infer_provider, prefixed_model_id, resolve_api_base

        provider_name = infer_provider(profile.get("model") or "", profile.get("provider"))
        model = prefixed_model_id(provider_name, profile.get("model") or model)
        api_key = box.decrypt(profile["api_key_enc"])
        api_base = profile.get("api_base") or ""
        if provider_name == "ollama":
            dyn.set("OLLAMA.API_BASE", api_base or settings.ollama_api_base or resolve_api_base("ollama", ""))
            dyn.set("OLLAMA.API_KEY", api_key)
        elif provider_name in {"openai", "openai_compat"}:
            dyn.set("OPENAI.KEY", api_key)
            dyn.set("OPENAI.API_BASE", api_base or resolve_api_base("openai", ""))
        elif provider_name == "openrouter":
            dyn.set("OPENROUTER.KEY", api_key)
            if api_base:
                dyn.set("OPENROUTER.API_BASE", api_base)
        elif provider_name == "anthropic":
            dyn.set("ANTHROPIC.KEY", api_key)
        else:
            dyn.set("DEEPSEEK.KEY", api_key)
    else:
        if settings.deepseek_api_key:
            dyn.set("DEEPSEEK.KEY", settings.deepseek_api_key)
        if settings.openai_api_key:
            dyn.set("OPENAI.KEY", settings.openai_api_key)
        if settings.openai_api_base:
            dyn.set("OPENAI.API_BASE", settings.openai_api_base)
        if settings.ollama_api_base:
            dyn.set("OLLAMA.API_BASE", settings.ollama_api_base)
        if settings.ollama_api_key:
            dyn.set("OLLAMA.API_KEY", settings.ollama_api_key)
        if settings.anthropic_api_key:
            dyn.set("ANTHROPIC.KEY", settings.anthropic_api_key)
        if settings.openrouter_api_key:
            dyn.set("OPENROUTER.KEY", settings.openrouter_api_key)
    dyn.set("CONFIG.MODEL", model)
    dyn.set("CONFIG.FALLBACK_MODELS", [model])
    if provider == "gitlab":
        dyn.set("GITLAB.PERSONAL_ACCESS_TOKEN", git_token)
        dyn.set("CONFIG.GIT_PROVIDER", "gitlab")
        if base_url:
            dyn.set("GITLAB.URL", base_url.rstrip("/"))
    elif provider == "github":
        dyn.set("GITHUB.USER_TOKEN", git_token)
        dyn.set("GITHUB.DEPLOYMENT_TYPE", "user")
        dyn.set("CONFIG.GIT_PROVIDER", "github")
        if base_url:
            dyn.set("GITHUB.BASE_URL", github_api_base(base_url))
    else:
        raise RuntimeError(f"Unsupported provider: {provider}")
    missing_llm = not (
        settings.deepseek_api_key
        or settings.openai_api_key
        or settings.ollama_api_base
        or settings.anthropic_api_key
        or settings.openrouter_api_key
        or profile
    )
    if missing_llm:
        raise RuntimeError("Missing LLM API key in application configuration")
    if not git_token:
        raise RuntimeError("Missing git token for connection")


def configure_review_settings(impact_path: Path, extra_instructions: str) -> None:
    from pr_agent.config_loader import get_settings

    dyn = get_settings()
    dyn.set("CONFIG.PUBLISH_OUTPUT", False)
    dyn.set("CONFIG.PUBLISH_OUTPUT_PROGRESS", False)
    dyn.set("PR_REVIEWER.MIN_FINDING_CONFIDENCE", MIN_FINDING_CONFIDENCE)
    dyn.set("PR_REVIEWER.INLINE_KEY_ISSUES", True)
    dyn.set("PR_REVIEWER.REQUIRE_MERGE_RECOMMENDATION", True)
    dyn.set("PR_REVIEWER.REQUIRE_RISK_ASSESSMENT", True)
    dyn.set("PR_REVIEWER.EXTRA_INSTRUCTIONS", extra_instructions)
    dyn.set("PR_REVIEWER.ENABLE_AUTO_APPROVAL", False)
    dyn.set("ARTIFACTS.ENABLE", True)
    dyn.set("ARTIFACTS.ARTIFACT_PATH", str(impact_path))
    dyn.set("ARTIFACTS.TARGET_COMMANDS", ["pr_reviewer"])
    dyn.set(
        "ARTIFACTS.ARTIFACT_INSTRUCTIONS",
        "Use this blast-radius artifact when reviewing the pull request. "
        "Flag breaking changes at callers, null/race/lock/security issues, and tests to re-run.",
    )
    os.environ["ARTIFACT_PATH"] = str(impact_path)


def _finding_confidence(issue: dict[str, Any]) -> float | None:
    value = issue.get("confidence")
    if value is None or isinstance(value, bool):
        return None
    try:
        confidence = float(str(value).strip())
    except ValueError:
        return None
    if 0 <= confidence <= 10:
        return confidence
    return None


def extract_findings(structured: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not structured:
        return []
    review = structured.get("review") if isinstance(structured.get("review"), dict) else structured
    issues = review.get("key_issues_to_review") if isinstance(review, dict) else None
    if not isinstance(issues, list):
        return []
    findings = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        confidence = _finding_confidence(issue)
        if confidence is not None and confidence < MIN_FINDING_CONFIDENCE:
            continue
        header = str(issue.get("issue_header") or issue.get("header") or "")
        body = str(issue.get("issue_content") or issue.get("body") or "")
        path = str(issue.get("relevant_file") or issue.get("path") or "")
        if not path or not (header or body):
            continue
        findings.append(
            {
                "path": path,
                "header": header,
                "body": body,
                "start_line": issue.get("start_line"),
                "end_line": issue.get("end_line"),
                "confidence": confidence,
            }
        )
    return findings


def load_prompt() -> str:
    if PROMPT_PATH.exists():
        return PROMPT_PATH.read_text(encoding="utf-8")
    return "Use the blast radius artifact when reviewing this change."


async def run_review(
    *,
    pr_url: str,
    provider: str,
    git_token: str,
    llm_profile: str,
    impact_markdown: str,
    job_dir: Path,
    extra_commands: list[str] | None = None,
    settings: HubSettings | None = None,
    db: Database | None = None,
    handle_request=None,
    base_url: str = "",
) -> ReviewOutcome:
    settings = settings or load_settings()
    db = db or Database(settings)
    impact_path = job_dir / "impact_context.md"
    json_path = job_dir / "review.json"
    impact_path.write_text(sanitize_text(impact_markdown), encoding="utf-8")
    extra = load_prompt() + "\n\n<BLAST_RADIUS>\n" + sanitize_text(impact_markdown) + "\n</BLAST_RADIUS>\n"

    from pr_agent.agent.pr_agent import PRAgent
    from pr_agent.algo.artifacts import inject_artifact_context
    from pr_agent.algo.review_json_output import review_json_output_path
    from pr_agent.config_loader import get_settings, global_settings, safe_request_cycle_context
    from pr_agent.git_providers.utils import apply_repo_settings

    async def _run() -> ReviewOutcome:
        apply_app_credentials(settings, db, llm_profile, git_token, provider, base_url=base_url)
        apply_repo_settings(pr_url)
        apply_app_credentials(settings, db, llm_profile, git_token, provider, base_url=base_url)
        configure_review_settings(impact_path, extra)
        inject_artifact_context()
        token = review_json_output_path.set(str(json_path))
        try:
            runner = handle_request or PRAgent().handle_request
            ok = await runner(pr_url, "review")
            dyn = get_settings()
            artifact = ""
            data = getattr(dyn, "data", None)
            if isinstance(data, dict):
                artifact = str(data.get("artifact") or "")
            structured = None
            if json_path.exists():
                structured = json.loads(json_path.read_text(encoding="utf-8"))
            review = structured.get("review") if isinstance(structured, dict) else {}
            coverage = structured.get("coverage") if isinstance(structured, dict) else {}
            findings = extract_findings(structured if isinstance(structured, dict) else None)
            for command in extra_commands or []:
                if command in {"describe", "improve"}:
                    configure_review_settings(impact_path, extra)
                    await runner(pr_url, command)
            return ReviewOutcome(
                ok=bool(ok),
                markdown=sanitize_text(artifact),
                findings=findings,
                merge_recommendation=(review or {}).get("merge_recommendation")
                or (review or {}).get("model_merge_recommendation"),
                model_risk_level=(review or {}).get("risk_level"),
                incremental=_as_bool((structured or {}).get("incremental")),
                unreviewed_files=len((coverage or {}).get("files_not_reviewed") or [])
                + len((coverage or {}).get("files_partially_reviewed") or []),
                failed_chunks=int((coverage or {}).get("failed_chunks") or 0),
                degraded=not bool(ok),
                files_not_reviewed=list((coverage or {}).get("files_not_reviewed") or []),
            )
        finally:
            review_json_output_path.reset(token)

    with safe_request_cycle_context({"settings": copy.deepcopy(global_settings)}):
        return await _run()


def run_review_sync(**kwargs) -> ReviewOutcome:
    return asyncio.run(run_review(**kwargs))
