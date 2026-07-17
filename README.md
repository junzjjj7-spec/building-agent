# 住宅建设管理评估 AI Agent

> 从5份建筑行业标准中智能出题的 AI Agent 系统。

## 项目概述

这是一个基于 **ReAct 架构**（Reasoning + Acting）的 AI 智能体，能够自主读取建筑行业标准文档，理解内容，调用工具生成专业评估试卷。

### 核心能力

- **自主决策**：Agent 自己思考下一步该做什么，而不是固定流程
- **智能出题**：从5份标准（138条）中自动生成50道题目（25选择+20判断+5主观）
- **多数据源**：覆盖绿色建筑、施工质量、安全检查、装配式建筑、综合管理5大领域
- **Web 前端**：Vue3 + FastAPI 问卷作答/计分界面

## 5大数据源

| # | 标准 | 内容 |
|---|------|------|
| 1 | 住宅建设综合管理规范 | 项目管理/招标采购/施工技术/安全管理/交付标准 |
| 2 | GB/T 50378-2019 | 绿色建筑评价标准（2024修订版）|
| 3 | GB/T 50375-2016 | 建筑工程施工质量评价标准 |
| 4 | JGJ 59-2011 | 建筑施工安全检查标准 |
| 5 | JGJ/T 494-2022 | 装配式住宅设计选型标准 |

## Agent 架构

```
用户目标
   ↓
┌─────────────────────────────┐
│  AgentLoop (ReAct 循环)      │
│                              │
│  Think → Act → Observe →     │
│  分析状态  调用工具  观察结果  │
│       ↑_______________↓      │
│        循环直到任务完成        │
└─────────────────────────────┘
   ↓                ↓
┌──────────┐   ┌──────────────┐
│ 6个Tool   │   │  LLM Client  │
│ load     │   │  (DeepSeek)  │
│ profile  │   └──────────────┘
│ understand│
│ ★generate│  ← Agent核心：读标准→出50题
│ build    │
│ report   │
└──────────┘
```

## 快速开始

```bash
# 1. 安装依赖
cd 02_数据处理/pipeline_v2
pip install -r requirements-api.txt
cd frontend && npm install && npm run build && cd ..

# 2. 运行 Agent 出题（自主思考、调用工具、生成试卷）
python run_agent.py --doc BUILDING_RESIDENTIAL

# 3. 启动 Web 查看结果
python main.py
# 浏览器打开 http://localhost:8000
```

## Agent 运行实录

```
Agent 启动: 从5份建筑行业标准中智能出题...
可用工具: 6 个
============================================================

[Round 1] 思考: 我需要先加载5个数据源的文档...
  → 调用工具: load_document({})
  ← OK: 加载完成: 2张表, 27个正文块

[Round 2] 思考: 文档已加载，需要分析结构特征...
  → 调用工具: profile_structure({})
  ← OK: 修复0处, 检测到2张表

[Round 3] 思考: 结构已分析，需要理解文档语义...
  → 调用工具: understand_document({})
  ← OK: 文档类型=assessment_indicator

[Round 4] 思考: ★ 前置步骤完成，调用核心出题工具
             从5份标准(138条)中生成50道题目！
  → 调用工具: generate_exam({})
  ← OK: AI出题完成！50道题目(25选择+20判断+5主观)

[Round 5] 思考: 汇总成果...
  → 调用工具: final_report({})
  ← OK: 20个文件全部生成

总轮数: 5
已完成: load_document, profile_structure, understand_document, generate_exam, final_report
```

## 产出文件

| 文件 | 说明 |
|------|------|
| `assessment_exam_pack.html` | 可直接打印的试卷HTML |
| `assessment_questionnaire.yaml` | 结构化问卷（前端读取） |
| `assessment_exam_pack.json` | 机器可读试卷数据 |
| `canonical_source_model.yaml` | 评估模型 |
| `scoring_spec.yaml` | 计分规则 |
| `agent_final_report.md` | Agent 运行报告 |

## 技术栈

- **Agent**: Python ReAct 循环 + ToolRegistry
- **LLM**: DeepSeek API（兼容 OpenAI 格式）
- **后端**: FastAPI + Uvicorn
- **前端**: Vue 3 + TypeScript + Vite
- **数据**: YAML/JSON 标准文件格式
