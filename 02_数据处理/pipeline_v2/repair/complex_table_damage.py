"""
repair/complex_table_damage.py
================================
COMPLEX_TABLE_HTML_DAMAGE —— MinerU complex_table HTML 重建损伤的诊断与保守修复。

阶段二 B-1（Task #8，只修 header_body_leak 的安全子集）
--------------------------------------------------------
`repair_bundle` 现在会：
1. 诊断一张表的全部损伤（`diagnose_html_table`）；
2. 仅对 header_body_leak 中"目标正文格存在、且未被任何其他 damage record
   命中"的安全子集，把泄漏尾巴前置到目标格、标签格清回短标签
   （`plan_leak_repairs` / `repair_header_body_leaks`），修复后重展平
   并通过 `html_table_reflatten.reflatten_and_swap` 换成新的 bundle 副本；
3. 其余所有发现（ghost_enum_cell、cross_column_split、duplicated_row_col、
   目标格冲突的 header_body_leak）继续只进 UnresolvedAnomaly，不修改数据。
一张表如果没有任何安全可修复的 leak，`repair_bundle` 对该表原样返回
（阶段一的行为在"无可修复项"时完全保留）。

问题背景
--------
MinerU 对带 rowspan/colspan 的表（table_type: complex_table）做 HTML 重建时，
原始 content_list_v2.json 里就存在结构性损伤（已用 PDF 页面图像核实，
非下游展平引入）：

1. header_body_leak     表头等级标签格拖带正文开头，
                        如 "<td>五级 应基于信息技术手段构</td>"；
2. ghost_enum_cell      表头标签行混入孤立枚举格 "<td>a)</td>"，
                        把等级标签整体挤歪一列；
3. cross_column_split   正文格内容被拆到相邻格（甚至顺序颠倒），
                        残留形如 "b) c) 调度" 的枚举残片；
4. duplicated_row_col   行/列整体重复（2A+ 补充，GBT43439 p25 回归样本）：
                        - label_colspan_duplication：标签行短标签带 colspan≥2，
                          展开后凭空复制出一列（"<td colspan=2>一级</td>"）；
                        - orphan_fragment_row：某行有效列数超出表宽（众数），
                          装不下的孤儿残片格（"<td>d）应结合</td>"）迫使
                          MinerU 给整行正文标 rowspan=2，展开后正文行整体复制。
                        删除重复行/列的风险高于幽灵格，恒不标自动修复候选。
5. unrecoverable_truncation
                        原始 HTML 中整段缺失，无法自动恢复（阶段一暂不判定，
                        需对照 golden/PDF 才能确认"整个 HTML 里都找不到"）。

检测信号（全部为结构信号，不针对任何具体文档的表名/等级名/正文硬编码）
----------------------------------------------------------------------
- 标签行：某行多数非空单元格长度 ≤ LABEL_MAX_LEN 的行（表头标签行）。
- ghost_enum_cell：标签行中整格恰为一个小写字母枚举标记（如 "a)"）。
- header_body_leak：标签行中"短标签 + 空白 + 较长连续正文"结构的格。
- cross_column_split（枚举残片形态）：正文格中出现 ≥2 个枚举标记，
  且某个标记后的正文片段短到不可能是完整条款（≤ FRAGMENT_MAX_LEN 字）。
"""

from __future__ import annotations

import json
import logging
import re
import statistics
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable

import copy

from contracts import RepairAction, UnresolvedAnomaly
from repair.html_table_reflatten import reflatten_and_swap

logger = logging.getLogger(__name__)

RULE_ID = "COMPLEX_TABLE_HTML_DAMAGE"

DAMAGE_HEADER_BODY_LEAK = "header_body_leak"
DAMAGE_GHOST_ENUM_CELL = "ghost_enum_cell"
DAMAGE_CROSS_COLUMN_SPLIT = "cross_column_split"
DAMAGE_DUPLICATED_ROW_COL = "duplicated_row_col"
DAMAGE_UNRECOVERABLE_TRUNCATION = "unrecoverable_truncation"
DAMAGE_CROSS_CELL_BOUNDARY_SHIFT = "cross_cell_boundary_shift"
DAMAGE_OCR_NOISE = "ocr_noise"
DAMAGE_DUPLICATE_ENUM_LETTER = "duplicate_enum_letter"

# 标签行判定：单元格长度 ≤ 该值视为"标签"；行内标签占比 ≥ LABEL_ROW_RATIO
# 且至少 MIN_LABEL_CELLS 个标签格时，该行视为表头标签行。
LABEL_MAX_LEN = 4
LABEL_ROW_RATIO = 0.5
MIN_LABEL_CELLS = 3

# header_body_leak：短标签(≤LABEL_MAX_LEN) + 空白 + 至少 LEAK_TAIL_MIN_LEN 字的尾巴。
LEAK_TAIL_MIN_LEN = 6

# cross_column_split（残片形态）：枚举标记后的片段 ≤ 该长度视为残片。
FRAGMENT_MAX_LEN = 4

# Task #10c 尝试过、已放弃的方案："缺义务动词开头"（GB/T 正文格几乎恒以
# "应/宜/可/适用时"或枚举标记开头，孤儿续接残片如"计划；""标、范围和
# 路径"恰好缺开头）——用真实数据反测时发现真实反例：一级/二级的简短
# 描述格常见"建立基础服务规范""持续改进服务质量"这类无"应"字开头但
# 完整正确的动宾短语，以及"现有信息技术基础设施应满足…"这类主语在前、
# "应"在句中的完整句子；缺开头这个信号本身不足以区分"真损伤"和"正常
# 简短表达"，误伤面太大，2026-07-09 验证后放弃，不进代码。

# Task #10 真实数据核实（2026-07-09，GBT43439）发现规则闸门原有的"重新
# 诊断"检查抓不住两类真实出现过的坏候选：模型悄悄不做任何拼接（目标格
# 文本原样返回）、模型悄悄丢掉一整段内容（拼接后总字数明显变少）。这两条
# 硬检查专门堵这两个口子；REATTACH_APPLY_THRESHOLD 是"结构合法"和"值得
# 自动落地"之间的第二道门——同一批真实数据里，即使通过了全部硬检查，
# 也只有真正干净的候选才配得上高置信度，其余的宁可进 unresolved 带候选
# 给人工复核，不强行自动应用。
_REATTACH_CONSERVATION_HARD_FLOOR = 0.85
REATTACH_APPLY_THRESHOLD = 0.9

# Task #10b（GBT43439 错误分类清单 #1/#2/#9）：真实 MinerU 原始 JSON 里核实过
# 的两类格内文本噪音——孤立的单个大写字母 "N"（紧贴文本首/尾，前后有空白
# 隔开）、相邻重复的 ≥2 字中文短语。范围收窄理由见
# tests/test_complex_table_ocr_noise_repair.py 顶部注释：字母限定 "N"（其他
# 大写字母有真实场景标签撞名风险）；重复短语限定 ≥2 字（1 字重叠是合法的
# 汉语叠词/强调用法，如"等等"，不能一律当噪音删）。
_ISOLATED_N_PREFIX = re.compile(r"^N\s+(?=\S)")
_ISOLATED_N_SUFFIX = re.compile(r"(?<=\S)\s+N$")
_ADJACENT_DUPLICATE_PHRASE = re.compile(r"([一-鿿]{2,6})\1")

# Task #10b 扩展：单个空格夹在两个汉字之间、或紧跟中文标点（，；、）后面
# 接汉字——MinerU 解析竖排/窄单元格多行文字时，把每一"行"识别成独立文本
# 片段，拼接时误插空格，换行断点偶尔正好落在标点后面（真实样本见
# tests/test_complex_table_ocr_noise_repair.py 顶部注释，GBT43439/GBT39116
# 原始 MinerU JSON 逐字核实过）。前置字符特意不包含半/全角右括号
# ")"/"）"——真实数据里"a) 应.../a）应..."这种枚举标记后的空格是合法格式
# （358 次真实出现，全部是"字母+右括号+空格+正文"），不是这类换行噪音，
# 混进来会误伤枚举标记的正常间距。中英文混排的合法空格（如"5G 网络"）
# 至少一边是字母/数字，不落在这个字符集里，不会被匹配到。
_MIDWORD_LINEWRAP_SPACE = re.compile(r"(?<=[一-鿿，；、]) (?=[一-鿿])")

_GHOST_ENUM = re.compile(r"[a-z][)）]")
_LEAK_SPLIT = re.compile(r"^(\S{1,%d})\s+(\S.{%d,})$" % (LABEL_MAX_LEN, LEAK_TAIL_MIN_LEN - 1))
# 枚举标记：小写字母 + 半/全角右括号，且前面不能紧贴字母数字（排除英文缩写等）
_ENUM_MARKER = re.compile(r"(?<![A-Za-z0-9])[a-z][)）]")
_TIER_WITH_SUFFIX = re.compile(r"^\d+\u6863$")
_TIER_DIGITS_ONLY = re.compile(r"^\d+$")
_TIER_SUFFIX = "\u6863"
MIN_TIER_PATTERN_CELLS = 3


@dataclass
class DamageFinding:
    damage_type: str
    tr_index: int
    td_index: int
    cell_text: str
    confidence: float
    reason: str
    auto_fix_candidate: bool
    suspect_header_text: str = ""
    suspect_body_cell: str = ""
    variant: str = ""


@dataclass
class _Cell:
    text: str
    rowspan: int = 1
    colspan: int = 1


@dataclass
class LeakRepairPlan:
    """一条已通过安全校验的 header_body_leak 修复计划（阶段二 B-1）。"""

    tr_index: int
    td_index: int
    target_tr_index: int
    target_td_index: int
    label: str
    tail: str


@dataclass
class MarkerNoiseRepairPlan:
    """一条已通过安全校验的 cross_column_split"单元格内部标记噪音"修复计划。

    只清除被夹在两个汉字中间（把真词拆断）或背靠背同字母重复的噪音标记，
    不改变其余文本；同行若还有别的格子被诊断出任何损伤则整行都不生成计划。
    """

    tr_index: int
    td_index: int
    cleaned_text: str


@dataclass
class OcrNoiseRepairPlan:
    """一条已应用的格内 OCR/提取噪音清洗计划（Task #10b）。

    跟 MarkerNoiseRepairPlan 是两种不同的噪音：那边清的是被诊断为
    cross_column_split 的格子里"夹在正文中的枚举标记"；这里清的是任意
    格子（不要求先有 DamageFinding）里孤立的单字母噪音、相邻重复短语——
    两类噪音都已用真实 MinerU 原始 JSON 核实，不是 pipeline_v2 引入的。
    """

    tr_index: int
    td_index: int
    original_text: str
    cleaned_text: str


@dataclass
class BoundaryShiftRepairPlan:
    """A safe adjacent-cell boundary repair, e.g. ["10", "档生态圈"] -> ["10档", "生态圈"]."""

    tr_index: int
    td_index: int
    target_td_index: int
    repaired_left: str
    repaired_right: str


@dataclass
class ReattachCandidate:
    """候选生成器（Task #10，未来实现为 LLM 调用）产出的一条重新拼接候选。

    候选生成器只提候选，不直接写数据；真正落地与否由
    evaluate_reattach_candidate 的规则闸门决定。corrected_target_text 是
    目标格拼接修复后的完整文本（不是要追加的片段本身）——真实损伤里残片
    可能需要插入目标格文本中间，而不是简单追加到首尾，让候选生成器直接
    给出拼接后的完整文本比给"插入位置"更简单也更不容易算错。
    """

    target_tr_index: int
    target_td_index: int
    corrected_source_text: str
    corrected_target_text: str
    model_confidence: float = 0.0
    model_reasoning: str = ""


@dataclass
class ReattachRepairPlan:
    """一条通过了结构性硬检查的 reattach 修复计划。

    confidence 不代表"已经可以自动落地"——它是模型自评置信度和闸门内容
    守恒信号的加权结果，是否真的自动应用由 plan_reattach_repairs 按
    REATTACH_APPLY_THRESHOLD 判定（见该函数与设计文档 2026-07-09 补充）。
    """

    tr_index: int
    td_index: int
    target_tr_index: int
    target_td_index: int
    corrected_source_text: str
    corrected_target_text: str
    confidence: float = 0.0


@dataclass
class RejectedReattachCandidate:
    """未通过规则闸门（或压根没拿到候选）的记录，供 unresolved 审计使用。"""

    tr_index: int
    td_index: int
    candidate: ReattachCandidate | None
    reason: str


# ── HTML 解析（stdlib，无新依赖） ────────────────────────────────────────────

class _TableGridParser(HTMLParser):
    """把单个 <table> 的 HTML 解析成 [[_Cell, ...], ...]（保留 span 属性，不展开）。"""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[_Cell]] = []
        self._row: list[_Cell] | None = None
        self._cell: list[str] | None = None
        self._cell_attrs: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._cell = []
            self._cell_attrs = dict(attrs)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            text = re.sub(r"\s+", " ", "".join(self._cell)).strip()
            if self._row is not None:
                self._row.append(_Cell(
                    text=text,
                    rowspan=self._span(self._cell_attrs.get("rowspan")),
                    colspan=self._span(self._cell_attrs.get("colspan")),
                ))
            self._cell = None
            self._cell_attrs = {}
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    @staticmethod
    def _span(value) -> int:
        try:
            return max(1, int(str(value)))
        except (TypeError, ValueError):
            return 1


def _parse_table(html: str) -> list[list[_Cell]]:
    parser = _TableGridParser()
    parser.feed(html or "")
    return parser.rows


def _cell_start_columns(rows: list[list[_Cell]]) -> tuple[list[list[int]], list[int]]:
    """span 占位计算：每个原始格的起始列 + 每行的有效列数（含 rowspan 占位）。"""
    pending: set[tuple[int, int]] = set()
    starts: list[list[int]] = []
    widths: list[int] = []
    for r, row in enumerate(rows):
        col = 0
        row_starts: list[int] = []
        while (r, col) in pending:
            pending.discard((r, col))
            col += 1
        for cell in row:
            while (r, col) in pending:
                pending.discard((r, col))
                col += 1
            row_starts.append(col)
            for c in range(cell.colspan):
                for dr in range(1, cell.rowspan):
                    pending.add((r + dr, col))
                col += 1
        while (r, col) in pending:
            pending.discard((r, col))
            col += 1
        starts.append(row_starts)
        widths.append(col)
    return starts, widths


def _render_table_html(rows: list[list[_Cell]], overrides: dict[tuple[int, int], str]) -> str:
    """按原始 rowspan/colspan 结构重新序列化，只替换 overrides 指定格的文本。

    输出只供 flatten_html_table 消费（自产自销），不追求兼容 MinerU 原始格式。
    """
    parts = ["<table>"]
    for tr_index, row in enumerate(rows):
        parts.append("<tr>")
        for td_index, cell in enumerate(row):
            text = overrides.get((tr_index, td_index), cell.text)
            attrs = ""
            if cell.rowspan > 1:
                attrs += f' rowspan="{cell.rowspan}"'
            if cell.colspan > 1:
                attrs += f' colspan="{cell.colspan}"'
            parts.append(f"<td{attrs}>{text}</td>")
        parts.append("</tr>")
    parts.append("</table>")
    return "".join(parts)


def _is_cjk(ch: str) -> bool:
    return bool(ch) and "一" <= ch <= "鿿"


def _content_length(text: str) -> int:
    """去空白后的字符数——用于内容守恒比较，避免 HTML 换行空白造成误差。"""
    return len(re.sub(r"\s+", "", text))


def _nearest_non_whitespace(text: str, index: int, step: int) -> str:
    """跳过空白，返回沿 step 方向遇到的第一个非空白字符（越界返回空串）。"""
    i = index
    while 0 <= i < len(text) and text[i].isspace():
        i += step
    return text[i] if 0 <= i < len(text) else ""


def _expand_span_with_surrounding_whitespace(text: str, start: int, end: int) -> tuple[int, int]:
    """把待删除区间向两侧扩展，吞掉紧邻的空白——噪音标记两侧的空白本身也是
    抽取伪影（真实词被拆断时中间插入的间隔），删标记时应该一并吞掉，
    让两侧的汉字重新贴合，而不是留下一个空格。"""
    s, e = start, end
    while s > 0 and text[s - 1].isspace():
        s -= 1
    while e < len(text) and text[e].isspace():
        e += 1
    return s, e


def _clean_cell_marker_noise(cell_text: str) -> str | None:
    """清除单元格内被夹在两个汉字中间、或背靠背同字母重复的噪音枚举标记。

    只是结构信号（字符类型相邻关系），不依赖任何具体文字：
    - 噪音（删除）：紧邻的前后字符（跳过空白）都是汉字——标记把真实词
      拆断了；或者与紧邻的前一个标记是同一字母、中间只隔空白——背靠背
      重复，删前一个、留后一个。
    - 真正的枚举边界：紧邻标点/单元格边界，不会同时被两个汉字夹住，
      保持不动。

    返回 None 表示没找到可安全清除的噪音标记，或者清除后仍有短残片
    （安全阀：噪音标记不能完全解释这格的损伤，交给上层维持 unresolved）。
    """
    markers = list(_ENUM_MARKER.finditer(cell_text))
    if not markers:
        return None

    noise_spans: list[tuple[int, int]] = []
    prev_marker: re.Match | None = None
    for m in markers:
        before = _nearest_non_whitespace(cell_text, m.start() - 1, -1)
        after = _nearest_non_whitespace(cell_text, m.end(), 1)
        is_word_split = _is_cjk(before) and _is_cjk(after)

        is_immediate_duplicate = (
            prev_marker is not None
            and cell_text[prev_marker.start()] == cell_text[m.start()]
            and cell_text[prev_marker.end():m.start()].strip() == ""
        )

        if is_word_split:
            noise_spans.append(_expand_span_with_surrounding_whitespace(cell_text, m.start(), m.end()))
        elif is_immediate_duplicate:
            noise_spans.append(_expand_span_with_surrounding_whitespace(
                cell_text, prev_marker.start(), prev_marker.end()
            ))
        prev_marker = m

    if not noise_spans:
        return None

    cleaned = cell_text
    for start, end in sorted(set(noise_spans), reverse=True):
        cleaned = cleaned[:start] + cleaned[end:]
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    remaining = list(_ENUM_MARKER.finditer(cleaned))
    for i, m in enumerate(remaining[:-1]):
        segment = cleaned[m.end():remaining[i + 1].start()].strip()
        if len(segment) <= FRAGMENT_MAX_LEN:
            return None  # 清理后仍有短残片，噪音标记解释不了这格的损伤

    return cleaned


def _clean_ocr_noise(cell_text: str, *, allow_linewrap_space_cleanup: bool = True) -> str:
    """清理格文本里的 OCR/提取噪音（Task #10b）。返回原文本表示没有噪音。

    allow_linewrap_space_cleanup=False 用于表头标签行（_is_label_row 命中的
    行）——header_body_leak 检测（_LEAK_SPLIT：≤4 字短标签 + 空白 + 长正文）
    专门扫这类行，那个空格是 leak 修复/冲突判定要用的结构信号，不是噪音，
    换行噪音清洗绝不能抢在 leak 检测前面把它吃掉：清掉了要么让真实 leak
    检测不到，要么让"因冲突搁置待复核"的格子被悄悄拼成没有间隔的错误文本。
    """
    cleaned = _ISOLATED_N_PREFIX.sub("", cell_text)
    cleaned = _ISOLATED_N_SUFFIX.sub("", cleaned)
    cleaned = _ADJACENT_DUPLICATE_PHRASE.sub(r"\1", cleaned)
    if allow_linewrap_space_cleanup:
        cleaned = _MIDWORD_LINEWRAP_SPACE.sub("", cleaned)
    return cleaned


# ── 诊断器 ────────────────────────────────────────────────────────────────────

class ComplexTableDamageDetector:
    """诊断 complex_table 原始 HTML 的结构损伤，并只修复高置信机械可逆子集。"""

    # ── 单表诊断（纯函数，供单测与 bundle 层共用） ─────────────────────────

    def diagnose_html_table(self, html: str) -> list[DamageFinding]:
        rows = _parse_table(html)
        findings: list[DamageFinding] = []
        for tr_index, row in enumerate(rows):
            if self._is_label_row(row):
                findings.extend(self._diagnose_label_row(tr_index, row))
            else:
                findings.extend(self._diagnose_body_row(tr_index, row))
        findings.extend(self._diagnose_boundary_shifts(rows))
        findings.extend(self._diagnose_orphan_cells(rows))
        findings.extend(self._diagnose_duplicate_enum_letters(rows))
        return findings

    @staticmethod
    def _is_label_row(row: list[_Cell]) -> bool:
        non_empty = [c for c in row if c.text]
        if len(non_empty) < MIN_LABEL_CELLS:
            return False
        labels = [c for c in non_empty if len(c.text) <= LABEL_MAX_LEN]
        return len(labels) / len(non_empty) >= LABEL_ROW_RATIO

    def _diagnose_label_row(self, tr_index: int, row: list[_Cell]) -> list[DamageFinding]:
        findings: list[DamageFinding] = []
        single_span = sum(1 for c in row if c.colspan == 1)
        for td_index, cell_obj in enumerate(row):
            cell = cell_obj.text
            # 标签列重复：短标签带 colspan≥2，而同行多数格是 colspan=1，
            # span 展开后会凭空复制出一列（等级轴被歪曲）。
            if (
                cell
                and len(cell) <= LABEL_MAX_LEN
                and cell_obj.colspan >= 2
                and single_span > len(row) / 2
            ):
                findings.append(DamageFinding(
                    damage_type=DAMAGE_DUPLICATED_ROW_COL,
                    tr_index=tr_index,
                    td_index=td_index,
                    cell_text=cell,
                    confidence=0.85,
                    reason=(
                        f"表头标签行第 {td_index} 格短标签 \"{cell}\" 带 "
                        f"colspan={cell_obj.colspan}，而同行 {single_span} 格均为单列，"
                        f"span 展开后会复制出重复标签列，歪曲等级轴；"
                        f"重复列删除风险高，不作自动修复候选"
                    ),
                    auto_fix_candidate=False,
                    variant="label_colspan_duplication",
                ))
                continue
            if _GHOST_ENUM.fullmatch(cell):
                findings.append(DamageFinding(
                    damage_type=DAMAGE_GHOST_ENUM_CELL,
                    tr_index=tr_index,
                    td_index=td_index,
                    cell_text=cell,
                    confidence=0.95,
                    reason=(
                        f"表头标签行第 {td_index} 格整格仅为枚举标记 \"{cell}\"，"
                        f"会把同行等级标签挤歪一列；ghost enum cell may carry real "
                        f"shifted body content; deletion is not mechanically safe —— "
                        f"已用真实样本核实：该幽灵列在正文行里有时是真垃圾残片，"
                        f"有时却可能承载被错位挪动的真实条款正文（删除方向无法机械"
                        f"确定该并入左侧还是右侧列），恒不作自动修复候选"
                    ),
                    auto_fix_candidate=False,
                ))
                continue
            m = _LEAK_SPLIT.match(cell)
            if m:
                label, tail = m.group(1), m.group(2)
                findings.append(DamageFinding(
                    damage_type=DAMAGE_HEADER_BODY_LEAK,
                    tr_index=tr_index,
                    td_index=td_index,
                    cell_text=cell,
                    confidence=0.9,
                    reason=(
                        f"表头标签行第 {td_index} 格在短标签 \"{label}\" 之后"
                        f"拖带了 {len(tail)} 字的连续正文，应为正文单元格开头泄漏进表头"
                    ),
                    auto_fix_candidate=True,
                    suspect_header_text=label,
                    suspect_body_cell=tail,
                ))
        return findings

    def _diagnose_body_row(self, tr_index: int, row: list[_Cell]) -> list[DamageFinding]:
        findings: list[DamageFinding] = []
        for td_index, cell_obj in enumerate(row):
            cell = cell_obj.text
            markers = list(_ENUM_MARKER.finditer(cell))
            if len(markers) < 2:
                continue
            # 各枚举标记之间/之后的正文片段长度
            segments: list[str] = []
            for i, m in enumerate(markers):
                start = m.end()
                end = markers[i + 1].start() if i + 1 < len(markers) else len(cell)
                segments.append(cell[start:end].strip())
            short = [s for s in segments if len(s) <= FRAGMENT_MAX_LEN]
            if not short:
                continue
            findings.append(DamageFinding(
                damage_type=DAMAGE_CROSS_COLUMN_SPLIT,
                tr_index=tr_index,
                td_index=td_index,
                cell_text=cell,
                confidence=0.7,
                reason=(
                    f"正文格含 {len(markers)} 个枚举标记，但其中 {len(short)} 个标记后"
                    f"仅剩 ≤{FRAGMENT_MAX_LEN} 字残片（如 {short[0]!r}），"
                    f"应为条款正文被拆到相邻单元格后的残留；残片归属无法机械确定"
                ),
                auto_fix_candidate=False,
                suspect_body_cell=cell,
            ))
        return findings

    def _diagnose_boundary_shifts(self, rows: list[list[_Cell]]) -> list[DamageFinding]:
        """Detect adjacent-cell boundary shifts in tier/breadth columns.

        Typical source damage: a coordinate row is split as ["10", "档生态圈"]
        while the same table overwhelmingly uses "N档" in the tier axis.
        The majority pattern keeps this rule out of arbitrary tables that merely
        contain a number followed by a word starting with "档".
        """
        tier_pattern_counts: dict[int, int] = {}
        for row in rows:
            for td_index, cell in enumerate(row):
                if _TIER_WITH_SUFFIX.fullmatch(cell.text):
                    tier_pattern_counts[td_index] = tier_pattern_counts.get(td_index, 0) + 1
        if not tier_pattern_counts:
            return []

        findings: list[DamageFinding] = []
        for tr_index, row in enumerate(rows):
            for td_index in range(len(row) - 1):
                left = row[td_index].text
                right = row[td_index + 1].text
                tier_pattern_count = tier_pattern_counts.get(td_index, 0)
                if tier_pattern_count < MIN_TIER_PATTERN_CELLS:
                    continue
                if not _TIER_DIGITS_ONLY.fullmatch(left):
                    continue
                if not right.startswith(_TIER_SUFFIX) or len(right) <= len(_TIER_SUFFIX):
                    continue
                repaired_left = f"{left}{_TIER_SUFFIX}"
                repaired_right = right[len(_TIER_SUFFIX):]
                findings.append(DamageFinding(
                    damage_type=DAMAGE_CROSS_CELL_BOUNDARY_SHIFT,
                    tr_index=tr_index,
                    td_index=td_index,
                    cell_text=f"{left} | {right}",
                    confidence=0.95,
                    reason=(
                        f"同一 complex_table 第 {td_index} 列已有 {tier_pattern_count} 个 "
                        f"N档 档次轴样本，但第 {tr_index} 行相邻两格被切成 "
                        f"\"{left}\" + \"{right}\"；"
                        f"可机械还原为 \"{repaired_left}\" + \"{repaired_right}\""
                    ),
                    auto_fix_candidate=True,
                    suspect_header_text=repaired_left,
                    suspect_body_cell=repaired_right,
                    variant="tier_suffix_boundary_shift",
                ))
        return findings

    def _diagnose_orphan_cells(self, rows: list[list[_Cell]]) -> list[DamageFinding]:
        """孤儿残片格：某行的有效列数（含 rowspan 占位）超出表宽（众数）。

        典型成因：正文格全部被标 rowspan=2 给一个装不进表宽的残片行腾位，
        span 展开后正文行整体复制、残片悬在表宽之外。
        """
        if len(rows) < 2:
            return []
        starts, widths = _cell_start_columns(rows)
        try:
            table_width = statistics.mode(widths)
        except statistics.StatisticsError:
            return []
        findings: list[DamageFinding] = []
        for tr_index, row in enumerate(rows):
            for td_index, cell_obj in enumerate(row):
                if starts[tr_index][td_index] < table_width:
                    continue
                findings.append(DamageFinding(
                    damage_type=DAMAGE_DUPLICATED_ROW_COL,
                    tr_index=tr_index,
                    td_index=td_index,
                    cell_text=cell_obj.text,
                    confidence=0.8,
                    reason=(
                        f"第 {tr_index} 行有效列数 {widths[tr_index]} 超出表宽"
                        f"（众数 {table_width}），第 {td_index} 格 "
                        f"\"{cell_obj.text[:20]}\" 为装不进表宽的孤儿残片；"
                        f"其占位会迫使相邻正文行被 rowspan 复制；"
                        f"残片归属无法机械确定，不作自动修复候选"
                    ),
                    auto_fix_candidate=False,
                    variant="orphan_fragment_row",
                ))
        return findings

    def _diagnose_duplicate_enum_letters(self, rows: list[list[_Cell]]) -> list[DamageFinding]:
        """格内重复枚举字母（Task #10c，只诊断不修复）：同一格内同一个
        枚举字母（a/b/c/...）出现 ≥2 次。真实样本已核实：这是相邻行同列
        内容跨行泄漏进本格时，把泄漏内容自带的枚举前缀也带了进来——正常
        的单一等级格内每个字母只应出现一次。跟 cross_column_split 是两种
        不同信号（那边靠"标记后残片过短"，这里靠"字母重复"），可能命中
        同一格，属于同一处物理损伤的不同侧面，不冲突。
        """
        findings: list[DamageFinding] = []
        for tr_index, row in enumerate(rows):
            if self._is_label_row(row):
                continue
            for td_index, cell_obj in enumerate(row):
                cell = cell_obj.text
                letters = [m.group(0)[0] for m in _ENUM_MARKER.finditer(cell)]
                if len(letters) == len(set(letters)):
                    continue
                findings.append(DamageFinding(
                    damage_type=DAMAGE_DUPLICATE_ENUM_LETTER,
                    tr_index=tr_index,
                    td_index=td_index,
                    cell_text=cell,
                    confidence=0.6,
                    reason=(
                        f"第 {tr_index} 行第 {td_index} 格内同一枚举字母重复出现"
                        f"（{letters}），正常单一等级格内每个字母只应出现一次；"
                        f"疑似相邻行同列内容跨行泄漏进本格，归属无法机械确定，"
                        f"不作自动修复候选"
                    ),
                    auto_fix_candidate=False,
                    variant="duplicate_enum_letter",
                ))
        return findings

    # ── header_body_leak 保守修复（阶段二 B-1） ────────────────────────────

    def plan_leak_repairs(self, html: str) -> tuple[list[LeakRepairPlan], list[DamageFinding]]:
        """对一张表的全部诊断发现做安全校验，返回可自动应用的 leak 修复计划。

        校验条件（用户 2026-07-03 定死）：
        - 目标正文格 = 泄漏格的同一 grid 列、下一行（第一个正文行）；
        - 该目标格存在，且未被任何其他 damage record 命中；
        - 用 grid 列号（经 rowspan/colspan 换算）对齐，不用行内 td 序号——
          不同表的名称列是否被 rowspan 吸收会导致 td 序号偏移量不同。
        """
        rows = _parse_table(html)
        findings = self.diagnose_html_table(html)
        starts, _ = _cell_start_columns(rows)
        damaged_positions = {(f.tr_index, f.td_index) for f in findings}

        plans: list[LeakRepairPlan] = []
        for f in findings:
            if f.damage_type != DAMAGE_HEADER_BODY_LEAK:
                continue
            target_tr = f.tr_index + 1
            if target_tr >= len(rows):
                continue
            grid_col = starts[f.tr_index][f.td_index]
            target_td = next(
                (idx for idx, start in enumerate(starts[target_tr]) if start == grid_col),
                None,
            )
            if target_td is None or (target_tr, target_td) in damaged_positions:
                continue
            plans.append(LeakRepairPlan(
                tr_index=f.tr_index,
                td_index=f.td_index,
                target_tr_index=target_tr,
                target_td_index=target_td,
                label=f.suspect_header_text,
                tail=f.suspect_body_cell,
            ))
        return plans, findings

    def repair_header_body_leaks(self, html: str) -> tuple[str, list[LeakRepairPlan]]:
        """应用 plan_leak_repairs 选出的安全修复，返回 (修复后 HTML, 已应用计划)。

        不跨列、不删列、不改表宽：只把每条计划的 label 写回标签格、
        tail 前置到目标正文格，其余单元格原样保留。
        """
        rows = _parse_table(html)
        plans, _ = self.plan_leak_repairs(html)
        if not plans:
            return html, []

        overrides: dict[tuple[int, int], str] = {}
        for p in plans:
            overrides[(p.tr_index, p.td_index)] = p.label
            target_cell = rows[p.target_tr_index][p.target_td_index]
            overrides[(p.target_tr_index, p.target_td_index)] = p.tail + target_cell.text
        return _render_table_html(rows, overrides), plans

    def plan_boundary_shift_repairs(self, html: str) -> list[BoundaryShiftRepairPlan]:
        """返回高置信相邻格边界错位修复计划。

        目前只覆盖一种机械可逆形态：同表已有多个 "N档" 档次轴样本，
        但某一行被切成 ["10", "档生态圈"]，可还原为 ["10档", "生态圈"]。
        """
        plans: list[BoundaryShiftRepairPlan] = []
        for f in self.diagnose_html_table(html):
            if f.damage_type != DAMAGE_CROSS_CELL_BOUNDARY_SHIFT:
                continue
            plans.append(BoundaryShiftRepairPlan(
                tr_index=f.tr_index,
                td_index=f.td_index,
                target_td_index=f.td_index + 1,
                repaired_left=f.suspect_header_text,
                repaired_right=f.suspect_body_cell,
            ))
        return plans

    def plan_marker_noise_repairs(self, html: str) -> list[MarkerNoiseRepairPlan]:
        """返回单元格内部标记噪音（cross_column_split 安全子集）的修复计划。

        范围限定：只处理被诊断为 DAMAGE_CROSS_COLUMN_SPLIT 的格子——
        header_body_leak/ghost_enum_cell/duplicated_row_col 各有自己的
        专属修复机制，不该被这里的"标记噪音清理"顺手碰到。

        每个符合范围的格子先各自独立尝试清理。安全阀（同行连坐）：
        1. 如果同一行里还有*任何其它类型*的损伤（不只是 cross_column_split），
           说明这一行更可能是跨列内容打散，本行的 cross_column_split 格子
           也不自动修，继续维持 unresolved；
        2. 只有当这一行里*所有* cross_column_split 格子都能独立清理干净，
           才应用这一整行的修复计划；只要有一个清不干净
           （_clean_cell_marker_noise 返回 None），整行都不应用——避免
           "看起来修好了一半"的误导性局部修复。
        """
        rows = _parse_table(html)
        findings = self.diagnose_html_table(html)
        all_damaged_cells_by_row: dict[int, set[int]] = {}
        split_cells_by_row: dict[int, set[int]] = {}
        for f in findings:
            all_damaged_cells_by_row.setdefault(f.tr_index, set()).add(f.td_index)
            if f.damage_type == DAMAGE_CROSS_COLUMN_SPLIT:
                split_cells_by_row.setdefault(f.tr_index, set()).add(f.td_index)

        plans: list[MarkerNoiseRepairPlan] = []
        for tr_index, split_cells in split_cells_by_row.items():
            if all_damaged_cells_by_row.get(tr_index, set()) != split_cells:
                continue  # 同行还有别的损伤类型，判定为跨列打散，整行不修
            row = rows[tr_index]
            row_plans: list[MarkerNoiseRepairPlan] = []
            row_fully_cleanable = True
            for td_index in split_cells:
                original = row[td_index].text
                cleaned = _clean_cell_marker_noise(original)
                if cleaned is None or cleaned == original:
                    row_fully_cleanable = False
                    break
                row_plans.append(MarkerNoiseRepairPlan(
                    tr_index=tr_index, td_index=td_index, cleaned_text=cleaned,
                ))
            if row_fully_cleanable:
                plans.extend(row_plans)
        return plans

    def repair_marker_noise(self, html: str) -> tuple[str, list[MarkerNoiseRepairPlan]]:
        """应用 plan_marker_noise_repairs 选出的安全修复，返回 (修复后 HTML, 已应用计划)。"""
        rows = _parse_table(html)
        plans = self.plan_marker_noise_repairs(html)
        if not plans:
            return html, []
        overrides = {(p.tr_index, p.td_index): p.cleaned_text for p in plans}
        return _render_table_html(rows, overrides), plans

    # ── 格内 OCR/提取噪音清洗（Task #10b） ──────────────────────────────────

    def plan_ocr_noise_repairs(self, html: str) -> list[OcrNoiseRepairPlan]:
        """扫描全表所有格子，对每格独立尝试 OCR 噪音清洗，不要求先有 DamageFinding。

        跟 marker_noise 不同：marker_noise 只处理已被诊断为 cross_column_split
        的格子（同行连坐保护）；这里的噪音（孤立字母、相邻重复短语）跟枚举
        标记打散是两类不相关的问题，任何格子都可能独立命中，不需要先诊断。
        """
        rows = _parse_table(html)
        plans: list[OcrNoiseRepairPlan] = []
        for tr_index, row in enumerate(rows):
            is_label_row = self._is_label_row(row)
            for td_index, cell in enumerate(row):
                cleaned = _clean_ocr_noise(
                    cell.text, allow_linewrap_space_cleanup=not is_label_row
                )
                if cleaned != cell.text:
                    plans.append(OcrNoiseRepairPlan(
                        tr_index=tr_index, td_index=td_index,
                        original_text=cell.text, cleaned_text=cleaned,
                    ))
        return plans

    def repair_ocr_noise(self, html: str) -> tuple[str, list[OcrNoiseRepairPlan]]:
        """应用 plan_ocr_noise_repairs 选出的清洗，返回 (修复后 HTML, 已应用计划)。"""
        rows = _parse_table(html)
        plans = self.plan_ocr_noise_repairs(html)
        if not plans:
            return html, []
        overrides = {(p.tr_index, p.td_index): p.cleaned_text for p in plans}
        return _render_table_html(rows, overrides), plans

    # ── cross_column_split 内容打散重新拼接（Task #10） ────────────────────

    def evaluate_reattach_candidate(
        self,
        html: str,
        finding: DamageFinding,
        candidate: ReattachCandidate,
    ) -> ReattachRepairPlan | RejectedReattachCandidate:
        """规则闸门：候选生成器不直接写数据，落地与否只看这里的判定。

        校验（设计文档第 4 节 + 2026-07-09 真实数据核实后补充）：
        1. target 坐标必须落在本表格范围内，且不能就是残片格自己；
        2. 目标格拼接后文本不能跟拼接前一字不差——真实样本观测到模型会
           "假装拼接"，实际把残片信息悄悄丢弃，目标格原样返回；
        3. 拼接前后总字数（残片格 + 目标格，去空白）不能大幅缩水——真实
           样本观测到模型会静默丢弃一整段内容（如某个 c) 条款整体消失），
           这种情况结构校验和"新损伤"校验都发现不了，必须用字数守恒兜底；
        4/5. 应用候选后重新解析，行数/每行有效列数（含 span 占位）必须
           与原表完全一致——candidate 只允许改文本，不允许动结构；
        6. 应用后重新诊断，残片格和目标格都不能再命中任何 damage_type
           （包括新出现的）。

        全部硬检查通过后返回的 ReattachRepairPlan 带一个 confidence 分数
        （模型自评 + 内容守恒比例各半），是否真的自动落地由调用方
        （plan_reattach_repairs）按 REATTACH_APPLY_THRESHOLD 再判定一次。
        """
        rows = _parse_table(html)

        if not (0 <= candidate.target_tr_index < len(rows)):
            return RejectedReattachCandidate(
                finding.tr_index, finding.td_index, candidate, "target_row_out_of_range"
            )
        target_row = rows[candidate.target_tr_index]
        if not (0 <= candidate.target_td_index < len(target_row)):
            return RejectedReattachCandidate(
                finding.tr_index, finding.td_index, candidate, "target_column_out_of_range"
            )
        if (candidate.target_tr_index, candidate.target_td_index) == (finding.tr_index, finding.td_index):
            return RejectedReattachCandidate(
                finding.tr_index, finding.td_index, candidate, "target_same_as_source"
            )

        original_target_text = target_row[candidate.target_td_index].text
        if candidate.corrected_target_text.strip() == original_target_text.strip():
            return RejectedReattachCandidate(
                finding.tr_index, finding.td_index, candidate, "target_unchanged_noop"
            )

        original_source_text = rows[finding.tr_index][finding.td_index].text
        original_combined_len = _content_length(original_source_text) + _content_length(original_target_text)
        corrected_combined_len = (
            _content_length(candidate.corrected_source_text)
            + _content_length(candidate.corrected_target_text)
        )
        conservation_ratio = (
            corrected_combined_len / original_combined_len if original_combined_len > 0 else 1.0
        )
        if conservation_ratio < _REATTACH_CONSERVATION_HARD_FLOOR:
            return RejectedReattachCandidate(
                finding.tr_index, finding.td_index, candidate, "content_loss_detected"
            )

        overrides = {
            (finding.tr_index, finding.td_index): candidate.corrected_source_text,
            (candidate.target_tr_index, candidate.target_td_index): candidate.corrected_target_text,
        }
        new_html = _render_table_html(rows, overrides)

        # candidate 只替换已有格子的文本，_render_table_html 保留原始
        # rowspan/colspan，行数/列结构机械上不可能改变——这一检查是防御性的
        # （防将来 candidate 形态变化或本函数被误用），当前构造下不会触发，
        # 因此不为它单独写一个只能人工构造反例才能命中的测试。
        new_rows = _parse_table(new_html)
        _, new_widths = _cell_start_columns(new_rows)
        _, old_widths = _cell_start_columns(rows)
        if len(new_rows) != len(rows) or new_widths != old_widths:
            return RejectedReattachCandidate(
                finding.tr_index, finding.td_index, candidate, "structure_changed"
            )

        touched = {
            (finding.tr_index, finding.td_index),
            (candidate.target_tr_index, candidate.target_td_index),
        }
        new_findings = self.diagnose_html_table(new_html)
        if any((f.tr_index, f.td_index) in touched for f in new_findings):
            return RejectedReattachCandidate(
                finding.tr_index, finding.td_index, candidate, "new_damage_introduced"
            )

        combined_confidence = round(
            (max(0.0, min(1.0, candidate.model_confidence)) + min(conservation_ratio, 1.0)) / 2,
            3,
        )
        return ReattachRepairPlan(
            tr_index=finding.tr_index,
            td_index=finding.td_index,
            target_tr_index=candidate.target_tr_index,
            target_td_index=candidate.target_td_index,
            corrected_source_text=candidate.corrected_source_text,
            corrected_target_text=candidate.corrected_target_text,
            confidence=combined_confidence,
        )

    def plan_reattach_repairs(
        self,
        html: str,
        candidate_generator: Callable[
            [DamageFinding, list[DamageFinding], list[list[_Cell]]], ReattachCandidate | None
        ],
    ) -> tuple[list[ReattachRepairPlan], list[RejectedReattachCandidate]]:
        """对一张表里全部 cross_column_split 发现尝试候选生成 + 规则闸门判定。

        candidate_generator 由调用方注入（生产环境是 LLM 调用，测试注入
        mock 函数），签名为
        (finding, 该表全部发现, 已解析的行数据) -> ReattachCandidate | None。
        返回 None 表示模型自己判断不出方向，直接维持 unresolved，不算
        candidate_generator 的错误。

        只处理 DAMAGE_CROSS_COLUMN_SPLIT 类型的发现——ghost_enum_cell/
        duplicated_row_col 各有自己的判定逻辑，风险性质不同，不复用这条
        候选生成器（设计文档第 6 节反例边界 1/2）。
        """
        findings = self.diagnose_html_table(html)
        split_findings = [f for f in findings if f.damage_type == DAMAGE_CROSS_COLUMN_SPLIT]
        rows = _parse_table(html)

        accepted: list[ReattachRepairPlan] = []
        rejected: list[RejectedReattachCandidate] = []

        for finding in split_findings:
            other_damaged = {
                (f.tr_index, f.td_index) for f in findings if f.tr_index == finding.tr_index
            } - {(finding.tr_index, finding.td_index)}
            if other_damaged:
                # 同一行还有别的损伤（可能是另一个 split 格，也可能是别的
                # 类型）——说明这一行更可能是复杂打散，整行都不处理，候选
                # 生成器不会被调用（同 plan_marker_noise_repairs 的"同行
                # 连坐"思路，设计文档第 6 节反例边界 5）。
                rejected.append(
                    RejectedReattachCandidate(
                        finding.tr_index, finding.td_index, None, "row_has_other_damage"
                    )
                )
                continue

            candidate = candidate_generator(finding, findings, rows)
            if candidate is None:
                rejected.append(
                    RejectedReattachCandidate(
                        finding.tr_index, finding.td_index, None, "model_returned_unknown"
                    )
                )
                continue

            result = self.evaluate_reattach_candidate(html, finding, candidate)
            if isinstance(result, ReattachRepairPlan):
                if result.confidence >= REATTACH_APPLY_THRESHOLD:
                    accepted.append(result)
                else:
                    # 通过了全部结构性硬检查，但置信度不够高——真实数据
                    # 核实过：这一档里仍然可能藏着规则闸门抓不住的细粒度
                    # 问题（如残留的重复标记）。宁可进 unresolved 带上
                    # 候选内容交给人工复核，也不自动落地。
                    rejected.append(
                        RejectedReattachCandidate(
                            finding.tr_index, finding.td_index, candidate,
                            "confidence_below_threshold",
                        )
                    )
            else:
                rejected.append(result)

        return accepted, rejected

    def repair_reattach(
        self,
        html: str,
        candidate_generator: Callable[
            [DamageFinding, list[DamageFinding], list[list[_Cell]]], ReattachCandidate | None
        ],
    ) -> tuple[str, list[ReattachRepairPlan]]:
        """应用 plan_reattach_repairs 选出的已接受计划，返回 (修复后 HTML, 已应用计划)。"""
        rows = _parse_table(html)
        accepted, _ = self.plan_reattach_repairs(html, candidate_generator)
        if not accepted:
            return html, []
        overrides: dict[tuple[int, int], str] = {}
        for p in accepted:
            overrides[(p.tr_index, p.td_index)] = p.corrected_source_text
            overrides[(p.target_tr_index, p.target_td_index)] = p.corrected_target_text
        return _render_table_html(rows, overrides), accepted

    def repair_safe_html_damage(
        self,
        html: str,
        candidate_generator: Callable[
            [DamageFinding, list[DamageFinding], list[list[_Cell]]], ReattachCandidate | None
        ]
        | None = None,
    ) -> tuple[
        str,
        list[LeakRepairPlan],
        list[BoundaryShiftRepairPlan],
        list[MarkerNoiseRepairPlan],
        list[ReattachRepairPlan],
        list[RejectedReattachCandidate],
        list[OcrNoiseRepairPlan],
    ]:
        """应用当前已证明机械安全的 complex_table 修复子集。

        candidate_generator 非 None 时额外尝试 cross_column_split 的重新
        拼接（Task #10）——规则闸门仍然独立判定，不会因为传了 generator
        就照单全收；不传 candidate_generator 时行为与 Task #10 之前完全
        一致（cross_column_split 恒进 unresolved）。OCR 噪音清洗（Task #10b）
        是纯规则、不调 LLM，恒生效，不受 candidate_generator 影响。
        """
        rows = _parse_table(html)
        leak_plans, _ = self.plan_leak_repairs(html)
        boundary_plans = self.plan_boundary_shift_repairs(html)
        marker_noise_plans = self.plan_marker_noise_repairs(html)
        ocr_noise_plans = self.plan_ocr_noise_repairs(html)
        reattach_plans: list[ReattachRepairPlan] = []
        rejected_reattach: list[RejectedReattachCandidate] = []
        if candidate_generator is not None:
            reattach_plans, rejected_reattach = self.plan_reattach_repairs(html, candidate_generator)

        if (
            not leak_plans and not boundary_plans and not marker_noise_plans
            and not reattach_plans and not ocr_noise_plans
        ):
            return html, [], [], [], [], rejected_reattach, []

        overrides: dict[tuple[int, int], str] = {}
        for p in leak_plans:
            overrides[(p.tr_index, p.td_index)] = p.label
            target_cell = rows[p.target_tr_index][p.target_td_index]
            overrides[(p.target_tr_index, p.target_td_index)] = p.tail + target_cell.text
        for p in boundary_plans:
            overrides[(p.tr_index, p.td_index)] = p.repaired_left
            overrides[(p.tr_index, p.target_td_index)] = p.repaired_right
        for p in marker_noise_plans:
            overrides[(p.tr_index, p.td_index)] = p.cleaned_text
        for p in ocr_noise_plans:
            # marker_noise/leak/boundary/reattach 都可能已经改写了同一格；
            # 只有还没被其它规则接触过的格子才应用 OCR 清洗结果，避免用
            # 清洗前的旧文本覆盖掉其它规则已经写入的新文本。
            if (p.tr_index, p.td_index) not in overrides:
                overrides[(p.tr_index, p.td_index)] = p.cleaned_text
        for p in reattach_plans:
            overrides[(p.tr_index, p.td_index)] = p.corrected_source_text
            overrides[(p.target_tr_index, p.target_td_index)] = p.corrected_target_text
        return (
            _render_table_html(rows, overrides),
            leak_plans,
            boundary_plans,
            marker_noise_plans,
            reattach_plans,
            rejected_reattach,
            ocr_noise_plans,
        )

    # ── bundle 层（Stage -0.5 接入点） ────────────────────────────────────

    def repair_bundle(
        self,
        bundle,
        document_id: str,
        candidate_generator: Callable[
            [DamageFinding, list[DamageFinding], list[list[_Cell]]], ReattachCandidate | None
        ]
        | None = None,
    ):
        """诊断全部 complex_table 损伤；仅 header_body_leak 的安全子集自动修复。

        其余损伤类型（ghost_enum_cell / cross_column_split / duplicated_row_col /
        目标格冲突的 header_body_leak）恒进 unresolved，不修改数据——除非
        传入 candidate_generator，此时 cross_column_split 会额外尝试
        Task #10 的重新拼接；被规则闸门拒绝的候选仍进 unresolved，但
        detail 里会多一个 candidate_rejected_reason 字段供人工复核参考。
        """
        unresolved: list[UnresolvedAnomaly] = []
        repairs = []
        current = bundle
        raw_path = getattr(bundle, "raw_json_path", "") or ""
        if not raw_path or not Path(raw_path).exists():
            return bundle, [], unresolved

        try:
            data = json.loads(Path(raw_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("[ComplexTableDamageDetector] %s: 无法读取原始 JSON: %s", document_id, exc)
            return bundle, [], unresolved

        for page_idx, page in enumerate(data if isinstance(data, list) else []):
            if not isinstance(page, list):
                continue
            table_index_on_page = -1
            for item in page:
                if not isinstance(item, dict) or item.get("type") != "table":
                    continue
                content = item.get("content") or {}
                if content.get("table_type") != "complex_table":
                    continue
                table_index_on_page += 1
                html = content.get("html", "")
                source_table_id = self._map_source_table_id(
                    bundle, document_id, page_idx, table_index_on_page
                )

                # 只有能在 bundle.flat_tables 中定位到真实表时才尝试自动修复；
                # 映射不到（展平结果与原始 JSON 表数不一致等异常情况）时，
                # 没有可写回的目标，该表全部发现一律降级为 diagnosed_only。
                if current.get_table(source_table_id) is not None:
                    (
                        repaired_html, leak_plans, boundary_plans, marker_noise_plans,
                        reattach_plans, rejected_reattach, ocr_noise_plans,
                    ) = self.repair_safe_html_damage(html, candidate_generator)
                else:
                    repaired_html, leak_plans, boundary_plans, marker_noise_plans = html, [], [], []
                    reattach_plans, rejected_reattach, ocr_noise_plans = [], [], []
                applied_positions = {
                    (DAMAGE_HEADER_BODY_LEAK, p.tr_index, p.td_index)
                    for p in leak_plans
                } | {
                    (DAMAGE_CROSS_CELL_BOUNDARY_SHIFT, p.tr_index, p.td_index)
                    for p in boundary_plans
                } | {
                    (DAMAGE_CROSS_COLUMN_SPLIT, p.tr_index, p.td_index)
                    for p in marker_noise_plans
                } | {
                    (DAMAGE_CROSS_COLUMN_SPLIT, p.tr_index, p.td_index)
                    for p in reattach_plans
                }
                rejected_reattach_reason_by_position = {
                    (r.tr_index, r.td_index): r.reason for r in rejected_reattach
                }
                if (
                    leak_plans or boundary_plans or marker_noise_plans
                    or reattach_plans or ocr_noise_plans
                ):
                    leak_provenance = [
                        {
                            "damage_type": DAMAGE_HEADER_BODY_LEAK,
                            "page_idx": page_idx,
                            "table_index_on_page": table_index_on_page,
                            "tr_index": p.tr_index,
                            "td_index": p.td_index,
                            "target_tr_index": p.target_tr_index,
                            "target_td_index": p.target_td_index,
                            "label": p.label,
                            "tail": p.tail,
                        }
                        for p in leak_plans
                    ]
                    boundary_provenance = [
                        {
                            "damage_type": DAMAGE_CROSS_CELL_BOUNDARY_SHIFT,
                            "page_idx": page_idx,
                            "table_index_on_page": table_index_on_page,
                            "tr_index": p.tr_index,
                            "td_index": p.td_index,
                            "target_td_index": p.target_td_index,
                            "repaired_left": p.repaired_left,
                            "repaired_right": p.repaired_right,
                        }
                        for p in boundary_plans
                    ]
                    marker_noise_provenance = [
                        {
                            "damage_type": DAMAGE_CROSS_COLUMN_SPLIT,
                            "variant": "marker_noise_cleanup",
                            "page_idx": page_idx,
                            "table_index_on_page": table_index_on_page,
                            "tr_index": p.tr_index,
                            "td_index": p.td_index,
                            "cleaned_text": p.cleaned_text,
                        }
                        for p in marker_noise_plans
                    ]
                    reattach_provenance = [
                        {
                            "damage_type": DAMAGE_CROSS_COLUMN_SPLIT,
                            "variant": "llm_reattach",
                            "page_idx": page_idx,
                            "table_index_on_page": table_index_on_page,
                            "tr_index": p.tr_index,
                            "td_index": p.td_index,
                            "target_tr_index": p.target_tr_index,
                            "target_td_index": p.target_td_index,
                            "corrected_source_text": p.corrected_source_text,
                            "corrected_target_text": p.corrected_target_text,
                        }
                        for p in reattach_plans
                    ]
                    ocr_noise_provenance = [
                        {
                            "damage_type": DAMAGE_OCR_NOISE,
                            "variant": "ocr_noise_cleanup",
                            "page_idx": page_idx,
                            "table_index_on_page": table_index_on_page,
                            "tr_index": p.tr_index,
                            "td_index": p.td_index,
                            "original_text": p.original_text,
                            "cleaned_text": p.cleaned_text,
                        }
                        for p in ocr_noise_plans
                    ]
                    current, action = reflatten_and_swap(
                        current,
                        source_table_id,
                        repaired_html,
                        confidence=0.9,
                        reason=(
                            f"complex_table safe repairs: "
                            f"header_body_leak={len(leak_plans)}, "
                            f"cross_cell_boundary_shift={len(boundary_plans)}, "
                            f"marker_noise_cleanup={len(marker_noise_plans)}, "
                            f"llm_reattach={len(reattach_plans)}, "
                            f"ocr_noise_cleanup={len(ocr_noise_plans)}; "
                            f"other damage types remain unresolved"
                        ),
                        provenance=(
                            leak_provenance + boundary_provenance
                            + marker_noise_provenance + reattach_provenance
                            + ocr_noise_provenance
                        ),
                    )
                    repairs.append(action)

                for f in self.diagnose_html_table(html):
                    if (f.damage_type, f.tr_index, f.td_index) in applied_positions:
                        continue  # 已自动修复，不重复进 unresolved
                    detail = {
                        "damage_type": f.damage_type,
                        "variant": f.variant,
                        "page_idx": page_idx,
                        "table_index_on_page": table_index_on_page,
                        "tr_index": f.tr_index,
                        "td_index": f.td_index,
                        "cell_text": f.cell_text,
                        "suspect_header_text": f.suspect_header_text,
                        "suspect_body_cell": f.suspect_body_cell,
                        "auto_fix_candidate": f.auto_fix_candidate,
                    }
                    rejection_reason = rejected_reattach_reason_by_position.get(
                        (f.tr_index, f.td_index)
                    )
                    if rejection_reason is not None:
                        detail["candidate_rejected_reason"] = rejection_reason
                    unresolved.append(UnresolvedAnomaly(
                        rule_id=RULE_ID,
                        source_table_id=source_table_id,
                        row_index=f.tr_index,
                        confidence=f.confidence,
                        reason=f.reason,
                        detail=detail,
                    ))

        if repairs or unresolved:
            logger.info(
                "[ComplexTableDamageDetector] %s: complex_table 自动修复 %d 处，%d 处待复核",
                document_id, len(repairs), len(unresolved),
            )
        return current, repairs, unresolved

    @staticmethod
    def _map_source_table_id(bundle, document_id: str, page_idx: int, nth_on_page: int) -> str:
        """按"页码 + 页内序号"把原始表映射回展平表 ID；映射不到时给可追溯的合成 ID。"""
        source_page = page_idx + 1
        same_page = [
            t for t in getattr(bundle, "flat_tables", [])
            if getattr(t, "source_page", None) == source_page
        ]
        if nth_on_page < len(same_page):
            return same_page[nth_on_page].source_table_id
        return f"{document_id}_rawP{page_idx}T{nth_on_page}"


# ── cross_column_split 候选生成器（Task #10，LLM 编排层） ──────────────────
#
# 跟上面的规则闸门是两个独立单元：闸门是纯函数、不调 LLM，已经单独测试
# 验收；这里是"喂给 LLM 什么、怎么解析它的回答"，LLM 调用本身通过参数
# 注入（生产传 utils.llm_client.LLMClient 实例，测试传 stub）。
#
# 方案（不需要视觉输入模型，降级为纯文本判断）：给模型看残片格文本 + 左右
# 相邻格文本，模型直接产出判断方向（left/right/unknown）和拼接后两个格子
# 各自的完整文本（不是"插入位置"，避免模型给错偏移量算出乱码）。
# unknown 或解析失败一律返回 None，交给 plan_reattach_repairs 维持
# unresolved——这跟规则闸门是两层独立保护，模型给出的候选还要再过一遍
# evaluate_reattach_candidate 的结构/再诊断校验才会真的落地。

_REATTACH_VALID_DIRECTIONS = {"left", "right", "unknown"}


def _reattach_prompt(
    source_text: str,
    left_text: str | None,
    right_text: str | None,
) -> tuple[str, str]:
    """构造判断残片归属方向的 system/user prompt。"""
    system = (
        "你是中文标准文档表格内容修复助手。PDF 解析工具在重建表格时，把某个"
        "单元格的正文错误地拆散到了相邻单元格，只在原位置留下枚举标记"
        "（如 a) b) c)）和短小的文字残片。你会看到这个残片格的文本，以及它"
        "左右相邻格子的文本。判断这个残片在语义上应该拼进左边格子还是右边"
        "格子，使拼接后的文本读起来是通顺完整的中文句子。如果两边都不通顺、"
        "或者无法确定，直接回答 unknown，不要勉强给出一个方向。"
        "corrected_target_text 必须是拼接后完整、真实、没有遗漏原文任何"
        "内容的文本——不能只返回目标格原文不做任何改动，也不能在拼接时"
        "丢掉目标格或残片格原有的任何一句话。"
        "confidence 如实反映你对这次拼接的把握程度，不要习惯性给高分。"
        "只返回 JSON，不要输出任何其他文字。"
    )
    user = json.dumps(
        {
            "source_cell_text": source_text,
            "left_neighbor_text": left_text,
            "right_neighbor_text": right_text,
            "response_format": {
                "direction": "left | right | unknown",
                "corrected_source_text": "残片格拼接后应保留的文本（通常为空字符串）",
                "corrected_target_text": "被选中的相邻格拼接修复后的完整文本，必须包含原来两个格子的全部内容",
                "confidence": "0.0 到 1.0 之间的数字，表示你对这次拼接方向和拼接结果的把握程度",
            },
            "note": "direction 为 unknown 时可以省略 corrected_source_text/corrected_target_text/confidence",
        },
        ensure_ascii=False,
    )
    return system, user


def _parse_reattach_response(raw: str) -> dict | None:
    """解析 LLM 的原始响应；解析失败/方向不合法/字段缺失/unknown 一律返回 None。"""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None

    direction = data.get("direction")
    if direction not in _REATTACH_VALID_DIRECTIONS:
        return None
    if direction == "unknown":
        return None

    corrected_source_text = data.get("corrected_source_text")
    corrected_target_text = data.get("corrected_target_text")
    if not isinstance(corrected_source_text, str) or not isinstance(corrected_target_text, str):
        return None

    confidence = data.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        return None
    if not (0.0 <= confidence <= 1.0):
        return None

    return {
        "direction": direction,
        "corrected_source_text": corrected_source_text,
        "corrected_target_text": corrected_target_text,
        "confidence": float(confidence),
    }


def generate_reattach_candidate_via_llm(
    llm_client,
    finding: DamageFinding,
    row: list[_Cell],
) -> ReattachCandidate | None:
    """对单个 cross_column_split 发现调用一次 LLM，产出候选或 None。

    llm_client 只要求有跟 utils.llm_client.LLMClient.call() 同签名的
    call(system_prompt, user_prompt, expect_json=True) -> str 方法——
    这里不直接依赖那个具体类，方便测试注入 stub。
    """
    left_text = row[finding.td_index - 1].text if finding.td_index > 0 else None
    right_text = row[finding.td_index + 1].text if finding.td_index + 1 < len(row) else None

    system, user = _reattach_prompt(finding.cell_text, left_text, right_text)
    raw = llm_client.call(system, user, expect_json=True)
    parsed = _parse_reattach_response(raw)
    if parsed is None:
        return None

    if parsed["direction"] == "left":
        target_td_index = finding.td_index - 1
    else:
        target_td_index = finding.td_index + 1

    return ReattachCandidate(
        target_tr_index=finding.tr_index,
        target_td_index=target_td_index,
        corrected_source_text=parsed["corrected_source_text"],
        corrected_target_text=parsed["corrected_target_text"],
        model_confidence=parsed["confidence"],
    )


def make_llm_reattach_candidate_generator(
    llm_client,
) -> Callable[[DamageFinding, list[DamageFinding], list[list[_Cell]]], ReattachCandidate | None]:
    """把 llm_client 闭包进一个匹配 plan_reattach_repairs 期望签名的函数。"""

    def _generator(
        finding: DamageFinding,
        all_findings: list[DamageFinding],
        rows: list[list[_Cell]],
    ) -> ReattachCandidate | None:
        return generate_reattach_candidate_via_llm(llm_client, finding, rows[finding.tr_index])

    return _generator


_FLAT_OCR_NOISE_RULE_ID = "FLAT_TABLE_OCR_NOISE_CLEANUP"


class FlatTableOcrNoiseCleaner:
    """在 bundle.flat_tables（已展平，跟 table_type 无关）这一层复用
    _clean_ocr_noise，堵住 ComplexTableDamageDetector.repair_bundle() 只处理
    table_type=="complex_table" 的缺口。

    受控重跑 GBT39116_2020 时发现：GBT39116 受换行空格噪音影响的表
    （"产品设计"）原始 table_type 是 "simple_table"，从未进入过
    ComplexTableDamageDetector 的检测/修复路径——这个类独立于那条判断，
    对全部 flat_tables 的每个格子都尝试同一套清洗规则（孤立 N/相邻重复
    短语/换行拼接空格），不需要先诊断出具体 damage_type。
    """

    def repair_bundle(self, bundle, document_id: str):
        new_tables = []
        repairs: list[RepairAction] = []
        unresolved: list[UnresolvedAnomaly] = []

        for table in bundle.flat_tables:
            new_grid = [list(row) for row in table.grid_data]
            for row_index, row in enumerate(new_grid):
                for col_index, cell in enumerate(row):
                    original = cell if isinstance(cell, str) else str(cell or "")
                    cleaned = _clean_ocr_noise(original)
                    if cleaned == original:
                        continue
                    new_grid[row_index][col_index] = cleaned
                    repairs.append(RepairAction(
                        rule_id=_FLAT_OCR_NOISE_RULE_ID,
                        source_table_id=table.source_table_id,
                        row_index=row_index,
                        confidence=0.9,
                        reason=(
                            f"格 ({row_index},{col_index}) 清理 OCR/换行拼接噪音，"
                            f"跟 table_type 无关（复用 Task #10b 同一套 _clean_ocr_noise）"
                        ),
                        before={"cell_value": original},
                        after={"cell_value": cleaned},
                    ))
            new_table = copy.copy(table)
            new_table.grid_data = new_grid
            new_tables.append(new_table)

        new_bundle = copy.copy(bundle)
        new_bundle.flat_tables = new_tables
        return new_bundle, repairs, unresolved
