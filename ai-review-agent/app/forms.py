"""Parse application/x-www-form-urlencoded bodies without extra packages."""

from __future__ import annotations

from urllib.parse import parse_qs

from fastapi import HTTPException, Request

from app.settings import MAX_FORM_BODY_BYTES


async def _parse_form(request: Request) -> dict[str, list[str]]:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_FORM_BODY_BYTES:
                raise HTTPException(status_code=413, detail="Form body too large")
        except ValueError:
            pass
    raw_bytes = await request.body()
    if len(raw_bytes) > MAX_FORM_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Form body too large")
    raw = raw_bytes.decode("utf-8")
    return parse_qs(raw, keep_blank_values=True)


async def read_form(request: Request) -> dict[str, str]:
    parsed = await _parse_form(request)
    return {key: values[-1] if values else "" for key, values in parsed.items()}


async def read_form_multi(request: Request) -> dict[str, list[str]]:
    return await _parse_form(request)


def form_list(form: dict[str, str], key: str) -> list[str]:
    raw = form.get(key, "")
    return [item.strip() for item in raw.split(",") if item.strip()]
