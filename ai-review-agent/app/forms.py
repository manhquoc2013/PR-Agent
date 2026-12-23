"""Parse application/x-www-form-urlencoded bodies without extra packages."""

from __future__ import annotations

from urllib.parse import parse_qs

from fastapi import Request


async def read_form(request: Request) -> dict[str, str]:
    raw = (await request.body()).decode("utf-8")
    parsed = parse_qs(raw, keep_blank_values=True)
    return {key: values[-1] if values else "" for key, values in parsed.items()}


def form_list(form: dict[str, str], key: str) -> list[str]:
    raw = form.get(key, "")
    return [item.strip() for item in raw.split(",") if item.strip()]
