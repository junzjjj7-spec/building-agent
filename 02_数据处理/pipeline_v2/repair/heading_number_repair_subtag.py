"""
repair/heading_number_repair_subtag.py
========================================
SUBSCRIPT_HEADING_NUMBER_DAMAGE —— 标题编号被 <sub> 标签污染的检测与修复。

问题背景
--------
以 GBT36073_2025 实测确认：MinerU 3.4.0 把 PDF 里字号偏小的分隔符
（"."/"．"/"·"）误识别成了下标，输出成 <sub>.</sub> 这样的标签片段，
夹在标题编号数字中间，例如：

    "3<sub>.</sub>2"                              → 应还原为编号 "3.2"
    "10<sub>.</sub>1<sub>.</sub>1"                → 应还原为编号 "10.1.1"

这类文本因为编号数字之间夹了标签，`HeadingNumberRepairer` 的
`_LEADING_NUMBER_RE`（要求编号紧跟在文本最前面、纯数字+点号）匹配不到，
会被当成"编号整体丢失"处理，比实际情况更严重。

本规则只做一件事：识别"标题最前面，由数字串和 <sub>[.．·]</sub> 分隔符
交替组成"的前缀片段，把其中的 <sub> 标签剥掉、分隔符规范成"."，
还原出干净的 heading_number。不做全局 HTML 清洗，不处理编号 block 和
域名 block 的合并（如果编号后面紧跟的域名文本是独立的另一个 title
block，这一版不管）。

保护边界
--------
"优化级"这类等级标签也会被同样的 <sub> 污染波及，例如：

    "<sub>)</sub> 第 级<sub>,</sub>优化级<sub>:</sub>"

这类文本前面根本没有数字（连字母编号"c"本身都在这次损伤里丢了，只剩
标点残留），本规则的前缀匹配天然覆盖不到，不会生造出一个 heading_number。

输出
----
- repairs   : RawContentBlock.heading_number 的修复（before/after 记录
              原始字段值、修复后的编号）。
- unresolved: 本规则当前版本不产生 unresolved（匹配不上就原样跳过，交给
              HeadingNumberRepairer 或后续 Stage 1.5 处理）。
"""

from __future__ import annotations

import copy
import logging
import re

from contracts import RawContentBlock, RepairAction, UnresolvedAnomaly

logger = logging.getLogger(__name__)

RULE_ID = "SUBSCRIPT_HEADING_NUMBER_DAMAGE"

# 标题最前面：数字串和 <sub>分隔符</sub> 交替出现的前缀片段。
# 分隔符字符只认 . ． · 这三种，不认其它 <sub> 内容（比如 ")" "," ":"），
# 这正是"优化级"污染样本不会被本规则命中的原因。
_LEADING_SUBTAG_RE = re.compile(r"^(?:\d+|<sub>[.．·]</sub>)+")
_SUBTAG_SEP_RE = re.compile(r"<sub>[.．·]</sub>")
_CLEAN_NUMBER_RE = re.compile(r"^\d+(\.\d+)*$")


def _extract_subtag_damaged_number(text: str) -> tuple[str, str] | None:
    """返回 (还原后的编号, 还原后的完整文本)；不匹配/不需要修复时返回 None。

    只重写命中的编号前缀片段，后面跟着的文本原样保留——不做全局 HTML 清洗，
    也不假设编号后面一定紧跟着域名文本（真实数据里编号和域名常常是两个
    独立的 title block，这一版不处理合并）。
    """
    stripped = (text or "").strip()
    match = _LEADING_SUBTAG_RE.match(stripped)
    if not match:
        return None
    candidate = match.group(0)
    if "<sub>" not in candidate:
        # 没有 <sub> 污染的纯数字前缀不属于本规则处理范围
        # （可能是干净编号，也可能是 HeadingNumberRepairer 该管的压缩编号）。
        return None
    cleaned = _SUBTAG_SEP_RE.sub(".", candidate)
    if not _CLEAN_NUMBER_RE.match(cleaned):
        return None
    repaired_text = cleaned + stripped[match.end():]
    return cleaned, repaired_text


class SubscriptHeadingNumberRepairer:
    """检测并修复标题编号中 <sub> 标签污染分隔符的损伤。"""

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
        new_blocks: list[RawContentBlock] = list(blocks)
        repairs: list[RepairAction] = []
        unresolved: list[UnresolvedAnomaly] = []

        for i, block in enumerate(blocks):
            if block.heading_level <= 0:
                continue

            result = _extract_subtag_damaged_number(block.text)
            if result is None:
                continue
            dotted, repaired_text = result
            if block.heading_number == dotted and block.text == repaired_text:
                continue

            new_block = copy.copy(block)
            new_block.heading_number = dotted
            # text 也要一并规范化，不能只改 heading_number 字段——下游的
            # HeadingNumberRepairer 按自己的设计原则不信任 heading_number
            # 字段，永远从 text 重新解析编号，只改字段不改 text 的话，
            # 它会再次从（仍被污染的）text 里解析失败，重复报一次
            # "编号整体丢失"的假阳性 unresolved。
            new_block.text = repaired_text
            new_blocks[i] = new_block
            repairs.append(RepairAction(
                rule_id=RULE_ID,
                source_table_id=block.block_id,
                row_index=-1,
                confidence=0.95,
                reason=(
                    f"标题编号前缀被 <sub> 标签污染，还原为 \"{dotted}\""
                ),
                before={"heading_number": block.heading_number, "text": block.text},
                after={"heading_number": dotted, "text": repaired_text},
            ))

        new_bundle = copy.copy(bundle)
        new_bundle.raw_content = new_blocks
        if repairs:
            logger.info(
                "[SubscriptHeadingNumberRepairer] %s: %d 处修复",
                document_id, len(repairs),
            )
        return new_bundle, repairs, unresolved
