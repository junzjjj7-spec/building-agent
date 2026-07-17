"""
全局配置模块
所有硬编码参数统一收敛于此，通过环境变量覆盖
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).parent


def _read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values

    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


_DOTENV = _read_dotenv(BASE_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name) or _DOTENV.get(name, default)

# 项目根目录
BASE_DIR = Path(__file__).parent

# Neo4j 图数据库
NEO4J_URI = os.getenv("NEO4J_URI", "neo4j://127.0.0.1:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PWD = os.getenv("NEO4J_PWD", "12345678")

# DeepSeek LLM
LLM_API_KEY = _env("LLM_API_KEY", "sk-5179de26d2184e49a7e76c403a2c7ba6")
LLM_BASE_URL = _env("LLM_BASE_URL", "https://api.deepseek.com/v1")
LLM_MODEL = _env("LLM_MODEL", "deepseek-chat")
LLM_TEMPERATURE = float(_env("LLM_TEMPERATURE", "0.4"))
LLM_MAX_TOKENS = int(_env("LLM_MAX_TOKENS", "4096"))

# 数据文件路径
RAW_JSON_PATH = str(BASE_DIR / "01_数据准备" / "住宅建设管理" / "test_content_list_v2.json")
FLAT_JSON_PATH = str(BASE_DIR / "02_数据处理" / "住宅建设管理数据" / "flattened_tables_building.json")

# PDF 证据抽取（pdf_to_evidence.py 使用）
DOCUMENT_CONFIGS = [
    {
        "pdf": str(BASE_DIR / "文档" / "GBT+50378-2019.pdf"),
        "output_dir": str(BASE_DIR / "01_数据准备" / "住宅建设管理" / "pdf_evidence"),
        "content_list": str(BASE_DIR / "01_数据准备" / "住宅建设管理" / "test_content_list_v2.json"),
    },
]

# 兼容旧引用（pdf_to_evidence.py CLI 模式）
PDF_PATH = DOCUMENT_CONFIGS[0]["pdf"]
PDF_EVIDENCE_OUTPUT_DIR = DOCUMENT_CONFIGS[0]["output_dir"]
PDF_EVIDENCE_PATCH_PATH = r"D:\桌面\实习\pdf和知识图谱\02_数据处理\改进优化\pdf_evidence_patch.json"

# MinerU content_list（兼容旧引用）
MINERU_CONTENT_LIST_PATH = DOCUMENT_CONFIGS[0]["content_list"]
