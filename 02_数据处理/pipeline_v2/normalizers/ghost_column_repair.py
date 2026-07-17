"""
normalizers/ghost_column_repair.py
=====================================
Task #51-C：`LevelMatrixNormalizer._merge_ghost_level_columns` 的方向判定。

根因（Task #51-B 已确认，见 `文档/GBT43439_错误分类清单.md`）：那个函数把
"夹在两个等级列之间、表头为空或是 a) 的幽灵列"一律无条件往前（已出现过的
最近一个等级列）追加，没有任何"该往哪边追加更对"的判断信号。真实数据核实
（Task #51-C）发现方向不是固定的（不是"永远往前"也不是"永远往后"），必须
比较幽灵列两侧邻居的内容质量，而简单的长度/关键词启发式（`_content_quality`）
在多数真实案例上分辨不出差异（见聊天记录里的 `_content_quality` 分数对比）。

架构边界（用户 2026-07-10 拍板，不容更改）：
- Stage 2（`LevelMatrixNormalizer`/`normalize_batch`）本体不得直接调用 LLM，
  必须保持确定性、可复现。这个模块是一个独立、可选的判定层，不在默认调用
  链里——`_merge_ghost_level_columns` 只有显式收到 `direction_decisions`
  参数时才会采纳这里产出的判断，不传就是原来的"永远往前"行为。
- LLM 只做方向判断（分类：追加给左边还是右边），不允许自由改写正文——
  实际写回表格的文本仍然由 `_merge_columns` 的既有拼接逻辑生成（原文本
  + "\\n" + 幽灵列内容），LLM 给出的 corrected_target_text 只用于硬闸门
  的内容守恒校验，从不直接写回表格。
- 硬闸门先于置信度阈值：方向不可执行（no_change/uncertain/非法值）、
  目标格文本没变、内容大幅缩水，三条中任意一条不通过就拒绝，不看置信度。
- 决策带 source_hash 落盘（`ghost_column_source_hash` + `load/save_ghost_
  column_decision_cache`），同样输入命中缓存不重复调用 LLM，rebuild 模式
  可以只读缓存、不传 llm_client。

这一版只实现候选检测 + 闸门 + LLM 调用 + 缓存读写这几个独立可测的构件，
以及 `_merge_ghost_level_columns` 的可选注入点。是否要在 Stage 2 dispatcher
里默认接上 LLM，是一个单独、审慎的后续决定（镜像 Task #10a `candidate_
generator=None` 默认不接的先例，见 `repair/complex_table_damage.py`）。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def _cell_str(cell: Any) -> str:
    return str(cell).strip() if cell is not None else ""


def _content_length(text: str) -> int:
    """去空白后的字符数——用于内容守恒比较，跟
    `repair/complex_table_damage.py::_content_length` 同一套定义。"""
    return len(re.sub(r"\s+", "", text or ""))


# ── 候选检测（纯规则，不判断方向） ────────────────────────────────────────────


@dataclass
class GhostColumnCandidate:
    """规则识别出的结构候选：幽灵列夹在两个等级列之间，不含方向判断。"""

    ghost_col: int
    left_col: int
    right_col: int
    left_header: str
    right_header: str
    ghost_text: str
    left_text: str
    right_text: str
    row_label: str


def find_ghost_column_candidates(
    grid: list, canonical: list[str]
) -> list[GhostColumnCandidate]:
    """定位"幽灵列夹在两个等级列之间"的结构候选。

    位置判定逻辑跟 `LevelMatrixNormalizer._merge_ghost_level_columns` 现有的
    候选定位完全一致（同一套 first_level/last_level/level_positions 计算），
    区别只是这里不再把 target 硬编码成"前一列"，而是把左右两个邻居的信息
    都收集出来，交给下游的方向判定层决定。

    每个幽灵列只产出一个代表性候选——取第一条幽灵内容非空的数据行（真实
    GBT43439 受影响的表都是一个子域一行，多行时取第一条有内容的即可）。
    幽灵列在所有数据行都是空的，说明没有内容需要判断方向，不产出候选。
    """
    if not grid:
        return []

    header = [_cell_str(c) for c in grid[0]]
    level_positions = [
        i for i, h in enumerate(header)
        if _is_level_token(h) or h in canonical
    ]
    if len(level_positions) < 2:
        return []

    first_level, last_level = level_positions[0], level_positions[-1]
    level_pos_set = set(level_positions)
    data_rows = grid[1:]

    candidates: list[GhostColumnCandidate] = []
    for col_idx in range(first_level + 1, last_level):
        if col_idx in level_pos_set:
            continue

        left_col = max(pos for pos in level_positions if pos < col_idx)
        right_col = min(pos for pos in level_positions if pos > col_idx)

        for row in data_rows:
            ghost_text = _cell_str(row[col_idx]) if col_idx < len(row) else ""
            if not ghost_text:
                continue
            candidates.append(GhostColumnCandidate(
                ghost_col=col_idx,
                left_col=left_col,
                right_col=right_col,
                left_header=header[left_col],
                right_header=header[right_col],
                ghost_text=ghost_text,
                left_text=_cell_str(row[left_col]) if left_col < len(row) else "",
                right_text=_cell_str(row[right_col]) if right_col < len(row) else "",
                row_label=_cell_str(row[0]) if row else "",
            ))
            break

    return candidates


# `_is_level_token` 跟 `normalizers/level_matrix.py` 的判定逻辑必须一致——
# 候选检测要复用同一套"什么算等级列"的规则，否则两边会算出不同的
# level_positions，产生互相对不上的候选。直接复制而不是 import，避免这个
# 独立判定层反向依赖 level_matrix（依赖方向应该是 level_matrix → 本模块）。
_LEVEL_TOKEN_PATTERNS = [
    re.compile(r"^第?[一二三四五六七八九十]+级(?:[（(][^）)]*[）)])?$"),
    re.compile(r"^[Ll]\s*\d+$"),
    re.compile(r"^Level\s*\d+$", re.IGNORECASE),
    re.compile(r"^\d+\s*级$"),
    re.compile(r"^\d+$"),
]


def _is_level_token(text: str) -> bool:
    t = text.strip()
    return any(p.match(t) for p in _LEVEL_TOKEN_PATTERNS)


# ── 硬闸门 ────────────────────────────────────────────────────────────────

_GHOST_DIRECTION_CONSERVATION_HARD_FLOOR = 0.85
GHOST_DIRECTION_APPLY_THRESHOLD = 0.7

_ACTIONABLE_DIRECTIONS = {"left", "right"}


@dataclass
class GhostColumnDirectionDecision:
    """通过硬闸门的方向判定结果——只携带"往哪边合并"，不携带要写回表格的
    文本（写回文本仍由 `_merge_columns` 的既有拼接逻辑生成）。"""

    ghost_col: int
    target_col: int
    confidence: float
    reason: str = ""


@dataclass
class RejectedGhostColumnDirection:
    """未通过硬闸门（或压根没拿到可执行方向）的记录，供 unresolved 审计使用。"""

    ghost_col: int
    candidate: GhostColumnCandidate | None
    reason: str


def evaluate_ghost_column_direction(
    candidate: GhostColumnCandidate,
    decision: dict,
) -> GhostColumnDirectionDecision | RejectedGhostColumnDirection:
    """规则闸门：LLM 判断不直接写数据，落地与否只看这里的判定。

    校验（镜像 `repair/complex_table_damage.py::evaluate_reattach_candidate`
    的思路，去掉结构 span 校验——幽灵列合并从不改变行列结构，只改变目标格
    文本）：
    1. direction 必须是 left/right 之一——no_change/uncertain/非法值一律
       视为"模型判断不出方向"，不算候选生成器的错误；
    2. 目标格拼接后文本不能跟原文一字不差——防"假装拼接"；
    3. 拼接前后总字数（幽灵格 + 目标格，去空白）不能大幅缩水——防模型
       静默丢内容；
    4. 硬检查全部通过后，模型自评置信度和内容守恒比例各半算出
       combined_confidence，低于 GHOST_DIRECTION_APPLY_THRESHOLD 才最终
       拒绝——置信度检查放在内容检查之后，因为置信度本身也用到了
       conservation_ratio，需要先算出这个比例。
    """
    direction = decision.get("direction")
    if direction not in _ACTIONABLE_DIRECTIONS:
        return RejectedGhostColumnDirection(
            candidate.ghost_col, candidate, "direction_not_actionable"
        )

    target_col = candidate.left_col if direction == "left" else candidate.right_col
    original_target_text = (
        candidate.left_text if direction == "left" else candidate.right_text
    )
    corrected_target_text = decision.get("corrected_target_text") or ""

    if corrected_target_text.strip() == original_target_text.strip():
        return RejectedGhostColumnDirection(
            candidate.ghost_col, candidate, "target_unchanged_noop"
        )

    original_combined_len = (
        _content_length(candidate.ghost_text) + _content_length(original_target_text)
    )
    corrected_combined_len = _content_length(corrected_target_text)
    conservation_ratio = (
        corrected_combined_len / original_combined_len
        if original_combined_len > 0 else 1.0
    )
    if conservation_ratio < _GHOST_DIRECTION_CONSERVATION_HARD_FLOOR:
        return RejectedGhostColumnDirection(
            candidate.ghost_col, candidate, "content_loss_detected"
        )

    model_confidence = decision.get("confidence", 0.0)
    combined_confidence = round(
        (max(0.0, min(1.0, model_confidence)) + min(conservation_ratio, 1.0)) / 2,
        3,
    )
    if combined_confidence < GHOST_DIRECTION_APPLY_THRESHOLD:
        return RejectedGhostColumnDirection(
            candidate.ghost_col, candidate, "confidence_below_threshold"
        )

    return GhostColumnDirectionDecision(
        ghost_col=candidate.ghost_col,
        target_col=target_col,
        confidence=combined_confidence,
        reason=decision.get("reason") or "",
    )


# ── LLM 调用（候选生成器，默认不接进 Stage 2） ────────────────────────────────

_GHOST_DIRECTION_VALID = {"append_left", "append_right", "no_change", "uncertain"}


def _ghost_column_direction_prompt(candidate: GhostColumnCandidate) -> tuple[str, str]:
    """构造判断幽灵列归属方向的 system/user prompt。

    2026-07-13 真实数据验证记录：第一版 prompt（判断依据是"追加后读起来
    通不通顺"）在 3 个真实 GBT43439 案例上全部判断成跟现有 bug 一样的
    错误方向——因为幽灵列内容拼进错误的一侧，读起来往往也是通顺中文
    （两段本来就都是完整从句），"通顺"这个信号根本区分不出该往哪边拼。
    真正有效的信号是"哪一侧本身不完整/像残片"（词/句被从中截断、缺收尾
    标点、枚举编号跳号），这一版把判断依据显式换成这个，不再问模型
    "读起来顺不顺"。"""
    system = (
        "你是中文标准文档表格结构修复助手。PDF 解析工具在重建等级要求表格时，"
        "把某个等级列的内容错误地拆成了额外一列（幽灵列），这一列夹在两个"
        "真正的等级列之间，表头是空的或只是一个枚举标记（如 a)）。你会看到"
        "这个幽灵列的文本，以及它左右两个真正等级列的文本、表头名和所在行"
        "的名称。"
        "判断依据（重要，不要只判断"
        "拼接后读起来顺不顺——两侧单独看往往都是通顺的中文，这个信号区分不出"
        "方向）：这类等级要求表里，每一级的正确内容通常是一组完整的并列条款"
        "（如 a)…b)…c)… 或独立成句、有完整主谓宾和收尾标点的表述）。幽灵列"
        "内容本来属于左右两侧中的一侧，但被错误拆开了——你要判断左右两侧"
        "文本里，哪一侧本身是不完整/残缺的（比如在词或句子中间断开、缺少"
        "收尾的字或标点、枚举编号跳号或未收尾），幽灵列内容大概率就属于这"
        "一侧，用于补全它；另一侧如果已经是自洽、完整收尾的条款，就不需要"
        "幽灵列内容，即使拼上去语义也能读通，也不要选它。"
        "如果两侧都完整、或都残缺、无法判断哪侧更需要补全，回答 no_change 或"
        "uncertain，不要勉强给出一个方向。corrected_target_text 必须是追加"
        "后完整、真实、没有遗漏被选中那一侧原文任何内容的文本——不能只返回"
        "目标列原文不做任何改动。confidence 如实反映你对这次方向判断和拼接"
        "结果的把握程度，不要习惯性给高分。只返回 JSON，不要输出任何其他文字。"
    )
    user = json.dumps(
        {
            "row_label": candidate.row_label,
            "left_header": candidate.left_header,
            "right_header": candidate.right_header,
            "left_text": candidate.left_text,
            "ghost_text": candidate.ghost_text,
            "right_text": candidate.right_text,
            "response_format": {
                "direction": "append_left | append_right | no_change | uncertain",
                "corrected_target_text": "被选中的等级列追加幽灵列内容后的完整文本",
                "confidence": "0.0 到 1.0 之间的数字",
                "reason": "一句话说明判断依据",
            },
            "note": "direction 为 no_change/uncertain 时可以省略 corrected_target_text/confidence",
        },
        ensure_ascii=False,
    )
    return system, user


def _parse_ghost_column_direction_response(raw: str) -> dict | None:
    """解析 LLM 原始响应；解析失败/方向不合法/字段缺失/不可执行方向一律
    返回 None，交给上层维持 unresolved。"""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None

    direction = data.get("direction")
    if direction not in _GHOST_DIRECTION_VALID:
        return None
    if direction in ("no_change", "uncertain"):
        return None

    corrected_target_text = data.get("corrected_target_text")
    if not isinstance(corrected_target_text, str):
        return None

    confidence = data.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        return None
    if not (0.0 <= confidence <= 1.0):
        return None

    reason = data.get("reason")
    if not isinstance(reason, str):
        reason = ""

    return {
        "direction": "left" if direction == "append_left" else "right",
        "corrected_target_text": corrected_target_text,
        "confidence": float(confidence),
        "reason": reason,
    }


def generate_ghost_column_direction_via_llm(
    llm_client, candidate: GhostColumnCandidate
) -> dict | None:
    """对单个幽灵列候选调用一次 LLM，产出方向判断或 None。

    llm_client 只要求有跟 utils.llm_client.LLMClient.call() 同签名的
    call(system_prompt, user_prompt, expect_json=True) -> str 方法。
    """
    system, user = _ghost_column_direction_prompt(candidate)
    raw = llm_client.call(system, user, expect_json=True)
    return _parse_ghost_column_direction_response(raw)


# ── 可复现缓存 ────────────────────────────────────────────────────────────


def ghost_column_source_hash(document_id: str, candidate: GhostColumnCandidate) -> str:
    """决策缓存的 key——只纳入判断方向真正依赖的输入字段，跟
    `stages/stage8_6_exam_pack_builder.py::_source_hash` 同一套设计。"""
    payload = {
        "document_id": document_id,
        "left_header": candidate.left_header,
        "right_header": candidate.right_header,
        "left_text": candidate.left_text,
        "ghost_text": candidate.ghost_text,
        "right_text": candidate.right_text,
        "row_label": candidate.row_label,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def load_ghost_column_decision_cache(path: Path) -> dict[str, dict]:
    """文件不存在或内容损坏一律返回空缓存——不让缓存读取失败中断整条链路。"""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def save_ghost_column_decision_cache(path: Path, cache: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


# ── 候选标注 + 人工确认（2026-07-13 架构调整） ───────────────────────────────
#
# 真实数据验证（3 个真实 GBT43439 案例，两轮 prompt 迭代）证明"闸门通过 +
# 高置信度"不能当成自动落地的充分条件：第二版 prompt 也只对了 2/3，第 3
# 个案例（#16/#17）模型在 reason 里已经正确识别出哪一侧残缺，却在同一段
# 推理里又绕回错误方向，置信度还高达 0.925——这不是"置信度阈值设低了"能
# 解决的问题，是方向判断本身不稳定。跟 Task #10a 的教训一致（真实数据
# 验证下来，8 个诊断发现里也只有 1 个安全到能自动应用）。
#
# 因此 evaluate_ghost_column_direction 通过硬闸门的结果不再直接可用——
# 必须先落盘成 status="proposed" 的候选，等人工确认（对应
# `文档/GBT43439_错误分类清单.md` 里"候选标注"这条），只有 status=
# "confirmed" 的缓存条目才能变成喂给 `LevelMatrixNormalizer._merge_ghost_
# level_columns` 的 direction_decisions。resolve_confirmed_direction_
# decisions 是这条红线的唯一合法入口——直接读 evaluate_ghost_column_
# direction 的返回值往 direction_decisions 里塞，绕过了这一步，是不允许的。


def proposed_cache_entry(decision: GhostColumnDirectionDecision) -> dict:
    """把通过硬闸门的方向判定包装成待人工确认的缓存记录。"""
    return {
        "status": "proposed",
        "target_col": decision.target_col,
        "confidence": decision.confidence,
        "reason": decision.reason,
    }


def resolve_confirmed_direction_decisions(
    document_id: str,
    candidates: list[GhostColumnCandidate],
    cache: dict[str, dict],
) -> dict[int, GhostColumnDirectionDecision]:
    """只从缓存里挑出人工已确认（status=="confirmed"）的条目，转成可以喂给
    `_merge_ghost_level_columns` 的 direction_decisions。status 是
    "proposed"（LLM+闸门刚产出、还没人看过）或缓存里压根没有这个
    source_hash，一律不采纳。"""
    resolved: dict[int, GhostColumnDirectionDecision] = {}
    for candidate in candidates:
        key = ghost_column_source_hash(document_id, candidate)
        entry = cache.get(key)
        if not entry or entry.get("status") != "confirmed":
            continue
        resolved[candidate.ghost_col] = GhostColumnDirectionDecision(
            ghost_col=candidate.ghost_col,
            target_col=entry["target_col"],
            confidence=entry.get("confidence", 0.0),
            reason=entry.get("reason", ""),
        )
    return resolved
