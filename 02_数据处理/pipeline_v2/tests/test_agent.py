"""
tests/test_agent.py
====================
AI Agent 集成测试 — 住宅建设管理评估。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

# 确保能导入
sys.path.insert(0, str(Path(__file__).parent.parent))

from agent_core import AgentLoop, AgentContext, ToolRegistry
from agent_tools import ALL_TOOLS


# ── Fixtures ──────────────────────────────────────

@pytest.fixture
def registry():
    """创建完整的工具注册表。"""
    reg = ToolRegistry()
    for tool in ALL_TOOLS:
        reg.register(tool)
    return reg


@pytest.fixture
def building_context(tmp_path):
    """创建 BUILDING_RESIDENTIAL 的 AgentContext（建筑行业）。"""
    ROOT = Path(__file__).parent.parent.parent.parent  # 住宅建设管理评估/
    return AgentContext(
        goal="分析住宅建设管理评估文档",
        document_id="BUILDING_RESIDENTIAL",
        output_dir=str(tmp_path / "output_agent"),
        flat_json_path=str(ROOT / "02_数据处理/住宅建设管理数据/flattened_tables_building.json"),
        raw_json_path=str(ROOT / "01_数据准备/住宅建设管理/test_content_list_v2.json"),
        max_rounds=10,
    )


@pytest.fixture
def sme_context(tmp_path):
    """创建 SME_2024 的 AgentContext（兼容旧测试，实际指向建筑数据）。"""
    ROOT = Path(__file__).parent.parent.parent.parent  # 住宅建设管理评估/
    return AgentContext(
        goal="分析住宅建设管理评估文档",
        document_id="BUILDING_RESIDENTIAL",
        output_dir=str(tmp_path / "output_agent"),
        flat_json_path=str(ROOT / "02_数据处理/住宅建设管理数据/flattened_tables_building.json"),
        raw_json_path=str(ROOT / "01_数据准备/住宅建设管理/test_content_list_v2.json"),
        max_rounds=10,
    )


# ── 单元测试 ──────────────────────────────────────

class TestToolRegistry:
    """工具注册表测试。"""

    def test_all_tools_registered(self, registry):
        """5 个工具全部注册。"""
        names = [t.name for t in registry.list_tools()]
        assert len(names) == 5
        assert "load_document" in names
        assert "build_all" in names
        assert "final_report" in names

    def test_get_existing_tool(self, registry):
        """查找已注册工具。"""
        tool = registry.get("load_document")
        assert tool is not None
        assert tool.name == "load_document"
        assert callable(tool.func)

    def test_get_nonexistent_tool(self, registry):
        """查找不存在的工具返回 None。"""
        assert registry.get("nonexistent") is None

    def test_execute_nonexistent_tool(self, registry, sme_context):
        """执行不存在的工具返回错误。"""
        result = registry.execute("nonexistent", sme_context)
        assert result["success"] is False
        assert "未知工具" in result["error"]

    def test_tool_descriptions(self, registry):
        """工具描述非空且包含工具名。"""
        desc = registry.descriptions()
        assert "load_document" in desc
        assert "build_all" in desc
        assert "final_report" in desc

    def test_tool_categories(self, registry):
        """每个工具有分类标签。"""
        for tool in registry.list_tools():
            assert tool.category in ("input", "analysis", "build", "validate", "report")


class TestAgentContext:
    """AgentContext 测试。"""

    def test_init(self, sme_context):
        assert sme_context.document_id == "SME_2024"
        assert sme_context.round_count == 0
        assert sme_context.completed_stages == []
        assert sme_context.errors == []

    def test_state_text(self, sme_context):
        text = sme_context.to_state_text()
        assert "SME_2024" in text
        assert "目标" in text

    def test_add_history(self, sme_context):
        sme_context.add_history("加载文档", "load_document()", "13张表, 34正文块")
        assert len(sme_context.history) == 1
        assert "load_document" in sme_context.recent_history()

    def test_recent_history_limit(self, sme_context):
        for i in range(10):
            sme_context.add_history(f"thought {i}", f"action {i}", f"obs {i}")
        recent = sme_context.recent_history(n=3)
        assert "thought 7" in recent
        assert "thought 9" in recent
        assert "thought 0" not in recent  # should be truncated


# ── 集成测试 ──────────────────────────────────────

class TestAgentTools:
    """工具函数集成测试。"""

    def test_load_document_success(self, registry, sme_context):
        result = registry.execute("load_document", sme_context)
        assert result["success"] is True
        assert result["data"]["table_count"] >= 0
        assert "加载完成" in result["summary"]

    def test_load_document_missing_file(self, sme_context):
        sme_context.flat_json_path = "/nonexistent/file.json"
        from agent_tools import tool_load_document
        result = tool_load_document(sme_context)
        assert result["success"] is False

    def test_profile_structure(self, registry, sme_context):
        result = registry.execute("profile_structure", sme_context)
        assert result["success"] is True
        assert "table_count" in result.get("data", {})

    def test_understand_document_with_fixture(self, registry, sme_context):
        result = registry.execute("understand_document", sme_context)
        # 应该有 fixture（output_all/SME_2024/document_understanding.json）
        assert result["success"] is True
        assert "document_class" in result.get("data", {})

    def test_build_all(self, registry, sme_context):
        # 前置步骤
        registry.execute("load_document", sme_context)
        registry.execute("understand_document", sme_context)
        # 一键构建
        result = registry.execute("build_all", sme_context)
        assert result["success"] is True
        assert result["data"]["generated_count"] >= 5
        # missing_files 应该为空（所有关键文件都生成了）
        assert result["data"]["missing_files"] == []

    def test_final_report(self, registry, sme_context):
        registry.execute("load_document", sme_context)
        registry.execute("understand_document", sme_context)
        registry.execute("build_all", sme_context)
        result = registry.execute("final_report", sme_context)
        assert result["success"] is True
        assert "total_files" in result.get("data", {})

    def test_full_pipeline_equivalent(self, registry, sme_context):
        """端到端测试：Agent全链路产出应与Pipeline一致。"""
        tool_order = [
            "load_document", "profile_structure", "understand_document",
            "build_all", "final_report",
        ]
        for tool_name in tool_order:
            result = registry.execute(tool_name, sme_context)
            assert result["success"], f"{tool_name} 失败: {result.get('error')}"

        out_dir = Path(sme_context.output_dir)
        assert (out_dir / "canonical_source_model.yaml").exists()
        assert (out_dir / "assessment_exam_pack.html").exists()
        assert (out_dir / "scoring_spec.yaml").exists()
        assert (out_dir / "questionnaire.json").exists()
        assert (out_dir / "agent_final_report.md").exists()


# ── AgentLoop 测试 ────────────────────────────────

class TestAgentLoop:
    """Agent 循环测试。"""

    def test_parse_valid_tool_call(self):
        """解析正确的工具调用JSON。"""
        text = '```json\n{"thought": "test", "tool": "load_document", "params": {}}\n```'
        loop = AgentLoop.__new__(AgentLoop)
        result = loop._parse_response(text)
        assert result is not None
        assert result["tool"] == "load_document"

    def test_parse_final_answer(self):
        """解析最终答案JSON。"""
        text = '```json\n{"thought": "done", "final_answer": "任务完成"}\n```'
        loop = AgentLoop.__new__(AgentLoop)
        result = loop._parse_response(text)
        assert result is not None
        assert result["final_answer"] == "任务完成"

    def test_parse_empty(self):
        """空输入返回 None。"""
        loop = AgentLoop.__new__(AgentLoop)
        assert loop._parse_response("") is None

    def test_parse_invalid(self):
        """无效JSON返回 None。"""
        loop = AgentLoop.__new__(AgentLoop)
        assert loop._parse_response("这不是JSON") is None
