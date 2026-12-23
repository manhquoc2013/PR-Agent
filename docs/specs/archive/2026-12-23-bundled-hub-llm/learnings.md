# Learnings: bundled hub and LLM catalog

- One hub process starts uvicorn and `python -m app.queue_worker`. If the worker dies, the watcher exits the API so Compose can restart the container. Redis stays a separate service.
- LLM save always re-fetches the provider list. Fetch failure or an unknown model returns 400. Blank API key on edit keeps the stored secret. Ollama may omit the key.
- Custom `api_base` goes through the existing http(s) URL guard. Model listing uses `httpx.get(..., follow_redirects=False)` and never puts the key in the URL.
- Anthropic listing sends `x-api-key`, Bearer, and `anthropic-version: 2026-10-21` to match the current SDK header date.
- OpenRouter model ids already contain a slash. Stored PR-Agent ids are `openrouter/{listed-id}`. OpenAI-compatible stores `openai/{id}` and `OPENAI.API_BASE`.
- The fetch button must use `formnovalidate`; a required model field blocked listing before any model existed.
- In Docker, Ollama on the host is `http://host.docker.internal:11434`, not `127.0.0.1`.
- UI profile wins when present. Env keys (`DEEPSEEK_API_KEY`, `OPENAI_*`, `OLLAMA_*`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`) apply only when no profile exists.
