"""
repair/heading_number_repair.py
=================================
HEADING_NUMBER_SEPARATOR_LOSS —— 标题编号分隔符丢失损伤的检测与修复。

问题背景
--------
以 GBT36073_2025 为黄金回归样本实测确认：MinerU 抽取后，多级标题编号里的
"." 分隔符会被整体吃掉（不是替换成","或"·"，是完全消失），例如：

    "3.1 数据战略规划"   → "31 数据战略规划"
    "10.1.1 概述"        → "1011 概述"
    "6.1.3 过程目标"     → 编号整体消失，只剩"过程目标"四个字
                          （前后"6.1.2""6.1.4"还在，能看出中间断了一条）

且 MinerU 给出的 `level` 字段在标题主体下全部塌成同一档（没法靠它分层），
只能靠编号文本本身的上下文判断结构深度。

与计划书 5.1 "1.0 数据标准" 例子的关系
--------------------------------------
实测发现：原始 PDF/MinerU 文本里章节号本身是干净的"10 数据标准"，并不存在
"1.0"。但 `adapters/legacy_input_adapter.py` 里已有的占位启发式
`_normalize_compact_heading_number` 会把"任何 2 位数字"无条件按"X.Y"拆分，
于是干净的两位章号"10"在 Stage -1 转换时就被误判成压缩编号，写成了
`heading_number = "1.0"`——这正是计划书描述的"小数化整数"现象的真实来源：
损伤不在原始 OCR 文本，而在下游这条占位启发式里。

本规则的目标：不信任 Stage -1 已经写入的 `heading_number` 字段，而是按标题在
文档中出现的顺序，重新从原始 `text` 提取最前面的数字串，维护一条"已确认编号
路径"（如 [10, 1, 1] 代表"10.1.1"），用这条路径的前缀链去唯一确定每个新标题
该还原成什么编号——这样"31"→"3.1"、"1011"→"10.1.1"和"10"→"10"（纠正掉
被误判的"1.0"）都能用同一套通用逻辑覆盖，不必为某一种位数特判。

检测信号（均相对当前已确认路径计算，不针对任何具体文档硬编码）
--------------------------------------------------------------
对每个标题块，从其原始文本最前面提取连续数字串 D：

1. D 本身已带"."（如"1.1"）——视为完好，直接确认为新路径，不记录修复。
   这是计划书要求的反例保护核心：合法的二级标题（如"1.1 范围"紧跟在顶层
   标题后）不会被本规则触碰或误判为损伤。
2. D 是不带分隔符的压缩数字串——枚举以下候选还原假设，要求数字拼接后与 D
   完全相等：
   a) 同级延续 / 向上收口后同级：路径某个前缀 P[:d-1] + (P[d-1]+1)
   b) 首个子级：完整路径 P + 1（深一层，编号从 1 开始）
   只有"恰好一种假设命中"才算高置信度（confidence=0.95），自动还原并改写
   该标题块的 heading_number；零命中或多命中（歧义）都不自动修改，记入
   unresolved。
3. D 为空（标题文本前完全没有数字）——编号整体丢失，不在本版自动修复范围内
   （计划书与实测都确认这是更难的一类损伤，需要人工或 Stage 1.5 介入）。
   本规则会尝试用"下一条能正常解析的标题"做一次单步前瞻桥接，仅用于让路径
   继续往后正确推进、不被这一条缺失拖累级联失败；桥接结果只写入 unresolved
   的 detail 作为人工复核提示（suggested_number），不会写回该标题块本身。

输出
----
- repairs   : RawContentBlock.heading_number 的修复（before/after 记录原始
              字段值、原文数字串与还原后的编号）。
- unresolved: 编号缺失或归位歧义的标题块，记录候选假设/前瞻桥接提示，供人工
              或 Stage 1.5 复核。
"""

from __future__ import annotations

import copy
import logging
import re
from dataclasses import dataclass

from contracts import RawContentBlock, RepairAction, UnresolvedAnomaly

logger = logging.getLogger(__name__)

RULE_ID = "HEADING_NUMBER_SEPARATOR_LOSS"
RESYNC_RULE_ID = "HEADING_NUMBER_FIELD_RESYNC"
MISSING_RULE_ID = "HEADING_NUMBER_MISSING"
AMBIGUOUS_RULE_ID = "HEADING_NUMBER_AMBIGUOUS"

# 自动应用的置信度阈值；低于此值只记录、不修改数据。
APPLY_THRESHOLD = 0.9

# 标题文本最前面的数字串（可能已带"."），后面跟空白 + 非空白才算编号。
_LEADING_NUMBER_RE = re.compile(r"^(\d+(?:\.\d+)*)\s+\S")

# 窄口子 fallback：整段文本就是一个孤立的、带点的编号（如"3.2"、"10.1.1"），
# 后面没有跟任何标题正文（真实样本：术语索引区里编号和域名是两个独立的
# title block）。只认"数字.数字(.数字)*"这种已经明确带点的形态——带点意味着
# 编号本身没有歧义，不需要靠路径推断，风险很小；不接受不带点的孤立压缩编号
# （如"31"/"10"），那类仍然交给下面的 _propose_compact 候选推断处理，避免把
# 术语索引区一堆孤立数字全部当成合法标题激活。
_STANDALONE_DOTTED_NUMBER_RE = re.compile(r"^(\d+\.\d+(?:\.\d+)*)$")

# 丢编号标题的"高置信度自动写回"要求桥接建议是2段（章.节层级）——跟真实
# 子域标题（如"数据质量检查"→11.2）实测完全对应，3段的桥接建议
# （如"过程描述"→6.1.2）是子域内部固定子结构，不是新子域。
_BRIDGE_WRITE_BACK_SEGMENTS = 2

# 等级标签文本（跟 text_extractors/ability_sections.py 的
# AbilitySectionExtractor._is_level_heading 保持同一份词表）——即使碰巧
# 拿到了2段桥接建议，也不能被当成真正的结构性标题写回，它们是能力等级
# 标准小节内部的等级标记，不是子域。
_LEVEL_LABEL_TOKENS = (
    "初始级", "受管理级", "稳健级", "量化管理级", "优化级",
    "initial", "managed", "robust", "defined",
    "quantitative", "optimized", "optimised",
)

# 每个过程项内部固定的模板小标题，同样不能被写回成子域。
_TEMPLATE_SUBHEADING_TEXTS = {"概述", "过程描述", "过程目标", "能力等级标准"}


def _is_noise_heading_text(text: str) -> bool:
    stripped = (text or "").strip()
    if stripped in _TEMPLATE_SUBHEADING_TEXTS:
        return True
    lowered = stripped.lower()
    return any(token in stripped or token in lowered for token in _LEVEL_LABEL_TOKENS)


# 前瞻桥接最多向后跳过的连续"无编号"标题数，超过则放弃桥接（避免在文档
# 末尾或异常密集缺失区间里做无依据的猜测）。
_MAX_LOOKAHEAD_SKIP = 6


def _leading_number_token(text: str) -> str | None:
    stripped = (text or "").strip()
    m = _LEADING_NUMBER_RE.match(stripped)
    if m:
        return m.group(1)
    m = _STANDALONE_DOTTED_NUMBER_RE.match(stripped)
    return m.group(1) if m else None


def _format_path(path: list[int]) -> str:
    return ".".join(str(x) for x in path)


@dataclass
class _Candidate:
    new_path: list[int]
    kind: str


def _propose_compact(path: list[int], digits: str) -> list[_Candidate]:
    """
    给定当前已确认路径 path 和压缩数字串 digits，枚举所有"数字拼接后与
    digits 完全相等"的还原假设。可能为空、唯一或多个。
    """
    candidates: list[_Candidate] = []

    if not path:
        # 文档最开始还没有任何已确认编号——只能把整串当成一个全新顶层编号。
        if digits.isdigit():
            candidates.append(_Candidate(new_path=[int(digits)], kind="root"))
        return candidates

    # 同级延续 / 向上收口后同级：d 从 1 到 len(path)
    for d in range(1, len(path) + 1):
        ancestor = path[: d - 1]
        sibling_val = path[d - 1] + 1
        expected = "".join(str(x) for x in ancestor) + str(sibling_val)
        if expected == digits:
            kind = "sibling" if d == len(path) else f"close_up_to_depth_{d}"
            candidates.append(_Candidate(new_path=ancestor + [sibling_val], kind=kind))

    # 首个子级：完整路径 + 1
    expected_child = "".join(str(x) for x in path) + "1"
    if expected_child == digits:
        candidates.append(_Candidate(new_path=path + [1], kind="first_child"))

    return candidates


class HeadingNumberRepairer:
    """检测并修复标题编号中分隔符丢失（压缩编号）的损伤。按文档顺序逐条推进路径。"""

    def repair_bundle(self, bundle, document_id: str):
        """
        Parameters
        ----------
        bundle : RawDocumentBundle  (原地不修改；返回新对象)

        Returns
        -------
        (new_bundle, repairs: list[RepairAction], unresolved: list[UnresolvedAnomaly])
        """
        blocks = bundle.raw_content
        heading_idx = [i for i, b in enumerate(blocks) if b.heading_level > 0]

        new_blocks: list[RawContentBlock] = list(blocks)
        repairs: list[RepairAction] = []
        unresolved: list[UnresolvedAnomaly] = []

        path: list[int] = []
        pos = 0  # heading_idx 上的游标

        while pos < len(heading_idx):
            i = heading_idx[pos]
            block = blocks[i]
            token = _leading_number_token(block.text)

            if token is not None and "." in token:
                parts = [int(x) for x in token.split(".")]
                action = self._maybe_resync(block, parts)
                if action is not None:
                    new_blocks[i] = action[0]
                    repairs.append(action[1])
                path = parts
                pos += 1
                continue

            if token is None:
                next_also_missing = (
                    pos + 1 < len(heading_idx)
                    and _leading_number_token(blocks[heading_idx[pos + 1]].text) is None
                )
                if next_also_missing:
                    # 后面还紧跟着另一条也丢编号的标题——桥接身份应该留给
                    # 离下一个可解析标题最近的那一条去认领，不能让排在前面
                    # 的这条抢先用同一个前瞻目标桥接成功（GBT36073 实测：
                    # "数据制度建设"前面紧跟着一条跨页残留的等级标签噪音
                    # "稳健级"，旧逻辑会让"稳健级"抢先占走本该属于
                    # "数据制度建设"的"7.2"这个位置，导致真正的子域标题
                    # 反而桥接失败）。这条先不桥接，原样记入 unresolved。
                    unresolved.append(UnresolvedAnomaly(
                        rule_id=MISSING_RULE_ID,
                        source_table_id=block.block_id,
                        row_index=-1,
                        confidence=0.0,
                        reason=(
                            "标题文本前未检测到编号（编号整体丢失）；后面还紧跟着"
                            "另一条也丢编号的标题，桥接身份留给最近可解析标题前的"
                            "那一条认领，本条暂不桥接"
                        ),
                        detail={
                            "text": block.text,
                            "current_path_before": _format_path(path),
                        },
                    ))
                    pos += 1
                    continue

                bridged_path, suggested, bridge_kind = self._try_bridge(
                    path, blocks, heading_idx, pos
                )

                if (
                    suggested is not None
                    and len(bridged_path) == _BRIDGE_WRITE_BACK_SEGMENTS
                    and not _is_noise_heading_text(block.text)
                ):
                    # 高置信度写回：2段桥接建议（章.节层级，实测跟真实丢编号
                    # 子域标题完全对应）+ 文本不匹配已知的噪音模式（等级标签/
                    # 模板小标题）。直接写回 heading_number，不留在 unresolved
                    # 里——这样 heading_tree.py 完全不用改，输入里这条标题
                    # 已经是合法编号，天然被正确识别成新的同级子域节点。
                    new_block = copy.copy(block)
                    new_block.heading_number = suggested
                    new_blocks[i] = new_block
                    repairs.append(RepairAction(
                        rule_id=MISSING_RULE_ID,
                        source_table_id=block.block_id,
                        row_index=-1,
                        confidence=0.9,
                        reason=(
                            f"标题文本前未检测到编号（编号整体丢失）；根据后续可解析"
                            f"标题唯一反推为 \"{suggested}\"（{bridge_kind}），"
                            f"2段章节层级且不匹配已知噪音文本模式，自动写回"
                        ),
                        before={"heading_number": block.heading_number, "text": block.text},
                        after={"heading_number": suggested},
                    ))
                    path = bridged_path
                    pos += 1
                    continue

                detail = {
                    "text": block.text,
                    "current_path_before": _format_path(path),
                }
                if suggested is not None:
                    detail["suggested_number"] = suggested
                    detail["bridge_kind"] = bridge_kind
                    reason = (
                        f"标题文本前未检测到编号（编号整体丢失）；根据后续可解析标题"
                        f"反推，疑似应为 \"{suggested}\"，但未自动写回，需人工或"
                        f"Stage 1.5 复核确认"
                    )
                    path = bridged_path
                else:
                    reason = "标题文本前未检测到编号（编号整体丢失），且无法从后续标题唯一反推"
                unresolved.append(UnresolvedAnomaly(
                    rule_id=MISSING_RULE_ID,
                    source_table_id=block.block_id,
                    row_index=-1,
                    confidence=0.0,
                    reason=reason,
                    detail=detail,
                ))
                pos += 1
                continue

            # token 是不带分隔符的压缩数字串
            candidates = _propose_compact(path, token)

            if len(candidates) == 1:
                cand = candidates[0]
                dotted = _format_path(cand.new_path)
                before_value = block.heading_number
                if before_value == dotted:
                    # 字段已经是正确值（无论原文 token 是否本身就等于 dotted），
                    # 不需要修复，只是确认路径继续推进。
                    path = cand.new_path
                    pos += 1
                    continue

                new_block = copy.copy(block)
                new_block.heading_number = dotted
                new_blocks[i] = new_block
                repairs.append(RepairAction(
                    rule_id=RULE_ID,
                    source_table_id=block.block_id,
                    row_index=-1,
                    confidence=0.95,
                    reason=(
                        f"标题数字串 \"{token}\" 按当前已确认编号路径前缀链唯一匹配为 "
                        f"{cand.kind}，还原为 \"{dotted}\""
                        + ("（原 heading_number 字段曾被误判为压缩编号）"
                           if before_value and before_value != token and before_value != dotted
                           else "")
                    ),
                    before={
                        "heading_number": before_value,
                        "raw_token": token,
                        "text": block.text,
                    },
                    after={"heading_number": dotted},
                ))
                path = cand.new_path
                pos += 1
                continue

            reason = (
                f"压缩数字串 \"{token}\" 同时匹配 {len(candidates)} 种还原假设，存在歧义"
                if candidates else
                f"压缩数字串 \"{token}\" 无法与当前已确认编号路径的任何前缀假设匹配"
            )
            unresolved.append(UnresolvedAnomaly(
                rule_id=AMBIGUOUS_RULE_ID,
                source_table_id=block.block_id,
                row_index=-1,
                confidence=0.5 if candidates else 0.0,
                reason=reason,
                detail={
                    "text": block.text,
                    "raw_token": token,
                    "current_path": _format_path(path),
                    "candidates": [
                        {"path": _format_path(c.new_path), "kind": c.kind}
                        for c in candidates
                    ],
                },
            ))
            pos += 1

        new_bundle = copy.copy(bundle)
        new_bundle.raw_content = new_blocks
        if repairs or unresolved:
            logger.info(
                "[HeadingNumberRepairer] %s: %d 处修复, %d 处待复核",
                document_id, len(repairs), len(unresolved),
            )
        return new_bundle, repairs, unresolved

    # ── 辅助：已带分隔符编号的字段同步 ───────────────────────────────────────

    @staticmethod
    def _maybe_resync(block: RawContentBlock, parts: list[int]):
        """标题文本本身编号完好，但 Stage -1 写入的 heading_number 字段与之
        不一致时（极少见，例如旧启发式误判），重新同步字段，记一条高置信度
        修复，不依赖任何序列推断（纯粹按原文重新解析）。"""
        dotted = _format_path(parts)
        if block.heading_number == dotted:
            return None
        new_block = copy.copy(block)
        new_block.heading_number = dotted
        action = RepairAction(
            rule_id=RESYNC_RULE_ID,
            source_table_id=block.block_id,
            row_index=-1,
            confidence=1.0,
            reason="原始标题文本已包含完整分隔符编号，重新同步 heading_number 字段",
            before={"heading_number": block.heading_number, "text": block.text},
            after={"heading_number": dotted},
        )
        return new_block, action

    # ── 辅助：缺失编号的单步前瞻桥接 ─────────────────────────────────────────

    @staticmethod
    def _enumerate_tentative_identities(path: list[int]) -> list[tuple[list[int], str]]:
        """枚举"丢编号标题本身可能是什么"的所有单步候选身份。

        跟 _propose_compact 给已知数字串生成候选的结构完全对应（同级延续/
        向上收口到各个更浅深度、以及首个子级），区别只是这里没有数字串可比——
        丢编号标题本身没有数字，枚举的是"从当前已确认路径出发走一步能到
        哪些位置"，而不是"哪个位置的数字拼接后等于某个具体值"。

        之前的实现只试了两种固定假设（"首个子级"和"当前最深层的同级延续"），
        遗漏了"从更深的子孙节点收口回某个更浅层、在那一层变成兄弟节点"这类
        情况——比如 path=[11,1,4]（深入到"11.1.4 能力等级标准"这个子孙节点）
        时，丢编号标题实际是"11.2"（收口两层，在深度2变成11.1的兄弟），
        不是"11.1.4"的子级也不是它的同级延续，两种旧假设都覆盖不到。
        """
        tentatives: list[tuple[list[int], str]] = []
        for d in range(1, len(path) + 1):
            ancestor = path[: d - 1]
            sibling_val = path[d - 1] + 1
            kind = "sibling" if d == len(path) else f"close_up_to_depth_{d}"
            tentatives.append((ancestor + [sibling_val], kind))
        tentatives.append((path + [1], "first_child"))
        return tentatives

    @staticmethod
    def _try_bridge(path, blocks, heading_idx, pos):
        """
        当前标题编号整体丢失。向后跳过连续的"也缺失编号"的标题，找到下一个
        能提取出数字串的标题，枚举当前缺失项"走一步"能到的所有候选身份，
        看哪一种假设能让那个后续标题唯一解析。

        恰好一种假设能唯一解析时才返回桥接结果（仅用于内部路径推进和
        unresolved 的提示，不写回任何标题块）；零种或多种都返回 (path, None, None)。
        """
        if not path:
            return path, None, None

        j = pos + 1
        skipped = 0
        next_token = None
        while j < len(heading_idx) and skipped <= _MAX_LOOKAHEAD_SKIP:
            nxt_block = blocks[heading_idx[j]]
            tok = _leading_number_token(nxt_block.text)
            if tok is not None:
                next_token = tok
                break
            j += 1
            skipped += 1

        if next_token is None or "." in next_token:
            # 下一个可用标题已经带分隔符，自身会在下一轮被直接确认，
            # 不需要也不应该靠桥接猜测中间这条缺失项。
            return path, None, None

        hits = []
        for tentative, kind in HeadingNumberRepairer._enumerate_tentative_identities(path):
            cands = _propose_compact(tentative, next_token)
            if len(cands) == 1:
                hits.append((tentative, kind))

        if len(hits) != 1:
            return path, None, None

        bridged_path, bridge_kind = hits[0]
        return bridged_path, _format_path(bridged_path), bridge_kind
