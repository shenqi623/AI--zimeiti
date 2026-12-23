"""Toutiao (今日头条) graphic article publisher — core + CLI + MCP."""

__version__ = "0.1.0"

# Editable installs and subdirectory CLI launches share the repository store.
from pathlib import Path as _Path
import sys as _sys

_root = _Path(__file__).resolve().parents[3]
if (_root / "publisher_store" / "__init__.py").is_file() and str(_root) not in _sys.path:
    _sys.path.append(str(_root))
