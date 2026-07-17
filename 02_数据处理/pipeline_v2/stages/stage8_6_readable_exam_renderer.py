"""
Stage 8.6 人可读视图：ReadableExamPackRenderer。

把 assessment_exam_pack.json 的递归树（levels[].domains[]....questions[]/
foundation_indicators[]....questions[]）摊平成 assessment_exam_pack_readable.json：
每道题一个短引用编号（"L1-001"/"F-001"），配一份 ref_index 反查回原始
question_id。纯粹是摊平+编号，不重新生成内容、不调 LLM。

用户提修改意见时直接引用这个编号（"L1-001 的选项不对"），不用去数第几级
第几个域第几道题。
"""

from __future__ import annotations

from typing import Any

_MISSING_TEXT_PLACEHOLDER = "（原文缺失，待人工复核）"


class ReadableExamPackRenderer:
    """Flatten an exam pack's recursive tree into a human-referenceable view."""

    schema_version = "1.0"

    def render(self, exam_pack: dict[str, Any]) -> dict[str, Any]:
        meta = exam_pack.get("meta") or {}
        ref_index: dict[str, str] = {}

        levels = []
        for level_entry in exam_pack.get("levels") or []:
            level = level_entry.get("level")
            questions = []
            seq = 0
            for domain in level_entry.get("domains") or []:
                for path, question in self._walk_leaves(domain, []):
                    seq += 1
                    ref = f"L{level}-{seq:03d}"
                    ref_index[ref] = question.get("question_id", "")
                    questions.append(self._readable_question(ref, path, question))
            levels.append(
                {
                    "level": level,
                    "level_label": level_entry.get("level_label", ""),
                    "questions": questions,
                }
            )

        foundation_questions = []
        f_seq = 0
        for root in exam_pack.get("foundation_indicators") or []:
            for path, question in self._walk_leaves(root, []):
                f_seq += 1
                ref = f"F-{f_seq:03d}"
                ref_index[ref] = question.get("question_id", "")
                foundation_questions.append(self._readable_question(ref, path, question))

        return {
            "meta": {
                "artifact_type": "assessment_exam_pack_readable",
                "schema_version": self.schema_version,
                "document_id": meta.get("document_id", ""),
            },
            "levels": levels,
            "foundation_questions": foundation_questions,
            "ref_index": ref_index,
        }

    @classmethod
    def _walk_leaves(
        cls,
        node: dict[str, Any],
        trail: list[str],
    ) -> list[tuple[str, dict[str, Any]]]:
        next_trail = trail + [node.get("name", "")]
        if "questions" in node:
            return [(" › ".join(next_trail), question) for question in node["questions"]]
        found: list[tuple[str, dict[str, Any]]] = []
        for child in node.get("children") or []:
            found.extend(cls._walk_leaves(child, next_trail))
        return found

    @staticmethod
    def _readable_question(ref: str, path: str, question: dict[str, Any]) -> dict[str, Any]:
        # requires_review 不等于"正文缺失"——Task #51-C 的 unresolved 标记
        # 传导（tools/apply_unresolved_flags_gbt43439.py）也会把这个字段
        # 置 True，但那种情况下 question_text 本身是真实完整的，只是内容
        # 被标记为已知有问题。只有真的没有 question_text 时才用占位符，
        # 不能一看到 requires_review 就无脑吞掉真实文本。
        question_text = question.get("question_text", "")
        if question_text:
            text = question_text
        else:
            text = _MISSING_TEXT_PLACEHOLDER
        needs_review = bool(question.get("requires_review"))

        options = [option.get("label", "") for option in question.get("options") or []]

        return {
            "ref": ref,
            "path": path,
            "question": text,
            "options": options,
            "needs_review": needs_review,
        }
