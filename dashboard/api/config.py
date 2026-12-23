import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API_DIR = Path(__file__).resolve().parent
WEB_DIST = ROOT / "dashboard" / "web" / "dist"
HOST = os.environ.get("FOLIO_HOST", "127.0.0.1")
PORT = int(os.environ.get("FOLIO_PORT", "8787"))


def settings_path() -> Path:
    return Path(os.environ.get("FOLIO_SETTINGS", ROOT / "data" / "folio_settings.json"))


def safe_mode() -> bool:
    """Default ON: never hit real platforms for write actions during development."""
    value = os.environ.get("FOLIO_SAFE_MODE", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}
