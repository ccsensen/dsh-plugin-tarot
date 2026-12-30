"""Internal JSON bridge. No HTTP listener or project settings."""
import asyncio
import json
import os
from pathlib import Path
import sys

os.umask(0o077)
sys.path.insert(0,str(Path(__file__).resolve().parent))


def run():
    from pydantic import ValidationError
    from tarot.errors import DomainError
    from tarot.plugin import dispatch
    try:
        return asyncio.run(dispatch(json.load(sys.stdin)))
    except DomainError as exc:
        return dict(ok=False,code=exc.code,message=exc.message)
    except ValidationError as exc:
        message = exc.errors(include_url=False,include_input=False)[0]["msg"]
        return dict(ok=False,code="INVALID_INPUT",message=message)


if __name__ == "__main__":
    try:
        value = run()
    except ModuleNotFoundError as exc:
        value = dict(ok=False,code="MISSING_DEPENDENCY",message=f"请安装 requirements.txt，缺少 {exc.name}")
    except Exception as exc:
        value = dict(ok=False,code="LOCAL_ERROR",message=f"塔罗处理失败 ({type(exc).__name__})")
    print(json.dumps(value,ensure_ascii=False,allow_nan=False))
