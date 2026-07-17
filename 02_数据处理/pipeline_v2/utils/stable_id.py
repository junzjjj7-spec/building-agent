"""
utils/stable_id.py
==================
所有节点 ID 的统一生成入口。

设计原则
--------
- 相同输入永远产生相同 ID（跨进程、跨机器）
- 不同语义的节点即使名称相同也产生不同 ID（通过加入上下文 parts）
- ID 可读性：前缀 + 20 位哈希，总长度固定
- 禁止在外部用索引（如 subdomain_index）构造 ID

用法示例
--------
# 坐标记录（必须包含全部四个维度）
cid = stable_id("T_AIITRE_10004_2023", "规范级", "1", "单点", "信息技术应用")

# 子域节点（必须包含等级上下文，防止跨等级同名合并）
sid = stable_id("T_AIITRE_10004_2023", "normative", "发展战略", "竞争合作优势", "5.2.2.1")

# 要求条款
rid = stable_id("T_AIITRE_10004_2023", "normative", "发展战略", "竞争合作优势", "5.2.2.1", "a")
"""

from __future__ import annotations

import hashlib
import re
import unicodedata


# ── 规范化单个 part ────────────────────────────────────────────────────────────

_NOISE_RE = re.compile(r"[\s\u3000\u00a0]+")   # 各类空白（含全角空格、不间断空格）

def _normalize_part(part: str) -> str:
    """
    对单个 ID 组成部分做规范化：
    - Unicode NFC 标准化
    - 去除首尾空白
    - 内部连续空白压缩为单个下划线
    - 转小写
    不做其他变换（保留标点、汉字等）
    """
    s = unicodedata.normalize("NFC", str(part))
    s = s.strip()
    s = _NOISE_RE.sub("_", s)
    return s.lower()


# ── 核心函数 ──────────────────────────────────────────────────────────────────

def stable_id(*parts: str, prefix: str = "") -> str:
    """
    由多个 parts 生成稳定哈希 ID。

    Parameters
    ----------
    *parts   : 构成身份的各个部分，顺序有意义
    prefix   : 可选的可读前缀，不参与哈希计算，仅用于调试识别

    Returns
    -------
    str : 格式为 "{prefix}_{hash20}" 或 "{hash20}"（无 prefix 时）

    注意
    ----
    - parts 中的空字符串会被跳过（不影响哈希）
    - 至少需要一个非空 part
    """
    normalized = [_normalize_part(p) for p in parts if str(p).strip()]
    if not normalized:
        raise ValueError("stable_id 至少需要一个非空 part")

    canonical = "|".join(normalized)
    hash20 = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]

    return f"{prefix}_{hash20}" if prefix else hash20


# ── 语义化包装（让调用方代码更易读）────────────────────────────────────────────

def coordinate_id(document_id: str, stage: str, tier: str | int,
                  breadth: str, depth: str) -> str:
    """
    坐标记录 ID。
    四个维度缺一不可，防止 stage+tier 重复时（如5档跨规范级和场景级）产生冲突。
    """
    return stable_id(document_id, stage, str(tier), breadth, depth, prefix="MC")


def stage_id(document_id: str, stage_code: str) -> str:
    """成熟度等级节点 ID。"""
    return stable_id(document_id, stage_code, prefix="STG")


def domain_id(document_id: str, stage_code: str, domain_name: str) -> str:
    """评价域节点 ID（含等级上下文）。"""
    return stable_id(document_id, stage_code, domain_name, prefix="DOM")


def subdomain_id(document_id: str, stage_code: str,
                 domain_name: str, subdomain_name: str,
                 source_clause: str = "") -> str:
    """
    评价子域节点 ID。
    必须含 stage_code，防止"与价值创造的载体有关的能力"
    在规范级和场景级被错误合并为同一节点。
    source_clause 进一步区分同名子域（如有）。
    """
    return stable_id(document_id, stage_code, domain_name,
                     subdomain_name, source_clause, prefix="SUB")


def requirement_id(document_id: str, stage_code: str,
                   domain_name: str, subdomain_name: str,
                   source_clause: str, clause_label: str) -> str:
    """要求条款节点 ID。"""
    return stable_id(document_id, stage_code, domain_name,
                     subdomain_name, source_clause, clause_label, prefix="REQ")


def indicator_id(document_id: str, *path_parts: str) -> str:
    """指标节点 ID（用于加权指标树）。"""
    return stable_id(document_id, *path_parts, prefix="IND")


def scenario_id(document_id: str, group_name: str, scenario_name: str) -> str:
    """应用场景节点 ID。"""
    return stable_id(document_id, group_name, scenario_name, prefix="SCN")


def block_id(document_id: str, page: int, seq: int) -> str:
    """正文块 ID（按页码和序号）。"""
    return stable_id(document_id, str(page), str(seq), prefix="BLK")


def table_id(document_id: str, seq: int) -> str:
    """源表 ID。"""
    return f"{document_id}_T{seq:03d}"


def normalized_table_id(document_id: str, seq: int) -> str:
    """归一化表 ID。"""
    return f"{document_id}_NT{seq:03d}"
