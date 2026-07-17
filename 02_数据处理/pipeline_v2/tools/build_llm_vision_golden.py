"""
tools/build_llm_vision_golden.py
==================================
用视觉 LLM 直接读取 PDF 页面图片，逐字转录每个子域"能力等级标准"小节，
产出一份不经过 MinerU/pdfplumber 字符流提取的独立 golden 基准。

跟 build_verbatim_golden.py 的区别：那个是从 MinerU markdown 里提取，
本质上还是复用了被测链路自己的产物，测不出 MinerU 抽取阶段丢的信息
（等级数字、a)/b)/c) 编号）。这个脚本绕开 MinerU，直接对原始 PDF 页面
截图做视觉转录，是真正独立于被测链路的基准来源。

不写入项目正式配置（.env / utils/llm_client.py）——所用的 key/端点
是一次性验证用途，故 api_key/base_url 只接受命令行传参，不落盘。

依赖 pdfplumber 定位每个子域"能力等级标准如下"小节的页码（按 golden
里 domains/subdomains 的既有顺序做位置对应，不按名字子串匹配——后者
在名字互相包含/提及时会误命中，见 GBT36073 的"数据战略规划"/
"数据战略实施"案例）。域/子域分组和顺序完全沿用现有 golden，不重新
判断"归属"，只重新转录"原文"。
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import time
from pathlib import Path
from typing import Any

import pdfplumber
import pypdfium2 as pdfium
import requests

_HEADING_MARK_RE = re.compile(r"能力等级标准如下")
_LEVEL_HEADER_RE = re.compile(
    r"^[a-eA-E][）)]\s*第\s*([1-5１-５一二三四五])\s*级[,，]\s*(.+?)[:：]\s*$",
    re.MULTILINE,
)
_SUBITEM_RE = re.compile(r"^\s*\d+[）)]\s*(.+)$")

_LEVEL_NUM_MAP = {
    "1": 1, "２": 2, "2": 2, "3": 3, "4": 4, "5": 5,
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "１": 1, "３": 3, "４": 4, "５": 5,
}


def locate_subdomain_pages(pdf_path: Path, subdomain_count: int) -> list[int]:
    """
    按文档出现顺序返回每个子域"能力等级标准如下"所在的起始页码（1-indexed）。
    返回值长度应等于 subdomain_count，按 golden 里子域的既有顺序一一对应。
    """
    pages_text: list[str] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            pages_text.append(page.extract_text(x_tolerance=1, y_tolerance=3) or "")

    full_text = ""
    page_offsets: list[int] = []
    for text in pages_text:
        page_offsets.append(len(full_text))
        full_text += text + "\n"

    def page_for_offset(offset: int) -> int:
        for i in range(len(page_offsets) - 1, -1, -1):
            if offset >= page_offsets[i]:
                return i + 1
        return 1

    starts = [m.start() for m in _HEADING_MARK_RE.finditer(full_text)]
    if len(starts) != subdomain_count:
        raise ValueError(
            f"「能力等级标准如下」出现次数 {len(starts)} 与子域数 {subdomain_count} 不一致，"
            f"位置对应假设不成立，需要人工核实页码"
        )
    return [page_for_offset(s) for s in starts]


def render_page_png(pdf_path: Path, page_number_1indexed: int, scale: float = 3.0) -> bytes:
    pdf = pdfium.PdfDocument(str(pdf_path))
    page = pdf[page_number_1indexed - 1]
    bitmap = page.render(scale=scale)
    pil_image = bitmap.to_pil()
    from io import BytesIO
    buf = BytesIO()
    pil_image.save(buf, format="PNG")
    return buf.getvalue()


def transcribe_page(
    png_bytes: bytes,
    subdomain_name: str,
    api_key: str,
    base_url: str,
    model: str,
    timeout: int = 120,
    broad_mode: bool = False,
) -> str:
    img_b64 = base64.b64encode(png_bytes).decode()
    if broad_mode:
        # 宽松模式：不按子域名过滤，把这一页上能看到的所有"能力等级标准"
        # 小节内容全部转录出来（可能跨两个子域），每段前面标注所属的
        # 章节编号和标题原文。用于修复"内容跨页、模型误判这页不属于
        # 目标子域从而漏转"的情况——匹配交给调用方按文档顺序做，不依赖
        # 模型自己判断"是不是这个子域"。
        prompt = (
            "请把图片里所有「能力等级标准」小节的内容逐字转录出来"
            "（这一页可能包含一个或两个子域的内容，都要转录）。"
            "每段前面用「## 章节编号 子域名」标注所属小节（照抄页面上的原文标题）。"
            "特别注意：如果页面**开头**就是 a)/b)/c)/d)/e) 或 第4级/第5级 这类编号内容、"
            "前面没有看到子域标题——说明这是上一页没抄完、延续过来的能力等级标准列表，"
            "**也必须转录**，不要因为看不到子域名就跳过；这一段前面标注"
            "「## CONTINUATION_FROM_PREVIOUS_PAGE」。"
            "保留所有编号（第几级、a)/b)/c)、1)/2)/3)），不要遗漏任何一条，不要改写用词。"
            "如果这一页完全没有「能力等级标准」相关内容（包括延续内容），只输出：NOT_FOUND。"
            "否则直接输出转录结果，不要解释。"
        )
    else:
        prompt = (
            f"请把图片中「{subdomain_name}」这个子域的"
            f"「能力等级标准」小节内容逐字转录出来，保留所有编号"
            f"（第几级、a)/b)/c)、1)/2)/3)），不要遗漏任何一条，不要改写用词。"
            f"如果这一页没有看到「{subdomain_name}」的能力等级标准小节，"
            f"只输出：NOT_FOUND。否则直接输出转录结果，不要解释。"
        )
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                ],
            }
        ],
        "max_tokens": 2000,
    }
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    last_error: Exception | None = None
    for attempt in range(5):
        try:
            resp = requests.post(f"{base_url}/chat/completions", json=payload, headers=headers, timeout=timeout)
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]
        except (requests.HTTPError, requests.ConnectionError, requests.Timeout) as exc:
            last_error = exc
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"视觉 API 调用重试 5 次仍失败: {last_error}")


def parse_transcription(text: str) -> dict[int, dict[str, Any]]:
    """
    把转录文本解析成 {level: {"text": 拼好的整句, "sub_items": 编号子项列表或 None}}。
    sub_items 保留原文的编号切分颗粒度（1)/2)/3)...），供 Stage 5 原子拆分级别的
    校验使用；text 字段是子项去编号后用原文标点拼接的整句，兼容原有 golden schema。
    """
    headers = list(_LEVEL_HEADER_RE.finditer(text))
    levels: dict[int, dict[str, Any]] = {}
    for idx, header_match in enumerate(headers):
        level_token = header_match.group(1)
        level = _LEVEL_NUM_MAP.get(level_token)
        if not level:
            continue
        block_start = header_match.end()
        block_end = headers[idx + 1].start() if idx + 1 < len(headers) else len(text)
        block = text[block_start:block_end]

        subitem_texts = []
        for line in block.splitlines():
            m = _SUBITEM_RE.match(line.strip())
            if m:
                subitem_texts.append(m.group(1).strip())
        if subitem_texts:
            levels[level] = {
                "text": "".join(subitem_texts),
                "sub_items": subitem_texts,
            }
        else:
            # 没有子项编号，整段就是这一级的内容，没有可拆分的子项列表
            joined = " ".join(l.strip() for l in block.splitlines() if l.strip())
            if joined:
                levels[level] = {"text": joined, "sub_items": None}
    return levels


def format_sub_items(sub_items: list[str] | None) -> list[str] | None:
    """
    给 sub_items 列表里每一项重新拼回"N) "编号前缀，跟 original_text 的
    编号保持一致——不依赖数组下标隐含表达"第几条"，字面上就能看出来。
    sub_items 为空（该级本来没有编号子项）时原样返回 None。
    """
    if not sub_items:
        return sub_items
    return [f"{i + 1}) {item}" for i, item in enumerate(sub_items)]


def format_original_text(level_data: dict[str, Any]) -> str:
    """
    original_text 就该是"原文"——PDF 原文本身是编号列表（1)/2)/3)...），
    不该在这里剥掉编号只留合并后的整句。有 sub_items 时按编号重新拼回
    多行文本；没有 sub_items（该级本来就是单句、原文没有编号）时原样返回。
    """
    sub_items = level_data.get("sub_items")
    if not sub_items:
        return level_data["text"]
    return "\n".join(format_sub_items(sub_items))


def build_golden(
    golden_path: Path,
    pdf_path: Path,
    api_key: str,
    base_url: str,
    model: str,
    output_path: Path,
    cache_dir: Path,
) -> dict[str, Any]:
    golden_model = json.loads(golden_path.read_text(encoding="utf-8-sig"))

    subdomains: list[dict] = []
    for section in golden_model.get("sections", []):
        for domain in section.get("data", {}).get("domains", []):
            for sub in domain.get("subdomains", []):
                subdomains.append(sub)

    start_pages = locate_subdomain_pages(pdf_path, len(subdomains))

    cache_dir.mkdir(parents=True, exist_ok=True)
    stats = {"total_subdomains": len(subdomains), "total_requirements": 0,
              "replaced": 0, "fallback": 0, "not_found": []}

    new_model = json.loads(json.dumps(golden_model, ensure_ascii=False))
    new_subdomains: list[dict] = []
    for section in new_model.get("sections", []):
        for domain in section.get("data", {}).get("domains", []):
            for sub in domain.get("subdomains", []):
                new_subdomains.append(sub)

    failed: list[str] = []
    for idx, (sub, start_page) in enumerate(zip(new_subdomains, start_pages)):
        name = sub["name"]
        levels: dict[int, dict[str, Any]] = {}
        # 大部分小节在起始页就能读完；个别（尤其 4/5 级）会溢到后面第2、3页，都试一遍。
        for page_offset in (0, 1, 2):
            page_no = start_page + page_offset
            cache_file = cache_dir / f"{idx:02d}_{name}_{page_no}.txt"
            try:
                if cache_file.exists():
                    transcription = cache_file.read_text(encoding="utf-8")
                else:
                    png = render_page_png(pdf_path, page_no)
                    transcription = transcribe_page(png, name, api_key, base_url, model)
                    cache_file.write_text(transcription, encoding="utf-8")
                    time.sleep(0.5)
            except Exception as exc:  # noqa: BLE001 - 单个失败不阻断整批，记录后继续
                print(f"[跳过] {name} page={page_no}: {exc}")
                failed.append(f"{name} page={page_no}: {exc}")
                continue
            if transcription.strip() == "NOT_FOUND":
                continue
            page_levels = parse_transcription(transcription)
            for level, level_data in page_levels.items():
                if level not in levels:
                    levels[level] = level_data
            if len(levels) >= 5:
                break

        for req in sub.get("requirements", []):
            stats["total_requirements"] += 1
            level = int(req["level"])
            level_data = levels.get(level)
            if level_data:
                formatted = format_original_text(level_data)
                req["original_text"] = formatted
                req["normalized_text"] = formatted
                req["sub_items"] = format_sub_items(level_data["sub_items"])
                req["verbatim_status"] = "llm_vision_transcribed"
                stats["replaced"] += 1
            else:
                req["sub_items"] = None
                req["verbatim_status"] = "llm_vision_not_found_fallback_to_edited_golden_text"
                stats["fallback"] += 1
        if not levels:
            stats["not_found"].append(name)

    stats["failed_calls"] = failed
    output_path.write_text(json.dumps(new_model, ensure_ascii=False, indent=2), encoding="utf-8")
    return stats


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("golden_path")
    parser.add_argument("pdf_path")
    parser.add_argument("output_path")
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", default="gpt-5.4")
    parser.add_argument("--cache-dir", default=".tmp/vision_golden_cache")
    args = parser.parse_args()

    stats = build_golden(
        golden_path=Path(args.golden_path),
        pdf_path=Path(args.pdf_path),
        api_key=args.api_key,
        base_url=args.base_url,
        model=args.model,
        output_path=Path(args.output_path),
        cache_dir=Path(args.cache_dir),
    )
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
