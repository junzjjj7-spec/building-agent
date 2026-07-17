"""
tools/build_synthetic_blind_test_gbt36073.py
================================================
盲测替代方案（2026-07-05，与合成损伤注入压力测试同批，但测试目标不同）：
早两次压力测试只验证了单个 repairer 在"未见过的损伤组合"下的鲁棒性；
这次要验证**整条 pipeline**（Stage 1 分类、Stage 3 语义标注、Builder
组装）在"从未见过的域/子域命名"下能不能正确工作——回答"删完硬编码之后，
这套 pipeline 到底是6份文档的专用工具，还是GB/T成熟度标准的通用引擎"。

做法：以 GBT36073（结构最复杂，9个能力域、33个能力子域）的真实 MinerU
原始输出为母本，把全部域/子域名称替换成全新词汇（保持编号/结构骨架完全
不变，要求正文 a)/b)/c)... 内容不变），再在其中一个"概述"标题上叠加
<sub> 标签编号污染（真实样本，此前只在原始域/子域名称上验证过，这次
验证同一损伤模式在全新文本上是否依然能被 SubscriptHeadingNumberRepairer
正确识别修复）。

产出：
  tests/fixtures/synthetic_blind_test_gbt36073/raw_content_list.json
  tests/fixtures/synthetic_blind_test_gbt36073/flattened_tables.json
  tests/fixtures/synthetic_blind_test_gbt36073/canonical_source_model_golden.json
  （golden 是把同一份 rename map 套用到真实 golden 上产出的，requirement
  正文文本保持原样，只有 domain/subdomain 的 name 字段被替换）

RENAME_MAP 的 42 条映射（9域+33子域）全部核对自
02_数据处理/pipeline_v2/output_all/GBT36073_2025/canonical_source_model_golden.json
的真实 domains/subdomains 结构，与项目里其余5份文档的既有词汇不重复。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
REAL_RAW_JSON = (
    ROOT
    / "01_数据准备"
    / "GBT+36073-2025"
    / "GBT+36073-2025_数据管理能力成熟度模型"
    / "auto"
    / "GBT+36073-2025_数据管理能力成熟度模型_content_list_v2.json"
)
REAL_FLAT_JSON = ROOT / "02_数据处理" / "GBT+36073-2025数据" / "flattened_tables_gbt36073.json"
REAL_GOLDEN_JSON = (
    ROOT
    / "02_数据处理"
    / "pipeline_v2"
    / "output_all"
    / "GBT36073_2025"
    / "canonical_source_model_golden.json"
)

OUT_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "synthetic_blind_test_gbt36073"

SYNTHETIC_DOCUMENT_ID = "GBT36073_SYNTHETIC_BLIND"

# 域名映射（9条）——放前面，替换时按全体key长度降序处理，不依赖字典顺序
DOMAIN_RENAME_MAP: dict[str, str] = {
    "数据战略": "信息规划",
    "数据治理": "智慧治理",
    "数据架构": "知识框架",
    "数据资产": "数字财富",
    "数据标准": "信息规范",
    "数据质量": "信息品质",
    "数据安全": "信息防护",
    "数据生存周期": "信息全周期",
    "数据应用流通": "信息应用流转",
}

# 子域名映射（33条）
SUBDOMAIN_RENAME_MAP: dict[str, str] = {
    "数据战略规划": "信息规划编制",
    "数据战略实施": "信息规划推进",
    "数据战略评估": "信息规划复盘",
    "数据治理组织": "智慧治理机构",
    "数据制度建设": "治理规范建设",
    "数据文化建设": "治理理念培育",
    "数据模型": "知识建模",
    "数据分布": "知识布局",
    "数据集成与共享": "知识融合共用",
    "元数据管理": "索引信息管理",
    "权属管理": "归属确权",
    "价值评估": "效益评测",
    "资产运营": "财富运营",
    "业务术语": "业务词典",
    "主数据": "核心数据",
    "参考数据": "对照数据",
    "数据元": "信息元素",
    "指标数据": "度量数据",
    "数据质量需求": "品质需求",
    "数据质量检查": "品质核查",
    "数据质量分析": "品质诊断",
    "数据质量提升": "品质优化",
    "数据合规管理": "合规管控",
    "数据安全防护": "安全屏障",
    "数据安全审计": "安全稽核",
    "数据需求": "信息需求",
    "数据设计与开发": "信息设计构建",
    "数据运维": "信息运维",
    "数据退役": "信息下线",
    "数据应用": "信息应用",
    "外部数据管理": "外部信息管理",
    "数据开放": "信息公开",
    "数据服务": "信息服务",
}

RENAME_MAP: dict[str, str] = {**DOMAIN_RENAME_MAP, **SUBDOMAIN_RENAME_MAP}

assert len(DOMAIN_RENAME_MAP) == 9
assert len(SUBDOMAIN_RENAME_MAP) == 33
assert len(RENAME_MAP) == 42, "domain/subdomain 名称不应有重复"

# 按 key 长度降序排列，保证长词（如"数据战略规划"）在短词（如"数据战略"）
# 之前被替换，避免长词被短词的替换规则先吃掉一部分导致拼接错乱。
_ORDERED_KEYS = sorted(RENAME_MAP, key=len, reverse=True)


def _rename_text(text: str) -> str:
    for old in _ORDERED_KEYS:
        if old in text:
            text = text.replace(old, RENAME_MAP[old])
    return text


def _rename_json_strings(node: Any) -> Any:
    """递归地对 JSON 结构里所有字符串值做重命名替换，结构本身不变。"""
    if isinstance(node, str):
        return _rename_text(node)
    if isinstance(node, list):
        return [_rename_json_strings(item) for item in node]
    if isinstance(node, dict):
        return {k: _rename_json_strings(v) for k, v in node.items()}
    return node


# ── 损伤注入：<sub> 标签编号污染 ──────────────────────────────────────────
# 真实样本（GBT36073，MinerU 3.4.0）：3层编号 "6.1.2" 被解析成
# "6<sub>.</sub>1<sub>.</sub>2"。此前只在原始域/子域名称组合上验证过
# （见 test_stage_neg0_5_combined_damage_stress.py），这里把同一损伤
# 模式叠加到本次改名后的"9<域9新名>11 概述"这个此前从未以这种文本内容
# 出现过的标题上，测试修复规则是否真的只依赖编号的字符结构、不依赖
# 具体文字内容。
_SUBSCRIPT_DAMAGE_TARGET_COMPACT = "911 概述"  # 域9第1子域（归属确权）的概述标题，原始压缩编号
_SUBSCRIPT_DAMAGE_TARGET_DOTTED_WITH_SUB = "9<sub>.</sub>1<sub>.</sub>1 概述"


def _inject_sub_tag_damage(text: str) -> str:
    return text.replace(
        _SUBSCRIPT_DAMAGE_TARGET_COMPACT, _SUBSCRIPT_DAMAGE_TARGET_DOTTED_WITH_SUB
    )


def build_raw_json() -> tuple[list, dict]:
    raw = json.loads(REAL_RAW_JSON.read_text(encoding="utf-8"))
    renamed = _rename_json_strings(raw)

    damage_applied = {"sub_tag": False}

    def _walk_and_damage(node: Any) -> Any:
        if isinstance(node, str):
            if _SUBSCRIPT_DAMAGE_TARGET_COMPACT in node:
                damage_applied["sub_tag"] = True
            return _inject_sub_tag_damage(node)
        if isinstance(node, list):
            return [_walk_and_damage(item) for item in node]
        if isinstance(node, dict):
            return {k: _walk_and_damage(v) for k, v in node.items()}
        return node

    renamed = _walk_and_damage(renamed)
    return renamed, damage_applied


def build_flat_json() -> list:
    flat = json.loads(REAL_FLAT_JSON.read_text(encoding="utf-8"))
    return _rename_json_strings(flat)


def build_golden_json() -> dict:
    golden = json.loads(REAL_GOLDEN_JSON.read_text(encoding="utf-8-sig"))
    # 跟 raw JSON 走同一条 _rename_json_strings 递归替换，而不是只改
    # domain/subdomain 的 name 字段——requirement 正文里同样会自然提到
    # 域/子域相关词汇（如"应确保数据质量""编制数据模型开发规范"），
    # raw 侧的替换是全文本无差别替换，golden 必须做完全相同的替换，
    # 否则 golden 里这些正文引用还是旧词、pipeline 抽出来的是新词，
    # 会产生大量看似真实实则是测试构造本身不一致导致的“假阳性”文本不匹配。
    new_golden = _rename_json_strings(golden)
    new_golden["meta"] = new_golden.get("meta", {})
    new_golden["meta"]["document_id"] = SYNTHETIC_DOCUMENT_ID
    return new_golden


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    raw, damage_applied = build_raw_json()
    flat = build_flat_json()
    golden = build_golden_json()

    (OUT_DIR / "raw_content_list.json").write_text(
        json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "flattened_tables.json").write_text(
        json.dumps(flat, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "canonical_source_model_golden.json").write_text(
        json.dumps(golden, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    report = {
        "output_dir": str(OUT_DIR),
        "renamed_domains": len(DOMAIN_RENAME_MAP),
        "renamed_subdomains": len(SUBDOMAIN_RENAME_MAP),
        "sub_tag_damage_injected": damage_applied["sub_tag"],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
