"""
utils/text_signals.py
======================
跨 repair / Stage 1 / Builder 复用的文本质量信号。
不针对任何具体文档，只看字符构成。
"""

from __future__ import annotations

import re

# 含至少一个中文字符（CJK 统一表意文字 + 扩展A区）
HAS_CJK = re.compile(r"[一-鿿㐀-䶿]")


def is_garbled_name(text: str) -> bool:
    """
    True 当 text 非空但不含任何中文字符——
    这是 OCR 把汉字吃掉、只剩符号/数字/拉丁字母的典型症状。
    与 repair.table_structure_repair.GarbledCellDetector 使用同一信号，
    这里独立暴露出来供 Builder / Stage 1 在不依赖 Stage -0.5 输出的
    情况下就地判断。
    """
    cleaned = (text or "").strip()
    return bool(cleaned) and not HAS_CJK.search(cleaned)


# ── 题目表（question_option_table）单元格解析 ──────────────────────────────
# 抽出来给 Stage 4（WeightedIndicatorBuilder，构建时持久化进 canonical
# model）和 Stage 7（stage7_blueprint_builder，离开 canonical model 时的
# 兜底回退）共用，避免两处各写一份、行为悄悄分叉。

_CHECKBOX_SPLIT_RE = re.compile(r"[☐□]")


def split_checkbox_options(raw: str) -> tuple[str, list[str]]:
    """把"题目正文☐选项1☐选项2"拆成 (题目正文, [选项1, 选项2, ...])。"""
    parts = [part.strip() for part in _CHECKBOX_SPLIT_RE.split(raw or "") if part.strip()]
    if not parts:
        return "", []
    if len(parts) == 1:
        return parts[0], []
    return parts[0], parts[1:]


def classify_option_type(raw: str) -> str:
    """从"选项类型"/"题型"列的原文（如"多选"）识别成通用题型代码。"""
    text = str(raw or "").strip()
    if "多选" in text:
        return "multi_choice"
    if "单选" in text:
        return "single_choice"
    return "unknown"


def question_sequence_id(raw_sequence: str, fallback_index: int) -> str:
    """从"序号"列原文（可能混了其他字符）里提取数字，生成 "Q01" 这样的 ID；
    提不出数字时用调用方给的兜底序号。"""
    match = re.search(r"\d+", str(raw_sequence or ""))
    if match:
        return f"Q{int(match.group(0)):02d}"
    return f"Q{fallback_index:02d}"
