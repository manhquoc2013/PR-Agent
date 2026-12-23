# Learnings: AI Review Agent hub completion

- Relative `sqlite:///data/agent.db` must resolve under `DATA_DIR`; Docker API and worker otherwise open different files.
- Clean-review gating cannot use PR-Agent's computed `merge_recommendation`; that verdict includes CI and a 100-line cap.
- GitHub inline comments need `create_inline_comment` payloads; GitLab `publish_inline_comments` is a no-op, so the hub calls `send_inline_comment` after `get_diff_files()`.
- FastAPI HTML forms can be parsed with `urllib.parse.parse_qs`, avoiding a new `python-multipart` dependency.
- Session cookies are HMAC-signed ids stored in SQLite; password hashes use stdlib scrypt.
- After the first user exists, `/setup` stays locked; a logged-in operator is sent to `/ui`.
