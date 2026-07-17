"""
tools/build_framework_snapshot_gbt43439.py
=============================================
产出 GBT43439 的 `framework_snapshot_v0`——候选版主框架快照，不是最终冻结。

背景：GBT43439 已被确定为跨文档主评估框架（`文档/GBT43439_错误分类清单.md`），
但内容正确率还没到 100%（133/145，剩余 12 条见该文档的分类清单）。用户决定
不再卡在追 100% 正确率，先带着已知 unresolved 问题把"主框架题目生成 → 补充
题源映射 → 统一试卷 JSON"这条产品链路跑通，回头再继续修正确率。

这个脚本做的事：从 `output_all/GBT43439_2023/canonical_source_model.yaml`
（Stage 4 产物）里读出完整的能力域/子域/等级要求树，对照
`文档/GBT43439_错误分类清单.md` 里记录的 12 条真实 unresolved 条目，在每条
requirement 上打 `unresolved` 标记 + 具体原因引用，输出成
`output_all/GBT43439_2023/framework_snapshot_v0.json`。

DOC_MAP 是 GBT43439 专属的硬编码——这不违反主链路"禁止 document_id 分支"的
红线，因为这个脚本本身就是只服务于 GBT43439（已经是文档专属工具，跟
`tools/patch_*.py` 一样），不在 Stage -0.5~4 的主链路代码里。

下游（题目生成 Stage 8.6、补充题源映射层）必须尊重 `unresolved` 标记，不能
把这些条目当成干净内容处理——具体怎么用（降低展示置信度/标记待复核/排除出
自动生成范围）由下游各自决定，这个脚本只负责把标记打对、打全。

用法：`python tools/build_framework_snapshot_gbt43439.py`
"""

from __future__ import annotations

import datetime
import json
import subprocess
import sys
from pathlib import Path

import yaml

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
DOC_DIR = PIPELINE_ROOT / "output_all" / "GBT43439_2023"

# (子域名, level) -> 已知问题清单条目。来自 `文档/GBT43439_错误分类清单.md`
# 分类表，人工核对过的真实结论，不是脚本自动生成的——改动前先看那份文档。
DOC_MAP: dict[tuple[str, int], dict[str, str]] = {
    ("数字化供应链", 1): {
        "issue_number": 3, "next_action": "fix_before_framework",
        "reason": "列角色重分配（该行标签列实际装的是相邻等级内容），不是简单方向问题",
    },
    ("数字化供应链", 2): {
        "issue_number": 4, "next_action": "fix_before_framework",
        "reason": "列角色重分配，golden 原文其实在别的列里，pipeline 没用它",
    },
    ("数字化供应链", 4): {
        "issue_number": 5, "next_action": "fix_before_framework",
        "reason": "跨行泄漏（内容跑到相邻行的同名列），根因未查清",
    },
    ("数字化财务", 1): {
        "issue_number": 6, "next_action": "can_defer",
        "reason": "纯截断损伤，level 归属没错，内容级问题",
    },
    ("数字化财务", 2): {
        "issue_number": 7, "next_action": "fix_before_framework",
        "reason": "列角色重分配，golden 原文其实在别的列里，pipeline 没用它",
    },
    ("数字化财务", 4): {
        "issue_number": 8, "next_action": "fix_before_framework",
        "reason": "跨行泄漏，与 #5 互为镜像",
    },
    ("数据业务化", 2): {
        "issue_number": 10, "next_action": "blocked_row_granularity",
        "reason": "幽灵列方向机制可修，但列级决策会误伤同表 #13 数据资产行，需要行+列粒度决策机制",
    },
    ("数据业务化", 3): {
        "issue_number": 11, "next_action": "blocked_row_granularity",
        "reason": "同 #10，与其互为镜像",
    },
    ("数据业务化", 5): {
        "issue_number": 12, "next_action": "can_defer",
        "reason": "纯截断，缺 2 字，内容级问题",
    },
    ("数据资产", 2): {
        "issue_number": 13, "next_action": "can_defer",
        "reason": "诊断器直接标记的格子本身，纯截断，内容级问题",
    },
    ("生产作业", 4): {
        "issue_number": 14, "next_action": "investigate",
        "reason": "根因未查清，可能是完全不同的机制（如格子字符数上限）",
    },
    ("转型战略", 3): {
        "issue_number": 18, "next_action": "can_defer",
        "reason": "OCR 噪音（重复字/多余标点），内容级问题，与表格结构无关",
    },
}


def _real_mismatches() -> list[dict]:
    """用真实 compute_accuracy.py 结果确定"现在到底哪些槽位不对"，不靠
    手动照抄 DOC_MAP——DOC_MAP 只提供"为什么不对"的原因，"是不是不对"永远
    以这次真实对比结果为准，两者对不上就说明清单该更新了。"""
    r = subprocess.run(
        [sys.executable, str(PIPELINE_ROOT / "tools" / "compute_accuracy.py"),
         str(DOC_DIR / "canonical_source_model_golden.json"),
         str(DOC_DIR / "canonical_source_model.yaml")],
        capture_output=True, cwd=str(PIPELINE_ROOT),
    )
    if r.returncode != 0:
        raise RuntimeError(f"compute_accuracy.py failed: {r.stderr.decode('utf-8', errors='replace')}")
    encoding = "utf-8"
    try:
        acc = json.loads(r.stdout.decode(encoding))
    except UnicodeDecodeError:
        encoding = "gbk"
        acc = json.loads(r.stdout.decode(encoding))
    return acc["domain_first_hierarchy"]["text_mismatches"]


def build() -> dict:
    model = yaml.safe_load((DOC_DIR / "canonical_source_model.yaml").read_text(encoding="utf-8"))
    mismatches = _real_mismatches()
    mismatch_keys = {(m["subdomain"], m["key"]) for m in mismatches}

    unmapped = mismatch_keys - set(DOC_MAP.keys())
    if unmapped:
        raise RuntimeError(
            f"compute_accuracy.py 报告了 DOC_MAP 里没有的 mismatch：{unmapped}——"
            "说明正确率有新变化，先去核实真实数据、更新 文档/GBT43439_错误分类清单.md "
            "和这个脚本的 DOC_MAP，再重新生成快照，不要跳过这一步直接改数字。"
        )

    domains_out = []
    total_req = 0
    unresolved_count = 0
    for section in model.get("sections") or []:
        if section.get("section_type") != "domain_first_hierarchy":
            continue
        for domain in (section.get("data") or {}).get("domains") or []:
            dom_out = {"domain_id": domain["domain_id"], "name": domain["name"], "subdomains": []}
            for sub in domain.get("subdomains") or []:
                sub_out = {"subdomain_id": sub["subdomain_id"], "name": sub["name"], "requirements": []}
                for req in sub.get("requirements") or []:
                    total_req += 1
                    entry = {
                        "requirement_id": req["requirement_id"],
                        "level": req["level"],
                        "level_label": req.get("level_label", ""),
                        "original_text": req.get("original_text", ""),
                        "source_ref": req.get("source_ref"),
                        "unresolved": False,
                    }
                    key = (sub["name"], req["level"])
                    if key in mismatch_keys:
                        doc_info = DOC_MAP[key]
                        unresolved_count += 1
                        entry["unresolved"] = True
                        entry["unresolved_ref"] = {
                            "issue_number": doc_info["issue_number"],
                            "next_action": doc_info["next_action"],
                            "reason": doc_info["reason"],
                            "known_issues_doc": "文档/GBT43439_错误分类清单.md",
                        }
                    sub_out["requirements"].append(entry)
                dom_out["subdomains"].append(sub_out)
            domains_out.append(dom_out)

    return {
        "meta": {
            "artifact_type": "framework_snapshot",
            "version": "v0",
            "status": "candidate",
            "document_id": "GBT43439_2023",
            "generated_at": datetime.date.today().isoformat(),
            "note": (
                "候选主框架快照，不是最终冻结版本。带着已知 unresolved 问题继续向"
                "下游走（题目生成/映射/合卷），下游消费方必须尊重 unresolved 标记"
                "（如降低置信度展示、标记待复核），不能当成干净内容处理。"
            ),
            "source_canonical_model": "output_all/GBT43439_2023/canonical_source_model.yaml",
            "known_issues_doc": "文档/GBT43439_错误分类清单.md",
            "accuracy_snapshot": {
                "requirement_text_accuracy": f"{total_req - unresolved_count}/{total_req}",
                "total_requirements": total_req,
                "unresolved_count": unresolved_count,
            },
        },
        "domains": domains_out,
    }


def main() -> None:
    snapshot = build()
    out_path = DOC_DIR / "framework_snapshot_v0.json"
    out_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    acc = snapshot["meta"]["accuracy_snapshot"]
    print(f"saved {out_path}")
    print(f"total={acc['total_requirements']} unresolved={acc['unresolved_count']} "
          f"accuracy={acc['requirement_text_accuracy']}")


if __name__ == "__main__":
    main()
