from __future__ import annotations

from dataclasses import dataclass

from contracts import RawContentBlock
from text_extractors.heading_tree import HeadingNode, HeadingTree


@dataclass
class AbilitySection:
    heading_block_id: str
    heading_number: str
    heading_text: str
    heading_path: list[str]
    content_blocks: list[RawContentBlock]
    page: int
    overview_text: str = ""


class AbilitySectionExtractor:
    """Extract body sections whose heading is an ability-level standard."""

    def extract(self, tree: HeadingTree) -> list[AbilitySection]:
        sections: list[AbilitySection] = []
        for node in self._walk(tree.top_level):
            if not self._is_ability_standard_heading(node):
                continue
            heading_number = node.heading_number or self._derive_missing_heading_number(node)
            if not heading_number:
                continue
            sections.append(
                AbilitySection(
                    heading_block_id=node.block_id,
                    heading_number=heading_number,
                    heading_text=node.text,
                    heading_path=node.path_texts,
                    content_blocks=self._section_content_blocks(node),
                    page=node.block.page,
                    overview_text=self._sibling_overview_text(node),
                )
            )
        return sections

    @staticmethod
    def _sibling_overview_text(node: HeadingNode) -> str:
        """"概述"和"能力等级标准"是同一父标题下的兄弟节点——
        AbilitySectionExtractor 本身只沿"能力等级标准"往下收集内容，
        从不回头看兄弟节点，导致"概述"段落被完全丢弃（真实样本，
        GBT36073"8.2 数据分布"：唯一保留完整"CDE"/"SOR"缩写词的段落）。
        这里补一步：查找同级兄弟里标题含"概述"的节点，把它的正文
        拼接返回，不做任何插入/改写条款文本的动作。
        """
        if node.parent is None:
            return ""
        for sibling in node.parent.children:
            if sibling is node or "概述" not in sibling.text:
                continue
            parts = [b.text for b in sibling.content_blocks if str(b.text or "").strip()]
            return "\n".join(parts)
        return ""

    def _walk(self, nodes: list[HeadingNode]):
        for node in nodes:
            yield node
            yield from self._walk(node.children)

    @staticmethod
    def _is_ability_standard_heading(node: HeadingNode) -> bool:
        text = node.text.lower()
        is_ability_heading = "能力等级标准" in text or "ability level standard" in text
        if not is_ability_heading:
            return False
        if not node.heading_number:
            return True
        return node.heading_number.split(".")[-1] == "4"

    def _section_content_blocks(self, node: HeadingNode) -> list[RawContentBlock]:
        blocks = list(node.content_blocks)
        for child in node.children:
            if not self._is_level_heading(child.text):
                continue
            blocks.append(child.block)
            blocks.extend(self._collect_subtree_content(child))
        return blocks

    def _collect_subtree_content(self, node: HeadingNode) -> list[RawContentBlock]:
        blocks = list(node.content_blocks)
        for child in node.children:
            if not self._is_level_heading(child.text):
                continue
            blocks.append(child.block)
            blocks.extend(self._collect_subtree_content(child))
        return blocks

    @staticmethod
    def _is_level_heading(text: str) -> bool:
        lowered = text.lower()
        labels = (
            "初始级",
            "受管理级",
            "稳健级",
            "量化管理级",
            "优化级",
            "initial",
            "managed",
            "robust",
            "defined",
            "quantitative",
            "optimized",
            "optimised",
        )
        return any(label in lowered or label in text for label in labels)

    @staticmethod
    def _derive_missing_heading_number(node: HeadingNode) -> str:
        if node.parent is None:
            return ""

        parent_number = node.parent.heading_number
        if parent_number:
            parent_parts = parent_number.split(".")
            try:
                parent_parts[-1] = str(int(parent_parts[-1]) + 1)
            except ValueError:
                return ""
            return ".".join(parent_parts)

        siblings = node.parent.children
        try:
            index = siblings.index(node)
        except ValueError:
            return ""

        for sibling in reversed(siblings[:index]):
            number = sibling.heading_number
            if not number:
                continue
            parts = number.split(".")
            try:
                parts[-1] = str(int(parts[-1]) + 1)
            except ValueError:
                return ""
            return ".".join(parts)

        return ""
