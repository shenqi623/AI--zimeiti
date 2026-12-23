from __future__ import annotations

import json
from copy import deepcopy

from dashboard.api.config import settings_path

DEFAULTS = {
    "contentRoots": {
        "douyin": "",
        "toutiao": "",
        "wechat": "",
    },
    "defaultAccount": "deve",
    "density": "comfortable",
    "reduceMotion": False,
    "onboarded": False,
}


def load_settings() -> dict:
    path = settings_path()
    if not path.exists():
        return deepcopy(DEFAULTS)
    data = json.loads(path.read_text(encoding="utf-8"))
    merged = deepcopy(DEFAULTS)
    merged.update({k: v for k, v in data.items() if k in DEFAULTS})
    if isinstance(data.get("contentRoots"), dict):
        merged["contentRoots"] = {**DEFAULTS["contentRoots"], **data["contentRoots"]}
    return merged


def save_settings(payload: dict) -> dict:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    current = load_settings()
    current.update({k: v for k, v in payload.items() if k in DEFAULTS})
    if isinstance(payload.get("contentRoots"), dict):
        current["contentRoots"] = {**DEFAULTS["contentRoots"], **payload["contentRoots"]}
    path.write_text(
        json.dumps(current, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return current
