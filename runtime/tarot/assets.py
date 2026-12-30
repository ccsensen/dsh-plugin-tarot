"""Access the private, versioned, read-only reference pack."""
from functools import cache
import hashlib
import json
import os
from pathlib import Path

_PLUGIN = "tarot"
_VERSION = "v1.0.0"
_ROOT = Path(__file__).resolve().parents[2]
_BASE = Path(os.environ.get("MCP_DATA_ROOT") or _ROOT.parent / "mcp-data")
if not _BASE.is_absolute():
    raise ValueError("MCP_DATA_ROOT must be an absolute directory")
DATA_DIR = (_BASE / _PLUGIN / _VERSION).resolve()


@cache
def _files():
    try:
        manifest = json.loads((DATA_DIR / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("schema") != 1 or manifest["plugin"] != _PLUGIN or manifest["version"] != _VERSION:
            raise ValueError("Data pack version mismatch")
        return manifest["files"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(f"Check MCP_DATA_ROOT and {_PLUGIN}/{_VERSION}/manifest.json") from exc


@cache
def resource(name: str) -> Path:
    """Only read declared names from a complete mount."""
    info = _files().get(name)
    path = (DATA_DIR / name).resolve()
    if not info or not path.is_relative_to(DATA_DIR) or not path.is_file():
        raise ValueError(f"Missing {_PLUGIN} resource: {name}")
    if hashlib.sha256(path.read_bytes()).hexdigest() != info["sha256"]:
        raise ValueError(f"Invalid {_PLUGIN} resource: {name}")
    return path


def load_json(name: str):
    return json.loads(resource(name).read_text(encoding="utf-8"))


@cache
def _reading_copy():
    return load_json("interpretation/reading-copy.json")


def reading_copy(section: str):
    """Load display text only. Decision rules remain in the calling module."""
    return _reading_copy()[section]
