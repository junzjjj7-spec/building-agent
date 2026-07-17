"""
normalizers/level_matrix.py
=============================
LevelMatrixNormalizer：处理等级横表（能力子域 × 成熟度等级）。

迁移自原 MatrixGridNormalizer 的核心算法：
- 学习 canonical level 序列（同组 fragment 联合学习）
- 清洗表头污染（等级 token 混入内容列）
- canonical level 序列对齐（空列吸收 / ghost_column 检测）

新增
----
- 接入 NormalizationContext 的显式跨表共享状态
- 统一输出 NormalizedTable 格式
- 禁止处理坐标表（不得重新判断表类型）
"""

from __future__ import annotations

import copy
import logging
import re
from collections import Counter
from typing import Any

from contracts import (
    TableNormalizer, NormalizationContext, NormalizedTable,
    NormalizedColumn, NormalizedRow, NormalizedCell,
    NormalizedTableLineage, NormalizationStatus,
)
from contracts.document_understanding import NormalizationPlan
from normalizers.ghost_column_repair import (
    GhostColumnDirectionDecision,
    find_ghost_column_candidates,
    resolve_confirmed_direction_decisions,
)
from utils.stable_id import normalized_table_id

logger = logging.getLogger(__name__)

# ── 等级 token 正则（与 Stage 0 保持一致）───────────────────────────────────
_LEVEL_TOKEN_PATTERNS = [
    re.compile(r"^第?[一二三四五六七八九十]+级(?:[（(][^）)]*[）)])?$"),
    re.compile(r"^[Ll]\s*\d+$"),
    re.compile(r"^Level\s*\d+$", re.IGNORECASE),
    re.compile(r"^\d+\s*级$"),
    re.compile(r"^\d+$"),
]

GHOST_MAX_LEN = 30
LONG_CONTENT_MIN_LEN = 15
APPLY_THRESHOLD = 0.65


def _cell_str(cell: Any) -> str:
    return str(cell).strip() if cell is not None else ""


def _is_level_token(text: str) -> bool:
    t = text.strip()
    return any(p.match(t) for p in _LEVEL_TOKEN_PATTERNS)


def _extract_level_token(text: str) -> tuple[str, str]:
    """
    从表头单元格中提取前缀等级 token 和剩余 spilled content。
    如果 rest 以汉字名词开头（如"指标""要求"），说明这是完整列名，不拆分。
    """
    text = text.strip()
    _NOUN_SUFFIX_RE = re.compile(r"^[指标要求说明描述类型编号名称权重得分分值情况]")
    for p in _LEVEL_TOKEN_PATTERNS:
        m = re.match(
            r"^(" + p.pattern.lstrip("^").rstrip("$") + r")\s*(.*)",
            text, re.DOTALL,
        )
        if m:
            tok, rest = m.group(1).strip(), m.group(2).strip()
            if rest:
                if _NOUN_SUFFIX_RE.match(rest):
                    return "", text
                return tok, rest
    return "", text


_PREDICATE_CHAR = re.compile(r"[应需须要建立制定实现具备]")


def _content_quality(cell: str) -> float:
    if not cell:
        return 0.0
    length = len(cell)
    if length <= 3:
        return 0.05
    has_predicate = bool(_PREDICATE_CHAR.search(cell))
    score = min(length / 200, 0.8)
    if has_predicate:
        score = min(score + 0.2, 1.0)
    return round(score, 3)


# ── 幽灵列合并内容策略（Task #51-C 续，2026-07-13）───────────────────────────
#
# 方向判断对了（该并入哪一列）不等于拼接方式对了。真实数据闭环验证发现：
# 光靠 `existing + "\n" + content` 机械拼接，在两类真实场景下拼出来的
# 结果对不上 golden：
# 1. 目标格本身是"光秃秃的枚举标记，标记后面没有实质内容"（如 "b) c)"）——
#    这不是需要补全的残缺内容，是纯噪音，该整体丢弃、用幽灵列内容整体替换。
# 2. 幽灵列内容剥离掉它自己的枚举标记噪音后，剩下的是一段很短、不含谓语
#    动词的残片（如"调度"、"标、范围和路径"）——是被截断词的收尾片段，该
#    直接贴在目标格末尾补词，不能换行追加（换行追加会把噪音标记也留在
#    结果里）。
#
# 判断依据完全是结构信号（标记后面有没有实质内容、剩余文本有没有谓语动词），
# 不依赖 LLM 语义判断——跟 `_content_quality` 用的是同一套谓语字符表。

_ENUM_MARKER = re.compile(r"(?<![A-Za-z0-9])[a-z][)）]")
_GHOST_FRAGMENT_GLUE_MAX_LEN = 10


def _strip_enum_markers(text: str) -> str:
    return _ENUM_MARKER.sub("", text or "")


def _is_marker_only_noise(text: str) -> bool:
    """去掉枚举标记后如果什么实质内容都不剩，这格就是纯噪音。"""
    return not _strip_enum_markers(text).strip()


def _is_cjk(ch: str) -> bool:
    return bool(ch) and "一" <= ch <= "鿿"


def _join_pollution_spill(spilled: str, existing: str) -> str:
    """把表头污染拆出的溢出前缀文字拼回数据行原有内容。

    跟幽灵列合并同一个根因家族——MinerU 把一个词从中间断开分到两处。只有
    当溢出文字结尾和数据行原有内容开头都是汉字时才直接拼接补词；真实数据
    行大多数以枚举标记（"a）"/"a)"）开头，那种情况开头字符是拉丁字母，
    规则天然不会误伤，继续保留换行分隔符。"""
    if spilled and existing and _is_cjk(spilled[-1]) and _is_cjk(existing[0]):
        return spilled + existing
    return spilled + "\n" + existing


def _merge_ghost_content(target_text: str, ghost_text: str) -> str:
    """决定幽灵列内容该怎么拼进目标格——不只是决定拼不拼。"""
    if _is_marker_only_noise(target_text):
        return ghost_text

    stripped_ghost = _strip_enum_markers(ghost_text).strip()
    is_completion_fragment = (
        stripped_ghost
        and len(stripped_ghost) <= _GHOST_FRAGMENT_GLUE_MAX_LEN
        and not _PREDICATE_CHAR.search(stripped_ghost)
    )
    if is_completion_fragment:
        return target_text + stripped_ghost

    return target_text + "\n" + ghost_text


class LevelMatrixNormalizer(TableNormalizer):

    def __init__(self, confirmed_decisions_cache: dict[str, dict] | None = None):
        """confirmed_decisions_cache：人工确认过的幽灵列方向决策缓存
        （`normalizers/ghost_column_repair.py::save_ghost_column_decision_
        cache` 落盘的格式，按 source_hash 索引，只有 status=="confirmed"
        的条目才会被采纳，见 `resolve_confirmed_direction_decisions`）。
        默认 None——`normalize_batch` 本身仍然不调用任何 LLM，只是多接受
        一份已经在别处算好的决策；不传或缓存未命中时，行为跟以前完全一样。
        """
        self._confirmed_decisions_cache = confirmed_decisions_cache or {}

    @property
    def supported_semantic_role(self) -> str:
        return "level_requirement_matrix"

    def normalize_batch(
        self,
        tables: list,
        context: NormalizationContext,
        normalization_plan: NormalizationPlan,
    ) -> list[NormalizedTable]:
        """
        同一 axis_group_id 内的表联合学习 canonical level 序列，
        然后各自独立修复。
        """
        if not tables:
            return []

        # Step 1: 学习 canonical（优先使用 plan 中的期望标签）
        canonical = normalization_plan.expected_axis_labels or []
        if not canonical:
            canonical = self._learn_canonical(tables)
        logger.debug(
            "[LevelMatrixNormalizer] axis_group=%s canonical=%s",
            context.axis_group_id, canonical,
        )

        results = []
        for seq, raw_table in enumerate(tables):
            result = self._normalize_one(
                raw_table, context, normalization_plan, canonical, seq
            )
            results.append(result)
        return results

    # ── 单表处理 ──────────────────────────────────────────────────────────────

    def _normalize_one(
        self,
        raw_table,
        context: NormalizationContext,
        plan: NormalizationPlan,
        canonical: list[str],
        seq: int,
    ) -> NormalizedTable:
        grid = raw_table.grid_data if hasattr(raw_table, "grid_data") else []
        issues: list[str] = []

        if not grid:
            return NormalizedTable(
                normalized_table_id=normalized_table_id(context.document_id, seq),
                source_table_id=raw_table.source_table_id,
                semantic_role=context.semantic_role,
                normalizer_used="LevelMatrixNormalizer",
                normalization_status=NormalizationStatus.FAILED,
                normalization_issues=["empty_grid"],
                requires_review=True,
            )

        grid = copy.deepcopy(grid)

        if plan.column_role_hints.get("__table_transform") == (
            "capability_profile_to_level_matrix"
        ):
            grid = self._transform_capability_profile_grid(
                grid,
                plan,
                canonical,
            )
            header_row_count = 1
            issues.append("capability_profile_transformed")
        else:
            # Step 1.5: 识别 MinerU 常见的双表头：
            # row0=父表头（如“成熟度等级要求”重复），row1=真实等级标签。
            grid, header_row_count, header_select_issues = self._select_header_row(grid)
            issues.extend(header_select_issues)

        # Step 2: 清洗表头污染
        grid, header_issues = self._clean_header_pollution(grid)
        issues.extend(header_issues)

        # Step 3: canonical 对齐（若有 canonical）
        if canonical:
            direction_decisions = None
            if self._confirmed_decisions_cache:
                candidates = find_ghost_column_candidates(grid, canonical)
                direction_decisions = resolve_confirmed_direction_decisions(
                    context.document_id, candidates, self._confirmed_decisions_cache
                )
            grid, align_issues = self._align_to_canonical(
                grid, canonical, direction_decisions
            )
            issues.extend(align_issues)

        header_row = grid[0] if grid else []
        data_rows = grid[1:] if len(grid) > 1 else []

        raw_headers = [_cell_str(c) for c in header_row]
        col_count = len(raw_headers)

        columns = [
            NormalizedColumn(
                column_id=f"C{i}",
                original_indices=[i],
                original_header=raw_headers[i],
                normalized_header=raw_headers[i],
                role_hint=plan.column_role_hints.get(f"C{i}", ""),
            )
            for i in range(col_count)
        ]

        rows = [
            NormalizedRow(
                row_id=f"R{r_idx}",
                cells={
                    f"C{c_idx}": NormalizedCell(
                        column_id=f"C{c_idx}",
                        raw_value=_cell_str(row[c_idx]) if c_idx < len(row) else "",
                    )
                    for c_idx in range(col_count)
                },
                source_page=getattr(raw_table, "source_page", 0),
                source_row_index=r_idx + header_row_count,
            )
            for r_idx, row in enumerate(data_rows)
        ]

        status = (
            NormalizationStatus.NORMALIZED
            if not issues else NormalizationStatus.NORMALIZED
            # 有 issues 也算 NORMALIZED，但 requires_review=True
        )

        return NormalizedTable(
            normalized_table_id=normalized_table_id(context.document_id, seq),
            source_table_id=raw_table.source_table_id,
            semantic_role=context.semantic_role,
            normalizer_used="LevelMatrixNormalizer",
            normalization_status=status,
            columns=columns,
            rows=rows,
            lineage=NormalizedTableLineage(
                source_table_ids=[raw_table.source_table_id]
            ),
            normalization_issues=issues,
            requires_review=len(issues) > 0,
        )

    @staticmethod
    def _transform_capability_profile_grid(
        grid: list,
        plan: NormalizationPlan,
        canonical: list[str],
    ) -> list[list[str]]:
        if not grid:
            return grid

        domain_name = str(plan.column_role_hints.get("__domain_name", "")).strip()
        if not domain_name:
            first_header = _cell_str(grid[0][0]) if grid and grid[0] else ""
            domain_name = re.sub(r"(成熟度)?等级$", "", first_header).strip() or "能力项"

        level_headers: list[str] = []
        requirement_cells: list[str] = []

        for row in grid[1:]:
            if not row or len(row) < 5:
                continue
            level_label = _cell_str(row[0])
            parts = [
                _cell_str(row[index])
                for index in range(1, min(len(row), 5))
                if _cell_str(row[index])
            ]
            if parts:
                level_headers.append(level_label)
                requirement_cells.append("；".join(parts))

        return [["能力子域"] + level_headers, [domain_name] + requirement_cells]

    # ── 学习 canonical 序列 ───────────────────────────────────────────────────

    def _learn_canonical(self, tables: list) -> list[str]:
        """多数派投票学习 canonical level 序列。"""
        token_counter: Counter = Counter()
        for raw_table in tables:
            grid = getattr(raw_table, "grid_data", [])
            if not grid:
                continue
            header_row, _ = self._best_level_header_row(grid)
            for cell in header_row:
                t = _cell_str(cell)
                if _is_level_token(t):
                    token_counter[t] += 1

        if not token_counter:
            return []

        # 按出现顺序排序（取首次出现顺序）
        first_seen: dict[str, int] = {}
        for raw_table in tables:
            grid = getattr(raw_table, "grid_data", [])
            if not grid:
                continue
            header_row, _ = self._best_level_header_row(grid)
            for i, cell in enumerate(header_row):
                t = _cell_str(cell)
                if _is_level_token(t) and t not in first_seen:
                    first_seen[t] = i

        tokens = sorted(token_counter.keys(), key=lambda t: first_seen.get(t, 999))
        return tokens

    # ── 表头选择 ──────────────────────────────────────────────────────────────

    @staticmethod
    def _level_token_count(row: list) -> int:
        return sum(1 for cell in row if _is_level_token(_cell_str(cell)))

    def _best_level_header_row(self, grid: list) -> tuple[list, int]:
        """
        返回最像等级标签的表头行及其原始行号。
        只在前两行内选择，避免把正文行误判为表头。
        """
        if not grid:
            return [], 0
        first = list(grid[0])
        if len(grid) < 2:
            return first, 0

        second = list(grid[1])
        first_count = self._level_token_count(first)
        second_count = self._level_token_count(second)
        if second_count >= 2 and second_count > first_count:
            return second, 1
        return first, 0

    def _select_header_row(self, grid: list) -> tuple[list, int, list[str]]:
        """
        把双表头折叠成单表头。
        返回：(新 grid, 消耗的原始表头行数, issues)。
        """
        if not grid:
            return grid, 1, []

        header_row, header_idx = self._best_level_header_row(grid)
        if header_idx == 0:
            return grid, 1, []

        parent_row = list(grid[0])
        col_count = max(len(parent_row), len(header_row))
        merged_header = []
        for i in range(col_count):
            child = _cell_str(header_row[i]) if i < len(header_row) else ""
            parent = _cell_str(parent_row[i]) if i < len(parent_row) else ""
            merged_header.append(child or parent)

        return (
            [merged_header] + grid[header_idx + 1:],
            header_idx + 1,
            [f"multirow_level_header_promoted: row{header_idx}"],
        )

    # ── 清洗表头污染 ──────────────────────────────────────────────────────────

    def _clean_header_pollution(
        self, grid: list
    ) -> tuple[list, list[str]]:
        """
        检测并修复等级 token 混入内容列的问题。
        例如：某列表头为 "一级（初始级）建立组织级数据战略"，
        应拆成 level_token="一级（初始级）" + spilled_content="建立组织级数据战略"。
        """
        if not grid:
            return grid, []

        issues = []
        header_row = list(grid[0])
        new_header = list(header_row)
        spilled: dict[int, str] = {}  # col_idx → spilled content

        for i, cell in enumerate(header_row):
            text = _cell_str(cell)
            tok, rest = _extract_level_token(text)
            if tok and rest:
                new_header[i] = tok
                spilled[i] = rest
                issues.append(f"header_pollution_col_{i}: '{tok}' + '{rest[:30]}'")

        if not spilled:
            return grid, []

        # 把 spilled content 注入第一条数据行
        new_grid = [new_header]
        if len(grid) > 1:
            first_data = list(grid[1])
            for col_idx, content in spilled.items():
                if col_idx < len(first_data):
                    existing = _cell_str(first_data[col_idx])
                    if not existing:
                        first_data[col_idx] = content
                    elif content not in existing:
                        first_data[col_idx] = _join_pollution_spill(content, existing)
                else:
                    while len(first_data) <= col_idx:
                        first_data.append("")
                    first_data[col_idx] = content
            new_grid.append(first_data)
            new_grid.extend(grid[2:])
        else:
            new_grid.extend(grid[1:])

        return new_grid, issues

    # ── canonical 对齐 ────────────────────────────────────────────────────────

    def _align_to_canonical(
        self, grid: list, canonical: list[str],
        direction_decisions: dict[int, "GhostColumnDirectionDecision"] | None = None,
    ) -> tuple[list, list[str]]:
        """
        将表头中的 level token 对齐到 canonical 序列。
        处理空列（ghost column）和列偏移。

        direction_decisions：Task #51-C 方向判定层（`normalizers/
        ghost_column_repair.py`）预先算好、通过硬闸门的幽灵列合并方向，
        按幽灵列在 grid 中的原始列号 (int) 索引。默认 None——不传就是
        `_merge_ghost_level_columns` 原有的"永远追加给前一个等级列"行为，
        Stage 2 dispatcher 当前不传这个参数，本方法本身不调用任何 LLM。
        """
        if not grid or not canonical:
            return grid, []

        grid, ghost_issues = self._merge_ghost_level_columns(
            grid, canonical, direction_decisions
        )
        grid, duplicate_issues = self._merge_duplicate_level_columns(grid)
        grid, trailing_issues = self._merge_trailing_level_columns(grid, canonical)
        header_row = [_cell_str(c) for c in grid[0]]
        issues = list(ghost_issues) + duplicate_issues + trailing_issues

        # 找到表头中的 level token 及其位置
        header_levels = [
            (i, h) for i, h in enumerate(header_row) if _is_level_token(h)
        ]

        if not header_levels:
            return grid, []

        # 检查是否已经对齐
        header_level_vals = [h for _, h in header_levels]
        if header_level_vals == canonical[:len(header_level_vals)]:
            return grid, issues

        # 简单对齐：按 canonical 顺序重排 level 列
        # 找到每个 canonical level 在表头中的位置
        canonical_to_col: dict[str, int] = {}
        for i, h in header_levels:
            if h in canonical:
                canonical_to_col[h] = i

        missing = [c for c in canonical if c not in canonical_to_col]
        if missing:
            issues.append(f"canonical_levels_not_found: {missing}")

        # 如果对齐关系清晰，重排列
        if len(canonical_to_col) == len(header_levels):
            return grid, issues

        issues.append(f"partial_canonical_alignment: found={list(canonical_to_col.keys())}")
        return grid, issues

    def _merge_duplicate_level_columns(
        self, grid: list
    ) -> tuple[list, list[str]]:
        """
        合并重复等级列。
        MinerU 有时会把同一等级拆成两列，并在第二列表头重复等级 token。
        """
        if not grid:
            return grid, []

        header = [_cell_str(c) for c in grid[0]]
        duplicate_to_target: dict[int, int] = {}
        seen_level_col: dict[str, int] = {}

        for col_idx, header_text in enumerate(header):
            if not _is_level_token(header_text):
                continue
            if header_text in seen_level_col:
                duplicate_to_target[col_idx] = seen_level_col[header_text]
            else:
                seen_level_col[header_text] = col_idx

        if not duplicate_to_target:
            return grid, []

        return self._merge_columns(
            grid,
            duplicate_to_target,
            issue_prefix="duplicate_level_column_merged",
        )

    def _merge_trailing_level_columns(
        self, grid: list, canonical: list[str]
    ) -> tuple[list, list[str]]:
        """
        合并最后一个等级后的续写列。
        常见于表格右边界识别失败，最后一列为空表头但有正文残片。
        """
        if not grid:
            return grid, []

        header = [_cell_str(c) for c in grid[0]]
        level_positions = [
            i for i, h in enumerate(header)
            if _is_level_token(h) or h in canonical
        ]
        if not level_positions:
            return grid, []

        last_level = level_positions[-1]
        trailing_to_target: dict[int, int] = {}
        for col_idx in range(last_level + 1, len(header)):
            header_text = header[col_idx]
            if _is_level_token(header_text) or header_text in canonical:
                continue
            trailing_to_target[col_idx] = last_level

        if not trailing_to_target:
            return grid, []

        return self._merge_columns(
            grid,
            trailing_to_target,
            issue_prefix="trailing_level_column_merged",
        )

    def _merge_ghost_level_columns(
        self, grid: list, canonical: list[str],
        direction_decisions: dict[int, "GhostColumnDirectionDecision"] | None = None,
    ) -> tuple[list, list[str]]:
        """
        合并夹在等级列之间的幽灵列。
        MinerU 有时会把一个等级单元格拆成两列，第二列表头为空或是 a)。
        这类列不是独立等级，默认合并回前一个等级列后删除。

        direction_decisions 为该幽灵列提供了通过硬闸门的判定（Task #51-C，
        见 `normalizers/ghost_column_repair.py`）时，采纳其 target_col
        （可能是前一列也可能是后一列）；没有对应决策时保持原有的"永远
        追加给前一个等级列"保守行为。决策只决定"往哪边合并"，实际写回
        表格的文本仍由下面的 `_merge_columns` 生成，不采纳 LLM 自己给出的
        文本，避免正文被自由改写。
        """
        if not grid:
            return grid, []

        header = [_cell_str(c) for c in grid[0]]
        level_positions = [
            i for i, h in enumerate(header)
            if _is_level_token(h) or h in canonical
        ]
        if len(level_positions) < 2:
            return grid, []

        first_level = level_positions[0]
        last_level = level_positions[-1]
        level_pos_set = set(level_positions)
        ghost_to_target: dict[int, int] = {}
        decisions = direction_decisions or {}

        for col_idx in range(first_level + 1, last_level):
            if col_idx in level_pos_set:
                continue
            decision = decisions.get(col_idx)
            if decision is not None and decision.target_col in level_pos_set:
                target = decision.target_col
            else:
                target = max(pos for pos in level_positions if pos < col_idx)
            ghost_to_target[col_idx] = target

        if not ghost_to_target:
            return grid, []

        return self._merge_columns(
            grid,
            ghost_to_target,
            issue_prefix="ghost_level_column_merged",
            content_merger=_merge_ghost_content,
        )

    @staticmethod
    def _merge_columns(
        grid: list,
        source_to_target: dict[int, int],
        issue_prefix: str,
        content_merger=None,
    ) -> tuple[list, list[str]]:
        if not grid or not source_to_target:
            return grid, []

        header = [_cell_str(c) for c in grid[0]]
        keep_cols = [
            idx for idx in range(len(header))
            if idx not in source_to_target
        ]
        new_index_by_old = {old: new for new, old in enumerate(keep_cols)}
        issues = []
        new_grid = []

        for row_idx, row in enumerate(grid):
            new_row = [
                row[old] if old < len(row) else ""
                for old in keep_cols
            ]
            if row_idx > 0:
                for source_col, target_col in source_to_target.items():
                    content = _cell_str(row[source_col]) if source_col < len(row) else ""
                    if not content:
                        continue
                    target_idx = new_index_by_old[target_col]
                    existing = _cell_str(new_row[target_idx])
                    if not existing:
                        new_row[target_idx] = content
                    elif content not in existing:
                        if content_merger is not None:
                            new_row[target_idx] = content_merger(existing, content)
                        else:
                            new_row[target_idx] = existing + "\n" + content
            new_grid.append(new_row)

        for source_col, target_col in source_to_target.items():
            issues.append(
                f"{issue_prefix}: "
                f"col_{source_col}_into_col_{target_col} header='{header[source_col]}'"
            )

        return new_grid, issues
