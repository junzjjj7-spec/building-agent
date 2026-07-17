"""
Stage 7: assessment blueprint builder.

This stage mechanically maps classified semantic nodes into a questionnaire
blueprint. It does not call LLMs and does not reinterpret source text.
"""

from __future__ import annotations

import re
from collections import OrderedDict, defaultdict
from datetime import datetime, timezone
from typing import Any

from utils.grading_rules import extract_grading_rules_from_table
from utils.text_signals import (
    classify_option_type,
    question_sequence_id,
    split_checkbox_options,
)


_WEIGHT_SUFFIX_RE = re.compile(r"^(.+?)(\d+(?:\.\d+)?)\s*%$")
_STAR_MARKER_RE = re.compile(r"[*＊★]")


class BlueprintBuilder:
    """Build an assessment blueprint from the Stage 6 semantic model."""

    schema_version = "1.0"

    def build(
        self,
        semantic_model: dict[str, Any],
        *,
        normalized_tables: list[Any] | None = None,
        canonical_source_model: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        normalized_tables = normalized_tables or []
        canonical_source_model = canonical_source_model or {}
        nodes = list(semantic_model.get("nodes") or [])
        section_map: OrderedDict[str, dict[str, Any]] = OrderedDict()
        scenario_constraints = self._scenario_constraints(normalized_tables)
        issues: list[dict[str, Any]] = []

        for node in nodes:
            node_type = str(node.get("node_type", ""))
            if node_type in {"constraint_rule", "applicability_rule"}:
                section = self._section_for(section_map, node)
                group = self._group_for(section, node)
                group["rules"].append(self._rule_binding(node))
            elif node_type == "scoring_rule":
                section = self._section_for(section_map, node)
                group = self._group_for(section, node)
                group["scoring_bindings"].append(self._rule_binding(node))

        grouped_nodes = self._question_nodes_by_group(nodes)
        for merge_group, question_nodes in grouped_nodes.items():
            first = question_nodes[0]
            section = self._section_for(section_map, first)
            group = self._group_for(section, first)
            if self._is_maturity_scale(question_nodes):
                group["questions"].append(
                    self._maturity_scale_question(
                        merge_group,
                        question_nodes,
                        scenario_constraints=scenario_constraints,
                        issues=issues,
                    )
                )
            else:
                for node in question_nodes:
                    group["questions"].append(self._single_question(node))

        sections = list(section_map.values())
        self._sort_nested_items(sections)
        foundation_items = self._canonical_foundation_items(
            canonical_source_model,
            normalized_tables,
            issues=issues,
        ) or self._foundation_items(normalized_tables)
        grading_rules = self._grading_rules(
            normalized_tables,
            canonical_source_model=canonical_source_model,
            issues=issues,
        )

        question_count = sum(
            len(group["questions"])
            for section in sections
            for group in section["groups"]
        ) + len(foundation_items)
        return {
            "meta": {
                "artifact_type": "assessment_blueprint",
                "schema_version": self.schema_version,
                "document_id": semantic_model.get("meta", {}).get("document_id", ""),
                "source_artifact_type": semantic_model.get("meta", {}).get("artifact_type", ""),
                "section_count": len(sections),
                "question_count": question_count,
                "foundation_question_count": len(foundation_items),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "builder_version": "stage7-v0.1",
            },
            "sections": sections,
            "foundation_items": foundation_items,
            "grading_rules": grading_rules,
            "issues": issues,
        }

    def _question_nodes_by_group(
        self,
        nodes: list[dict[str, Any]],
    ) -> OrderedDict[str, list[dict[str, Any]]]:
        grouped: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        singles: dict[str, int] = defaultdict(int)
        for node in nodes:
            if node.get("node_type") not in {
                "assessment_item",
                "level_description",
                "evidence_requirement",
            }:
                continue
            merge_group = str(node.get("merge_group", "")).strip()
            if not merge_group:
                singles["single"] += 1
                merge_group = f"SINGLE_{node.get('node_id', singles['single'])}"
            grouped.setdefault(merge_group, []).append(node)
        return grouped

    def _maturity_scale_question(
        self,
        merge_group: str,
        nodes: list[dict[str, Any]],
        *,
        scenario_constraints: dict[str, Any] | None = None,
        issues: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        first = nodes[0]
        options = [
            {
                "level": node.get("level"),
                "level_label": node.get("level_label", ""),
                "text": self._node_text(node),
                "source_node_id": node.get("node_id", ""),
                "source_refs": list(node.get("source_refs") or []),
                "evidence_type": node.get("evidence_type", ""),
            }
            for node in sorted(nodes, key=self._level_sort_key)
        ]
        question_id = f"Q_{merge_group}"
        question = {
            "question_id": question_id,
            "question_type": "maturity_scale",
            "title": self._question_title(first),
            "merge_group": merge_group,
            "source_node_ids": [node.get("node_id", "") for node in nodes],
            "options": options,
        }

        # 优先读 canonical model 一路透传下来的 is_required（Stage 4 的
        # ScenarioMatrixBuilder 算好、Stage 5/6 透传的星号约束标记）——
        # 不依赖 normalized_tables，rebuild_from_canonical() 场景（只有
        # canonical model）也能拿到正确结果。只有 node 上没有这个字段
        # （旧 canonical model，还没经过这次修复）才回退到现场扫
        # normalized_tables，并记一条 constraint_metadata_missing 警告，
        # 如实反映这条约束信息是靠回退路径拼出来的、不如持久化字段可靠。
        if first.get("is_required") is not None:
            question["constraint"] = bool(first["is_required"])
            question["constraint_source"] = "canonical_is_required"
        else:
            constraint = self._constraint_for_question(nodes, scenario_constraints or {})
            if constraint is not None:
                question["constraint"] = constraint
                question["constraint_source"] = (
                    "source_star_marker" if constraint else "source_star_marker_absent"
                )
            if issues is not None:
                issues.append({
                    "code": "constraint_metadata_missing",
                    "severity": "warning",
                    "question_id": question_id,
                    "message": (
                        "node 上没有 is_required 字段，约束标记回退到现场扫描"
                        " normalized_tables 得出；离开 normalized_tables"
                        "（如 rebuild_from_canonical）重跑会拿不到这个结果。"
                    ),
                })
        return question

    def _single_question(self, node: dict[str, Any]) -> dict[str, Any]:
        node_type = str(node.get("node_type", ""))
        question_type = "evidence_check" if node_type == "evidence_requirement" else "binary_check"
        return {
            "question_id": f"Q_{node.get('node_id', '')}",
            "question_type": question_type,
            "title": self._question_title(node),
            "text": self._node_text(node),
            "source_node_id": node.get("node_id", ""),
            "source_refs": list(node.get("source_refs") or []),
            "evidence_type": node.get("evidence_type", ""),
        }

    def _canonical_foundation_items(
        self,
        canonical_source_model: dict[str, Any],
        normalized_tables: list[Any],
        issues: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        indicator_section = self._weighted_indicator_section(canonical_source_model)
        if not indicator_section:
            return []

        # 现场扫描 normalized_tables 只在 collection_item 自己没有持久化
        # 题目元数据（question_text，Stage 4 的 WeightedIndicatorBuilder
        # 透传的）时才需要——离开 normalized_tables 的
        # rebuild_from_canonical() 场景下，这个 fallback map 天然是空的，
        # 完全依赖 collection 自带字段。
        question_items = {
            self._foundation_name_key(str(item.get("collection_item", ""))): item
            for item in self._foundation_question_items(normalized_tables)
            if item.get("collection_item")
        }
        items: list[dict[str, Any]] = []
        for primary in indicator_section.get("primary_indicators") or []:
            primary_name = str(primary.get("name") or "").strip()
            for secondary in primary.get("secondary_indicators") or []:
                secondary_name = str(secondary.get("name") or "").strip()
                for collection in secondary.get("collection_items") or []:
                    collection_name = str(collection.get("name") or "").strip()
                    if not primary_name or not collection_name:
                        continue

                    canonical_question_text = str(collection.get("question_text") or "").strip()
                    if canonical_question_text:
                        question_text = canonical_question_text
                        sequence = str(collection.get("question_sequence") or "")
                        question_type = str(collection.get("question_type") or "unknown")
                        options = list(collection.get("question_options") or [])
                        question_source_ref = None
                    else:
                        fallback_item = question_items.get(
                            self._foundation_name_key(collection_name), {},
                        )
                        question_text = str(fallback_item.get("question") or "").strip()
                        if not question_text:
                            if issues is not None:
                                issues.append({
                                    "code": "foundation_item_dropped_no_question_text",
                                    "severity": "error",
                                    "collection_item": collection_name,
                                    "message": (
                                        "collection_item 既没有持久化的"
                                        " question_text，现场扫描"
                                        " normalized_tables 也找不到对应"
                                        "题目正文，该 foundation item 已"
                                        "被跳过（静默丢题）。"
                                    ),
                                })
                            continue
                        sequence = str(fallback_item.get("sequence") or "")
                        question_type = str(fallback_item.get("type") or "unknown")
                        options = list(fallback_item.get("options") or [])
                        question_source_ref = fallback_item.get("source_ref")
                        if issues is not None:
                            issues.append({
                                "code": "foundation_question_metadata_missing",
                                "severity": "warning",
                                "collection_item": collection_name,
                                "message": (
                                    "collection_item 上没有持久化的题目正文"
                                    "（question_text），回退到现场扫描"
                                    " normalized_tables 得出；离开"
                                    " normalized_tables（如"
                                    " rebuild_from_canonical）重跑会拿不到"
                                    "这个结果。"
                                ),
                            })

                    source_ref = dict(collection.get("source_ref") or {})
                    item = {
                        "id": question_sequence_id(sequence, len(items) + 1),
                        "indicator_path": " > ".join(
                            part for part in [
                                primary_name,
                                secondary_name,
                                collection_name,
                            ]
                            if part
                        ),
                        "weight": " × ".join(
                            self._format_weight_percent(value)
                            for value in [
                                primary.get("weight"),
                                secondary.get("weight"),
                                collection.get("weight"),
                            ]
                            if value is not None
                        ),
                        "type": question_type,
                        "question": question_text,
                        "options": options,
                        "source_ref": source_ref,
                    }
                    if question_source_ref:
                        item["question_source_ref"] = dict(question_source_ref)
                    items.append(item)
        return self._deduplicate_foundation_items(items)

    @staticmethod
    def _weighted_indicator_section(
        canonical_source_model: dict[str, Any],
    ) -> dict[str, Any]:
        for section in canonical_source_model.get("sections") or []:
            if section.get("section_type") != "weighted_indicator_tree":
                continue
            data = section.get("data") or section.get("raw_data") or {}
            if data.get("primary_indicators"):
                return data
        return {}

    def _foundation_question_items(
        self,
        normalized_tables: list[Any],
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for table in normalized_tables:
            if getattr(table, "semantic_role", "") != "question_option_table":
                continue
            columns = self._question_option_columns(table)
            last_path: list[tuple[str, str]] = [("", ""), ("", ""), ("", "")]
            for row in getattr(table, "rows", []) or []:
                for idx, col_id in enumerate(columns["path"]):
                    raw = self._cell_text(row, col_id)
                    if raw:
                        last_path[idx] = self._split_weight(raw)
                collection_item = last_path[2][0]
                question_text, options = split_checkbox_options(
                    self._cell_text(row, columns["question"])
                )
                if not collection_item or not question_text:
                    continue
                items.append({
                    "collection_item": collection_item,
                    "sequence": self._cell_text(row, columns["sequence"]),
                    "type": classify_option_type(
                        self._cell_text(row, columns["option_type"])
                    ),
                    "question": question_text,
                    "options": options,
                    "source_ref": {
                        "source_table_id": getattr(table, "source_table_id", ""),
                        "row_index": getattr(row, "source_row_index", -1),
                    },
                })
        return items

    @staticmethod
    def _foundation_name_key(raw: str) -> str:
        return re.sub(r"\s+", "", str(raw or "")).strip()

    @staticmethod
    def _format_weight_percent(value: Any) -> str:
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return str(value)
        percent = numeric * 100
        if percent.is_integer():
            return f"{int(percent)}%"
        return f"{percent:g}%"

    def _foundation_items(self, normalized_tables: list[Any]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for table in normalized_tables:
            if getattr(table, "semantic_role", "") != "question_option_table":
                continue
            columns = self._question_option_columns(table)
            last_path: list[tuple[str, str]] = [("", ""), ("", ""), ("", "")]
            for row in getattr(table, "rows", []) or []:
                path_parts: list[str] = []
                weights: list[str] = []
                for idx, col_id in enumerate(columns["path"]):
                    raw = self._cell_text(row, col_id)
                    if raw:
                        last_path[idx] = self._split_weight(raw)
                    name, weight = last_path[idx]
                    path_parts.append(name)
                    weights.append(weight)

                path_parts = [part for part in path_parts if part]
                question_text, options = split_checkbox_options(
                    self._cell_text(row, columns["question"])
                )
                if not path_parts or not question_text:
                    continue

                raw_sequence = self._cell_text(row, columns["sequence"])
                source_ref = {
                    "source_table_id": getattr(table, "source_table_id", ""),
                    "row_index": getattr(row, "source_row_index", -1),
                }
                items.append(
                    {
                        "id": question_sequence_id(raw_sequence, len(items) + 1),
                        "indicator_path": " > ".join(path_parts),
                        "weight": " × ".join(weight for weight in weights if weight),
                        "type": classify_option_type(
                            self._cell_text(row, columns["option_type"])
                        ),
                        "question": question_text,
                        "options": options,
                        "source_ref": source_ref,
                    }
                )
        return self._deduplicate_foundation_items(items)

    def _canonical_grading_rules(
        self,
        canonical_source_model: dict[str, Any],
    ) -> list[dict[str, Any]] | None:
        """优先读 canonical model 里持久化的 grading_rule_table section
        （Stage 4 的 GradingRuleBuilder 已经解析好），不存在时返回 None
        （不是空列表——空列表意味着"确认没有规则"，None 意味着"这份
        canonical model 没有这个 section，需要回退"，两者语义不同）。"""
        for section in canonical_source_model.get("sections") or []:
            if section.get("section_type") != "grading_rule_table":
                continue
            data = section.get("data") or section.get("raw_data") or {}
            return list(data.get("grading_rules") or [])
        return None

    def _grading_rules(
        self,
        normalized_tables: list[Any],
        canonical_source_model: dict[str, Any] | None = None,
        issues: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        canonical_rules = self._canonical_grading_rules(canonical_source_model or {})
        if canonical_rules is not None:
            return canonical_rules

        rules: list[dict[str, Any]] = []
        scanned_any_scoring_table = False
        for table in normalized_tables:
            if getattr(table, "semantic_role", "") != "scoring_rule_table":
                continue
            scanned_any_scoring_table = True
            rules.extend(extract_grading_rules_from_table(table))
        rules.sort(key=lambda rule: int(rule.get("level", 9999)))

        if scanned_any_scoring_table and issues is not None:
            issues.append({
                "code": "grading_rules_metadata_missing",
                "severity": "warning",
                "message": (
                    "canonical model 里没有持久化的 grading_rule_table"
                    " section，回退到现场扫描 normalized_tables 得出；"
                    "离开 normalized_tables（如 rebuild_from_canonical）"
                    "重跑会拿不到这个结果。"
                ),
            })
        return rules

    def _scenario_constraints(self, normalized_tables: list[Any]) -> dict[str, Any]:
        known = False
        has_star_markers = False
        by_source: dict[tuple[str, int], bool] = {}
        by_name: dict[str, bool] = {}

        for table in normalized_tables:
            if getattr(table, "semantic_role", "") != "level_requirement_matrix":
                continue
            known = True
            columns = list(getattr(table, "columns", []) or [])
            group_col = self._scenario_group_column(table)
            scenario_col = self._scenario_name_column(table)
            for row in getattr(table, "rows", []) or []:
                raw_group = self._cell_text(row, group_col)
                raw_scenario = self._cell_text(row, scenario_col)
                scenario_name = self._strip_star_marker(raw_scenario)
                if not scenario_name or self._is_header_word(scenario_name):
                    continue
                starred = bool(_STAR_MARKER_RE.search(raw_group) or _STAR_MARKER_RE.search(raw_scenario))
                source_key = (
                    str(getattr(table, "source_table_id", "")),
                    int(getattr(row, "source_row_index", -1)),
                )
                by_source[source_key] = by_source.get(source_key, False) or starred
                name_key = self._scenario_name_key(scenario_name)
                by_name[name_key] = by_name.get(name_key, False) or starred
                has_star_markers = has_star_markers or starred

        return {
            "known": known and has_star_markers,
            "by_source": by_source,
            "by_name": by_name,
        }

    @staticmethod
    def _scenario_group_column(table: Any) -> str:
        return BlueprintBuilder._column_id(
            table,
            ("一级指标", "场景组", "维度"),
            "C0",
        )

    @staticmethod
    def _scenario_name_column(table: Any) -> str:
        return BlueprintBuilder._column_id(
            table,
            ("业务场景", "二级指标", "场景名称", "场景"),
            "C1",
        )

    @staticmethod
    def _strip_star_marker(raw: str) -> str:
        text = _STAR_MARKER_RE.sub("", str(raw or ""))
        text = re.sub(r"\s+", "", text)
        return text.strip()

    @staticmethod
    def _scenario_name_key(raw: str) -> str:
        return re.sub(r"\s+", "", str(raw or "")).strip()

    @staticmethod
    def _is_header_word(text: str) -> bool:
        compact = re.sub(r"[\s()（）]+", "", str(text or ""))
        return compact in {
            "一级指标",
            "二级指标",
            "业务场景",
            "二级指标业务场景",
            "指标",
            "场景",
            "序号",
            "编号",
        }

    def _constraint_for_question(
        self,
        nodes: list[dict[str, Any]],
        scenario_constraints: dict[str, Any],
    ) -> bool | None:
        if not scenario_constraints.get("known"):
            return None

        by_source = scenario_constraints.get("by_source") or {}
        for node in nodes:
            for source_ref in node.get("source_refs") or []:
                source_key = (
                    str(source_ref.get("source_table_id", "")),
                    int(source_ref.get("row_index", -1)),
                )
                if source_key in by_source:
                    return bool(by_source[source_key])

        by_name = scenario_constraints.get("by_name") or {}
        first = nodes[0] if nodes else {}
        path = [
            str(part).strip()
            for part in (first.get("path") or [])
            if str(part).strip()
        ]
        candidates = [self._question_title(first)]
        if path:
            candidates.append(path[-1])

        for candidate in candidates:
            key = self._scenario_name_key(candidate)
            if key in by_name:
                return bool(by_name[key])
            for known_name, is_constraint in by_name.items():
                if key and len(key) >= 2 and (key in known_name or known_name in key):
                    return bool(is_constraint)

        return False

    @staticmethod
    def _question_option_columns(table: Any) -> dict[str, Any]:
        return {
            "path": [
                BlueprintBuilder._column_id(table, ("一级指标",), "C0"),
                BlueprintBuilder._column_id(table, ("二级指标",), "C1"),
                BlueprintBuilder._column_id(table, ("采集项", "三级指标"), "C2"),
            ],
            "sequence": BlueprintBuilder._column_id(table, ("序号", "编号"), "C3"),
            "question": BlueprintBuilder._column_id(table, ("题目", "问题"), "C4"),
            "option_type": BlueprintBuilder._column_id(table, ("选项类型", "题型"), "C5"),
        }

    @staticmethod
    def _column_id(table: Any, tokens: tuple[str, ...], fallback: str) -> str:
        for column in getattr(table, "columns", []) or []:
            header = str(
                getattr(column, "normalized_header", "")
                or getattr(column, "original_header", "")
            ).strip()
            if any(token in header for token in tokens):
                return str(getattr(column, "column_id", fallback))
        return fallback

    @staticmethod
    def _cell_text(row: Any, column_id: str) -> str:
        cell = (getattr(row, "cells", {}) or {}).get(column_id)
        if cell is None:
            return ""
        return str(getattr(cell, "raw_value", cell) or "").strip()

    @staticmethod
    def _split_weight(raw: str) -> tuple[str, str]:
        text = re.sub(r"\s+", "", str(raw or ""))
        match = _WEIGHT_SUFFIX_RE.match(text)
        if not match:
            return text, ""
        return match.group(1).strip(), f"{match.group(2)}%"

    # _split_question_options/_question_id/_question_type 已经搬到
    # utils/text_signals.py（split_checkbox_options/question_sequence_id/
    # classify_option_type），Stage 4 的 WeightedIndicatorBuilder 持久化
    # 题目元数据时复用同一份实现，避免两处各写一份悄悄分叉。

    @staticmethod
    def _deduplicate_foundation_items(
        items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        deduped: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        for item in items:
            item_id = str(item.get("id", "")).strip()
            key = (item_id, "") if item_id else ("", str(item.get("question", "")))
            if key not in deduped:
                deduped[key] = item
                continue
            if BlueprintBuilder._foundation_item_score(item) > BlueprintBuilder._foundation_item_score(deduped[key]):
                deduped[key] = item
        return list(deduped.values())

    @staticmethod
    def _foundation_item_score(item: dict[str, Any]) -> tuple[int, int, int]:
        path = str(item.get("indicator_path", ""))
        path_depth = len([part for part in path.split(" > ") if part.strip()])
        source_ref = item.get("source_ref") or {}
        source_table_id = str(source_ref.get("source_table_id", ""))
        table_rank = 0
        match = re.search(r"_T(\d+)$", source_table_id)
        if match:
            table_rank = -int(match.group(1))
        return path_depth, len(path), table_rank

    @staticmethod
    def _section_for(
        section_map: OrderedDict[str, dict[str, Any]],
        node: dict[str, Any],
    ) -> dict[str, Any]:
        path = [str(part).strip() for part in (node.get("path") or []) if str(part).strip()]
        title = path[0] if path else "未分组"
        section_id = f"S{len(section_map) + 1:03d}" if title not in section_map else section_map[title]["section_id"]
        return section_map.setdefault(
            title,
            {
                "section_id": section_id,
                "title": title,
                "groups": [],
            },
        )

    @staticmethod
    def _group_for(section: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
        path = [str(part).strip() for part in (node.get("path") or []) if str(part).strip()]
        title = path[1] if len(path) > 1 else path[0] if path else "默认分组"
        for group in section["groups"]:
            if group["title"] == title:
                return group
        group = {
            "group_id": f"{section['section_id']}_G{len(section['groups']) + 1:03d}",
            "title": title,
            "questions": [],
            "rules": [],
            "scoring_bindings": [],
        }
        section["groups"].append(group)
        return group

    @staticmethod
    def _rule_binding(node: dict[str, Any]) -> dict[str, Any]:
        return {
            "rule_type": node.get("node_type", ""),
            "text": BlueprintBuilder._node_text(node),
            "source_node_id": node.get("node_id", ""),
            "source_refs": list(node.get("source_refs") or []),
        }

    @staticmethod
    def _is_maturity_scale(nodes: list[dict[str, Any]]) -> bool:
        if len(nodes) > 1:
            return any(node.get("level") is not None for node in nodes)
        return nodes[0].get("node_type") == "level_description" or nodes[0].get("level") is not None

    @staticmethod
    def _question_title(node: dict[str, Any]) -> str:
        path = [str(part).strip() for part in (node.get("path") or []) if str(part).strip()]
        if len(path) >= 2:
            return path[-1]
        if path:
            return path[0]
        return str(node.get("node_id", "未命名题目"))

    @staticmethod
    def _node_text(node: dict[str, Any]) -> str:
        return str(
            node.get("normalized_text")
            or node.get("atomic_text")
            or node.get("original_text")
            or ""
        )

    @staticmethod
    def _level_sort_key(node: dict[str, Any]) -> tuple[int, str]:
        level = node.get("level")
        try:
            return int(level), str(node.get("node_id", ""))
        except (TypeError, ValueError):
            return 9999, str(node.get("node_id", ""))

    @staticmethod
    def _sort_nested_items(sections: list[dict[str, Any]]) -> None:
        for section in sections:
            for group in section["groups"]:
                group["questions"].sort(key=lambda question: question["question_id"])
                group["rules"].sort(key=lambda rule: rule["source_node_id"])
                group["scoring_bindings"].sort(key=lambda rule: rule["source_node_id"])
