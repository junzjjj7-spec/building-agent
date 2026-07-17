"""
agent_core.py
=============
AI Agent 循环引擎 — 把 Pipeline 升级为自主文档分析智能体。

核心设计：ReAct 模式 (Reasoning + Acting)
  1. Think:  LLM 分析当前状态，决定下一步
  2. Act:    执行选中的 Tool
  3. Observe: 观察 Tool 返回结果
  4. Replan:  如果任务未完成，回到 Think；否则输出最终报告

用法:
    from agent_core import AgentLoop, ToolRegistry, AgentContext
    from agent_tools import ALL_TOOLS

    registry = ToolRegistry()
    for tool in ALL_TOOLS:
        registry.register(tool)

    context = AgentContext(
        goal="分析 SME_2024 标准文档，生成评估问卷和评分规则",
        document_id="SME_2024",
        output_dir="output_agent",
    )

    agent = AgentLoop(
        llm_client=llm_client,
        registry=registry,
        context=context,
    )
    result = agent.run()
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

# ── 常量 ──────────────────────────────────────────
_MAX_ROUNDS = 20          # 最大循环轮数（防无限循环）
_ROUND_TIMEOUT = 120      # 单轮 LLM 调用超时（秒）
_TOOL_CALL_PATTERN = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)

# ── System Prompt ─────────────────────────────────
SYSTEM_PROMPT = """你是「住宅建设管理评估 AI 智能体」。你拥有6个专业工具，可以自主决策完成从标准文档解析到评估试卷生成的全流程。

你的核心能力是 **generate_exam** — 读取5个建筑行业数据源（GB/T 50378绿色建筑、GB/T 50375施工质量、JGJ 59安全检查、JGJ/T 494装配式、住宅建设综合管理），智能生成50道评估题目（25选择题+20判断题+5主观题），并自动生成HTML试卷和YAML问卷。

你必须像一位真正的评估专家一样：先加载文档了解内容，再分析结构，然后调用出题工具生成试卷，最后汇总报告。

## 可用工具

{tool_descriptions}

## 当前状态

{context_state}

## 决策规则

1. 每次只调用一个工具。
2. 如果工具返回 error，分析原因并决定：重试 / 跳过 / 换策略。
3. 如果工具返回 review_required，提示用户介入。
4. 当你判断任务目标已达成，输出 final_answer。
5. 不要编造结果——所有结论必须基于工具返回的实际数据。

## 建筑行业评估领域知识
- 评估维度：从业人员能力（5级成熟度） + 项目质量（百分制评分）
- 参考标准：GB/T 50378-2019（绿色建筑）、GB/T 50375-2016（施工质量）、JGJ/T 494-2022（装配式住宅）
- 能力域：项目管理、施工技术、安全管理、绿色建筑、数字化

## 输出格式

如果要调用工具，严格输出：
```json
{{
  "thought": "我需要先...",
  "tool": "工具名",
  "params": {{"参数名": "参数值"}}
}}
```

如果任务完成，严格输出：
```json
{{
  "thought": "任务已完成的理由...",
  "final_answer": "对用户的完整总结报告"
}}
```"""


# ── Data Classes ──────────────────────────────────

@dataclass
class AgentContext:
    """Agent 共享状态，在每轮循环中传递和更新。"""
    goal: str
    document_id: str
    output_dir: str
    flat_json_path: str = ""
    raw_json_path: str = ""
    max_rounds: int = _MAX_ROUNDS

    # 运行时状态
    round_count: int = 0
    completed_stages: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    tool_results: dict[str, Any] = field(default_factory=dict)
    history: list[dict] = field(default_factory=list)

    # 中间数据摘要（供 LLM 了解进度）
    table_count: int = 0
    block_count: int = 0
    document_class: str = ""
    section_count: int = 0
    requirement_count: int = 0
    validation_status: str = ""

    def to_state_text(self) -> str:
        """生成给 LLM 看的状态摘要。"""
        lines = [
            f"目标: {self.goal}",
            f"文档ID: {self.document_id}",
            f"输出目录: {self.output_dir}",
            f"当前轮次: {self.round_count}/{self.max_rounds}",
            f"已完成阶段: {', '.join(self.completed_stages) if self.completed_stages else '无'}",
        ]
        if self.table_count:
            lines.append(f"表格数: {self.table_count}")
        if self.block_count:
            lines.append(f"正文块数: {self.block_count}")
        if self.document_class:
            lines.append(f"文档类型: {self.document_class}")
        if self.section_count:
            lines.append(f"Section数: {self.section_count}")
        if self.requirement_count:
            lines.append(f"原子要求数: {self.requirement_count}")
        if self.validation_status:
            lines.append(f"验证状态: {self.validation_status}")
        if self.errors:
            lines.append(f"错误 ({len(self.errors)}): {self.errors[-2:]}")
        if self.warnings:
            lines.append(f"警告 ({len(self.warnings)}): {self.warnings[-2:]}")
        return "\n".join(f"  {line}" for line in lines)

    def add_history(self, thought: str, action: str, observation: str):
        self.history.append({
            "round": self.round_count,
            "thought": thought,
            "action": action,
            "observation": observation[:500],  # 截断，防止 context 爆炸
        })

    def recent_history(self, n: int = 4) -> str:
        """返回最近 n 轮的历史摘要。"""
        if not self.history:
            return "（无历史）"
        lines = []
        for h in self.history[-n:]:
            lines.append(
                f"  Round {h['round']}: {h['thought'][:80]} → {h['action'][:80]}"
            )
        return "\n".join(lines)


@dataclass
class AgentTool:
    """一个可被 Agent 调用的工具。"""
    name: str
    description: str
    parameters: dict  # JSON Schema 格式
    func: Callable    # func(context: AgentContext, **params) -> dict
    category: str = ""  # "input" | "analysis" | "build" | "validate" | "report"

    def to_schema_text(self) -> str:
        """生成给 LLM 看的工具描述。"""
        params_text = json.dumps(self.parameters, ensure_ascii=False, indent=2)
        return (
            f"### {self.name}\n"
            f"描述: {self.description}\n"
            f"参数: {params_text}\n"
        )


class ToolRegistry:
    """工具注册表：注册 → 查找 → 校验 → 执行。"""

    def __init__(self):
        self._tools: dict[str, AgentTool] = {}

    def register(self, tool: AgentTool):
        self._tools[tool.name] = tool

    def list_tools(self) -> list[AgentTool]:
        return list(self._tools.values())

    def get(self, name: str) -> AgentTool | None:
        return self._tools.get(name)

    def descriptions(self) -> str:
        """所有工具的描述文本（注入 System Prompt）。"""
        return "\n".join(t.to_schema_text() for t in self.list_tools())

    def execute(self, name: str, context: AgentContext, **params) -> dict:
        """执行指定工具，自动捕获异常。"""
        tool = self.get(name)
        if tool is None:
            return {"success": False, "error": f"未知工具: {name}",
                    "available": list(self._tools.keys())}
        try:
            result = tool.func(context, **params)
            return result
        except Exception as e:
            logger.exception("[Agent] 工具 %s 执行异常", name)
            return {"success": False, "error": str(e)}


# ── Agent Loop ────────────────────────────────────

class AgentLoop:
    """ReAct 模式的 Agent 循环。

    LLM 作为大脑，ToolRegistry 作为手脚。
    每轮：LLM思考 → 选择工具 → 执行 → 观察结果 → 循环直到完成。
    """

    def __init__(
        self,
        llm_client,           # 需要 .call(system, user, expect_json=False) -> str
        registry: ToolRegistry,
        context: AgentContext,
        verbose: bool = True,
    ):
        self._llm = llm_client
        self._registry = registry
        self._ctx = context
        self._verbose = verbose

    def run(self) -> dict:
        """启动 Agent 循环，返回最终结果。"""
        if self._verbose:
            print(f"\n{'='*60}")
            print(f"Agent 启动: {self._ctx.goal}")
            print(f"文档: {self._ctx.document_id}")
            print(f"可用工具: {len(self._registry.list_tools())} 个")
            print(f"{'='*60}\n")

        while self._ctx.round_count < self._ctx.max_rounds:
            self._ctx.round_count += 1
            round_num = self._ctx.round_count

            # ── 1. Think: 让 LLM 决定下一步 ──
            if self._verbose:
                print(f"[Round {round_num}] 思考中...")

            llm_response = self._call_llm()
            parsed = self._parse_response(llm_response)

            if parsed is None:
                self._ctx.errors.append(f"Round {round_num}: LLM 输出无法解析")
                continue

            thought = parsed.get("thought", "")

            # ── 检查是否完成 ──
            if "final_answer" in parsed:
                if self._verbose:
                    print(f"[Round {round_num}] 任务完成!")
                    print(f"\n{'='*60}")
                    # 安全打印，避免Windows GBK编码问题
                    answer = parsed["final_answer"]
                    # 替换emoji为文本
                    for emoji, text in [('✅', '[OK]'), ('❌', '[FAIL]'),
                                        ('⚠', '[WARN]'), ('✨', '[DONE]')]:
                        answer = answer.replace(emoji, text)
                    print(answer)
                    print(f"{'='*60}\n")
                return {
                    "success": True,
                    "final_answer": parsed["final_answer"],
                    "rounds": round_num,
                    "completed_stages": self._ctx.completed_stages,
                    "errors": self._ctx.errors,
                }

            # ── 2. Act: 执行工具 ──
            tool_name = parsed.get("tool", "")
            tool_params = parsed.get("params", {})

            if self._verbose:
                print(f"[Round {round_num}] {thought}")
                print(f"[Round {round_num}] → 调用工具: {tool_name}({tool_params})")

            result = self._registry.execute(tool_name, self._ctx, **tool_params)

            # ── 3. Observe: 处理结果 ──
            success = result.get("success", False)
            observation = self._make_observation(tool_name, result)

            if self._verbose:
                status = "OK" if success else "FAIL"
                print(f"[Round {round_num}] ← {status}: {observation[:120]}")

            # 更新上下文
            self._ctx.add_history(thought, f"{tool_name}({json.dumps(tool_params, ensure_ascii=False)})", observation)
            self._ctx.tool_results[tool_name] = result

            if success:
                self._update_context_from_result(tool_name, result)
            else:
                self._ctx.errors.append(
                    f"Round {round_num}: {tool_name} 失败 - {result.get('error', 'unknown')}"
                )

            if self._verbose:
                print()

        # 达到最大轮数
        return {
            "success": False,
            "final_answer": f"达到最大轮数 {self._ctx.max_rounds}，任务未完成。"
                            f"已完成: {self._ctx.completed_stages}",
            "rounds": self._ctx.round_count,
            "errors": self._ctx.errors,
        }

    def _call_llm(self) -> str:
        """调用 LLM 获取下一轮决策。"""
        system_prompt = SYSTEM_PROMPT.format(
            tool_descriptions=self._registry.descriptions(),
            context_state=self._ctx.to_state_text(),
        )

        user_prompt = (
            f"## 历史操作\n{self._ctx.recent_history()}\n\n"
            f"请根据当前状态和历史操作，决定下一步：调用工具还是输出最终答案。\n"
            f"严格按照 JSON 格式输出，不要输出其他内容。"
        )

        result = self._llm.call(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            expect_json=False,  # 手动解析，因为有 markdown 代码块
        )

        if not result:
            logger.warning("[Agent] LLM 返回空内容")
            return ""

        return result

    def _parse_response(self, text: str) -> dict | None:
        """从 LLM 输出中提取 JSON。"""
        if not text:
            return None

        # 尝试直接解析
        try:
            return json.loads(text.strip())
        except json.JSONDecodeError:
            pass

        # 尝试从 markdown 代码块中提取
        match = _TOOL_CALL_PATTERN.search(text)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                pass

        logger.warning("[Agent] 无法解析 LLM 输出: %s", text[:200])
        return None

    def _make_observation(self, tool_name: str, result: dict) -> str:
        """生成给 LLM 看的观察摘要。"""
        if result.get("success"):
            summary = result.get("summary", "成功")
            return f"[{tool_name}] {summary}"
        else:
            error = result.get("error", "未知错误")
            suggestion = result.get("suggestion", "")
            hint = result.get("hint", "")
            parts = [f"[{tool_name}] 失败: {error}"]
            if suggestion:
                parts.append(f"建议: {suggestion}")
            if hint:
                parts.append(f"提示: {hint}")
            return " | ".join(parts)

    def _update_context_from_result(self, tool_name: str, result: dict):
        """根据工具执行结果更新 AgentContext 的摘要字段。"""
        data = result.get("data", {})
        if not isinstance(data, dict):
            return

        # 映射工具 → 上下文字段
        field_map = {
            "load_document": [
                ("table_count", "table_count"),
                ("block_count", "block_count"),
            ],
            "understand_document": [
                ("document_class", "document_class"),
            ],
            "build_canonical": [
                ("section_count", "section_count"),
            ],
            "validate_model": [
                ("status", "validation_status"),
            ],
            "build_criteria_bank": [
                ("requirement_count", "requirement_count"),
            ],
        }

        updates = field_map.get(tool_name, [])
        for data_key, ctx_attr in updates:
            if data_key in data:
                setattr(self._ctx, ctx_attr, data[data_key])

        # 记录完成的阶段
        if tool_name not in self._ctx.completed_stages:
            self._ctx.completed_stages.append(tool_name)
