"""
Stage 5 normalizer: LLM-assisted wording cleanup for criteria banks.

This is a derived layer over criteria_bank.yaml. It never mutates canonical
source text and falls back to atomic_text whenever normalization is unavailable
or unsafe.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
from typing import Any


_SYSTEM_PROMPT = """你是标准条文清洗助手。
任务：把给定的标准要求改写成更适合评估使用的简洁中文问题。
要求：
1. 只做去噪、修标点、修明显 OCR 错字和问句化。
2. 不得扩展标准原意，不得增加原文没有的对象、条件、范围或证据要求。
3. 不确定的内容保守保留。
4. 只返回 JSON：{"normalized_text": "..."}。
"""


@dataclass
class NormalizationStats:
    total_count: int = 0
    normalized_count: int = 0
    fallback_count: int = 0
    skipped_count: int = 0
    batch_limit: int | None = None


class CriteriaNormalizer:
    def __init__(
        self,
        llm_client: Any | None,
        enabled: bool = True,
        max_items: int | None = None,
        force: bool = False,
    ):
        self._llm = llm_client
        self._enabled = enabled and llm_client is not None
        self._max_items = max_items
        self._force = force

    def normalize(self, criteria_bank: dict[str, Any]) -> dict[str, Any]:
        bank = deepcopy(criteria_bank)
        criteria = bank.get("criteria", [])
        stats = NormalizationStats(
            total_count=len(criteria),
            batch_limit=self._max_items,
        )

        if not self._enabled:
            for item in criteria:
                self._fallback(item, "skipped", "llm_not_configured")
                stats.skipped_count += 1
            self._write_meta(bank, "skipped", stats)
            return bank

        attempted_count = 0
        limit_reached = False
        for item in criteria:
            atomic_text = str(item.get("atomic_text") or "").strip()
            existing = str(item.get("normalized_text") or "").strip()
            if existing and not self._force:
                item["normalization_status"] = "already_normalized"
                item["normalization_error"] = ""
                stats.skipped_count += 1
                continue

            if self._max_items is not None and attempted_count >= self._max_items:
                self._fallback(item, "skipped", "batch_limit_reached")
                stats.skipped_count += 1
                limit_reached = True
                continue

            attempted_count += 1
            normalized_text, error = self._normalize_one(atomic_text)
            if error:
                self._fallback(item, "fallback", error)
                stats.fallback_count += 1
                continue

            item["normalized_text"] = normalized_text
            item["normalization_status"] = "normalized"
            item["normalization_error"] = ""
            stats.normalized_count += 1

        self._write_meta(bank, "partial" if limit_reached else "completed", stats)
        return bank

    def _normalize_one(self, atomic_text: str) -> tuple[str, str]:
        if not atomic_text:
            return atomic_text, "empty_atomic_text"

        try:
            response = self._llm.call(
                _SYSTEM_PROMPT,
                self._build_user_prompt(atomic_text),
                expect_json=True,
            )
        except Exception as exc:
            return atomic_text, str(exc)

        if not response:
            return atomic_text, "empty_llm_response"

        try:
            payload = json.loads(response)
        except json.JSONDecodeError:
            return atomic_text, "invalid_llm_json"

        normalized_text = str(payload.get("normalized_text") or "").strip()
        if not normalized_text:
            return atomic_text, "empty_normalized_text"
        if self._is_suspicious(atomic_text, normalized_text):
            return atomic_text, "suspicious_normalized_text"

        return normalized_text, ""

    @staticmethod
    def _build_user_prompt(atomic_text: str) -> str:
        return (
            "请清洗并问句化下面这条标准要求，保留原意。\n"
            f"原子要求：{atomic_text}"
        )

    @staticmethod
    def _is_suspicious(atomic_text: str, normalized_text: str) -> bool:
        if len(normalized_text) < 4:
            return True
        if len(atomic_text) >= 10 and len(normalized_text) < max(4, len(atomic_text) // 5):
            return True
        return False

    @staticmethod
    def _fallback(item: dict[str, Any], status: str, error: str) -> None:
        item["normalized_text"] = str(item.get("atomic_text") or "")
        item["normalization_status"] = status
        item["normalization_error"] = error

    @staticmethod
    def _write_meta(
        bank: dict[str, Any],
        status: str,
        stats: NormalizationStats,
    ) -> None:
        meta = bank.setdefault("meta", {})
        meta["normalization"] = {
            "status": status,
            "total_count": stats.total_count,
            "normalized_count": stats.normalized_count,
            "fallback_count": stats.fallback_count,
            "skipped_count": stats.skipped_count,
        }
        if stats.batch_limit is not None:
            meta["normalization"]["batch_limit"] = stats.batch_limit


def normalize_criteria_bank(
    criteria_bank: dict[str, Any],
    normalizer: CriteriaNormalizer | None = None,
) -> dict[str, Any]:
    if normalizer is None:
        return criteria_bank
    return normalizer.normalize(criteria_bank)
