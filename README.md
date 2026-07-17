# 🏗️ 住宅建设管理评估 AI Agent

> 基于 ReAct 架构的 AI 智能体，自主读取建筑行业标准文档并生成专业评估试卷。

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10+-blue?logo=python" alt="Python">
  <img src="https://img.shields.io/badge/LLM-DeepSeek-536DFE?logo=openai" alt="DeepSeek">
  <img src="https://img.shields.io/badge/前端-Vue3-4FC08D?logo=vuedotjs" alt="Vue 3">
  <img src="https://img.shields.io/badge/后端-FastAPI-009688?logo=fastapi" alt="FastAPI">
  <img src="https://img.shields.io/badge/许可证-MIT-green" alt="License">
</p>

---

## 📖 目录

- [项目概述](#项目概述)
- [效果展示](#效果展示)
- [系统架构](#系统架构)
- [核心功能](#核心功能)
- [快速开始](#快速开始)
- [使用指南](#使用指南)
- [项目结构](#项目结构)
- [数据源](#数据源)
- [Agent 工具](#agent-工具)
- [配置说明](#配置说明)
- [技术栈](#技术栈)

---

## 项目概述

**住宅建设管理评估 Agent** 是一个 AI 驱动的自主文档分析智能体，能将建筑行业标准自动转化为结构化评估试卷。

核心思路：Agent 不像传统 Pipeline 那样按固定步骤执行，而是**自己思考 → 自己决策 → 自己调用工具**。它先读文档理解内容，再分析结构特征，最后调用出题工具，从 5 份标准中生成 50 道题目——每道题都能追溯到来源条文。

### 工作流程

```
用户目标："从5份建筑标准中生成50道评估题"
   │
   ▼
┌──────────────────────────────────────────────┐
│  Agent ReAct 循环                              │
│                                               │
│  [第1轮] "我需要先加载5个数据源的文档..."        │
│          → 调用 load_document()                │
│  [第2轮] "文档已加载，分析结构特征..."           │
│          → 调用 profile_structure()            │
│  [第3轮] "★ 调用核心出题工具，生成50道题！"       │
│          → 调用 generate_exam()                │
│  [第4轮] "任务完成，汇总成果..."                 │
│          → 调用 final_report()                 │
└──────────────────────────────────────────────┘
   │
   ▼
  产出: HTML试卷 + YAML问卷 + JSON数据 + 计分规则
```

---

## 效果展示

### 选择题（25题）

![选择题](docs/images/选择题.png)

### 判断题（20题）

![判断题](docs/images/判断题.png)

### 主观题（5题）

![主观题](docs/images/主观题.png)

### Agent 终端运行实录

```
============================================================
Agent 启动: 从5份建筑行业标准中智能出题...
文档: BUILDING_RESIDENTIAL
可用工具: 6 个
============================================================

[Round 1] 思考中...
  我需要先加载5个数据源的标准条文，这是所有后续步骤的基础。
  → 调用工具: load_document({})
  ← OK: 加载完成: 2张表, 27个正文块

[Round 2] 思考中...
  文档已加载，需要分析结构特征和表格模式类型。
  → 调用工具: profile_structure({})
  ← OK: 修复0处, 检测到2张表, 标题深度=2

[Round 3] 思考中...
  ★ 前置步骤完成，调用核心出题工具 generate_exam！
  从5份标准(138条)中生成50道题目(25选择+20判断+5主观)...
  → 调用工具: generate_exam({})
  ← OK: AI出题完成！从5份标准(138条)中生成50道题目

[Round 4] 思考中...
  出题成功，汇总成果并生成最终报告...
  → 调用工具: final_report({})
  ← OK: 最终报告已生成: 20个文件

总轮数: 4
已完成: load_document, profile_structure, generate_exam, final_report
```

---

## 系统架构

```mermaid
flowchart TB
    subgraph UI["🖥️ 用户界面"]
        Vue["Vue 3 SPA\n文档选择 / 问卷作答 / 计分报告"]
        API["FastAPI 服务\nGET /documents\nGET /questionnaire\nPOST /score"]
    end

    subgraph Agent["🤖 Agent 核心"]
        Loop["AgentLoop ReAct 循环引擎"]
        Think["Think 思考\n(LLM 决策)"]
        Act["Act 执行\n(调用工具)"]
        Observe["Observe 观察\n(分析结果)"]

        subgraph Tools["ToolRegistry 工具注册表（6个工具）"]
            T1["load_document\n加载文档"]
            T2["profile_structure\n结构画像"]
            T3["understand_document\n文档理解"]
            T4["★ generate_exam\n智能出题"]
            T5["build_all\n构建模型"]
            T6["final_report\n最终报告"]
        end

        LLM["LLM 客户端\n(DeepSeek API)"]
    end

    subgraph Data["📊 5大数据源"]
        D1["住宅建设综合管理"]
        D2["GB/T 50378 绿色建筑"]
        D3["GB/T 50375 施工质量"]
        D4["JGJ 59 安全检查"]
        D5["JGJ/T 494 装配式"]
    end

    Vue --> API
    API -->|读取| Tools
    Loop --> Think --> Act --> Observe -->|循环| Think
    Act --> Tools
    Think -.->|调用| LLM
    Tools -->|读取| Data

    style T4 fill:#f96,stroke:#333,stroke-width:3px
    style Loop fill:#4fc08d,stroke:#333,color:#fff
    style Data fill:#e1f5fe,stroke:#0288d1
```

> **Agent 循环机制**：每个 Round 中 Agent 自主分析当前状态，决定下一步调用哪个工具，而不是硬编码的执行顺序。LLM 作为大脑，ToolRegistry 作为手脚，实现真正的自主决策。

---

## 核心功能

### 🤖 自主 Agent
- **ReAct 循环**：Think → Act → Observe → Replan，LLM 驱动每一步决策
- **6 个专业工具**：每个工具封装一项核心能力，Agent 按需自主调用
- **双模式运行**：LLM 自主模式 + 确定性执行模式（无需 API Key）
- **自动纠错**：工具返回异常时，Agent 自动分析原因并重新规划

### 📝 智能出题
- **50 道题目**：25 选择题 + 20 判断题 + 5 主观题
- **来源追溯**：每道题标注来源标准、章节、条文编号
- **多源覆盖**：按比例涵盖全部 5 份标准
- **HTML 试卷**：自带专业排版的打印级试卷

### 🌐 Web 界面
- **文档浏览器**：下拉切换已处理的文档
- **交互式问卷**：Vue3 单页应用，实时追踪作答状态
- **计分引擎**：加权评分 + 等级判定 + 报告生成
- **深色模式**：自动跟随系统明暗主题

### 📊 数据管理
- **5 个独立数据源**：每个标准独立目录，版本可追溯
- **结构化格式**：兼容 MinerU 的 JSON + YAML 标准格式
- **Fixture 缓存**：缓存 LLM 结果，支持离线复现

---

## 快速开始

### 环境要求
- Python 3.10+
- Node.js 18+
- DeepSeek API Key（可选，无 Key 时 Agent 以确定性模式运行）

### 安装

```bash
# 克隆仓库
git clone https://github.com/junzjjj7-spec/building-agent.git
cd building-agent

# 安装 Python 依赖
cd 02_数据处理/pipeline_v2
pip install -r requirements-api.txt

# 安装并构建前端
cd frontend
npm install
npm run build
cd ..
```

### 运行

```bash
# 第一步：运行 Agent 生成试卷
python run_agent.py --doc BUILDING_RESIDENTIAL

# 第二步：启动 Web 服务查看结果
python main.py
# 浏览器打开 http://localhost:8000
```

配置真实 LLM API Key（写入 `.env` 文件）后，Agent 进入完整 ReAct 自主模式：

```bash
# LLM 驱动的自主 Agent 模式
python run_agent.py --doc BUILDING_RESIDENTIAL --llm --verbose
```

---

## 使用指南

### Agent 命令行

```bash
# 查看所有可用文档
python run_agent.py --help

# 运行指定文档
python run_agent.py --doc BUILDING_RESIDENTIAL

# LLM 自主模式（需要 API Key）
python run_agent.py --llm --max-rounds 15 --verbose

# 处理不同标准
python run_agent.py --doc GBT50378_GREEN      # 绿色建筑评价标准
python run_agent.py --doc GBT50375_QUALITY    # 施工质量评价标准
python run_agent.py --doc BUILDING_SAFETY     # 建筑施工安全检查标准
python run_agent.py --doc BUILDING_ASSEMBLY   # 装配式住宅设计选型标准
```

### API 接口

| 方法 | 端点 | 说明 |
|--------|----------|-------------|
| `GET` | `/documents` | 获取可用文档列表 |
| `GET` | `/documents/{id}/questionnaire` | 获取问卷数据（前端渲染用） |
| `POST` | `/documents/{id}/score` | 提交答案并获取评分 |
| `GET` | `/documents/{id}/canonical_model` | 获取评估模型 |
| `POST` | `/documents/process` | 处理新文档 |

### 产出文件

```
output_all/BUILDING_RESIDENTIAL/
├── assessment_exam_pack.html       # 可直接打印的试卷
├── assessment_questionnaire.yaml   # 结构化问卷（API 读取）
├── assessment_exam_pack.json       # 机器可读试卷数据
├── canonical_source_model.yaml     # 评估模型
├── criteria_bank.yaml              # 指标库定义
├── scoring_spec.yaml               # 计分规则
└── agent_final_report.md           # Agent 运行报告
```

---

## 项目结构

```
building-agent/
├── README.md                           # 项目文档
├── config.py                           # 全局配置
├── .env                                # API 密钥（已 gitignore）
├── docs/images/                        # 截图和文档图片
├── 01_数据准备/                          # 原始数据（5个标准源）
│   ├── BUILDING_RESIDENTIAL/            # 住宅建设综合管理（5章22条）
│   ├── GBT50378_GREEN/                  # 绿色建筑评价标准（6章29条）
│   ├── GBT50375_QUALITY/                # 施工质量评价标准（7章32条）
│   ├── BUILDING_SAFETY/                 # 安全检查标准（3章15条）
│   └── BUILDING_ASSEMBLY/               # 装配式住宅设计标准（4章18条）
├── 02_数据处理/
│   ├── *_数据/                           # 各标准扁平化表格数据
│   └── pipeline_v2/                     # ★ 核心 Pipeline + Agent
│       ├── agent_core.py                # ★ ReAct Agent 循环引擎
│       ├── agent_tools.py               # ★ 6 个 Agent 工具
│       ├── run_agent.py                 # ★ Agent 命令行入口
│       ├── main.py                      # FastAPI Web 服务器
│       ├── pipeline.py                  # Pipeline 编排器
│       ├── stages/                      # Stage 0-9 处理阶段
│       ├── builders/                    # 模型构建器
│       ├── normalizers/                 # 表格归一化器
│       ├── adapters/                    # 输入适配器
│       ├── contracts/                   # 数据类型约定
│       ├── utils/                       # 工具函数（LLM 客户端等）
│       ├── api/                         # FastAPI 路由
│       ├── frontend/                    # Vue 3 前端
│       │   └── src/
│       │       ├── views/               # 页面组件
│       │       ├── api/                 # API 客户端
│       │       └── state/               # 会话状态
│       ├── tests/                       # 测试套件（629 个用例）
│       └── output_all/                  # 生成产物目录
└── 文档/                                 # 参考文档
```

---

## 数据源

| # | 标准编号 | 标准名称 | 章节数 | 条款数 |
|---|----------|----------|--------|--------|
| 1 | — | 住宅建设综合管理规范 | 5 | 22 |
| 2 | GB/T 50378-2019 | 绿色建筑评价标准（2024修订版） | 6 | 29 |
| 3 | GB/T 50375-2016 | 建筑工程施工质量评价标准 | 7 | 32 |
| 4 | JGJ 59-2011 | 建筑施工安全检查标准 | 3 | 15 |
| 5 | JGJ/T 494-2022 | 装配式住宅设计选型标准 | 4 | 18 |
| **合计** | | | **25** | **138** |

---

## Agent 工具

| 工具 | 分类 | 功能说明 |
|------|------|----------|
| `load_document` | 输入 | 加载5个数据源的 flat.json + raw.json，统计表格数和条款数 |
| `profile_structure` | 分析 | 检测文档表格模式类型（加权指标型/五级矩阵型/正文型等） |
| `understand_document` | 分析 | LLM 文档理解：识别文档类别、模型结构类型、语义角色 |
| **`generate_exam`** | **出题** | **★ 核心工具：读取全部138条标准条文，智能生成50道评估题（25选择+20判断+5主观），自动生成 HTML 试卷 + YAML 问卷 + JSON 数据** |
| `build_all` | 构建 | 运行完整 Pipeline（Stage 2-9），生成评估模型和计分规则 |
| `final_report` | 报告 | 汇总所有产出文件和关键指标，生成 Markdown 报告 |

---

## 配置说明

复制 `.env.example` 为 `.env`，按需配置：

```bash
# LLM 配置（可选，无 Key 时 Agent 以确定性模式运行）
LLM_API_KEY=sk-your-deepseek-api-key
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat
LLM_TEMPERATURE=0.4
LLM_MAX_TOKENS=4096

# Neo4j 图数据库（可选，用于图谱导出）
NEO4J_URI=neo4j://127.0.0.1:7687
NEO4J_USER=neo4j
NEO4J_PWD=your-password
```

---

## 技术栈

| 层级 | 技术选型 |
|------|----------|
| **Agent 引擎** | Python ReAct 循环 + ToolRegistry 模式 |
| **LLM 后端** | DeepSeek API（兼容 OpenAI 格式） |
| **Web 后端** | FastAPI + Uvicorn |
| **Web 前端** | Vue 3 + TypeScript + Vite |
| **数据格式** | YAML + JSON（兼容 MinerU 输出规范） |
| **Pipeline** | 多阶段 ETL（Stage -1 ~ Stage 9） |
| **测试框架** | pytest（629 个用例）+ vitest（前端） |

---

## 许可证

MIT License

---

<p align="center">
  <sub>Built with ❤️ for the construction industry</sub>
</p>
