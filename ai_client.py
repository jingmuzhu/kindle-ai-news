"""Small DeepSeek Chat Completions client using the Python standard library."""

import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


ENDPOINT = "https://api.deepseek.com/chat/completions"
DEFAULT_MODEL = "deepseek-flash"
# USD per million tokens at peak rates: cached input, other input, output.
PEAK_RATES = {
    "deepseek-flash": (0.006, 0.30, 1.20),
    "deepseek-v4-pro": (0.044, 1.32, 3.96),
}
ENV_FILE = Path(__file__).with_name(".env")


class DeepSeekError(Exception):
    """A failure with a message safe to print."""


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_api_key():
    try:
        for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            name, separator, value = line.partition("=")
            if separator and name.strip() == "DEEPSEEK_API_KEY":
                key = value.strip().strip("'\"")
                if key:
                    return key
    except FileNotFoundError:
        pass
    raise DeepSeekError("请在项目根目录的 .env 中配置 DEEPSEEK_API_KEY。")


def complete_json(system, user, *, model=DEFAULT_MODEL, max_tokens=1024, retries=1):
    if model not in PEAK_RATES:
        raise ValueError("不支持的 DeepSeek 模型。")

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "temperature": 0,
        "max_tokens": max_tokens,
        "stream": False,
    }
    request = Request(
        ENDPOINT,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {get_api_key()}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    opener = build_opener(RejectRedirects())
    started = time.monotonic()
    for attempt in range(retries + 1):
        try:
            with opener.open(request, timeout=25) as response:
                raw = response.read()
            break
        except HTTPError as error:
            status = error.code
            error.close()
            if status not in {429, 500, 502, 503, 504} or attempt == retries:
                advice = {
                    400: "检查请求参数或模型名称。",
                    401: "检查本机配置的 API Key。",
                    402: "检查账户余额。",
                    429: "请求受限，请稍后再试。",
                }
                raise DeepSeekError(
                    f"DeepSeek HTTP {status}。{advice.get(status, '')}"
                ) from None
            time.sleep(2 ** attempt)
        except (URLError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise DeepSeekError(
                f"DeepSeek 网络请求失败（{type(reason).__name__}）。"
                "请检查本机网络、代理或 TLS 配置。"
            ) from None

    try:
        response = json.loads(raw)
        choice = response["choices"][0]
        finish_reason = choice["finish_reason"]
        if finish_reason != "stop":
            raise DeepSeekError(f"DeepSeek 输出未正常结束（{finish_reason}）。")
        content = choice["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise DeepSeekError("DeepSeek 返回了空 JSON 内容。")
        result = json.loads(content)
        usage = response["usage"]
        prompt = usage["prompt_tokens"]
        output = usage["completion_tokens"]
        hits = usage.get("prompt_cache_hit_tokens", 0)
        misses = usage.get("prompt_cache_miss_tokens", prompt - hits)
        if not all(type(value) is int and value >= 0 for value in (prompt, output, hits, misses)):
            raise ValueError
        if hits + misses != prompt or not isinstance(result, dict):
            raise ValueError
    except (KeyError, IndexError, TypeError, ValueError):
        raise DeepSeekError("DeepSeek 的 JSON 或 Token 用量字段格式异常。") from None

    peak_usd = sum(
        tokens * rate
        for tokens, rate in zip((hits, misses, output), PEAK_RATES[model])
    ) / 1_000_000
    return result, {
        "model": response.get("model", model),
        "request_id": response.get("id"),
        "attempts": attempt + 1,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "prompt_tokens": prompt,
        "completion_tokens": output,
        "prompt_cache_hit_tokens": hits,
        "prompt_cache_miss_tokens": misses,
        "estimated_usd_off_peak": round(peak_usd / 2, 10),
        "estimated_usd_peak": round(peak_usd, 10),
    }
