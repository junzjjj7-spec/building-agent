"""
tools/build_llm_vision_golden_gbt45988.py
============================================
GBT45988 正文条款（第4~9章，31条）的 LLM 视觉转录golden构建。

跟 GBT36073 的关键区别：这份文档没有"等级"维度，每个条款
（4 / 5.1 / 5.2.3.2 / ... / 9）只对应一段文本，不是 5 个等级各一段。
条款号本身就是最可靠的匹配键——已验证 MinerU 抽取会把"5.1"这类
编号写坏（比如"5.1 通则"变成"51 通则"），但视觉转录能读对，所以
按"页面上转录出来的条款号"做匹配，不依赖 golden 里已有的、被验证
不精确的 source_ref.page 字段。

内容范围小（PDF 第10~18页，9页），采用"每页一次转录，按条款号切分"
的策略，而不是像 GBT36073 那样按子域逐个定位页码——效率更高，因为
这里没有等级导致的"一个子域可能跨多页"的复杂度，条款粒度本身就是
自然的切分单位。
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from build_llm_vision_golden import render_page_png, transcribe_page

_SECTION_TAG_RE = re.compile(r"^##[ \t]*(\S+)[ \t]*(.*?)[ \t]*$", re.MULTILINE)
_SUBITEM_RE = re.compile(r"^\s*(?:[a-zA-Z]|\d+)[）)]\s*(.+)$")


def transcribe_gbt45988_page(png_bytes, api_key: str, base_url: str, model: str) -> str:
    import base64
    import time
    import requests

    img_b64 = base64.b64encode(png_bytes).decode()
    prompt = (
        "请把图片里所有带编号的条款正文逐字转录出来"
        "（编号形如 4 / 5.1 / 5.2.3.2 / 8 / 9 这种多级数字编号，"
        "每页可能包含一个或多个条款，也可能是上一页条款正文的延续）。"
        "每条前面用「## 编号 标题」标注（照抄页面上的原文编号和标题，"
        "标题抄不全或看不清就留空）。"
        "如果页面开头就是没有编号标题的正文延续内容（上一页没登完），"
        "也要转录，标注为「## CONTINUATION_FROM_PREVIOUS_PAGE」。"
        "条款内部如果有 a)/b)/c) 或 1)/2)/3) 这类编号列表，也要保留编号，"
        "不要遗漏、不要改写用词。"
        "如果这一页完全没有条款正文内容，只输出：NOT_FOUND。"
        "否则直接输出转录结果，不要解释。"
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
        "max_tokens": 4096,
    }
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    last_error = None
    for attempt in range(5):
        try:
            resp = requests.post(f"{base_url}/chat/completions", json=payload, headers=headers, timeout=120)
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"视觉 API 调用重试 5 次仍失败: {last_error}")


def split_by_clause(text: str) -> list[tuple[str, str, str]]:
    """返回 [(clause_number, title, body), ...]，按 '## 编号 标题' 切分。"""
    tags = list(_SECTION_TAG_RE.finditer(text))
    if not tags:
        return []
    segments = []
    for idx, tag in enumerate(tags):
        clause_no = tag.group(1).strip()
        title = tag.group(2).strip()
        start = tag.end()
        end = tags[idx + 1].start() if idx + 1 < len(tags) else len(text)
        segments.append((clause_no, title, text[start:end]))
    return segments


def extract_lead_and_subitems(body: str) -> tuple[str, list[str] | None, str]:
    """
    从条款正文块里切出三段：
    - 引导句（编号列表出现之前的文字，例如"...包括但不限于："）
    - sub_items（a)/b)/c)/1)/2)/3) 编号列表项）
    - 收尾段落（编号列表结束之后还跟着的正文，例如某些条款在 a)/b)
      列表说完之后还有一段不带编号的总结性文字——不是每条都有，但
      有的话不能丢，早期版本只顾"列表前"和"列表中"，把"列表后"的
      内容漏了）。

    三段都不能丢——跟管道实际产物（原样保留了引导句+列表+收尾）逐字
    比对时，少了任何一段都会产生假阴性，误判成管道抽取错误。
    format_text() 会把三段重新拼回去。

    没有编号列表时，返回 (整段正文, None, "")。
    """
    lines = [l for l in body.splitlines() if l.strip()]
    marked_indices = [i for i, l in enumerate(lines) if _SUBITEM_RE.match(l.strip())]
    if not marked_indices:
        return "".join(lines), None, ""

    first_marked, last_marked = marked_indices[0], marked_indices[-1]
    lead_lines = lines[:first_marked]
    between_lines = lines[first_marked:last_marked + 1]
    trailing_lines = lines[last_marked + 1:]

    subitems = [
        m.group(1).strip()
        for line in between_lines
        if (m := _SUBITEM_RE.match(line.strip()))
    ]
    if len(subitems) < len(between_lines) * 0.5:
        # 大半行其实不是编号项，不认为这是编号列表结构，整段按原文拼接返回。
        return "".join(lines), None, ""

    return "".join(lead_lines), subitems, "".join(trailing_lines)


def format_text(lead_text: str, sub_items: list[str] | None, trailing_text: str = "") -> str:
    if not sub_items:
        return lead_text
    numbered = "\n".join(f"{i + 1}) {item}" for i, item in enumerate(sub_items))
    parts = [p for p in (lead_text, numbered, trailing_text) if p]
    return "\n".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("golden_path")
    parser.add_argument("pdf_path")
    parser.add_argument("output_path")
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", default="gpt-5.4")
    parser.add_argument("--first-page", type=int, required=True, help="正文起始 PDF 页码（1-indexed）")
    parser.add_argument("--last-page", type=int, required=True, help="正文结束 PDF 页码（1-indexed，含）")
    parser.add_argument("--cache-dir", default=".tmp/vision_golden_cache_gbt45988")
    args = parser.parse_args()

    golden_model = json.loads(Path(args.golden_path).read_text(encoding="utf-8-sig"))
    cache_dir = Path(args.cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    mr = golden_model["sections"][0]["data"]
    requirements: list[dict] = []
    for domain in mr["domains"]:
        for sub in domain["subdomains"]:
            for req in sub["requirements"]:
                requirements.append(req)

    by_clause: dict[str, dict] = {req["clause"]: req for req in requirements if req.get("clause")}
    print(f"待匹配条款数: {len(by_clause)}")

    recovered_by_clause: dict[str, dict[str, Any]] = {}
    last_open_clause = None

    for page_no in range(args.first_page, args.last_page + 1):
        cache_file = cache_dir / f"page_{page_no}.txt"
        if cache_file.exists():
            transcription = cache_file.read_text(encoding="utf-8")
        else:
            png = render_page_png(Path(args.pdf_path), page_no)
            transcription = transcribe_gbt45988_page(png, args.api_key, args.base_url, args.model)
            cache_file.write_text(transcription, encoding="utf-8")

        if transcription.strip() == "NOT_FOUND":
            continue

        for clause_no, title, body in split_by_clause(transcription):
            if clause_no == "CONTINUATION_FROM_PREVIOUS_PAGE":
                if last_open_clause is None or last_open_clause not in recovered_by_clause:
                    continue
                target_data = recovered_by_clause[last_open_clause]

                # 续接段落开头、第一个编号子项出现之前的文字，是接上一页
                # 最后一条（通常被截断）内容的尾巴，不是新条目——要拼回
                # 已有内容，不能按"有没有匹配到编号"直接丢弃。拼到哪要看
                # 当前进度：已经有编号子项了，就是最后一条子项没写完；
                # 还没有子项（引导句本身被截断），就是引导句没写完。
                lines = [l for l in body.splitlines() if l.strip()]
                first_marked = next(
                    (i for i, l in enumerate(lines) if _SUBITEM_RE.match(l.strip())),
                    None,
                )
                leading_lines = lines if first_marked is None else lines[:first_marked]
                rest_lines = [] if first_marked is None else lines[first_marked:]

                leading_text = "".join(leading_lines)
                if leading_text:
                    if target_data.get("trailing_text"):
                        # 已经进入"列表后收尾段落"阶段，续接的开头文字接收尾段落的尾巴
                        target_data["trailing_text"] += leading_text
                    elif target_data.get("sub_items"):
                        target_data["sub_items"][-1] += leading_text
                    else:
                        target_data["lead_text"] = target_data.get("lead_text", "") + leading_text

                new_subitems = [
                    m.group(1).strip()
                    for line in rest_lines
                    if (m := _SUBITEM_RE.match(line.strip()))
                ]
                if new_subitems:
                    if not target_data.get("sub_items"):
                        target_data["sub_items"] = []
                    target_data["sub_items"].extend(new_subitems)
                continue

            if clause_no not in by_clause:
                continue

            lead_text, sub_items, trailing_text = extract_lead_and_subitems(body)
            recovered_by_clause[clause_no] = {
                "lead_text": lead_text,
                "sub_items": sub_items,
                "trailing_text": trailing_text,
            }
            last_open_clause = clause_no

    fixed = []
    still_missing = []
    for clause_no, req in by_clause.items():
        data = recovered_by_clause.get(clause_no)
        if not data:
            still_missing.append(clause_no)
            continue
        formatted = format_text(data["lead_text"], data.get("sub_items"), data.get("trailing_text", ""))
        req["original_text"] = formatted
        req["normalized_text"] = formatted
        req["sub_items"] = data.get("sub_items")
        req["verbatim_status"] = "llm_vision_transcribed"
        fixed.append(clause_no)

    Path(args.output_path).write_text(json.dumps(golden_model, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"补上 {len(fixed)} 条: {fixed}")
    print(f"仍缺 {len(still_missing)} 条: {still_missing}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
