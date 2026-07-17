"""
compute_accuracy.py
====================
对比"LLM 直读 PDF 生成的标准答案"(canonical_source_model.golden.json)
与"项目管道实际跑出的结果"(canonical_source_model.yaml)，计算正确率。

两者 schema 相同（都是 Stage4 canonical_source_model 结构），可以逐字段比对。
注意：golden 用字段名 raw_data，管道实际输出序列化后字段名是 data —— 已在脚本里兼容。

匹配策略：不用 indicator_id / requirement_id 比（两边 ID 生成方式不同，无法直接相等），
按"名称"（指标树）和"组名+场景名"（场景矩阵）做内容匹配。
"""
import json
import re
import sys
from collections import Counter

import yaml

_PUNCT_MAP = str.maketrans({
    "，": ",", "（": "(", "）": ")", "：": ":", "；": ";",
    "！": "!", "？": "?", "“": '"', "”": '"', "‘": "'", "’": "'",
})


_PUNCT_STRIP_RE = re.compile(
    r"[，。；：、,.;:()（）《》\"'“”‘’—\-_/·\s]+"
)
_ENUM_LABEL_RE = re.compile(r"^(?:\d+|[a-zA-Z])[)）]")

# 句内枚举标记（"...；b) ..." "...。c) ..."）：真实样本（GBT39116）显示部分
# 文档把整条要求的多个 a)/b)/c) 分项写成一整段连续文本（没有换行分隔），
# 只有落在整段最前面的第一个标记会被上面按行的 _ENUM_LABEL_RE 剥掉——
# "；"/"。"之后的后续标记因为不在字符串开头，完全没被剥离，导致这一侧
# 比另一侧多出裸字母，被误判成内容不一致。用 "+" 顺带吃掉紧跟着的重复
# 标记（如"b) b)"，抽取误差导致同一个标记被连续吐出两次）。
_MID_TEXT_ENUM_LABEL_RE = re.compile(
    r"(?:^|(?<=[;,.:、。]))(?:\s*(?:\d+|[a-zA-Z])[)）])+"
)

# 段内嵌套枚举标记（a/b/c/.../cc...）：真实样本（GBT43439）显示这类"a)"/"b)"
# 标记的右括号在抽取时常被吞掉，只剩裸字母贴在中文正文中间，且具体贴在哪个
# 字符位置会因抽取误差漂移、甚至重复（如"cc"）——但两边指向的仍是同一条
# 要求内容。只匹配孤立的1~2位小写字母（不是更长字母串的一部分，避免误伤
# "ETL"/"CDE"/"SOR"这类真实大写缩写——大写完全不在这个字符集里，天然免疫），
# 且至少一侧紧邻中文字符（避免误删不挨中文正文的孤立字母）。
_ISOLATED_LOWER_RUN_RE = re.compile(r"(?<![a-zA-Z])[a-z]{1,2}(?![a-zA-Z])")

# 标准号引用里的破折号被 OCR 误识别成汉字"一"（真实样本，GBT45988"评测"：
# "GB/T 45341—2025"被OCR成"GB/T45341一2025"，已用PDF原图核实原文是破折号）。
# 只在"一"两侧都紧邻纯数字串时才当破折号处理——不夹在数字之间的"一"
# （如"统一""一个"）是真实内容，不能被当成标点抹掉。
_DASH_AS_YI_BETWEEN_DIGITS_RE = re.compile(r"(?<=\d)一(?=\d)")

# CJK 邻接判断时，跳过 PDF 换行在标记周围注入的空白和圆括号本身
# （真实样本，GBT39116"物流"：孤立标记与真正的中文文本之间隔着一个
# 换行空格，直接检查紧邻字符会漏判）。
_SKIP_FOR_CJK_ADJACENCY = " \t\r\n()（）"


def _is_cjk(ch: str) -> bool:
    return bool(ch) and "一" <= ch <= "鿿"


def _nearest_real_char(s: str, index: int, step: int) -> str:
    """从 index 开始按 step 方向跳过空白/圆括号，返回遇到的第一个其他字符。"""
    i = index
    while 0 <= i < len(s) and s[i] in _SKIP_FOR_CJK_ADJACENCY:
        i += step
    return s[i] if 0 <= i < len(s) else ""


def _strip_inline_enum_markers(s: str) -> str:
    def _replace(m: re.Match) -> str:
        start, end = m.span()
        before = _nearest_real_char(s, start - 1, -1)
        after = _nearest_real_char(s, end, 1)
        if _is_cjk(before) or _is_cjk(after):
            return ""
        return m.group(0)

    return _ISOLATED_LOWER_RUN_RE.sub(_replace, s)


def norm(s):
    """
    比较用规范化：去编号前缀（1)/2)/a)...）+ 去段内孤立枚举字母 + 去标点 + 去空白。
    golden 的 original_text 保留了逐条编号和标点（忠实原文），但管道实际产物
    经 Stage 5 规范化后标点会被剥掉——不把两边拉到同一个规范化粒度，
    逐字比对会把"内容一样、只是标点/编号风格不同"的条目全部误判成不匹配。
    """
    s = str(s or "").translate(_PUNCT_MAP)
    s = _DASH_AS_YI_BETWEEN_DIGITS_RE.sub("", s)
    lines = [_ENUM_LABEL_RE.sub("", part).strip() for part in s.split("\n")]
    s = "".join(lines)
    s = _MID_TEXT_ENUM_LABEL_RE.sub("", s)
    s = _strip_inline_enum_markers(s)
    return _PUNCT_STRIP_RE.sub("", s).strip()


def get_section_data(sections, section_id):
    for s in sections:
        if s.get("section_id") == section_id:
            return s.get("raw_data") or s.get("data") or {}
    return {}


def get_section_data_by_type(sections, section_type):
    """
    按 section_type 而不是 section_id 取数据——golden 和管道实际产物给同一类
    section 起的 section_id 字符串不一定一样（例如 GBT36073 的等级要求树，
    golden/pipeline 都叫 process_items 算巧合对上；GBT45988 的坐标记录段，
    golden 叫 maturity_level_coordinates，pipeline 叫 maturity_coordinates，
    字符串对不上但 section_type 一样），section_type 更可靠。
    """
    for s in sections:
        if s.get("section_type") == section_type:
            return s.get("raw_data") or s.get("data") or {}
    return {}


def load_golden(path):
    return json.load(open(path, encoding="utf-8"))


def load_pipeline(path):
    return yaml.safe_load(open(path, encoding="utf-8"))


# -- 加权指标树比对 --

def compare_weighted_indicators(golden_data, pipe_data):
    def flatten(data):
        items = []  # (primary, secondary, item, weight)
        for pi in data.get("primary_indicators", []):
            for si in pi.get("secondary_indicators", []):
                for ci in si.get("collection_items", []):
                    items.append((norm(pi["name"]), norm(si["name"]), norm(ci["name"]), ci.get("weight")))
        return items

    g_items = flatten(golden_data)
    p_items = flatten(pipe_data)

    g_keys = {(a, b, c): w for a, b, c, w in g_items}
    p_keys = {(a, b, c): w for a, b, c, w in p_items}

    matched = set(g_keys) & set(p_keys)
    missing = set(g_keys) - set(p_keys)
    extra = set(p_keys) - set(g_keys)

    weight_correct = sum(
        1 for k in matched
        if g_keys[k] is not None and p_keys[k] is not None and abs(g_keys[k] - p_keys[k]) < 1e-6
    )

    g_primaries = {a for a, b, c in g_keys}
    p_primaries = {a for a, b, c in p_keys}
    g_secondaries = {(a, b) for a, b, c in g_keys}
    p_secondaries = {(a, b) for a, b, c in p_keys}

    return {
        "primary_recall": f"{len(g_primaries & p_primaries)}/{len(g_primaries)}",
        "secondary_recall": f"{len(g_secondaries & p_secondaries)}/{len(g_secondaries)}",
        "collection_item_recall": f"{len(matched)}/{len(g_keys)}",
        "collection_item_precision": f"{len(matched)}/{len(p_keys)}" if p_keys else "0/0",
        "weight_field_accuracy": f"{weight_correct}/{len(matched)}" if matched else "0/0",
        "missing_items": sorted(missing),
        "extra_items": sorted(extra),
    }


# -- 场景矩阵比对 --

def compare_scenario_matrix(golden_data, pipe_data):
    def index_by_key(data):
        idx = {}
        for sc in data.get("scenarios", []):
            key = (norm(sc.get("group_name", "")), norm(sc.get("scenario_name", "")))
            idx[key] = sc
        return idx

    g_idx = index_by_key(golden_data)
    p_idx = index_by_key(pipe_data)

    matched_keys = set(g_idx) & set(p_idx)
    missing = set(g_idx) - set(p_idx)
    extra = set(p_idx) - set(g_idx)

    level_text_correct = 0
    level_text_total = 0
    level_count_mismatches = []

    for key in matched_keys:
        g_sc, p_sc = g_idx[key], p_idx[key]
        g_levels = {lr["level"]: norm(lr["original_text"]) for lr in g_sc.get("level_requirements", [])}
        p_levels = {lr["level"]: norm(lr["original_text"]) for lr in p_sc.get("level_requirements", [])}
        if len(g_levels) != len(p_levels):
            level_count_mismatches.append({"scenario": key, "golden_levels": len(g_levels), "pipeline_levels": len(p_levels)})
        for lvl, g_text in g_levels.items():
            level_text_total += 1
            if p_levels.get(lvl) == g_text:
                level_text_correct += 1

    is_required_correct = sum(
        1 for key in matched_keys
        if g_idx[key].get("is_required") == p_idx[key].get("is_required")
    )

    return {
        "scenario_recall": f"{len(matched_keys)}/{len(g_idx)}",
        "scenario_precision": f"{len(matched_keys)}/{len(p_idx)}" if p_idx else "0/0",
        "missing_scenarios": sorted(missing),
        "extra_scenarios": sorted(extra),
        "level_requirement_text_accuracy": f"{level_text_correct}/{level_text_total}" if level_text_total else "0/0",
        "level_count_mismatches": level_count_mismatches,
        "is_required_flag_accuracy": f"{is_required_correct}/{len(matched_keys)}" if matched_keys else "0/0",
    }


# -- 域优先/条款优先等级要求树比对 --
# 覆盖 process_item_list（GBT36073）、domain_first_hierarchy（GBT39116/GBT43439）、
# management_requirements（GBT45988 正文）——三者共享同一种
# domains[].subdomains[].requirements[] 树形状，区别只是 requirement 用
# level（有等级维度）还是 clause（没有等级维度，按条款）做 key。

def _flatten_domain_tree(data):
    flat = {}
    for dom in data.get("domains", []):
        for sub in dom.get("subdomains", []):
            sub_name = norm(sub.get("name", ""))
            for req in sub.get("requirements", []):
                level = req.get("level")
                req_key = level if level is not None else norm(req.get("clause", ""))
                flat[(sub_name, req_key)] = norm(req.get("original_text", ""))
    return flat


def _classify_mismatch(golden_text, pipeline_text):
    """
    区分"疑似golden跨页/边界截断"（一方是另一方的严格前缀）跟"实质内容不同"。
    真实案例（GBT36073, 见 golden_cross_page_audit.json）：15条golden文本
    都是pipeline文本的严格前缀，核对PDF原图后确认是golden在页面边界截断了
    编号列表续接，不是pipeline拼错——这个信号本身在下一份文档上同样可能
    出现，值得做成通用分类而不是重新手写一次筛查脚本。
    只是"前缀"不代表一定是这一类问题（也可能是内容边界合并错位），仍需人工
    核对PDF原图才能下最终结论；这里只做候选筛查，不自动判定谁对谁错。
    """
    if not golden_text or not pipeline_text:
        return "other"
    if pipeline_text.startswith(golden_text):
        return "golden_prefix_of_pipeline"
    if golden_text.startswith(pipeline_text):
        return "pipeline_prefix_of_golden"
    return "other"


def compare_domain_tree(golden_data, pipe_data):
    g_flat = _flatten_domain_tree(golden_data)
    p_flat = _flatten_domain_tree(pipe_data)

    g_subs = {k[0] for k in g_flat}
    p_subs = {k[0] for k in p_flat}

    matched_keys = set(g_flat) & set(p_flat)
    text_correct = sum(1 for k in matched_keys if g_flat[k] == p_flat[k])
    mismatch_keys = [k for k in matched_keys if g_flat[k] != p_flat[k]]
    mismatch_types = [_classify_mismatch(g_flat[k], p_flat[k]) for k in mismatch_keys]
    text_mismatches = [
        {
            "subdomain": k[0],
            "key": k[1],
            "golden": g_flat[k][:60],
            "pipeline": p_flat[k][:60],
            "mismatch_type": mismatch_type,
        }
        for k, mismatch_type in zip(mismatch_keys, mismatch_types)
    ]
    text_mismatch_type_counts = dict(Counter(mismatch_types))

    return {
        "subdomain_recall": f"{len(g_subs & p_subs)}/{len(g_subs)}" if g_subs else "0/0",
        "subdomain_precision": f"{len(g_subs & p_subs)}/{len(p_subs)}" if p_subs else "0/0",
        "requirement_recall": f"{len(matched_keys)}/{len(g_flat)}" if g_flat else "0/0",
        "requirement_precision": f"{len(matched_keys)}/{len(p_flat)}" if p_flat else "0/0",
        "requirement_text_accuracy": f"{text_correct}/{len(matched_keys)}" if matched_keys else "0/0",
        "missing_subdomains": sorted(g_subs - p_subs),
        "extra_subdomains": sorted(p_subs - g_subs),
        "text_mismatches": text_mismatches[:20],
        "text_mismatch_type_counts": text_mismatch_type_counts,
    }


# -- 坐标记录比对（附录矩阵，GBT45988/TAIITRE）--
# golden/pipeline 都把 coordinates 列表直接放在 section 顶层
# （不像其它 section 包一层 data/raw_data），单独取。

def get_coordinates(sections):
    for s in sections:
        if s.get("section_type") == "coordinate_records":
            return s.get("coordinates") or []
    return []


def compare_coordinate_records(golden_coords, pipe_coords):
    def key_of(c):
        # 四维联合键（stage+tier+breadth+depth）——跟 CoordinateRecordsBuilder
        # 生成 coordinate_id 时用的维度一致。golden 里多出一个 dimension_name
        # 字段（管道 schema 里根本没有这个字段，builders/coordinate_records_builder.py
        # 从不产出它），如果把它也算进联合键，golden 和管道产物永远对不上，
        # 制造出 0/N 的假阴性。
        return (
            norm(c.get("maturity_stage", "")),
            c.get("maturity_tier"),
            norm(c.get("coverage_breadth", "")),
            norm(c.get("coverage_depth", "")),
        )

    g_idx = {key_of(c): c for c in golden_coords}
    p_idx = {key_of(c): c for c in pipe_coords}

    matched = set(g_idx) & set(p_idx)
    missing = set(g_idx) - set(p_idx)
    extra = set(p_idx) - set(g_idx)

    kr_correct = 0
    kr_total = 0
    for key in matched:
        # 按 clause_label 做字典键会在 golden 把 clause_label 留空时把同一坐标下
        # 多条 key_requirements 全部塌缩成同一个 "" 键、互相覆盖（TAIITRE 就是这样），
        # 制造假阴性。改成按 normalized original_text 做多重集合比较，
        # 不依赖 clause_label 是否被两边一致地填写。
        g_multiset = Counter(
            norm(kr.get("original_text", ""))
            for kr in g_idx[key].get("key_requirements", [])
        )
        p_multiset = Counter(
            norm(kr.get("original_text", ""))
            for kr in p_idx[key].get("key_requirements", [])
        )
        for text, count in g_multiset.items():
            kr_total += count
            kr_correct += min(count, p_multiset.get(text, 0))

    return {
        "coordinate_recall": f"{len(matched)}/{len(g_idx)}" if g_idx else "0/0",
        "coordinate_precision": f"{len(matched)}/{len(p_idx)}" if p_idx else "0/0",
        "key_requirement_text_accuracy": f"{kr_correct}/{kr_total}" if kr_total else "0/0",
        "missing_count": len(missing),
        "extra_count": len(extra),
    }


_DOMAIN_TREE_SECTION_TYPES = ("process_item_list", "domain_first_hierarchy", "management_requirements")


def _section_report(section_type, p_types, compute_fn):
    """golden 有 section_type 时的统一入口：pipeline 完全没有同名 section_type
    （典型如 Stage1 selector/section_type 误判）时直接报显式错误，不静默算出
    "0/0" 这类容易被误读成"无需比较"的比例——迫使真实的结构性失败被看见。
    两边都有该 section_type、只是内容恰好都是空的，仍视为合法状态，照常比对。
    """
    if section_type not in p_types:
        return {"error": "pipeline_section_type_missing", "section_type": section_type}
    return compute_fn()


def build_report(golden, pipeline):
    g_sections = golden["sections"]
    p_sections = pipeline["sections"]
    g_types = {s.get("section_type") for s in g_sections}
    p_types = {s.get("section_type") for s in p_sections}

    report = {
        "document_id": golden.get("document_id") or (golden.get("meta") or {}).get("document_id"),
    }

    if "weighted_indicator_tree" in g_types:
        report["weighted_indicator_tree"] = _section_report(
            "weighted_indicator_tree", p_types,
            lambda: compare_weighted_indicators(
                get_section_data_by_type(g_sections, "weighted_indicator_tree"),
                get_section_data_by_type(p_sections, "weighted_indicator_tree"),
            ),
        )
    if "scenario_matrix" in g_types:
        report["scenario_matrix"] = _section_report(
            "scenario_matrix", p_types,
            lambda: compare_scenario_matrix(
                get_section_data_by_type(g_sections, "scenario_matrix"),
                get_section_data_by_type(p_sections, "scenario_matrix"),
            ),
        )
    for tree_type in _DOMAIN_TREE_SECTION_TYPES:
        if tree_type in g_types:
            report[tree_type] = _section_report(
                tree_type, p_types,
                lambda tree_type=tree_type: compare_domain_tree(
                    get_section_data_by_type(g_sections, tree_type),
                    get_section_data_by_type(p_sections, tree_type),
                ),
            )
    if "coordinate_records" in g_types:
        report["coordinate_records"] = _section_report(
            "coordinate_records", p_types,
            lambda: compare_coordinate_records(
                get_coordinates(g_sections),
                get_coordinates(p_sections),
            ),
        )

    return report


def main():
    golden_path = sys.argv[1]
    pipeline_path = sys.argv[2]

    golden = load_golden(golden_path)
    pipeline = load_pipeline(pipeline_path)

    report = build_report(golden, pipeline)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    main()
