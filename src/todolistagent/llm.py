"""DeepSeek（OpenAI 兼容）客户端与配置。

密钥只从环境变量或本地 .env 读取，不写入仓库、不打印日志。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

_ENV_FILE = Path(".env")


class LLMError(Exception):
    """LLM 调用失败。"""


def load_env_file(path: str | Path | None = None) -> None:
    """读取本地 .env（若存在），不覆盖已设置的环境变量。"""
    env_path = Path(path) if path else _ENV_FILE
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


@dataclass(frozen=True, slots=True)
class LLMSettings:
    api_key: str
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-chat"
    timeout: float = 90.0


def settings_from_env() -> LLMSettings | None:
    """从环境变量构造 LLM 配置；没有密钥时返回 None。"""
    load_env_file()
    api_key = (os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("LLM_API_KEY") or "").strip()
    if not api_key:
        return None
    base_url = (
        os.environ.get("DEEPSEEK_BASE_URL")
        or os.environ.get("LLM_BASE_URL")
        or "https://api.deepseek.com"
    ).strip()
    model = (
        os.environ.get("DEEPSEEK_MODEL") or os.environ.get("LLM_MODEL") or "deepseek-chat"
    ).strip()
    return LLMSettings(api_key=api_key, base_url=base_url, model=model)


def chat_json(
    settings: LLMSettings,
    messages: list[dict],
    *,
    temperature: float = 0.0,
    max_tokens: int = 2500,
) -> dict:
    """调用 chat/completions，要求返回 JSON 对象。"""
    payload = {
        "model": settings.model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    data = _post_chat(settings, payload)
    content = _message_content(data)
    return _parse_json_content(content)


def chat_text(
    settings: LLMSettings,
    messages: list[dict],
    *,
    temperature: float = 0.3,
    max_tokens: int = 1500,
) -> str:
    """普通对话，返回文本。"""
    payload = {
        "model": settings.model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    data = _post_chat(settings, payload)
    return _message_content(data)


def _message_content(data: dict) -> str:
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"LLM 响应格式异常：{exc}") from exc
    return (content or "").strip()


def _post_chat(settings: LLMSettings, payload: dict) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    url = settings.base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.api_key}",
        "Content-Type": "application/json",
    }

    last_error: LLMError | None = None
    for attempt in range(2):
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=settings.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            last_error = LLMError(f"LLM 请求失败（HTTP {exc.code}）：{detail}")
            if exc.code in {429, 500, 502, 503, 504} and attempt == 0:
                time.sleep(2)
                continue
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = LLMError(f"LLM 连接失败：{exc}")
            if attempt == 0:
                time.sleep(2)
                continue
        except json.JSONDecodeError as exc:
            raise LLMError(f"LLM 响应不是合法 JSON：{exc}") from exc

    raise last_error or LLMError("LLM 请求失败")


def _parse_json_content(content: str) -> dict:
    text = (content or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMError(f"LLM 返回的不是合法 JSON：{exc}") from exc
    if not isinstance(parsed, dict):
        raise LLMError("LLM 返回的 JSON 顶层不是对象")
    return parsed
