"""Explicit configuration for this local plugin only. No dotenv search."""
import os
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, SecretStr
from .errors import QueryError


class Settings(BaseModel):
    data_home: Path = Path.home() / ".local/share/dsh-plugin-tarot"
    knowledge_home: Path | None = None
    report_version: str = "1.0"
    generation_strategy: str | None = None
    deadline_seconds: int = 120
    max_tokens: int = 8192
    effort: str = "high"
    structured_json_gateway: bool = True
    model: str = ""
    base_url: str | None = None
    api_key: SecretStr = SecretStr("")


def local_settings(directory):
    mode = os.getenv("TAROT_PLUGIN_MODE", "local")
    if mode == "local":
        return Settings(data_home=directory)
    if mode != "model":
        raise QueryError("TAROT_PLUGIN_MODE 仅支持 local 或 model。")
    endpoint = os.getenv("TAROT_PLUGIN_BASE_URL", "").strip()
    model = os.getenv("TAROT_PLUGIN_MODEL", "").strip()
    key = os.getenv("TAROT_PLUGIN_API_KEY", "").strip()
    try:
        url = urlsplit(endpoint)
        _ = url.port
    except ValueError:
        raise QueryError("模型服务地址无效。", code="MODEL_NOT_CONFIGURED") from None
    if not (url.scheme == "https" and url.hostname and not url.username and not url.password
            and not url.query and not url.fragment and model and key):
        raise QueryError("独立解读模式需要设置 HTTPS 模型服务地址、模型名和密钥。", code="MODEL_NOT_CONFIGURED")
    return Settings(data_home=directory, model=model, base_url=endpoint, api_key=key)
