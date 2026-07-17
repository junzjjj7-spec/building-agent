"""
utils/llm_client.py
====================
pipeline_v2 自己的 LLM 客户端，不依赖旧代码。

关键修复：用 data= + encode("utf-8") 而不是 json= 参数，
避免 requests 用 latin-1 编码 Content-Type header 导致中文字符报错。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass

import requests

logger = logging.getLogger(__name__)

_MAX_RETRIES = 3
_RETRY_INTERVAL = 2
_TIMEOUT = 120


@dataclass
class LLMCallResult:
    success: bool
    content: str = ""
    error: str = ""
    retry_count: int = 0


class LLMClient:
    """
    pipeline_v2 专用 LLM 客户端。
    兼容 DeepSeek / OpenAI 格式的 /chat/completions 接口。
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.deepseek.com/v1",
        model: str = "deepseek-chat",
        temperature: float = 0.0,
        max_tokens: int = 4000,
    ):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._temperature = temperature
        self._max_tokens = max_tokens

    def call(
        self,
        system_prompt: str,
        user_prompt: str,
        expect_json: bool = True,
    ) -> str:
        """
        调用 LLM，返回字符串。
        expect_json=True 时尝试提取并验证 JSON，失败则返回空字符串。
        """
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user",   "content": user_prompt},
            ],
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
        }

        # 关键：手动序列化 + encode utf-8，不用 requests 的 json= 参数
        payload_bytes = json.dumps(
            payload, ensure_ascii=False
        ).encode("utf-8")

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {self._api_key}",
        }

        url = f"{self._base_url}/chat/completions"
        session = requests.Session()
        session.trust_env = False

        for attempt in range(_MAX_RETRIES):
            try:
                resp = session.post(
                    url,
                    data=payload_bytes,
                    headers=headers,
                    timeout=_TIMEOUT,
                )
                resp.raise_for_status()
                result = resp.json()
                content = (
                    result.get("choices", [{}])[0]
                    .get("message", {})
                    .get("content", "")
                )

                if not content:
                    logger.warning("[LLMClient] 第%d次调用：LLM 返回空内容", attempt + 1)
                    if attempt < _MAX_RETRIES - 1:
                        time.sleep(_RETRY_INTERVAL)
                        continue
                    return ""

                # 去除 <think>...</think> 标签（DeepSeek-R1 系列）
                import re
                content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()

                if expect_json:
                    # 去除 markdown 代码块
                    clean = re.sub(r"```(?:json)?\s*|\s*```", "", content).strip()
                    try:
                        json.loads(clean)   # 验证是合法 JSON
                        return clean
                    except json.JSONDecodeError:
                        logger.warning(
                            "[LLMClient] 第%d次调用：JSON 解析失败，重试", attempt + 1
                        )
                        if attempt < _MAX_RETRIES - 1:
                            time.sleep(_RETRY_INTERVAL)
                            continue
                        return ""

                return content

            except requests.Timeout:
                logger.warning("[LLMClient] 第%d次调用：超时", attempt + 1)
            except requests.HTTPError as e:
                logger.error("[LLMClient] HTTP 错误: %s", e)
                return ""
            except Exception as e:
                logger.warning("[LLMClient] 第%d次调用：%s", attempt + 1, e)

            if attempt < _MAX_RETRIES - 1:
                time.sleep(_RETRY_INTERVAL)

        return ""
