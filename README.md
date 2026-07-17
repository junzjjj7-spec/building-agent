# 🏗️ Building Assessment Agent

> An AI-powered autonomous agent that reads construction industry standards and generates professional assessment exams — built with ReAct (Reasoning + Acting) architecture.

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10+-blue?logo=python" alt="Python">
  <img src="https://img.shields.io/badge/LLM-DeepSeek-536DFE?logo=openai" alt="DeepSeek">
  <img src="https://img.shields.io/badge/Frontend-Vue3-4FC08D?logo=vuedotjs" alt="Vue 3">
  <img src="https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi" alt="FastAPI">
  <img src="https://img.shields.io/badge/License-MIT-green" alt="License">
</p>

---

## 📖 Table of Contents

- [Overview](#overview)
- [Demo](#demo)
- [Architecture](#architecture)
- [Features](#features)
- [Quick Start](#quick-start)
- [Usage](#usage)
- [Project Structure](#project-structure)
- [Data Sources](#data-sources)
- [Agent Tools](#agent-tools)
- [Configuration](#configuration)
- [Tech Stack](#tech-stack)

---

## Overview

**Building Assessment Agent** transforms construction industry standards into structured assessment exams through autonomous AI decision-making. Instead of following a fixed pipeline, the agent **thinks, decides, and acts** — reading source documents, understanding their content, and generating exam questions with full traceability back to standard clauses.

### How It Works

```
User Goal: "Generate 50 exam questions from 5 building standards"
   │
   ▼
┌──────────────────────────────────────────────┐
│  Agent Loop (ReAct)                           │
│                                               │
│  Round 1: "I need to load the documents..."   │
│           → load_document()                    │
│  Round 2: "Let me analyze the structure..."   │
│           → profile_structure()                │
│  Round 3: "Now I understand the content..."    │
│           → understand_document()              │
│  Round 4: "★ Generating 50 questions!"         │
│           → generate_exam()                    │
│  Round 5: "Task complete, generating report"   │
│           → final_report()                     │
└──────────────────────────────────────────────┘
   │
   ▼
  Output: HTML exam + YAML questionnaire + JSON data
```

---

## Demo

### Agent Terminal Output

```
============================================================
Agent 启动: 从5份建筑行业标准中智能出题...
文档: BUILDING_RESIDENTIAL
可用工具: 6 个
============================================================

[Round 1] 思考: 我需要先加载5个数据源的标准条文...
  → 调用工具: load_document({})
  ← OK: 加载完成: 2张表, 27个正文块

[Round 2] 思考: 文档已加载，需要分析结构特征和表格模式...
  → 调用工具: profile_structure({})
  ← OK: 修复0处, 检测到2张表, 标题深度=2

[Round 3] 思考: ★ 前置步骤完成，调用核心出题工具generate_exam
             从5份标准(138条)中生成50道题目！
  → 调用工具: generate_exam({})
  ← OK: AI出题完成！从5份标准(138条)中生成50道题目

[Round 4] 思考: 出题成功，汇总成果并生成最终报告...
  → 调用工具: final_report({})
  ← OK: 最终报告已生成: 20个文件

总轮数: 4   |   已完成: load_document, profile_structure, generate_exam, final_report
```

### Web Frontend

> 📸 *Screenshots coming soon — capture these views after running:*

| View | Description |
|------|-------------|
| **Document Selector** | `http://localhost:8000` — Select `BUILDING_RESIDENTIAL` from dropdown |
| **Questionnaire** | `http://localhost:8000/questionnaire` — 50 questions (25 choice + 20 judgment + 5 essay) |
| **Scoring Report** | After submitting answers — Score breakdown with level assessment |

---

## Architecture

```mermaid
flowchart TB
    subgraph UI["🖥️ User Interface"]
        Vue["Vue 3 SPA\nDocument Selector\nQuestionnaire\nScoring Report"]
        API["FastAPI Server\nGET /documents\nGET /questionnaire\nPOST /score"]
    end

    subgraph Agent["🤖 Agent Core"]
        Loop["AgentLoop\n(ReAct Engine)"]
        Think["Think\n(LLM Decision)"]
        Act["Act\n(Tool Call)"]
        Observe["Observe\n(Result)"]

        subgraph Tools["ToolRegistry (6 Tools)"]
            T1["load_document"]
            T2["profile_structure"]
            T3["understand_document"]
            T4["★ generate_exam"]
            T5["build_all"]
            T6["final_report"]
        end

        LLM["LLM Client\n(DeepSeek API)"]
    end

    subgraph Data["📊 Data Sources"]
        D1["住宅建设综合管理"]
        D2["GB/T 50378\n绿色建筑"]
        D3["GB/T 50375\n施工质量"]
        D4["JGJ 59\n安全检查"]
        D5["JGJ/T 494\n装配式"]
    end

    Vue --> API
    API -->|reads| Tools
    Loop --> Think --> Act --> Observe -->|loop| Think
    Act --> Tools
    Think -.->|calls| LLM
    Tools -->|reads| Data

    style T4 fill:#f96,stroke:#333,stroke-width:3px
    style Loop fill:#4fc08d,stroke:#333,color:#fff
    style Data fill:#e1f5fe,stroke:#0288d1
```

> **Agent Loop**: The agent autonomously decides which tool to call next based on current state, rather than following a hardcoded sequence.

### Screenshots

<p align="center">
  <em>Add screenshots to </em><code>docs/images/</code><em> and reference them here:</em>
</p>

| Screenshot | What to Capture |
|------------|----------------|
| `docs/images/agent-terminal.png` | Terminal output showing the Agent's thinking process (Round 1-5) |
| `docs/images/web-questionnaire.png` | Browser showing the 50-question exam at `http://localhost:8000` |
| `docs/images/web-scoring.png` | Scoring result page after submitting answers |
| `docs/images/exam-pack-html.png` | The generated `assessment_exam_pack.html` opened in browser |

---

## Features

### 🤖 Autonomous Agent
- **ReAct Loop**: Think → Act → Observe → Replan cycle with LLM-driven decision making
- **6 Specialized Tools**: Each tool wraps a specific capability, callable by the agent on demand
- **Dual Mode**: LLM-driven autonomous mode + deterministic execution mode (no API key needed)
- **Self-correction**: Agent detects errors and replans automatically

### 📝 Intelligent Exam Generation
- **50 Questions**: 25 multiple-choice + 20 true/false + 5 essay questions
- **Source Tracing**: Every question links back to its source standard clause
- **Multi-source Coverage**: Questions span all 5 standards proportionally
- **HTML Output**: Ready-to-print exam paper with professional styling

### 🌐 Web Interface
- **Document Browser**: Select and switch between processed documents
- **Interactive Questionnaire**: Vue 3 SPA with real-time answer tracking
- **Scoring Engine**: Weighted scoring with level assessment and report generation
- **Dark Mode**: Automatic light/dark theme switching

### 📊 Data Management
- **5 Independent Data Sources**: Each standard as a separate, version-controlled dataset
- **Structured Format**: MinerU-compatible JSON + YAML formats
- **Fixture System**: Cached LLM results for reproducible offline execution

---

## Quick Start

### Prerequisites
- Python 3.10+
- Node.js 18+
- DeepSeek API key (optional — agent works in deterministic mode without it)

### Installation

```bash
# Clone the repository
git clone https://github.com/junzjjj7-spec/building-agent.git
cd building-agent

# Install Python dependencies
cd 02_数据处理/pipeline_v2
pip install -r requirements-api.txt

# Install and build frontend
cd frontend
npm install
npm run build
cd ..
```

### Run

```bash
# Step 1: Run the Agent to generate exam questions
python run_agent.py --doc BUILDING_RESIDENTIAL

# Step 2: Start the Web server
python main.py
# Open http://localhost:8000
```

With a real LLM API key (set in `.env`), the agent uses full ReAct autonomous mode:

```bash
# Full LLM-driven mode
python run_agent.py --doc BUILDING_RESIDENTIAL --llm --verbose
```

---

## Usage

### Agent CLI

```bash
# List available documents
python run_agent.py --help

# Run with specific document
python run_agent.py --doc BUILDING_RESIDENTIAL

# Run with LLM (requires API key)
python run_agent.py --llm --max-rounds 15 --verbose

# Process different standards
python run_agent.py --doc GBT50378_GREEN
python run_agent.py --doc GBT50375_QUALITY
python run_agent.py --doc BUILDING_SAFETY
python run_agent.py --doc BUILDING_ASSEMBLY
```

### API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/documents` | List available documents |
| `GET` | `/documents/{id}/questionnaire` | Get questionnaire data |
| `POST` | `/documents/{id}/score` | Submit answers and get score |
| `GET` | `/documents/{id}/canonical_model` | Get assessment model |
| `POST` | `/documents/process` | Process a new document |

### Output Files

```
output_all/BUILDING_RESIDENTIAL/
├── assessment_exam_pack.html       # Printable exam paper
├── assessment_questionnaire.yaml   # Structured questionnaire (API serves this)
├── assessment_exam_pack.json       # Machine-readable exam data
├── canonical_source_model.yaml     # Assessment model
├── criteria_bank.yaml              # Criteria definitions
├── scoring_spec.yaml               # Scoring rules
└── agent_final_report.md           # Agent execution report
```

---

## Project Structure

```
building-agent/
├── README.md
├── config.py                           # Global configuration
├── .env                                # API keys (gitignored)
├── 01_数据准备/                          # Raw data (5 sources)
│   ├── BUILDING_RESIDENTIAL/            # 住宅建设综合管理
│   ├── GBT50378_GREEN/                  # 绿色建筑评价标准
│   ├── GBT50375_QUALITY/                # 施工质量评价标准
│   ├── BUILDING_SAFETY/                 # 建筑施工安全检查
│   └── BUILDING_ASSEMBLY/               # 装配式住宅设计选型
├── 02_数据处理/
│   ├── *_数据/                           # Processed flat tables
│   └── pipeline_v2/                     # Core pipeline
│       ├── agent_core.py                # ★ ReAct Agent Loop Engine
│       ├── agent_tools.py               # ★ 6 Agent Tools
│       ├── run_agent.py                 # ★ Agent CLI Entry Point
│       ├── main.py                      # FastAPI Web Server
│       ├── pipeline.py                  # Pipeline Orchestrator
│       ├── stages/                      # Processing Stages (0-9)
│       ├── builders/                    # Model Builders
│       ├── normalizers/                 # Table Normalizers
│       ├── adapters/                    # Input Adapters
│       ├── contracts/                   # Data Contracts/Types
│       ├── utils/                       # Utilities (LLM client, IO)
│       ├── api/                         # FastAPI Routes
│       ├── frontend/                    # Vue 3 SPA
│       │   └── src/
│       │       ├── views/               # Page Components
│       │       ├── api/                 # API Client
│       │       └── state/               # Session State
│       ├── tests/                       # Test Suite
│       └── output_all/                  # Generated Output
└── 文档/                                 # Reference Documents
```

---

## Data Sources

| # | Standard | Full Name | Chapters | Clauses |
|---|----------|-----------|----------|---------|
| 1 | 住宅建设综合管理 | Residential Construction Management | 5 | 22 |
| 2 | GB/T 50378-2019 | Green Building Evaluation Standard | 6 | 29 |
| 3 | GB/T 50375-2016 | Construction Quality Evaluation | 7 | 32 |
| 4 | JGJ 59-2011 | Construction Safety Inspection | 3 | 15 |
| 5 | JGJ/T 494-2022 | Prefabricated Housing Design | 4 | 18 |
| **Total** | | | **25** | **138** |

---

## Agent Tools

| Tool | Category | Description |
|------|----------|-------------|
| `load_document` | Input | Load flat.json + raw.json from 5 data sources |
| `profile_structure` | Analysis | Detect table patterns and document structure |
| `understand_document` | Analysis | LLM-powered document classification and semantic role assignment |
| **`generate_exam`** | **Build** | **★ Core: Read all 138 clauses, generate 50 exam questions with options, save HTML+YAML+JSON** |
| `build_all` | Build | Run full pipeline (Stages 2-9) for structural model generation |
| `final_report` | Report | Aggregate all output files and key metrics |

---

## Configuration

Copy `.env.example` to `.env` and configure:

```bash
# LLM Configuration
LLM_API_KEY=sk-your-deepseek-api-key
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat

# Neo4j (optional, for graph database export)
NEO4J_URI=neo4j://127.0.0.1:7687
NEO4J_USER=neo4j
NEO4J_PWD=your-password
```

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| **Agent Engine** | Python ReAct Loop with ToolRegistry pattern |
| **LLM Backend** | DeepSeek API (OpenAI-compatible) |
| **Web Backend** | FastAPI + Uvicorn |
| **Web Frontend** | Vue 3 + TypeScript + Vite |
| **Data Format** | YAML, JSON (MinerU-compatible schema) |
| **Pipeline** | Multi-stage ETL (Stage -1 to Stage 9) |
| **Testing** | pytest (600+ tests), vitest (frontend) |

---

## License

MIT License — see [LICENSE](LICENSE) file for details.

---

<p align="center">
  <sub>Built with ❤️ for the construction industry</sub>
</p>
