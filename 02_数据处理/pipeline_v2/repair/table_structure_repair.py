"""
repair/table_structure_repair.py
==================================
CROSS_PAGE_MERGE_SPLIT —— 跨页表格行合并损伤的检测与修复。

问题背景
--------
矩阵类表格（level_requirement_matrix 等）在跨页时，上游展平工具有时会把
"上一页最后一条记录"和"下一页第一条记录"拼成同一个 grid_data 行，例如：

    源表（PDF 中是两条独立记录）：
        工艺设计   | ...工艺设计相关的四级描述...
        营销管理*  | ...营销管理相关的四级描述...

    展平后（损伤后的单条记录）：
        工艺设计营销管理*  | ...工艺设计描述。...营销管理描述。...（每级都拼了两句）

这不是该标准的设计意图（已用原始 PDF 核实：两者在标准的二级指标索引表里
是分列的两个独立条目，且约束性标记不同），而是抽取链路的结构性损伤。

检测信号（均为相对该表自身基线计算，不针对任何具体文档硬编码）
--------------------------------------------------------------
1. 名称列长度异常：该行"名称列"文本（去掉末尾 `*`）的长度，
   约等于该列其余行文本长度的众数（mode）的 2 倍。
2. 内容列句末标点（"。"）数量异常：该行"内容列"中，句末标点出现次数
   达到该列自身众数的 2 倍及以上的列的占比。
   —— 必须是"该行内容列中绝大多数列同时出现倍增"，而不是单独某一列偶然
   出现两句话（例如某条记录的某一级描述本身就有两句话，是合法数据，
   不应被误判 —— 这是本规则的反例保护核心）。

两个信号同时满足、且比例达到 1.0（内容列全部倍增）时，才视为高置信度
（confidence = 0.95），自动拆分为两条独立记录；比例落在 [0.75, 1.0) 之间时，
仅记为待人工复核的 unresolved 异常，不自动修改数据。

拆分方法
--------
- 名称列：去掉末尾 `*`，从正中点切成两半；前半不带 `*`，
  后半保留原 `*`（如果原名称带 `*`，约束性标记语义上属于后半部分——
  已用原始 PDF 核实这一假设成立）。
- 内容列：在第一个 "。" 处切开（含该标点），前半归第一条记录，
  后半归第二条记录。
- 名称列左侧的列（如"场景组"列）在第二条新记录中留空，
  沿用本文档其余"续行不重复填写组名"的既有约定。
"""

from __future__ import annotations

import copy
import logging
import re
import statistics
from dataclasses import dataclass

from contracts import RawTable, RepairAction, UnresolvedAnomaly
from utils.text_signals import is_garbled_name

logger = logging.getLogger(__name__)

RULE_ID = "CROSS_PAGE_MERGE_SPLIT"

# 自动应用的置信度阈值；低于此值只记录、不修改数据。
APPLY_THRESHOLD = 0.9

# 判定"内容列倍增比例"达到候选资格的下限。
CANDIDATE_RATIO = 0.75

# 参与基线统计所需的最少有效数据行数；样本太少时不做判定，避免噪声。
MIN_BASELINE_ROWS = 5

_SENTENCE_END = "。"

_HEADER_HINT_WORDS = ("指标", "场景", "序号", "编号", "名称")


def _clean(text) -> str:
    text = re.sub(r"[\n\r]+", " ", str(text or ""))
    return re.sub(r"\s+", " ", text).strip()


def _looks_like_header(text: str) -> bool:
    """通用表头/标签词过滤，不针对具体文档。"""
    if not text:
        return True
    compact = re.sub(r"[\s()（）]+", "", text)
    if len(compact) <= 10 and any(kw in compact for kw in _HEADER_HINT_WORDS):
        return True
    return False


@dataclass
class _ColumnLayout:
    name_col: int
    content_cols: list[int]


class CrossPageMergeRepairer:
    """检测并修复单张表内的跨页行合并损伤。逐表独立运作，不依赖语义标注。"""

    def repair_bundle(self, bundle, document_id: str):
        """
        Parameters
        ----------
        bundle : RawDocumentBundle  (原地不修改；返回新对象)

        Returns
        -------
        (new_bundle, repairs: list[RepairAction], unresolved: list[UnresolvedAnomaly])
        """
        new_tables: list[RawTable] = []
        all_repairs: list[RepairAction] = []
        all_unresolved: list[UnresolvedAnomaly] = []

        for table in bundle.flat_tables:
            new_table, repairs, unresolved = self.repair_table(table, document_id)
            new_tables.append(new_table)
            all_repairs.extend(repairs)
            all_unresolved.extend(unresolved)

        new_bundle = copy.copy(bundle)
        new_bundle.flat_tables = new_tables
        return new_bundle, all_repairs, all_unresolved

    # ── 单表处理 ──────────────────────────────────────────────────────────

    def repair_table(self, table: RawTable, document_id: str):
        grid = table.grid_data
        repairs: list[RepairAction] = []
        unresolved: list[UnresolvedAnomaly] = []

        if not grid or len(grid) < MIN_BASELINE_ROWS + 2:
            return table, repairs, unresolved

        layout = self._detect_layout(grid)
        if layout is None or len(layout.content_cols) < 2:
            return table, repairs, unresolved

        data_row_idx = list(range(1, len(grid)))
        valid_rows = [
            r for r in data_row_idx
            if r < len(grid) and not _looks_like_header(_clean(self._cell(grid[r], layout.name_col)))
        ]
        if len(valid_rows) < MIN_BASELINE_ROWS:
            return table, repairs, unresolved

        name_lengths = [
            len(_clean(self._cell(grid[r], layout.name_col)).rstrip("*").strip())
            for r in valid_rows
        ]
        name_lengths = [n for n in name_lengths if n > 0]
        if len(name_lengths) < MIN_BASELINE_ROWS:
            return table, repairs, unresolved
        mode_len = statistics.mode(name_lengths)

        col_mode_period: dict[int, int] = {}
        for c in layout.content_cols:
            counts = [
                self._cell(grid[r], c).count(_SENTENCE_END) if c < len(grid[r]) else 0
                for r in valid_rows
            ]
            counts = [n for n in counts if n > 0]
            col_mode_period[c] = statistics.mode(counts) if counts else 1

        new_grid: list[list] = [grid[0]]
        for r in data_row_idx:
            row = grid[r] if r < len(grid) else []
            outcome = self._evaluate_row(
                row=row, row_index=r, layout=layout,
                mode_len=mode_len, col_mode_period=col_mode_period,
            )
            if outcome is None:
                new_grid.append(row)
                continue

            kind, payload = outcome
            if kind == "repair":
                row_a, row_b, confidence, reason, before_snapshot = payload
                new_grid.append(row_a)
                new_grid.append(row_b)
                repairs.append(RepairAction(
                    rule_id=RULE_ID,
                    source_table_id=table.source_table_id,
                    row_index=r,
                    confidence=confidence,
                    reason=reason,
                    before=before_snapshot,
                    after={"row_a": row_a, "row_b": row_b},
                ))
            else:  # unresolved
                detail, confidence, reason = payload
                new_grid.append(row)
                unresolved.append(UnresolvedAnomaly(
                    rule_id=RULE_ID,
                    source_table_id=table.source_table_id,
                    row_index=r,
                    confidence=confidence,
                    reason=reason,
                    detail=detail,
                ))

        if not repairs:
            return table, repairs, unresolved

        new_table = copy.copy(table)
        new_table.grid_data = new_grid
        logger.info(
            "[CrossPageMergeRepairer] %s/%s: %d 处修复, %d 处待复核",
            document_id, table.source_table_id, len(repairs), len(unresolved),
        )
        return new_table, repairs, unresolved

    # ── 列布局识别（通用，不假设具体文档结构） ────────────────────────────

    def _detect_layout(self, grid: list[list]) -> _ColumnLayout | None:
        """
        识别"名称列"和"内容列"：
        内容列 = 该列大多数非空单元格都含有句末标点的列；
        名称列 = 内容列区块开始前的最后一列。
        """
        ncols = max((len(r) for r in grid), default=0)
        if ncols < 3:
            return None

        content_like = [False] * ncols
        for c in range(ncols):
            texts = [self._cell(row, c) for row in grid[1:] if c < len(row) and self._cell(row, c)]
            if len(texts) < MIN_BASELINE_ROWS:
                continue
            with_period = sum(1 for t in texts if _SENTENCE_END in t)
            if with_period >= max(2, int(0.6 * len(texts))):
                content_like[c] = True

        first_content = next((c for c in range(ncols) if content_like[c]), None)
        if first_content is None or first_content == 0:
            return None

        name_col = first_content - 1
        content_cols = [c for c in range(first_content, ncols) if content_like[c]]
        return _ColumnLayout(name_col=name_col, content_cols=content_cols)

    # ── 单行判定 ──────────────────────────────────────────────────────────

    def _evaluate_row(self, row, row_index, layout, mode_len, col_mode_period):
        name = _clean(self._cell(row, layout.name_col))
        if not name or _looks_like_header(name):
            return None

        had_star = name.endswith("*")
        base = name.rstrip("*").strip()
        if not base or mode_len <= 0:
            return None

        # 信号 1：名称长度 ≈ 2 × 该列众数长度
        length_anomalous = (
            base != "" and len(base) != mode_len
            and abs(len(base) - 2 * mode_len) <= 1
        )
        if not length_anomalous:
            return None

        # 信号 2：内容列句末标点倍增比例
        doubled_cols = []
        for c in layout.content_cols:
            text = self._cell(row, c) if c < len(row) else ""
            base_count = col_mode_period.get(c, 1)
            if text.count(_SENTENCE_END) >= 2 * base_count:
                doubled_cols.append(c)
        ratio = len(doubled_cols) / len(layout.content_cols) if layout.content_cols else 0.0

        if ratio < CANDIDATE_RATIO:
            return None

        confidence = round(0.6 + 0.35 * ratio, 4)
        reason = (
            f"名称列文本长度 {len(base)} 字 ≈ 2×该列众数长度({mode_len}字)，"
            f"且 {len(doubled_cols)}/{len(layout.content_cols)} 个内容列出现句末标点倍增，"
            f"判定为跨页表格行合并损伤"
        )

        can_split_name = len(base) % 2 == 0
        split_points = {}
        can_split_content = True
        for c in layout.content_cols:
            text = self._cell(row, c) if c < len(row) else ""
            pos = text.find(_SENTENCE_END)
            if pos < 0 or pos >= len(text) - 1:
                can_split_content = False
                break
            split_points[c] = pos

        if not (can_split_name and can_split_content and ratio >= 0.999 and confidence >= APPLY_THRESHOLD):
            detail = {
                "name": name,
                "ratio": ratio,
                "doubled_columns": doubled_cols,
                "can_split_name": can_split_name,
                "can_split_content": can_split_content,
            }
            return ("unresolved", (detail, confidence, reason))

        half = len(base) // 2
        first_name = base[:half]
        second_name = base[half:] + ("*" if had_star else "")

        row_a = list(row) + [""] * max(0, layout.content_cols[-1] + 1 - len(row))
        row_b = list(row_a)

        row_a[layout.name_col] = first_name
        row_b[layout.name_col] = second_name
        for c in range(0, layout.name_col):
            row_b[c] = ""

        for c in layout.content_cols:
            text = self._cell(row, c) if c < len(row) else ""
            pos = split_points[c]
            row_a[c] = text[: pos + 1].strip()
            row_b[c] = text[pos + 1:].strip()

        before_snapshot = {"row_index": row_index, "raw_row": list(row)}
        return ("repair", (row_a, row_b, confidence, reason, before_snapshot))

    @staticmethod
    def _cell(row, idx) -> str:
        if idx < 0 or idx >= len(row):
            return ""
        return _clean(row[idx])


# ── 乱码/OCR 损坏单元格检测 ────────────────────────────────────────────────

_GARBLED_CELL_ID = "GARBLED_NAME_CELL"

# 名称为空、纯空白、或仅由 ASCII 符号/数字/标点组成（不含任何中文）
# 的特征——这是 OCR 把汉字吃掉的典型症状。
# 这条规则不针对任何特定文档，只看单元格字符构成。


class GarbledCellDetector:
    """检测表格首列中不含中文字符的 OCR 损坏单元格，标记为 unresolved。"""

    def repair_bundle(self, bundle, document_id: str):
        repairs = []
        unresolved = []

        for table in bundle.flat_tables:
            grid = table.grid_data
            if not grid or len(grid) < 2 or len(grid[0]) < 2:
                continue

            # 检测首列（名称/键列）中不含中文的行
            for row_idx, row in enumerate(grid[1:], start=1):
                if not row or len(row) == 0:
                    continue
                cell = _clean(row[0])
                if not is_garbled_name(cell):
                    continue

                # 不含中文但非空 → OCR 损坏的典型症状
                unresolved.append(UnresolvedAnomaly(
                    rule_id=_GARBLED_CELL_ID,
                    source_table_id=table.source_table_id,
                    row_index=row_idx,
                    confidence=0.99,
                    reason=(
                        f"表格首列单元格 \"{cell}\" 不含任何中文字符，"
                        f"疑为 OCR 将原文汉字损坏为符号/数字/标点，"
                        f"无法自动修复，需对照原始 PDF 人工复核"
                    ),
                    detail={
                        "cell_value": str(row[0]),
                        "table_id": table.source_table_id,
                        "row_index": row_idx,
                    },
                ))

        new_bundle = copy.copy(bundle)
        if unresolved:
            logger.info(
                "[GarbledCellDetector] %s: %d 处可疑 OCR 损坏单元格",
                document_id, len(unresolved),
            )
        return new_bundle, repairs, unresolved
