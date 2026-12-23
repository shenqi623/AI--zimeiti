from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, field
from typing import Any

from dashboard.api.config import safe_mode


@dataclass
class AdapterResult:
    ok: bool
    code: str = "ok"
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    safe: bool = False


_TOKENS: dict[str, dict[str, Any]] = {}


def issue_token(payload: dict[str, Any]) -> str:
    token = secrets.token_urlsafe(16)
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    _TOKENS[token] = {"payload": payload, "digest": digest}
    return token


def validate_token(token: str, payload: dict[str, Any]) -> bool:
    entry = _TOKENS.get(token)
    if not entry:
        return False
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    return digest == entry["digest"]


def consume_token(token: str) -> None:
    _TOKENS.pop(token, None)


def guarded(name: str):
    """Mark results when Folio is in SAFE_MODE (default)."""
    def wrap(fn):
        def inner(*args, **kwargs):
            if safe_mode():
                return AdapterResult(
                    ok=True,
                    code="safe_mode",
                    message=f"{name} skipped because Folio safe mode is enabled.",
                    data={"action": name, "args": _safe_args(args, kwargs)},
                    safe=True,
                )
            return fn(*args, **kwargs)
        return inner
    return wrap


def _safe_args(args, kwargs):
    out = {"args": [str(a)[:200] for a in args], "kwargs": {}}
    for key, value in kwargs.items():
        if key.lower() in {"secret", "token", "password", "cookie", "app_secret", "app_token"}:
            out["kwargs"][key] = "[redacted]"
        else:
            out["kwargs"][key] = str(value)[:200]
    return out
