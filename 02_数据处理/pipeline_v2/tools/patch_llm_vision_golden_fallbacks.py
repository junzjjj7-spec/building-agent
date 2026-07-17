"""
tools/patch_llm_vision_golden_fallbacks.py
=============================================
一次性补丁脚本：修复 build_llm_vision_golden.py 跑完之后仍然 fallback 的条目。

根因：这些条目对应的"能力等级标准"内容跨页，续接的那一页同时也是
下一个子域的开头，用"这一页是不是属于目标子域"过滤的窄提示词会让
模型看到新标题就判定"不属于"、直接回 NOT_FOUND，漏掉续接内容。

本脚本对每个仍缺失的子域，把它对应的边界页改用"宽松模式"（不按子域
名过滤，把页面上能看到的所有能力等级标准内容都转录，按章节标题分段）
重新转录，再按子域名在转录结果里定位对应分段、解析出缺失的等级。

只处理传入的 golden 文件，就地覆盖同一份文件（调用前建议自己留一份
备份，或者本来就在 git 里能回滚）。
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from build_llm_vision_golden import (
    _LEVEL_HEADER_RE,
    _LEVEL_NUM_MAP,
    _SUBITEM_RE,
    format_original_text,
    format_sub_items,
    locate_subdomain_pages,
    parse_transcription,
    render_page_png,
    transcribe_page,
)

_SECTION_TAG_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)


def extract_leading_orphan_subitems(seg_text: str) -> list[str]:
    """
    续接段有时开头就是裸编号子项（1) ... 2) ...），前面没有等级标题——
    说明上一页只截到"标题"没截到"正文"，正文续在这一页开头。
    返回第一个等级标题出现之前的所有裸编号子项文本（已去掉编号前缀）。
    """
    first_header = _LEVEL_HEADER_RE.search(seg_text)
    head = seg_text[: first_header.start()] if first_header else seg_text
    orphans = []
    for line in head.splitlines():
        m = _SUBITEM_RE.match(line.strip())
        if m:
            orphans.append(m.group(1).strip())
    return orphans


def split_broad_transcription(text: str) -> list[tuple[str, str]]:
    """把宽松模式的转录结果按 '## 编号 子域名' 标记切成 (子域名, 内容) 段。"""
    tags = list(_SECTION_TAG_RE.finditer(text))
    if not tags:
        return [("", text)]
    segments = []
    for idx, tag in enumerate(tags):
        name = tag.group(1).strip()
        start = tag.end()
        end = tags[idx + 1].start() if idx + 1 < len(tags) else len(text)
        segments.append((name, text[start:end]))
    return segments


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("golden_path")
    parser.add_argument("pdf_path")
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", default="gpt-5.4")
    parser.add_argument("--cache-dir", default=".tmp/vision_golden_cache_patch")
    args = parser.parse_args()

    golden_path = Path(args.golden_path)
    pdf_path = Path(args.pdf_path)
    cache_dir = Path(args.cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    model_data = json.loads(golden_path.read_text(encoding="utf-8"))

    subdomains: list[dict] = []
    for section in model_data.get("sections", []):
        for domain in section.get("data", {}).get("domains", []):
            for sub in domain.get("subdomains", []):
                subdomains.append(sub)

    start_pages = locate_subdomain_pages(pdf_path, len(subdomains))

    fixed = []
    still_missing = []

    for idx, (sub, start_page) in enumerate(zip(subdomains, start_pages)):
        missing_levels = {
            int(req["level"])
            for req in sub.get("requirements", [])
            if req.get("verbatim_status", "").startswith("llm_vision_not_found")
        }
        if not missing_levels:
            continue

        name = sub["name"]
        # 缺失的都是后面几级，边界页大概率是 start_page+1 或 +2（下一子域紧挨着开始的那页）
        recovered: dict[int, dict] = {}
        for boundary_offset in (1, 2, 3):
            page_no = start_page + boundary_offset
            cache_file = cache_dir / f"{idx:02d}_{name}_{page_no}_broad.txt"
            if cache_file.exists():
                transcription = cache_file.read_text(encoding="utf-8")
            else:
                png = render_page_png(pdf_path, page_no)
                transcription = transcribe_page(
                    png, name, args.api_key, args.base_url, args.model, broad_mode=True
                )
                cache_file.write_text(transcription, encoding="utf-8")

            if transcription.strip() == "NOT_FOUND":
                continue

            for seg_name, seg_text in split_broad_transcription(transcription):
                is_continuation = "CONTINUATION_FROM_PREVIOUS_PAGE" in seg_name
                if not is_continuation and name not in seg_name and seg_name not in name:
                    continue

                if is_continuation:
                    # 续接段开头可能是裸编号（没有等级标题），是上一页只截到
                    # 标题、正文续在这里的情况——归到目前还缺的最小那个 level。
                    orphans = extract_leading_orphan_subitems(seg_text)
                    still_missing_sorted = sorted(missing_levels - recovered.keys())
                    if orphans and still_missing_sorted:
                        target_level = still_missing_sorted[0]
                        recovered[target_level] = {
                            "text": "".join(orphans),
                            "sub_items": orphans,
                        }

                seg_levels = parse_transcription(seg_text)
                for level, level_data in seg_levels.items():
                    if level in missing_levels and level not in recovered:
                        recovered[level] = level_data

            if set(recovered.keys()) >= missing_levels:
                break

        for req in sub.get("requirements", []):
            level = int(req["level"])
            if level in recovered:
                formatted = format_original_text(recovered[level])
                req["original_text"] = formatted
                req["normalized_text"] = formatted
                req["sub_items"] = format_sub_items(recovered[level]["sub_items"])
                req["verbatim_status"] = "llm_vision_transcribed_broad_mode_patch"
                fixed.append(f"{name} level={level}")

        still = missing_levels - set(recovered.keys())
        for level in still:
            still_missing.append(f"{name} level={level}")

    golden_path.write_text(json.dumps(model_data, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"补上 {len(fixed)} 条: {fixed}")
    print(f"仍缺 {len(still_missing)} 条: {still_missing}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
