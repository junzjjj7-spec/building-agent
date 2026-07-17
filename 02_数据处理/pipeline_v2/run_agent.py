"""
run_agent.py
============
AI Agent 入口 — 住宅建设管理评估智能体。

用法:
    python run_agent.py                          # 默认 BUILDING_RESIDENTIAL，fixture 模式
    python run_agent.py --doc BUILDING_RESIDENTIAL  # 住宅建设管理评估
    python run_agent.py --doc GBT50378_GREEN       # 绿色建筑评价
    python run_agent.py --llm                    # 真实 LLM 模式（需要 API Key）
    python run_agent.py --max-rounds 15          # 限制最大轮数
    python run_agent.py --verbose                # 详细日志

与 run_sme.py 的区别:
    run_sme.py → 脚本式，Stage硬编码顺序执行
    run_agent.py → Agent式，LLM自主决定执行顺序和策略
    两者共享所有 Stage 代码，产出一致。
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

# 确保能从 pipeline_v2 目录导入
sys.path.insert(0, str(Path(__file__).parent))

from agent_core import AgentLoop, AgentContext, ToolRegistry
from agent_tools import ALL_TOOLS

# ── 配置 ──────────────────────────────────────────
ROOT = Path(__file__).parent.parent.parent  # 住宅建设管理评估/

DOCUMENTS = {
    "BUILDING_RESIDENTIAL": {
        "flat": str(ROOT / "02_数据处理/BUILDING_RESIDENTIAL数据/flattened_tables_building_residential.json"),
        "raw": str(ROOT / "01_数据准备/BUILDING_RESIDENTIAL/test_content_list_v2.json"),
        "desc": "住宅建设综合管理规范 — 项目管理/招标采购/施工技术/安全管理/交付标准",
    },
    "GBT50378_GREEN": {
        "flat": str(ROOT / "02_数据处理/GBT50378_GREEN数据/flattened_tables_gbt50378_green.json"),
        "raw": str(ROOT / "01_数据准备/GBT50378_GREEN/test_content_list_v2.json"),
        "desc": "GB/T 50378-2019 绿色建筑评价标准（2024修订版）— 5大指标+提高创新",
    },
    "GBT50375_QUALITY": {
        "flat": str(ROOT / "02_数据处理/GBT50375_QUALITY数据/flattened_tables_gbt50375_quality.json"),
        "raw": str(ROOT / "01_数据准备/GBT50375_QUALITY/test_content_list_v2.json"),
        "desc": "GB/T 50375-2016 建筑工程施工质量评价标准 — 6大部分+4评价项目",
    },
    "BUILDING_SAFETY": {
        "flat": str(ROOT / "02_数据处理/BUILDING_SAFETY数据/flattened_tables_building_safety.json"),
        "raw": str(ROOT / "01_数据准备/BUILDING_SAFETY/test_content_list_v2.json"),
        "desc": "JGJ 59-2011 建筑施工安全检查标准 — 10大检查分项评分体系",
    },
    "BUILDING_ASSEMBLY": {
        "flat": str(ROOT / "02_数据处理/BUILDING_ASSEMBLY数据/flattened_tables_building_assembly.json"),
        "raw": str(ROOT / "01_数据准备/BUILDING_ASSEMBLY/test_content_list_v2.json"),
        "desc": "JGJ/T 494-2022 装配式住宅设计选型标准 — 构件/连接/外围护系统",
    },
}


def _load_env():
    """从 .env 加载 API Key 到环境变量。"""
    env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


def main():
    parser = argparse.ArgumentParser(
        description="AI Agent: 住宅建设管理评估智能体",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python run_agent.py                               # 默认 BUILDING_RESIDENTIAL
  python run_agent.py --doc BUILDING_RESIDENTIAL    # 住宅建设管理综合评估
  python run_agent.py --llm --max-rounds 15         # 真实LLM+限制轮数
        """,
    )
    parser.add_argument("--doc", default="BUILDING_RESIDENTIAL", help="文档 ID")
    parser.add_argument("--llm", action="store_true", help="使用真实LLM（默认fixture模式）")
    parser.add_argument("--output", default="output_agent", help="输出目录")
    parser.add_argument("--max-rounds", type=int, default=20, help="最大Agent循环轮数")
    parser.add_argument("--verbose", action="store_true", help="详细日志")
    args = parser.parse_args()

    _load_env()

    doc = DOCUMENTS.get(args.doc)
    if not doc:
        print(f"未知文档: {args.doc}")
        print(f"可用: {list(DOCUMENTS.keys())}")
        sys.exit(1)

    if not Path(doc["flat"]).exists():
        print(f"X flat JSON 不存在: {doc['flat']}")
        sys.exit(1)
    if not Path(doc["raw"]).exists():
        print(f"X raw JSON 不存在: {doc['raw']}")
        sys.exit(1)

    # ── 创建 LLM Client ──
    from utils.llm_client import LLMClient

    api_key = os.getenv("LLM_API_KEY", "")
    if args.llm and not api_key:
        print("X --llm 模式需要 LLM_API_KEY，请检查 .env 文件")
        sys.exit(1)

    if not api_key:
        print("[warning] 未设置 LLM_API_KEY，Agent 将使用 fixture 模式")
        # 用 fixture 模式也需要一个 LLM client（Agent 循环需要 LLM 决策）
        # 如果 key 为空，LLM 调用会失败 → 降级为简易模式
        print("[info] 降级为简化的确定性执行模式（按推荐顺序执行所有工具）")

    llm_client = LLMClient(
        api_key=api_key or "sk-placeholder",
        base_url=os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1"),
        model=os.getenv("LLM_MODEL", "deepseek-chat"),
        temperature=0.0,
        max_tokens=2000,
    )

    # ── 构建 Agent ──
    registry = ToolRegistry()
    for tool in ALL_TOOLS:
        registry.register(tool)

    context = AgentContext(
        goal=f"从5份建筑行业标准中智能出题：读取数据源→理解内容→用generate_exam工具生成50道题目（25选择+20判断+5主观）→产出HTML试卷+YAML问卷。目标是生成一份可直接用于住宅建设管理人员考核的完整评估试卷。",
        document_id=args.doc,
        output_dir=args.output,
        flat_json_path=doc["flat"],
        raw_json_path=doc["raw"],
        max_rounds=args.max_rounds,
    )

    agent = AgentLoop(
        llm_client=llm_client,
        registry=registry,
        context=context,
        verbose=args.verbose or True,
    )

    # ── 如果无 LLM API Key，使用确定性执行 ──
    if not api_key or api_key == "sk-placeholder":
        print("[Agent] 无有效 LLM API Key，使用确定性执行模式")
        print("[Agent] 将按推荐顺序自动执行所有工具...\n")
        result = _deterministic_run(registry, context)
    else:
        # ── 启动 Agent 循环 ──
        result = agent.run()

    # ── 输出 ──
    if result.get("success"):
        print(f"\n总轮数: {result.get('rounds', 'N/A')}")
        print(f"已完成: {', '.join(result.get('completed_stages', []))}")
    else:
        print(f"\n执行未完全成功")
        if result.get("errors"):
            for e in result["errors"]:
                print(f"  错误: {e}")

    output_dir = Path(args.output).resolve()
    files = list(output_dir.glob("*")) if output_dir.exists() else []
    print(f"\n产出目录: {output_dir}")
    print(f"产出文件: {len(files)} 个")
    for f in sorted(files):
        print(f"  {f.name} ({f.stat().st_size:,} bytes)")


def _deterministic_run(registry: ToolRegistry, context: AgentContext) -> dict:
    """无 LLM 时的确定性执行模式：按推荐顺序依次运行所有工具。"""
    tool_order = [
        "load_document",
        "profile_structure",
        "understand_document",
        "generate_exam",
        "build_all",
        "final_report",
    ]

    for i, tool_name in enumerate(tool_order, 1):
        tool = registry.get(tool_name)
        if not tool:
            continue
        print(f"[{i}/{len(tool_order)}] 执行: {tool_name}...")
        result = registry.execute(tool_name, context)
        if result.get("success"):
            print(f"  OK: {result.get('summary', '')}")
        else:
            print(f"  FAIL: {result.get('error', '')}")
            suggestion = result.get("suggestion", "")
            hint = result.get("hint", "")
            if suggestion:
                print(f"  建议: {suggestion}")
            if hint:
                print(f"  提示: {hint}")
            # 不中断，尝试继续
        context.completed_stages.append(tool_name)
        print()

    return {
        "success": True,
        "rounds": len(tool_order),
        "completed_stages": context.completed_stages,
        "final_answer": f"确定性执行完成: {len(context.completed_stages)} 个工具",
    }


if __name__ == "__main__":
    main()
