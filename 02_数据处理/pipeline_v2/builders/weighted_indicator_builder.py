"""
builders/weighted_indicator_builder.py
========================================
WeightedIndicatorBuilder

从 weighted_indicator_table 构建层级树，再从 question_option_table
的行首列值中提取权重（如"数字化基础50%"），按名称回填到树上。

不硬编码任何文档内容——权重提取基于通用的百分比后缀模式。
"""

from __future__ import annotations
import logging
import re
from contracts import AnnotatedTable, NormalizedTable, SectionType, GenericSection
from utils.stable_id import indicator_id
from utils.text_signals import classify_option_type, split_checkbox_options

logger = logging.getLogger(__name__)

# 通用：从"名称50%"中提取名称和权重
_WEIGHT_SUFFIX_RE = re.compile(r"^(.+?)(\d+(?:\.\d+)?)\s*%$")

# 三个层级各自对应的列角色（由 Normalizer 根据表头文字识别写入
# NormalizedColumn.role_hint，见 normalizers/passthrough.py 的
# _COLUMN_ROLE_BY_HEADER）。用角色定位列，而不是假设"第几列是第几层"
# ——表头文字才是列语义的来源，列在表里的物理顺序可以任意变化。
_LEVEL_ROLES = ("primary_indicator", "secondary_indicator", "collection_item")

# 题目元数据列角色——同一张题目表里，除了三级权重路径之外，往往还带
# 序号/题目正文/选项类型这几列。这些内容此前只在 Stage 7 现场扫描
# normalized_tables 时读取、从未持久化进 canonical model，导致
# rebuild_from_canonical()（脱离 normalized_tables）拿不到题目正文。
# 在 Stage 4 构建时就一并捕获、存到 collection_item 节点上，
# canonical model 才是真正自足的唯一事实源。
_QUESTION_META_ROLES = ("sequence", "question_text", "option_type")


def _resolve_role_columns(nt) -> list[str | None]:
    """返回 [primary列的column_id, secondary列的column_id, item列的column_id]，
    某一层在这张表里没有对应角色列时该位置为 None。"""
    role_to_col: dict[str, str] = {}
    for col in getattr(nt, "columns", []) or []:
        role = getattr(col, "role_hint", "")
        if role in _LEVEL_ROLES and role not in role_to_col:
            role_to_col[role] = col.column_id
    return [role_to_col.get(role) for role in _LEVEL_ROLES]


def _resolve_question_meta_columns(nt) -> dict[str, str | None]:
    """返回 {"sequence": col_id或None, "question_text": ..., "option_type": ...}。"""
    role_to_col: dict[str, str] = {}
    for col in getattr(nt, "columns", []) or []:
        role = getattr(col, "role_hint", "")
        if role in _QUESTION_META_ROLES and role not in role_to_col:
            role_to_col[role] = col.column_id
    return {role: role_to_col.get(role) for role in _QUESTION_META_ROLES}


def _parse_name_weight(raw: str) -> tuple[str, float | None]:
    """从"数字化基础50%"中提取("数字化基础", 0.50)。无百分比返回原字符串和None。"""
    m = _WEIGHT_SUFFIX_RE.match(raw.strip())
    if m:
        try:
            return m.group(1).strip(), float(m.group(2)) / 100.0
        except ValueError:
            pass
    return raw.strip(), None


class WeightedIndicatorBuilder:

    def __init__(self, document_id: str, section_id: str):
        self._doc_id = document_id
        self._section_id = section_id

    def build(
        self,
        annotated_tables: list[AnnotatedTable],
        normalized_tables: list[NormalizedTable],
    ) -> GenericSection:

        indicator_tables = [
            nt for nt in normalized_tables
            if nt.semantic_role == "weighted_indicator_table"
            and nt.normalization_status.value == "normalized"
        ]

        if not indicator_tables:
            logger.warning("[WeightedIndicatorBuilder] 无 normalized weighted_indicator_table")
            return GenericSection(
                section_id=self._section_id,
                section_type=SectionType.WEIGHTED_INDICATOR_TREE,
                raw_data={"primary_indicators": []},
            )

        sample_nt = indicator_tables[0]
        has_l3 = any("C_L3" in row.cells for row in sample_nt.rows)

        if has_l3:
            result = self._build_three_level(indicator_tables)
        else:
            result = self._build_two_level(indicator_tables)

        # ── 权重回填：从 question_option_table 行首列提取百分比权重 ──
        question_tables = [
            nt for nt in normalized_tables
            if nt.semantic_role == "question_option_table"
            and nt.normalization_status.value == "passthrough"
        ]
        if question_tables:
            weight_map, question_meta_map = self._extract_weights_from_questions(question_tables)
            self._backfill_weights(result.raw_data["primary_indicators"], weight_map)
            self._backfill_question_meta(result.raw_data["primary_indicators"], question_meta_map)

        return result

    # ── 权重提取（通用：按行读取完整路径，用路径元组做 key）──────────────────

    def _extract_weights_from_questions(
        self, question_tables
    ) -> tuple[
        dict[tuple[str, str | None, str | None], float],
        dict[tuple[str, str, str], dict],
    ]:
        """从题目表每一行提取完整的 (一级, 二级, 采集项) 路径及各级权重，
        以及每个采集项自己那一行的题目元数据（序号/题目正文/选项/题型）。

        列的定位用 role_hint（见 _resolve_role_columns），不假设"第几列
        是第几层"——之前按 C0/C1/C2 固定位置读取，等价于硬编码"表头
        一定是[一级,二级,采集项,...]这个顺序"，换一种列排列（比如
        "题目"排在最前面）就会读错列。role_hint 由 Normalizer 根据表头
        文字本身识别写入，列序任意变化都不影响。

        用完整路径元组做 key，而不是单独按列拆分成 3 个按名字存的字典：
        按名字存在两类同名碰撞——(1) 同一行内二级指标和采集项同名
        （如"数据采集20%" vs "数据采集100%"），(2) 不同一级指标下的
        二级指标同名（如两个一级指标下都有名为"规划管理"的二级指标，
        但权重不同）。前者靠"按列分层"能避开，后者靠"按列分层"仍然
        会碰撞——因为按列分层后每层还是一个全局按名字存的扁平字典，
        不区分挂在哪个上级节点下面。完整路径元组把"挂在哪个上级节点
        下面"也编码进 key 里，两类碰撞都天然避开，且不依赖任何列号
        假设——列号只是本函数读取一行三元组的输入来源，不是匹配逻辑
        本身依赖的东西。
        """
        weight_map: dict[tuple[str, str | None, str | None], float] = {}
        question_meta_map: dict[tuple[str, str, str], dict] = {}

        for nt in question_tables:
            primary_col, secondary_col, item_col = _resolve_role_columns(nt)
            if primary_col is None:
                logger.warning(
                    "[WeightedIndicatorBuilder] 表 %s 未识别到 一级指标/二级指标/"
                    "采集项 表头列，跳过权重提取",
                    getattr(nt, "source_table_id", "?"),
                )
                continue
            level_cols = (primary_col, secondary_col, item_col)
            meta_cols = _resolve_question_meta_columns(nt)

            # 前向填充一级/二级：rowspan 覆盖的行在展平后，本行自己的
            # 一级/二级列格是空的（真实来自源表格的合并单元格，见 SME
            # "信息安全"/"资金保障" 行），跟 normalizers/weighted_indicator.py
            # 的 _parse_three_row 用的是同一套既有约定，不是新发明的规则。
            current_l1: str | None = None
            current_l1_weight: float | None = None
            current_l2: str | None = None
            current_l2_weight: float | None = None

            for row in nt.rows:
                cells = row.cells
                path: list[str | None] = [None, None, None]
                weights: list[float | None] = [None, None, None]
                for level, col_id in enumerate(level_cols):
                    if col_id is None:
                        continue
                    cell = cells.get(col_id)
                    if cell is None:
                        continue
                    raw = str(cell.raw_value).strip() if hasattr(cell, "raw_value") else str(cell).strip()
                    name, weight = _parse_name_weight(raw)
                    if name:
                        path[level] = name
                    weights[level] = weight

                if path[0] is not None:
                    current_l1, current_l1_weight = path[0], weights[0]
                else:
                    path[0], weights[0] = current_l1, current_l1_weight

                if path[1] is not None:
                    current_l2, current_l2_weight = path[1], weights[1]
                elif path[0] is not None:
                    path[1], weights[1] = current_l2, current_l2_weight

                if path[0] is None:
                    continue
                if weights[0] is not None:
                    weight_map[(path[0], None, None)] = weights[0]
                if path[1] is not None and weights[1] is not None:
                    weight_map[(path[0], path[1], None)] = weights[1]
                if path[1] is not None and path[2] is not None and weights[2] is not None:
                    weight_map[(path[0], path[1], path[2])] = weights[2]

                if path[1] is not None and path[2] is not None:
                    question_text, question_options = split_checkbox_options(
                        self._cell_text(cells, meta_cols["question_text"])
                    )
                    if question_text:
                        question_meta_map[(path[0], path[1], path[2])] = {
                            "question_sequence": self._cell_text(cells, meta_cols["sequence"]),
                            "question_text": question_text,
                            "question_options": question_options,
                            "question_type": classify_option_type(
                                self._cell_text(cells, meta_cols["option_type"])
                            ),
                        }

        logger.info(
            "[WeightedIndicatorBuilder] 从题目表提取到权重路径 %d 条，题目元数据 %d 条",
            len(weight_map), len(question_meta_map),
        )
        return weight_map, question_meta_map

    @staticmethod
    def _cell_text(cells: dict, column_id: str | None) -> str:
        if column_id is None:
            return ""
        cell = cells.get(column_id)
        if cell is None:
            return ""
        return str(getattr(cell, "raw_value", cell) or "").strip()

    def _backfill_weights(
        self,
        primary_indicators: list,
        weight_map: dict[tuple[str, str | None, str | None], float],
    ):
        """按指标树当前遍历路径回填权重——每个节点用自己在树里的完整路径
        去查表，不会跟其他分支的同名节点混淆。"""
        filled = 0
        for pi in primary_indicators:
            key = (pi["name"], None, None)
            if key in weight_map:
                pi["weight"] = weight_map[key]
                pi["weight_source"] = "official_document"
                filled += 1
            for si in pi.get("secondary_indicators", []):
                key = (pi["name"], si["name"], None)
                if key in weight_map:
                    si["weight"] = weight_map[key]
                    si["weight_source"] = "official_document"
                    filled += 1
                for ci in si.get("collection_items", []):
                    key = (pi["name"], si["name"], ci["name"])
                    if key in weight_map:
                        ci["weight"] = weight_map[key]
                        ci["weight_source"] = "official_document"
                        filled += 1
        logger.info("[WeightedIndicatorBuilder] 权重回填: %d 个节点", filled)

    def _backfill_question_meta(
        self,
        primary_indicators: list,
        question_meta_map: dict[tuple[str, str, str], dict],
    ):
        """把题目正文/选项/题型/序号写到对应采集项节点上——这是
        rebuild_from_canonical() 的前置条件：Stage 7 生成 foundation_items
        时如果只能从 canonical model 取数（脱离 normalized_tables），
        题目正文必须已经在这里持久化，不能只活在题目表的现场扫描里。"""
        filled = 0
        for pi in primary_indicators:
            for si in pi.get("secondary_indicators", []):
                for ci in si.get("collection_items", []):
                    key = (pi["name"], si["name"], ci["name"])
                    meta = question_meta_map.get(key)
                    if meta is not None:
                        ci.update(meta)
                        filled += 1
        logger.info("[WeightedIndicatorBuilder] 题目元数据回填: %d 个节点", filled)

    # ── 格式B：三级层级（一级→二级→采集项）─────────────────────────────────

    def _build_three_level(self, tables) -> GenericSection:
        primary_map: dict[str, dict] = {}

        for nt in tables:
            for row in nt.rows:
                l1 = (row.cells.get("C_L1") or NullCell()).raw_value.strip()
                l2 = (row.cells.get("C_L2") or NullCell()).raw_value.strip()
                l3 = (row.cells.get("C_L3") or NullCell()).raw_value.strip()
                if not l1 or not l3:
                    continue

                if l1 not in primary_map:
                    primary_map[l1] = {
                        "indicator_id": indicator_id(self._doc_id, l1),
                        "name": l1,
                        "weight": None,
                        "weight_source": "absent_in_document",
                        "secondary_indicators": [],
                    }

                pi = primary_map[l1]
                l2_entry = next(
                    (x for x in pi["secondary_indicators"] if x["name"] == l2),
                    None
                )
                if l2_entry is None:
                    l2_entry = {
                        "indicator_id": indicator_id(self._doc_id, l1, l2),
                        "name": l2,
                        "weight": None,
                        "weight_source": "absent_in_document",
                        "collection_items": [],
                    }
                    pi["secondary_indicators"].append(l2_entry)

                item_id = indicator_id(self._doc_id, l1, l2, l3)
                if not any(x["indicator_id"] == item_id
                           for x in l2_entry["collection_items"]):
                    l2_entry["collection_items"].append({
                        "indicator_id": item_id,
                        "name": l3,
                        "weight": None,
                        "weight_source": "absent_in_document",
                        "source_ref": {
                            "source_table_id": nt.source_table_id,
                            "row_index": row.source_row_index,
                        },
                    })

        primary_indicators = list(primary_map.values())
        total_items = sum(
            len(si["collection_items"])
            for pi in primary_indicators
            for si in pi["secondary_indicators"]
        )

        logger.info(
            "[WeightedIndicatorBuilder] %s: %d 个一级指标, %d 个二级指标, %d 个采集项",
            self._doc_id,
            len(primary_indicators),
            sum(len(p["secondary_indicators"]) for p in primary_indicators),
            total_items,
        )

        return GenericSection(
            section_id=self._section_id,
            section_type=SectionType.WEIGHTED_INDICATOR_TREE,
            raw_data={"primary_indicators": primary_indicators},
        )

    # ── 格式A：两级层级（一级→二级，含权重）────────────────────────────────

    def _build_two_level(self, tables) -> GenericSection:
        primary_map: dict[str, dict] = {}

        for nt in tables:
            for row in nt.rows:
                l1 = (row.cells.get("C_L1") or NullCell()).raw_value.strip()
                l2 = (row.cells.get("C_L2") or NullCell()).raw_value.strip()
                w_str = (row.cells.get("C_W") or NullCell()).raw_value.strip()
                ws = (row.cells.get("C_WS") or NullCell()).raw_value.strip()

                if not l1 or not l2:
                    continue

                try:
                    weight = float(w_str) if w_str else None
                except ValueError:
                    weight = None

                if l1 not in primary_map:
                    primary_map[l1] = {
                        "indicator_id": indicator_id(self._doc_id, l1),
                        "name": l1,
                        "weight": None,
                        "weight_source": "absent_in_document",
                        "secondary_indicators": [],
                    }

                l2_id = indicator_id(self._doc_id, l1, l2)
                if not any(x["indicator_id"] == l2_id
                           for x in primary_map[l1]["secondary_indicators"]):
                    primary_map[l1]["secondary_indicators"].append({
                        "indicator_id": l2_id,
                        "name": l2,
                        "weight": weight,
                        "weight_raw": ws,
                        "weight_source": (
                            "official_document" if weight is not None
                            else "absent_in_document"
                        ),
                        "source_ref": {
                            "source_table_id": nt.source_table_id,
                            "row_index": row.source_row_index,
                        },
                    })

        primary_indicators = list(primary_map.values())
        logger.info(
            "[WeightedIndicatorBuilder] %s: %d 个一级指标, %d 个二级指标",
            self._doc_id,
            len(primary_indicators),
            sum(len(p["secondary_indicators"]) for p in primary_indicators),
        )

        return GenericSection(
            section_id=self._section_id,
            section_type=SectionType.WEIGHTED_INDICATOR_TREE,
            raw_data={"primary_indicators": primary_indicators},
        )


class NullCell:
    raw_value = ""