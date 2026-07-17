from __future__ import annotations

from dataclasses import dataclass, field

from contracts import RawContentBlock


@dataclass
class HeadingNode:
    block: RawContentBlock
    depth: int
    parent: "HeadingNode | None" = None
    children: list["HeadingNode"] = field(default_factory=list)
    content_blocks: list[RawContentBlock] = field(default_factory=list)

    @property
    def block_id(self) -> str:
        return self.block.block_id

    @property
    def text(self) -> str:
        return self.block.text

    @property
    def heading_number(self) -> str:
        return self.block.heading_number

    @property
    def path(self) -> list["HeadingNode"]:
        nodes: list[HeadingNode] = []
        current: HeadingNode | None = self
        while current is not None:
            nodes.append(current)
            current = current.parent
        return list(reversed(nodes))

    @property
    def path_texts(self) -> list[str]:
        return [node.text for node in self.path]


@dataclass
class HeadingTree:
    top_level: list[HeadingNode] = field(default_factory=list)
    by_number: dict[str, HeadingNode] = field(default_factory=dict)
    by_block_id: dict[str, HeadingNode] = field(default_factory=dict)

    def find_by_number(self, heading_number: str) -> HeadingNode | None:
        return self.by_number.get(heading_number)


class HeadingTreeBuilder:
    """Build a heading hierarchy from RawContentBlock heading markers."""

    def build(self, blocks: list[RawContentBlock]) -> HeadingTree:
        tree = HeadingTree()
        stack: list[HeadingNode] = []

        for block in blocks:
            if self._is_heading(block):
                depth = self._heading_depth(block)
                if block.heading_number:
                    while stack and stack[-1].depth >= depth:
                        stack.pop()
                elif stack:
                    depth = stack[-1].depth + 1

                parent = stack[-1] if stack else None
                node = HeadingNode(block=block, depth=depth, parent=parent)
                if parent is None:
                    tree.top_level.append(node)
                else:
                    parent.children.append(node)

                stack.append(node)
                tree.by_block_id[block.block_id] = node
                if block.heading_number:
                    tree.by_number[block.heading_number] = node
                continue

            if stack:
                stack[-1].content_blocks.append(block)

        return tree

    @staticmethod
    def _is_heading(block: RawContentBlock) -> bool:
        return bool(block.heading_level or block.heading_number)

    @staticmethod
    def _heading_depth(block: RawContentBlock) -> int:
        if block.heading_number:
            return block.heading_number.count(".") + 1
        return max(block.heading_level, 1)
