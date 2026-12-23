# Implementation Plan: manual review by MR/PR URL

## Overview

Operators paste a GitHub or GitLab MR/PR URL. The hub matches one enabled connection, confirms the item is open, then enqueues the existing review job. Manual submit forces a completed SHA to run again and refuses a same-SHA job that is already queued or running.

## Architecture Decisions

- Parse and lookup live in `app/manual_review.py` so REST and UI share one path.
- Provider state is fetched with httpx and the stored git token; `pr_agent/` stays unchanged.
- URL paths are split on `/` after a length cap. No nested regex.
- Force re-review writes Redis status `queued` for the SHA key. Webhook `claim` skip is untouched.

## Task List

See `tasks/todo.md`. Wave 1 is parse and match. Wave 2 is lookup plus force enqueue. Wave 3 is REST, UI, and docs.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| Self-hosted GitLab URL with subgroups | High | Repo key is every path segment before `merge_requests` |
| Token leaked in lookup URL | High | Token only in headers |
| Force enqueue races with webhook | Med | Reject when Redis or SQLite shows queued/running for that SHA |
| Closed GitHub PR uses `state=closed` | Med | Require `state=open` and `merged` false |

## Open Questions

None.
